"""Esportazione del modello a stella: cartella Parquet/CSV, zip in memoria, Excel, dizionario dati.

Il `risultato` è un oggetto con gli attributi `fact`, `dimensioni` (dict di DataFrame), `meta` (dict),
`parametri` (dict), `mappatura` (oggetto con `to_dict()`) e `preset_cdc` (come `pipeline.Risultato`).
Tabelle in più (per esempio i risultati della rete) si passano in `meta["tabelle_extra"]` (dict di DataFrame).

Ogni esportazione contiene:
- un file per tabella con il nome della tabella (`fact_accessi`, `dim_*`, tabelle in più);
- `dizionario_dati.csv` (tabella, colonna, tipo, descrizione);
- `LEGGIMI.txt` (come caricare la cartella in Power BI);
- `manifest.json` (versione dello schema, righe per tabella, SHA-256 di ogni file, parametri, preset, mappatura).

Con `pubblicabile=True` non si scrivono mai la fact a livello di accesso né `dim_paziente`:
al loro posto ci sono tabelle aggregate (`agg_*`) con i conteggi piccoli oscurati (`generale.k_min_celle`).

Il file Excel si scrive direttamente in formato xlsx (XML costruito a blocchi, senza cicli sulle righe):
è molto più veloce di openpyxl sulle tabelle grandi.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import io
import json
import math
import re
import zipfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager
from functools import partial
from pathlib import Path
from typing import IO, Any
from xml.sax.saxutils import escape as _escape_xml

import numpy as np
import pandas as pd

from . import __version__
from .contract import CDC_CLASSI, DIMENSIONI, FACT_ACCESSI
from .privacy import (
    METODI_SOPPRESSIONE,
    celle_piccole,
    colonne_conteggio,
    colonne_derivate,
    conta_celle_piccole,
    ha_colonne_individuali,
    sopprimi_celle_piccole,
)

VERSIONE_SCHEMA = "1"
FORMATI = ("parquet", "csv", "xlsx")
NOME_FACT = "fact_accessi"
# Tabelle a livello di singolo accesso o paziente: mai nelle esportazioni pubblicabili.
TABELLE_PERSONALI: tuple[str, ...] = (NOME_FACT, "dim_paziente")
K_PREDEFINITO = 10
RIGHE_MAX_EXCEL = 1_048_575          # righe di dati in un foglio Excel (più l'intestazione)
NOME_EXCEL = "tabelle.xlsx"
FILE_DIZIONARIO = "dizionario_dati.csv"
FILE_LEGGIMI = "LEGGIMI.txt"
FILE_MANIFEST = "manifest.json"
_RIGHE_ZIP64 = 500_000               # oltre questa soglia le voci dello zip usano ZIP64
# Chiavi di meta che finiscono nel manifest di un'esportazione pubblicabile (le altre solo per nome).
_META_PUBBLICABILE = ("periodo", "giorni", "anni", "varianti", "regioni", "province", "strutture")
# Parole che non devono mai finire nel manifest (chiavi di pseudonimizzazione e simili).
_RE_SEGRETO = re.compile(r"segret|secret|password|token|chiave_hmac", re.IGNORECASE)

_DESCR_FACT: dict[str, str] = {c.nome: c.descrizione for c in FACT_ACCESSI}

_DESCR_COLONNE: dict[str, str] = {
    # calendario
    "data": "Data (giorno).",
    "anno": "Anno.",
    "trimestre": "Trimestre (1-4).",
    "mese": "Mese (1-12).",
    "mese_nome": "Nome del mese.",
    "anno_mese": "Anno e mese nel formato AAAA-MM.",
    "settimana_iso": "Settimana dell'anno secondo ISO 8601.",
    "giorno": "Giorno del mese.",
    "giorno_settimana": "Giorno della settimana (1 = lunedì ... 7 = domenica).",
    "giorno_nome": "Nome del giorno della settimana.",
    "festivo": "Vero se il giorno è festivo.",
    "tipo_giorno": "Tipo di giorno (per esempio feriale o festivo).",
    "in_periodo": "Vero se il giorno è dentro il periodo coperto dai dati.",
    # ore e turni
    "ora": "Ora del giorno (0-23).",
    "etichetta": "Etichetta da mostrare.",
    "fascia_oraria": "Fascia oraria (dai parametri).",
    "turno": "Codice del turno (dai parametri).",
    "turno_nome": "Nome del turno.",
    "ore_turno": "Durata del turno in ore.",
    # fasce d'età
    "ordine": "Ordine di visualizzazione.",
    "eta_min": "Età minima della fascia (anni).",
    "eta_max": "Età massima della fascia (anni; vuoto se la fascia è aperta).",
    # strutture
    "nome": "Nome o etichetta.",
    "tipo": "Tipo.",
    "comune_sede": "Codice ISTAT del comune sede (testo).",
    "lat": "Latitudine (gradi decimali, WGS84).",
    "lon": "Longitudine (gradi decimali, WGS84).",
    "accessi": "Numero di accessi.",
    "pazienti": "Numero di pazienti distinti.",
    "primo_giorno": "Primo giorno con accessi.",
    "ultimo_giorno": "Ultimo giorno con accessi.",
    # pazienti
    "eta_primo_accesso": "Età al primo accesso del periodo.",
    "n_accessi": "Numero di accessi nel periodo.",
    "classe_frequenza": "Classe di frequenza d'uso del Pronto Soccorso.",
    "primo_accesso": "Data e ora del primo accesso.",
    "ultimo_accesso": "Data e ora dell'ultimo accesso.",
    # comuni
    "cod_istat": "Codice ISTAT del comune (6 cifre, testo).",
    "comune": "Nome del comune.",
    "cod_prov": "Codice ISTAT della provincia (testo).",
    "sigla_prov": "Sigla della provincia.",
    "provincia": "Nome della provincia.",
    "cod_reg": "Codice ISTAT della regione.",
    "regione": "Nome della regione.",
    "area_km2": "Superficie in km².",
    "pop_tot": "Popolazione residente totale.",
    "pop_m": "Popolazione residente, maschi.",
    "pop_f": "Popolazione residente, femmine.",
    "anno_popolazione": "Anno di riferimento della popolazione.",
    # codifiche
    "codice": "Codice (testo).",
    "descrizione": "Descrizione.",
    "livello": "Livello armonizzato 1-5 (0 = deceduto).",
    "gruppo": "Gruppo di aggregazione.",
    "minore": "Vero per i codici minori (livello 4 o 5).",
    "paese": "Nome dello Stato.",
    "area": "Area geografica.",
    "continente": "Continente.",
    # diagnosi
    "codice_puntato": "Codice ICD-9-CM con il punto (es. 465.9).",
    "categoria3": "Categoria ICD-9-CM a 3 caratteri.",
    "capitolo": "Capitolo ICD-9-CM.",
    "cdc_compatibile": "Esito della regola diagnostica CdC per il codice (vuoto = nessuna regola).",
    # Case della Comunità
    "cdc_classe": "Classe CdC: Compatibile, Non classificabile, Non compatibile.",
    "cdc_motivo": "Etichetta del primo criterio CdC falso o, se nessuno è falso, del primo non valutabile.",
    # aggregati
    "attesa_mediana_min": "Mediana dei minuti di attesa del gruppo.",
    "permanenza_mediana_min": "Mediana dei minuti di permanenza del gruppo.",
}
_DESCR_SPECIFICHE: dict[tuple[str, str], str] = {
    ("dim_diagnosi", "cdc_motivo"): "Motivo della regola diagnostica CdC per il codice.",
    ("dim_cdc_classe", "ordine"): "Ordine delle classi CdC (1 = Compatibile).",
}
_DESCR_TABELLE: dict[str, str] = {
    NOME_FACT: "Una riga per accesso (tabella dei fatti).",
    "agg_accessi_giorno": "Accessi per giorno, struttura, livello di triage in ingresso e gruppo di esito.",
    "agg_accessi_mese": "Accessi per mese, struttura, livello di triage in ingresso e gruppo di esito, con mediane.",
    "agg_residenza": "Accessi per comune di residenza, fascia d'età e sesso (tutto il periodo).",
    "agg_ora_settimana": "Accessi per struttura, giorno della settimana e ora di arrivo (tutto il periodo).",
    "agg_cdc_mese": "Accessi per mese, struttura e classe CdC.",
    "agg_cdc_motivi": "Accessi per classe CdC e motivo.",
    "dim_cdc_classe": "Classi CdC con ordine di visualizzazione.",
}


# ---------------------------------------------------------------------------------------------------------
# Raccolta delle tabelle
# ---------------------------------------------------------------------------------------------------------

def _valore(x: Any) -> Any:
    """Riduce un parametro scritto come {valore: ...} al solo valore."""
    if isinstance(x, Mapping) and "valore" in x:
        return x["valore"]
    return x


def _k_min(parametri: Mapping | None) -> int:
    generale = (parametri or {}).get("generale", {}) or {}
    k = _valore(generale.get("k_min_celle", K_PREDEFINITO))
    try:
        return max(int(k), 0)
    except (TypeError, ValueError):
        return K_PREDEFINITO


def _controlla_metodo(metodo: str) -> None:
    if metodo not in METODI_SOPPRESSIONE:
        raise ValueError(f"Metodo non previsto: {metodo!r}. Valori ammessi: {', '.join(METODI_SOPPRESSIONE)}.")


def _nome_tabella(nome: Any) -> str:
    """Nome di file sicuro: lettere, cifre, trattino basso e trattino."""
    pulito = re.sub(r"[^0-9A-Za-z_\-]+", "_", str(nome)).strip("_")
    return pulito or "tabella"


def _come_formati(formati: str | Iterable[str]) -> tuple[str, ...]:
    if isinstance(formati, str):
        formati = (formati,)
    elenco = []
    for f in formati:
        f = str(f).lower().lstrip(".")
        f = {"excel": "xlsx", "xls": "xlsx"}.get(f, f)
        if f not in FORMATI:
            raise ValueError(f"Formato non previsto: {f!r}. Formati ammessi: {', '.join(FORMATI)}.")
        if f not in elenco:
            elenco.append(f)
    if not elenco:
        raise ValueError("Serve almeno un formato di esportazione.")
    return tuple(elenco)


def _colonna_oggetto(s: pd.Series) -> pd.Series:
    """Converte una colonna `object` in un tipo che Parquet, CSV ed Excel scrivono senza sorprese."""
    tipo = pd.api.types.infer_dtype(s, skipna=True)
    if tipo in ("string", "empty"):
        return s.astype("string")
    if tipo == "boolean":
        return s.astype("boolean")
    if tipo == "integer":
        return s.astype("Int64")
    if tipo in ("floating", "mixed-integer-float"):
        return pd.to_numeric(s, errors="coerce").astype("float64")
    if tipo == "date":
        return s                                   # date senza ora: Parquet le scrive come date
    if tipo in ("datetime", "datetime64"):
        return pd.to_datetime(s, errors="coerce").astype("datetime64[us]")
    return s.astype("string")                      # valori misti: testo


def _prepara(df: pd.DataFrame) -> pd.DataFrame:
    """Uniforma i tipi prima della scrittura: testo "string", date-ora in microsecondi, niente "object" misti.

    Toglie anche `attrs`: pandas li scriverebbe nei metadati del Parquet (e si fermerebbe se non sono JSON).
    """
    if df.attrs:
        df = df.copy(deep=False)
        df.attrs = {}
    if any(n is not None for n in df.index.names):
        df = df.reset_index()                       # un indice con nome contiene informazione: diventa colonna
    if not all(isinstance(c, str) for c in df.columns):
        df = df.rename(columns=lambda c: str(c))
    nuove: dict[str, pd.Series] = {}
    for c in df.columns:
        s = df[c]
        tipo = s.dtype
        if isinstance(tipo, pd.CategoricalDtype):
            s = s.astype(s.cat.categories.dtype)
            tipo = s.dtype
            nuove[c] = s
        if isinstance(tipo, pd.StringDtype):
            if getattr(tipo, "na_value", pd.NA) is not pd.NA:   # "str" di pandas 3 (mancanti = NaN)
                nuove[c] = s.astype("string")
        elif pd.api.types.is_object_dtype(tipo):
            nuove[c] = _colonna_oggetto(s)
        elif isinstance(tipo, pd.DatetimeTZDtype):
            nuove[c] = s.dt.tz_localize(None).astype("datetime64[us]")
        elif pd.api.types.is_datetime64_dtype(tipo) and tipo != np.dtype("datetime64[us]"):
            nuove[c] = s.astype("datetime64[us]")
    if nuove:
        df = df.assign(**nuove)
    return df


def _dim_cdc_classe() -> pd.DataFrame:
    return pd.DataFrame({
        "cdc_classe": pd.Series(list(CDC_CLASSI), dtype="string"),
        "ordine": pd.Series(range(1, len(CDC_CLASSI) + 1), dtype="Int64"),
    })


def _tabelle_extra(meta: Mapping) -> tuple[dict[str, pd.DataFrame], list[str]]:
    extra = meta.get("tabelle_extra") or {}
    tabelle: dict[str, pd.DataFrame] = {}
    saltate: list[str] = []
    for nome, t in extra.items():
        if isinstance(t, pd.Series):
            t = t.to_frame()
        if isinstance(t, pd.DataFrame):
            tabelle[_nome_tabella(nome)] = t
        else:
            saltate.append(str(nome))
    return tabelle, saltate


def _serie_data(fact: pd.DataFrame) -> pd.Series:
    if "data_arrivo" in fact.columns:
        return pd.Series(fact["data_arrivo"], copy=False).astype("datetime64[us]")
    if "dt_arrivo" in fact.columns:
        return pd.to_datetime(fact["dt_arrivo"], errors="coerce").dt.normalize().astype("datetime64[us]")
    return pd.Series(pd.NaT, index=fact.index, dtype="datetime64[us]")


def _testo_anno_mese(chiave: pd.Series) -> pd.Series:
    """Da un intero AAAAMM al testo "AAAA-MM" (vuoto se mancante)."""
    numeri = pd.to_numeric(chiave, errors="coerce").astype("Int64")
    anno = (numeri // 100).astype("string")
    mese = (numeri % 100).astype("string").str.zfill(2)
    return (anno + "-" + mese).astype("string")


def _aggrega(base: pd.DataFrame, chiavi: list[str], k: int, metodo: str,
             mediane: Mapping[str, str] | None = None) -> tuple[pd.DataFrame, int]:
    """Conta gli accessi per gruppo (mancanti compresi, così i totali restano completi) e protegge i piccoli."""
    mediane = {n: c for n, c in (mediane or {}).items() if c in base.columns}
    if not chiavi:
        out = pd.DataFrame({"accessi": pd.Series([len(base)], dtype="Int64")})
    else:
        g = base.groupby(chiavi, dropna=False, sort=True, observed=True)
        if mediane:
            spec: dict[str, tuple[str, str]] = {}
            for nome, col in mediane.items():
                spec[nome] = (col, "median")
                spec[f"_n_{nome}"] = (col, "count")
            out = g.agg(**spec)
            out.insert(0, "accessi", g.size().to_numpy())
            out = out.reset_index()
        else:
            out = g.size().rename("accessi").reset_index()
    out["accessi"] = out["accessi"].astype("Int64")
    for nome in mediane:
        out[nome] = out[nome].astype("float64")
    if k <= 1:
        return out.drop(columns=[c for c in out.columns if c.startswith("_n_")]), 0
    n = int(celle_piccole(out["accessi"], k).sum())
    out = sopprimi_celle_piccole(out, "accessi", k, metodo=metodo, colonne_derivate=list(mediane))
    for nome in mediane:                       # mediana calcolata su pochi valori: si svuota
        pochi = pd.to_numeric(out[f"_n_{nome}"], errors="coerce").fillna(0).to_numpy() < k
        out[nome] = out[nome].mask(pochi)
    return out.drop(columns=[c for c in out.columns if c.startswith("_n_")]), n


def _aggregati(risultato: Any, k: int, metodo: str) -> tuple[dict[str, pd.DataFrame], dict[str, int]]:
    fact = getattr(risultato, "fact", None)
    if not isinstance(fact, pd.DataFrame):
        return {}, {}
    data = _serie_data(fact)
    chiave_mese = data.dt.year * 100 + data.dt.month
    giorno_sett = data.dt.day_of_week + 1
    colonne = {c: fact[c] for c in ("codice_struttura", "triage_ingresso_livello", "esito_gruppo",
                                    "comune_residenza", "residenza_tipo", "fascia_eta", "sesso", "ora_arrivo",
                                    "attesa_min", "permanenza_min", "cdc_classe", "cdc_motivo") if c in fact.columns}
    colonne.update(data_arrivo=data, _mese=chiave_mese, giorno_settimana=giorno_sett)
    base = pd.DataFrame(colonne, copy=False)       # solo le colonne che servono, senza copiare tutta la fact

    def presenti(*nomi: str) -> list[str]:
        return [c for c in nomi if c in base.columns]

    tabelle: dict[str, pd.DataFrame] = {}
    celle: dict[str, int] = {}
    ripresi = {"attesa_mediana_min": "attesa_min", "permanenza_mediana_min": "permanenza_min"}
    piani: list[tuple[str, list[str], Mapping[str, str] | None]] = [
        ("agg_accessi_giorno", presenti("data_arrivo", "codice_struttura", "triage_ingresso_livello", "esito_gruppo"),
         None),
        ("agg_accessi_mese", presenti("_mese", "codice_struttura", "triage_ingresso_livello", "esito_gruppo"),
         ripresi),
        ("agg_residenza", presenti("comune_residenza", "residenza_tipo", "fascia_eta", "sesso"), None),
        ("agg_ora_settimana", presenti("codice_struttura", "giorno_settimana", "ora_arrivo"), None),
    ]
    if "cdc_classe" in base.columns:
        piani.append(("agg_cdc_mese", presenti("_mese", "codice_struttura", "cdc_classe"), None))
        piani.append(("agg_cdc_motivi", presenti("cdc_classe", "cdc_motivo"), None))
    for nome, chiavi, mediane in piani:
        out, n = _aggrega(base, chiavi, k, metodo, mediane)
        if "_mese" in out.columns:
            out.insert(0, "anno_mese", _testo_anno_mese(out.pop("_mese")))
        if "giorno_settimana" in out.columns:
            out["giorno_settimana"] = pd.to_numeric(out["giorno_settimana"], errors="coerce").astype("Int64")
        tabelle[nome] = _prepara(out)
        celle[nome] = n
    return tabelle, celle


def tabelle_pubblicabili(risultato: Any, k: int | None = None, metodo: str = "oscura") -> dict[str, pd.DataFrame]:
    """Tabelle aggregate adatte alla diffusione, con i conteggi da 1 a k-1 oscurati (o arrotondati a 5).

    - `agg_accessi_giorno`: data_arrivo x codice_struttura x triage_ingresso_livello x esito_gruppo;
    - `agg_accessi_mese`: come sopra per anno_mese, con attesa e permanenza mediane;
    - `agg_residenza`: comune_residenza x residenza_tipo x fascia_eta x sesso;
    - `agg_ora_settimana`: codice_struttura x giorno_settimana x ora_arrivo;
    - `agg_cdc_mese` e `agg_cdc_motivi` se la fact ha `cdc_classe`.
    I gruppi con valori mancanti restano (i totali non perdono righe). `k` predefinito: `generale.k_min_celle`.
    Le mediane si svuotano anche quando sono calcolate su meno di k valori.
    """
    _controlla_metodo(metodo)
    k = _k_min(getattr(risultato, "parametri", None)) if k is None else max(int(k), 0)
    return _aggregati(risultato, k, metodo)[0]


@dataclasses.dataclass
class _Raccolta:
    tabelle: dict[str, pd.DataFrame]
    escluse: list[dict]
    celle_protette: dict[str, int]
    k: int | None
    metodo: str | None
    saltate: list[str]
    note: dict[tuple[str, str], str] = dataclasses.field(default_factory=dict)   # (tabella, colonna) -> nota


def _note_protezione(note: dict, nome: str, conteggi: Iterable[str], derivate: Iterable[str], k: int,
                     metodo: str) -> None:
    if k <= 1:
        return
    modo = "oscurati (vuoti)" if metodo == "oscura" else "arrotondati a multipli di 5"
    for c in conteggi:
        note[(nome, c)] = f"Valori da 1 a {k - 1} {modo}."
    for c in derivate:
        note[(nome, c)] = "Vuoto nelle righe con un conteggio protetto."


def _raccogli(risultato: Any, pubblicabile: bool, k: int | None, metodo: str) -> _Raccolta:
    _controlla_metodo(metodo)
    meta = getattr(risultato, "meta", None) or {}
    fact = getattr(risultato, "fact", None)
    dimensioni = dict(getattr(risultato, "dimensioni", None) or {})
    if isinstance(fact, pd.DataFrame) and "cdc_classe" in fact.columns and "dim_cdc_classe" not in dimensioni:
        dimensioni["dim_cdc_classe"] = _dim_cdc_classe()
    ordine = [d for d in DIMENSIONI if d in dimensioni] + [d for d in dimensioni if d not in DIMENSIONI]
    extra, saltate = _tabelle_extra(meta)
    gia = {NOME_FACT, *(_nome_tabella(d) for d in dimensioni)}
    doppie = sorted(set(extra) & gia)
    if doppie:
        raise ValueError(f"Tabelle in più con lo stesso nome di tabelle del modello: {', '.join(doppie)}")

    tabelle: dict[str, pd.DataFrame] = {}
    escluse: list[dict] = []
    if not pubblicabile:
        if isinstance(fact, pd.DataFrame):
            tabelle[NOME_FACT] = _prepara(fact)
        for d in ordine:
            if isinstance(dimensioni[d], pd.DataFrame):
                tabelle[_nome_tabella(d)] = _prepara(dimensioni[d])
        for nome, t in extra.items():
            tabelle[nome] = _prepara(t)
        return _Raccolta(tabelle, escluse, {}, None, None, saltate)

    k = _k_min(getattr(risultato, "parametri", None)) if k is None else max(int(k), 0)
    note: dict[tuple[str, str], str] = {}
    righe_fact = len(fact) if isinstance(fact, pd.DataFrame) else 0
    if isinstance(fact, pd.DataFrame):
        escluse.append({"tabella": NOME_FACT, "motivo": "una riga per accesso"})
    aggregati, celle = _aggregati(risultato, k, metodo)
    for nome, t in aggregati.items():
        tabelle[nome] = t
        _note_protezione(note, nome, ["accessi"], [c for c in t.columns if c.endswith("_mediana_min")], k, metodo)
    candidate = [(_nome_tabella(d), dimensioni[d], False) for d in ordine] + [(n, t, True) for n, t in extra.items()]
    for nome, t, in_piu in candidate:
        if not isinstance(t, pd.DataFrame):
            continue
        if nome in TABELLE_PERSONALI:
            escluse.append({"tabella": nome, "motivo": "una riga per paziente o per accesso"})
            continue
        if ha_colonne_individuali(t):
            escluse.append({"tabella": nome, "motivo": "contiene identificativi o istanti esatti di accesso"})
            continue
        t = _prepara(t)
        conteggi = colonne_conteggio(t)
        if in_piu and not conteggi and righe_fact > 0 and len(t) == righe_fact:
            escluse.append({"tabella": nome, "motivo": "stesse righe della fact e nessun conteggio: "
                                                       "probabilmente una riga per accesso"})
            continue
        if conteggi and k > 1:
            derivate = colonne_derivate(t, conteggi)
            n = conta_celle_piccole(t, conteggi, k)
            if n:
                t = sopprimi_celle_piccole(t, conteggi, k, metodo=metodo, colonne_derivate=derivate)
                celle[nome] = n
            _note_protezione(note, nome, conteggi, derivate, k, metodo)
        tabelle[nome] = t
    return _Raccolta(tabelle, escluse, celle, k, metodo, saltate, note)


def tabelle_esportabili(risultato: Any, pubblicabile: bool = False, k: int | None = None,
                        metodo: str = "oscura") -> dict[str, pd.DataFrame]:
    """Le tabelle esattamente come vengono scritte da `esporta_cartella`, `esporta_zip` ed `esporta_excel`."""
    return _raccogli(risultato, pubblicabile, k, metodo).tabelle


# ---------------------------------------------------------------------------------------------------------
# Dizionario dati
# ---------------------------------------------------------------------------------------------------------

def _descrizione(tabella: str, colonna: str) -> str:
    if (tabella, colonna) in _DESCR_SPECIFICHE:
        return _DESCR_SPECIFICHE[(tabella, colonna)]
    if tabella == NOME_FACT and colonna in _DESCR_FACT:
        return _DESCR_FACT[colonna]
    base = _DESCR_COLONNE.get(colonna)
    if base is None:
        m = re.fullmatch(r"pop_(\d{2})_(\d{2})", colonna)
        if m:
            base = f"Popolazione residente da {int(m.group(1))} a {int(m.group(2))} anni."
        elif re.fullmatch(r"pop_(\d{2})_plus", colonna):
            base = f"Popolazione residente di {int(colonna[4:6])} anni e più."
        elif colonna in _DESCR_FACT:
            base = _DESCR_FACT[colonna]
        elif colonna.startswith("cdc_"):
            base = f"Esito del criterio CdC «{colonna[4:]}» (vuoto = non valutabile)."
        else:
            base = f"Colonna «{colonna}»."
    if tabella in DIMENSIONI and DIMENSIONI[tabella][0] == colonna:
        return f"Chiave della tabella, collegata a {NOME_FACT}.{DIMENSIONI[tabella][1]}. {base}"
    if tabella == "dim_cdc_classe" and colonna == "cdc_classe":
        return f"Chiave della tabella, collegata a {NOME_FACT}.cdc_classe. {base}"
    return base


def _dizionario(tabelle: Mapping[str, pd.DataFrame], note: Mapping[tuple[str, str], str] | None = None
                ) -> pd.DataFrame:
    note = note or {}
    righe = []
    for nome, df in tabelle.items():
        for c in df.columns:
            testo = _descrizione(nome, str(c))
            if (nome, str(c)) in note:
                testo = f"{testo} {note[(nome, str(c))]}"
            righe.append((nome, str(c), str(df[c].dtype), testo))
    return pd.DataFrame({
        "tabella": pd.Series([r[0] for r in righe], dtype="string"),
        "colonna": pd.Series([r[1] for r in righe], dtype="string"),
        "tipo": pd.Series([r[2] for r in righe], dtype="string"),
        "descrizione": pd.Series([r[3] for r in righe], dtype="string"),
    })


def dizionario_dati(risultato: Any, tabelle: Mapping[str, pd.DataFrame] | None = None, *,
                    pubblicabile: bool = False, k: int | None = None, metodo: str = "oscura") -> pd.DataFrame:
    """Una riga per colonna esportata: tabella, colonna, tipo (pandas), descrizione.

    Le descrizioni della fact vengono da `contract.FACT_ACCESSI`; per le altre tabelle sono generate.
    Senza `tabelle` descrive l'esportazione completa o, con `pubblicabile=True`, quella pubblicabile
    (con una nota sulle colonne protette).
    """
    if tabelle is not None:
        return _dizionario(tabelle)
    raccolta = _raccogli(risultato, pubblicabile, k, metodo)
    return _dizionario(raccolta.tabelle, raccolta.note)


# ---------------------------------------------------------------------------------------------------------
# Manifest e LEGGIMI
# ---------------------------------------------------------------------------------------------------------

def _json(x: Any) -> Any:
    """Converte un oggetto in qualcosa che `json.dumps` sa scrivere (date in ISO, niente bytes)."""
    if x is None or isinstance(x, (bool, str)):
        return x
    if isinstance(x, (bytes, bytearray, memoryview)):
        return None                                    # mai chiavi o dati binari nel manifest
    if isinstance(x, (np.datetime64, np.timedelta64)):
        return None if np.isnat(x) else _json(pd.Timestamp(x) if isinstance(x, np.datetime64) else pd.Timedelta(x))
    if isinstance(x, np.generic):
        return _json(x.item())
    if isinstance(x, int):
        return x
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, pd.DataFrame):
        return {"righe": len(x), "colonne": [str(c) for c in x.columns]}
    if isinstance(x, (pd.Series, pd.Index, np.ndarray)):
        return [_json(v) for v in list(x)]
    if isinstance(x, Mapping):
        return {str(k): _json(v) for k, v in x.items() if not _RE_SEGRETO.search(str(k))}
    if isinstance(x, (list, tuple)):
        return [_json(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted((_json(v) for v in x), key=str)
    try:
        if pd.isna(x):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(x, (dt.datetime, dt.date, dt.time)):
        return x.isoformat()
    if isinstance(x, (dt.timedelta, pd.Timedelta)):
        return str(x)
    if isinstance(x, Path):
        return str(x)
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return _json(dataclasses.asdict(x))
    if hasattr(x, "to_dict"):
        return _json(x.to_dict())
    return str(x)


def _riassunto_rapporto(rapporto: Any) -> dict | None:
    if rapporto is None:
        return None
    campi = ("righe", "colonne", "punteggio", "verdetto", "periodo")
    return {c: _json(getattr(rapporto, c)) for c in campi if hasattr(rapporto, c)}


def _passi(passi: Iterable[Any], pubblicabile: bool, k: int) -> list[dict]:
    out = []
    for p in passi:
        righe = getattr(p, "righe_interessate", None)
        if pubblicabile:
            # i conteggi piccoli dei passi di pulizia si oscurano come le celle delle tabelle
            n = pd.to_numeric(pd.Series([righe]), errors="coerce").iloc[0]
            out.append({"nome": _json(getattr(p, "nome", None)),
                        "righe_interessate": None if pd.notna(n) and 0 < n < k else _json(righe)})
        else:
            out.append(_json({"nome": getattr(p, "nome", None), "descrizione": getattr(p, "descrizione", None),
                              "righe_interessate": righe}))
    return out


def _manifest(risultato: Any, raccolta: _Raccolta, file_info: dict[str, dict], file_tabelle: dict[str, list[str]],
              formati: tuple[str, ...], pubblicabile: bool, csv_italiano: bool, creato: str) -> dict:
    meta = dict(getattr(risultato, "meta", None) or {})
    extra = meta.pop("tabelle_extra", None) or {}
    mappatura = getattr(risultato, "mappatura", None)
    mappa = mappatura.to_dict() if hasattr(mappatura, "to_dict") else mappatura
    varianti = meta.get("varianti")
    if not varianti and isinstance(mappa, Mapping):
        varianti = mappa.get("varianti")
    omesse: list[str] = []
    if pubblicabile:
        omesse = sorted(str(c) for c in meta if c not in _META_PUBBLICABILE)
        meta = {c: v for c, v in meta.items() if c in _META_PUBBLICABILE}
    k = raccolta.k or 0
    manifest = {
        "schema_version": VERSIONE_SCHEMA,
        "created_at": creato,
        "ptcdc_version": __version__,
        "pubblicabile": bool(pubblicabile),
        "formati": list(formati),
        "csv": {"separatore": ";" if csv_italiano else ",", "decimale": "," if csv_italiano else ".",
                "codifica": "utf-8-sig" if csv_italiano else "utf-8"} if "csv" in formati else None,
        "periodo": _json(meta.get("periodo")),
        "preset_cdc": _json(getattr(risultato, "preset_cdc", None)),
        "varianti": _json(varianti),
        "tabelle": {
            nome: {"righe": int(len(df)), "colonne": int(df.shape[1]), "file": file_tabelle.get(nome, []),
                   "descrizione": _DESCR_TABELLE.get(nome, "")}
            for nome, df in raccolta.tabelle.items()
        },
        "file": file_info,
        "parametri": _json(getattr(risultato, "parametri", None) or {}),
        "mappatura": _json(mappa),
        "meta": _json(meta),
        "tabelle_extra": sorted(str(n) for n in extra),
        "rapporto": _riassunto_rapporto(getattr(risultato, "rapporto", None)),
        "passi": _passi(getattr(risultato, "passi", None) or [], pubblicabile, k),
    }
    if raccolta.saltate:
        manifest["tabelle_extra_saltate"] = raccolta.saltate
    if pubblicabile:
        gen = manifest["parametri"].get("generale") if isinstance(manifest["parametri"], dict) else None
        if isinstance(gen, dict):                      # il k usato davvero, anche se cambiato dopo l'elaborazione
            if isinstance(gen.get("k_min_celle"), dict):
                gen["k_min_celle"]["valore"] = raccolta.k
            else:
                gen["k_min_celle"] = raccolta.k
        manifest["meta_omesse"] = omesse
        manifest["protezione"] = {
            "k_min_celle": raccolta.k,
            "metodo": raccolta.metodo,
            "celle_protette": raccolta.celle_protette,
            "escluse": raccolta.escluse,
            "nota": "Oscuramento primario dei conteggi da 1 a k-1; nessuna soppressione secondaria.",
        }
    return manifest


def _relazioni(tabelle: Mapping[str, pd.DataFrame]) -> list[str]:
    chiavi = {d: v for d, v in DIMENSIONI.items() if d in tabelle}
    if "dim_cdc_classe" in tabelle:
        chiavi["dim_cdc_classe"] = ("cdc_classe", "cdc_classe")
    righe = []
    for nome, df in tabelle.items():
        if nome in chiavi:
            continue
        for dim, (chiave_dim, col) in chiavi.items():
            if col in df.columns and chiave_dim in tabelle[dim].columns:
                righe.append(f"   {nome}[{col}]  ->  {dim}[{chiave_dim}]")
    return righe


def _righe_leggimi(tabelle: Mapping[str, pd.DataFrame], formati: tuple[str, ...], pubblicabile: bool,
                   csv_italiano: bool, creato: str, raccolta: _Raccolta) -> list[str]:
    def num(n: int) -> str:
        return f"{n:,}".replace(",", ".")

    ext = [f for f in formati if f in ("parquet", "csv")]
    solo_excel = not ext
    righe = [
        "Progettazione Territoriale CdC - esportazione del modello a stella",
        f"Creata il {creato} - versione del pacchetto {__version__} - versione dello schema {VERSIONE_SCHEMA}",
        "Tipo: " + ("pubblicabile (solo tabelle aggregate e dimensioni)" if pubblicabile
                    else "completa (una riga per accesso, identificativi dei pazienti pseudonimi)"),
        "",
        "CONTENUTO",
        "- un foglio per tabella:" if solo_excel
        else f"- un file per tabella ({', '.join(ext)}), con il nome della tabella:",
    ]
    largh = max((len(n) for n in tabelle), default=10)
    for nome, df in tabelle.items():
        righe.append(f"   {nome.ljust(largh)}  {num(len(df)).rjust(12)} righe")
    if solo_excel:
        righe += [
            "- foglio dizionario_dati: tabella, colonna, tipo e descrizione di ogni colonna",
            "- una tabella troppo grande per Excel diventa un foglio con una nota: usa Parquet o CSV.",
            "",
            "POWER BI",
            "Per Power BI conviene l'esportazione Parquet (cartella o zip): conserva i tipi e ha un file",
            "per tabella. Le istruzioni sono nel file LEGGIMI.txt di quella esportazione.",
        ]
        return righe + _righe_riservatezza(pubblicabile, raccolta)
    if "xlsx" in formati:
        righe.append(f"- {NOME_EXCEL}: le stesse tabelle in un file Excel (un foglio per tabella)")
    primo = next(iter(tabelle), NOME_FACT)
    righe += [
        f"- {FILE_DIZIONARIO}: tabella, colonna, tipo e descrizione di ogni colonna",
        f"- {FILE_MANIFEST}: righe per tabella, impronta SHA-256 di ogni file, parametri, preset CdC, mappatura",
        "",
        "COME CARICARE LA CARTELLA IN POWER BI DESKTOP",
        "1. Copia la cartella su un disco locale (il connettore Parquet legge file locali o archivi Azure).",
        "2. Trasforma dati > Gestisci parametri > Nuovo parametro: nome CartellaDati, tipo Testo,",
        "   valore = percorso della cartella con la barra finale (per esempio C:\\Dati\\esportazione\\).",
        "3. Per ogni tabella: Nuova origine > Query vuota > Editor avanzato, incolla il testo qui sotto",
        "   cambiando il nome del file, e dai alla query il nome della tabella:",
        "      let",
        f"          Origine = Parquet.Document(File.Contents(CartellaDati & \"{primo}.parquet\"))",
        "      in",
        "          Origine",
        "   Un file Parquet per tabella conserva i tipi: i codici restano testo con gli zeri iniziali.",
        "   Le date (dim_calendario[data], data_arrivo) arrivano come data e ora: in Power Query imposta il tipo Data.",
    ]
    relazioni = _relazioni(tabelle)
    if relazioni:
        righe.append("4. Relazioni da creare (molti a uno, filtro in una sola direzione):")
        righe += relazioni
        righe.append("5. Segna dim_calendario come tabella data (colonna data), se presente.")
    righe += [
        "Per un periodo diverso o più strutture basta sostituire i file: nomi e tipi delle colonne restano",
        "gli stessi finché schema_version nel manifest non cambia.",
    ]
    if "csv" in formati:
        sep, dec = (";", ",") if csv_italiano else (",", ".")
        cod = "UTF-8 con BOM" if csv_italiano else "UTF-8"
        righe += [
            "",
            "FILE CSV",
            f"- {cod}, separatore \"{sep}\", decimale \"{dec}\", date AAAA-MM-GG (con l'ora AAAA-MM-GG hh:mm:ss),",
            "  vero/falso scritti True/False, vuoto = mancante.",
            "- Power BI: Csv.Document(File.Contents(CartellaDati & \"fact_accessi.csv\"),"
            f" [Delimiter=\"{sep}\", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),",
            "  poi \"Usa la prima riga come intestazione\" e tipi presi da dizionario_dati.csv (codici = Testo).",
            "- Excel: apri i CSV da Dati > Da testo/CSV e imposta i codici come testo; con il doppio clic",
            "  Excel toglie gli zeri iniziali dei codici.",
        ]
    return righe + _righe_riservatezza(pubblicabile, raccolta)


def _righe_riservatezza(pubblicabile: bool, raccolta: _Raccolta) -> list[str]:
    righe = ["", "RISERVATEZZA"]
    if pubblicabile:
        k = raccolta.k or 0
        modo = "oscurati (vuoti)" if raccolta.metodo == "oscura" else "arrotondati a multipli di 5"
        righe += [
            "- Nessuna riga per accesso o per paziente: fact_accessi e dim_paziente non ci sono.",
            f"- I conteggi da 1 a {max(k - 1, 0)} sono {modo}; quote, tassi e mediane delle stesse righe",
            "  sono svuotati. Il dizionario dati indica le colonne protette.",
            "- Non c'è soppressione secondaria: prima di pubblicare controlla che totali presi da altre",
            "  tabelle non permettano di ricalcolare una cella oscurata.",
        ]
    else:
        righe += [
            "- Questi dati sono sanitari e a livello di singolo accesso. Gli identificativi dei pazienti",
            "  sono pseudonimi, ma i dati restano personali: conservali in un luogo protetto e non",
            "  pubblicarli. Per condividere usa l'esportazione pubblicabile (solo aggregati).",
        ]
    return righe


# ---------------------------------------------------------------------------------------------------------
# Scrittura
# ---------------------------------------------------------------------------------------------------------

class _ScrittoreImpronta(io.RawIOBase):
    """Inoltra i byte a un file e intanto calcola SHA-256 e dimensione."""

    def __init__(self, destinazione: IO[bytes]):
        super().__init__()
        self._dest = destinazione
        self._sha = hashlib.sha256()
        self.byte = 0

    def writable(self) -> bool:
        return True

    def write(self, b) -> int:  # type: ignore[override]
        vista = memoryview(b)
        self._sha.update(vista)
        self._dest.write(vista)
        self.byte += vista.nbytes
        return vista.nbytes

    def impronta(self) -> str:
        return self._sha.hexdigest()


def _scrivi_csv(df: pd.DataFrame, dest: IO[bytes], csv_italiano: bool) -> None:
    testo = io.TextIOWrapper(dest, encoding="utf-8-sig" if csv_italiano else "utf-8", newline="")
    try:
        df.to_csv(testo, index=False, sep=";" if csv_italiano else ",", decimal="," if csv_italiano else ".",
                  lineterminator="\r\n")
        testo.flush()
    finally:
        testo.detach()


def _scrivi_parquet(df: pd.DataFrame, dest: IO[bytes]) -> None:
    df.to_parquet(dest, engine="pyarrow", index=False, compression="snappy",
                  coerce_timestamps="us", allow_truncated_timestamps=True)


def _scrivi_testo(testo: str, dest: IO[bytes]) -> None:
    dest.write(testo.encode("utf-8"))


_Apri = Callable[[str, bool], AbstractContextManager[IO[bytes]]]


def _esporta(risultato: Any, apri: _Apri, formati: str | Iterable[str], pubblicabile: bool, csv_italiano: bool,
             k: int | None, metodo: str) -> dict:
    formati_t = _come_formati(formati)
    raccolta = _raccogli(risultato, pubblicabile, k, metodo)
    tabelle = raccolta.tabelle
    creato = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    file_info: dict[str, dict] = {}
    file_tabelle: dict[str, list[str]] = {}

    def scrivi(nome_file: str, funzione: Callable[[IO[bytes]], None], grande: bool = False,
               tabella: str | None = None) -> None:
        with apri(nome_file, grande) as f:
            impronta = _ScrittoreImpronta(f)
            funzione(impronta)
        file_info[nome_file] = {"sha256": impronta.impronta(), "byte": impronta.byte}
        if tabella:
            file_info[nome_file]["tabella"] = tabella
            file_tabelle.setdefault(tabella, []).append(nome_file)

    for nome, df in tabelle.items():
        grande = len(df) > _RIGHE_ZIP64
        if "parquet" in formati_t:
            scrivi(f"{nome}.parquet", partial(_scrivi_parquet, df), grande, nome)
        if "csv" in formati_t:
            scrivi(f"{nome}.csv", partial(_scrivi_csv, df, csv_italiano=csv_italiano), grande, nome)
    diz = _dizionario(tabelle, raccolta.note)
    righe = _righe_leggimi(tabelle, formati_t, pubblicabile, csv_italiano, creato, raccolta)
    if "xlsx" in formati_t:
        scrivi(NOME_EXCEL, partial(_scrivi_xlsx, tabelle, diz, righe), True)
    scrivi(FILE_DIZIONARIO, partial(_scrivi_csv, diz, csv_italiano=csv_italiano))
    scrivi(FILE_LEGGIMI, partial(_scrivi_testo, "\r\n".join(righe) + "\r\n"))
    manifest = _manifest(risultato, raccolta, file_info, file_tabelle, formati_t, pubblicabile, csv_italiano,
                         creato)
    testo = json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False)
    with apri(FILE_MANIFEST, False) as f:
        f.write(testo.encode("utf-8"))
    return manifest


def esporta_cartella(risultato: Any, cartella: str | Path, formati: str | Iterable[str] = ("parquet",),
                     pubblicabile: bool = False, *, csv_italiano: bool = False, k: int | None = None,
                     metodo: str = "oscura") -> dict:
    """Scrive il modello a stella in una cartella e restituisce il manifest (lo stesso di `manifest.json`).

    - `formati`: "parquet", "csv", "xlsx" (anche più di uno). Un file per tabella, con il nome della tabella.
    - `csv_italiano`: separatore ";", decimale "," e UTF-8 con BOM (per Excel); altrimenti "," e "." in UTF-8.
    - `pubblicabile`: niente fact a livello di accesso né dim_paziente; aggregati con celle piccole protette
      (`k` predefinito: `generale.k_min_celle`; `metodo`: "oscura" o "arrotonda5").
    I file già presenti con lo stesso nome vengono sostituiti; gli altri restano.
    """
    cartella = Path(cartella)
    cartella.mkdir(parents=True, exist_ok=True)
    if pubblicabile:
        vecchi = sorted(p.name for p in cartella.iterdir()
                        if p.is_file() and p.name.split(".")[0] in TABELLE_PERSONALI)
        if vecchi:
            raise FileExistsError("La cartella contiene già file a livello di accesso o di paziente "
                                  f"({', '.join(vecchi)}): scegli una cartella vuota per l'esportazione pubblicabile.")

    def apri(nome: str, grande: bool) -> AbstractContextManager[IO[bytes]]:
        return open(cartella / nome, "wb")

    return _esporta(risultato, apri, formati, pubblicabile, csv_italiano, k, metodo)


def esporta_zip(risultato: Any, formati: str | Iterable[str] = ("parquet", "csv"), pubblicabile: bool = False, *,
                csv_italiano: bool = False, k: int | None = None, metodo: str = "oscura") -> bytes:
    """Come `esporta_cartella`, ma restituisce un archivio zip in memoria (bytes), con i file nella radice."""
    buffer = io.BytesIO()
    adesso = dt.datetime.now().timetuple()[:6]
    with zipfile.ZipFile(buffer, "w", allowZip64=True) as zf:

        def apri(nome: str, grande: bool) -> AbstractContextManager[IO[bytes]]:
            info = zipfile.ZipInfo(nome, date_time=adesso)
            # Parquet ed Excel sono già compressi: si archiviano senza ricomprimerli
            gia_compresso = nome.endswith((".parquet", ".xlsx"))
            info.compress_type = zipfile.ZIP_STORED if gia_compresso else zipfile.ZIP_DEFLATED
            return zf.open(info, "w", force_zip64=grande)

        _esporta(risultato, apri, formati, pubblicabile, csv_italiano, k, metodo)
    return buffer.getvalue()


# ---------------------------------------------------------------------------------------------------------
# Excel: file xlsx scritto direttamente (un foglio per tabella, celle costruite a blocchi con numpy)
# ---------------------------------------------------------------------------------------------------------

_NS_FOGLIO = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_MAX_CARATTERI_CELLA = 32_767
_CELLE_PER_BLOCCO = 300_000
_LIVELLO_ZIP_EXCEL = 1                # compressione veloce: il file è un po' più grande, la scrittura molto più rapida
_LIMITE_ZIP64 = 1_500_000_000         # stima della parte XML oltre la quale si usa ZIP64
_EPOCA_EXCEL = np.datetime64("1899-12-30T00:00:00", "us")
_PRIMA_DATA_EXCEL = np.datetime64("1900-03-01T00:00:00", "us")   # prima Excel sbaglia (1900 "bisestile")
_ULTIMA_DATA_EXCEL = np.datetime64("9999-12-31T23:59:59", "us")
_US_GIORNO = 86_400_000_000
# Caratteri non ammessi in XML (controllo, surrogati isolati): si tolgono dal testo delle celle.
# Il testo su pyarrow \u00e8 sempre UTF-8 valido (niente surrogati) e il suo motore non accetta surrogati nel modello.
_RE_NON_XML = "[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]"
_RE_NON_XML_PYTHON = "[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]"
# Pezzi di XML di una cella: apertura (dopo r="A1) e chiusura.
_C_NUMERO = ('"><v>', "</v></c>")
_C_BOOLEANO = ('" t="b"><v>', "</v></c>")
_C_TESTO = ('" t="inlineStr"><is><t xml:space="preserve">', "</t></is></c>")
_C_DATA = ('" s="1"><v>', "</v></c>")
_C_DATAORA = ('" s="2"><v>', "</v></c>")
_C_INTESTAZIONE = ('" s="3" t="inlineStr"><is><t xml:space="preserve">', "</t></is></c>")
_STILI = (
    _XML + f'<styleSheet xmlns="{_NS_FOGLIO}">'
    '<numFmts count="2"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/>'
    '<numFmt numFmtId="165" formatCode="yyyy-mm-dd hh:mm:ss"/></numFmts>'
    '<fonts count="2"><font><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/><family val="2"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>"
)


@dataclasses.dataclass
class _ColonnaExcel:
    nome: str
    serie: pd.Series
    tipo: str            # "b" booleano, "i" intero, "f" decimale, "t" data/ora, "s" testo
    solo_data: bool = False


def _lettera(i: int) -> str:
    """Lettera della colonna Excel (0 -> A, 26 -> AA)."""
    testo = ""
    i += 1
    while i:
        i, resto = divmod(i - 1, 26)
        testo = chr(65 + resto) + testo
    return testo


def _colonne_excel(df: pd.DataFrame) -> list[_ColonnaExcel]:
    out = []
    for j in range(df.shape[1]):
        s = df.iloc[:, j]
        tipo = s.dtype
        nome = str(df.columns[j])
        if pd.api.types.is_bool_dtype(tipo):
            out.append(_ColonnaExcel(nome, s, "b"))
        elif pd.api.types.is_integer_dtype(tipo) and getattr(tipo, "itemsize", 8) <= 8 \
                and str(tipo).lower() != "uint64":
            out.append(_ColonnaExcel(nome, s, "i"))
        elif pd.api.types.is_numeric_dtype(tipo) and not pd.api.types.is_complex_dtype(tipo):
            out.append(_ColonnaExcel(nome, s, "f"))
        elif pd.api.types.is_datetime64_any_dtype(tipo) or (
                pd.api.types.is_object_dtype(tipo)
                and pd.api.types.infer_dtype(s, skipna=True) in ("date", "datetime", "datetime64")):
            if isinstance(tipo, pd.DatetimeTZDtype):
                s = s.dt.tz_localize(None)
            s = pd.to_datetime(s, errors="coerce").astype("datetime64[us]")
            valori = s.to_numpy(dtype="datetime64[us]")
            validi = valori[~np.isnat(valori)].astype("int64")
            out.append(_ColonnaExcel(nome, s, "t", bool((validi % _US_GIORNO == 0).all())))
        else:
            out.append(_ColonnaExcel(nome, s.astype("string"), "s"))
    return out


def _testo_xml(s: pd.Series) -> np.ndarray:
    """Testo pronto per l'XML: tagliato a 32.767 caratteri, senza caratteri non ammessi, con &, <, > protetti."""
    s = s.astype("string")
    if bool((s.str.len() > _MAX_CARATTERI_CELLA).any()):
        s = s.str.slice(0, _MAX_CARATTERI_CELLA)
    modello = _RE_NON_XML if getattr(s.dtype, "storage", "python") == "pyarrow" else _RE_NON_XML_PYTHON
    if bool(s.str.contains(modello, regex=True).any()):
        s = s.str.replace(modello, "", regex=True)
    if bool(s.str.contains("[&<>]", regex=True).any()):
        s = s.str.replace("&", "&amp;", regex=False).str.replace("<", "&lt;", regex=False)
        s = s.str.replace(">", "&gt;", regex=False)
    return s.to_numpy(dtype=object, na_value="")


def _pezzi_colonna(col: _ColonnaExcel, s: pd.Series) -> tuple[Any, Any, np.ndarray, np.ndarray]:
    """(apertura, chiusura, valore come testo, presente) per ogni cella di un blocco di righe."""
    if col.tipo == "s":
        return (*_C_TESTO, _testo_xml(s), s.notna().to_numpy(dtype=bool))
    if col.tipo == "b":
        presenti = s.notna().to_numpy(dtype=bool)
        valori = np.where(s.to_numpy(dtype=bool, na_value=False), "1", "0").astype(object)
        return (*_C_BOOLEANO, valori, presenti)
    if col.tipo == "i":
        presenti = s.notna().to_numpy(dtype=bool)
        valori = s.to_numpy(dtype="int64", na_value=0).astype(str).astype(object)
        return (*_C_NUMERO, valori, presenti)
    if col.tipo == "f":
        numeri = s.to_numpy(dtype="float64", na_value=np.nan)
        return (*_C_NUMERO, numeri.astype(str).astype(object), np.isfinite(numeri))
    istanti = s.to_numpy(dtype="datetime64[us]")
    presenti = ~np.isnat(istanti)
    micro = (istanti - _EPOCA_EXCEL).astype("int64")
    if col.solo_data:
        valori = (micro // _US_GIORNO).astype(str).astype(object)
        apertura: Any = _C_DATA[0]
    else:
        valori = (micro / _US_GIORNO).astype(str).astype(object)
        apertura = _C_DATAORA[0]
    chiusura: Any = _C_DATA[1]
    fuori = presenti & ((istanti < _PRIMA_DATA_EXCEL) | (istanti > _ULTIMA_DATA_EXCEL))
    if fuori.any():                                      # date che Excel non sa scrivere: restano testo ISO
        apertura = np.where(fuori, _C_TESTO[0], apertura).astype(object)
        chiusura = np.where(fuori, _C_TESTO[1], chiusura).astype(object)
        valori[fuori] = np.datetime_as_string(istanti[fuori], unit="s").astype(object)
    return apertura, chiusura, valori, presenti


def _xml_righe(pezzi_colonne: list[tuple[str, tuple]], prima_riga: int, n: int) -> bytes:
    """XML di n righe consecutive: tutti i pezzi in una matrice di oggetti, poi un solo join (niente cicli sulle righe)."""
    numeri = np.arange(prima_riga, prima_riga + n).astype(str).astype(object)
    matrice = np.empty((n, 4 + 5 * len(pezzi_colonne)), dtype=object)
    matrice[:, 0] = '<row r="'
    matrice[:, 1] = numeri
    matrice[:, 2] = '">'
    for j, (lettera, (apertura, chiusura, valori, presenti)) in enumerate(pezzi_colonne):
        b = 3 + 5 * j
        matrice[:, b] = f'<c r="{lettera}'
        matrice[:, b + 1] = numeri
        matrice[:, b + 2] = apertura
        matrice[:, b + 3] = valori
        matrice[:, b + 4] = chiusura
        if not presenti.all():
            matrice[~presenti, b:b + 5] = ""
    matrice[:, -1] = "</row>"
    return "".join(matrice.ravel().tolist()).encode("utf-8")


def _blocchi_xml(colonne: list[_ColonnaExcel], prima_riga: int, passo: int) -> Iterator[bytes]:
    n = len(colonne[0].serie) if colonne else 0
    lettere = [_lettera(j) for j in range(len(colonne))]
    for inizio in range(0, n, passo):
        fine = min(inizio + passo, n)
        pezzi = []
        for lettera, col in zip(lettere, colonne, strict=True):
            p = _pezzi_colonna(col, col.serie.iloc[inizio:fine])
            if p[3].any():                                 # colonna tutta vuota nel blocco: nessuna cella
                pezzi.append((lettera, p))
        yield _xml_righe(pezzi, prima_riga + inizio, fine - inizio)


def _larghezza(col: _ColonnaExcel) -> float:
    tipica = {"b": 8, "i": 10, "f": 12, "t": 11 if col.solo_data else 19}.get(col.tipo)
    if tipica is None:
        lunghezze = col.serie.iloc[:200].str.len()
        tipica = int(lunghezze.max()) if bool(lunghezze.notna().any()) else 8
    return float(min(max(tipica, len(col.nome)) + 2, 80))


def _scrivi_foglio(zf: zipfile.ZipFile, parte: str, df: pd.DataFrame, intestazione: bool = True) -> None:
    colonne = _colonne_excel(df)
    n, ncol = len(df), len(colonne)
    prima = 2 if intestazione else 1
    ultima = f"{_lettera(max(ncol, 1) - 1)}{max(n + prima - 1, 1)}"
    testa = [_XML, f'<worksheet xmlns="{_NS_FOGLIO}" xmlns:r="{_NS_REL_DOC}">', f'<dimension ref="A1:{ultima}"/>']
    if intestazione:
        testa.append('<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
                     'activePane="bottomLeft" state="frozen"/><selection pane="bottomLeft" activeCell="A2" '
                     'sqref="A2"/></sheetView></sheetViews>')
    else:
        testa.append('<sheetViews><sheetView workbookViewId="0"/></sheetViews>')
    testa.append('<sheetFormatPr defaultRowHeight="15"/>')
    if ncol:
        testa.append("<cols>" + "".join(f'<col min="{j + 1}" max="{j + 1}" width="{_larghezza(c):g}" customWidth="1"/>'
                                        for j, c in enumerate(colonne)) + "</cols>")
    testa.append("<sheetData>")
    if intestazione and ncol:
        celle = "".join(f'<c r="{_lettera(j)}1{_C_INTESTAZIONE[0]}'
                        f'{_escape_xml(re.sub(_RE_NON_XML_PYTHON, "", c.nome))}{_C_INTESTAZIONE[1]}'
                        for j, c in enumerate(colonne))
        testa.append(f'<row r="1">{celle}</row>')
    passo = int(np.clip(_CELLE_PER_BLOCCO // max(ncol, 1), 500, 50_000))
    blocchi = _blocchi_xml(colonne, prima, passo)
    primo = next(blocchi, b"")
    stima = len(primo) * (n / max(min(passo, n), 1)) * 2
    with zf.open(parte, "w", force_zip64=stima > _LIMITE_ZIP64) as f:
        f.write("".join(testa).encode("utf-8"))
        f.write(primo)
        for blocco in blocchi:
            f.write(blocco)
        f.write(b"</sheetData></worksheet>")


def _nome_foglio(nome: str, usati: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]", "_", nome).strip("'")[:31] or "foglio"
    if base.lower() == "history":                       # nome riservato da Excel
        base = base + "_"
    candidato, i = base, 1
    while candidato.lower() in usati:
        suffisso = f"~{i}"
        candidato = base[: 31 - len(suffisso)] + suffisso
        i += 1
    usati.add(candidato.lower())
    return candidato


def _parti_pacchetto(nomi_fogli: list[str]) -> dict[str, str]:
    n = len(nomi_fogli)
    tipo_foglio = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
    tipi = "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{tipo_foglio}"/>'
                   for i in range(1, n + 1))
    fogli = "".join(f'<sheet name="{_escape_xml(nome, {chr(34): "&quot;"})}" sheetId="{i}" r:id="rId{i}"/>'
                    for i, nome in enumerate(nomi_fogli, start=1))
    rel_fogli = "".join(
        f'<Relationship Id="rId{i}" Type="{_NS_REL_DOC}/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, n + 1))
    adesso = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "[Content_Types].xml": (
            _XML + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '<Override PartName="/docProps/core.xml" '
            'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            '<Override PartName="/docProps/app.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
            f"{tipi}</Types>"),
        "_rels/.rels": (
            _XML + f'<Relationships xmlns="{_NS_REL_PKG}">'
            f'<Relationship Id="rId1" Type="{_NS_REL_DOC}/officeDocument" Target="xl/workbook.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/'
            'metadata/core-properties" Target="docProps/core.xml"/>'
            f'<Relationship Id="rId3" Type="{_NS_REL_DOC}/extended-properties" Target="docProps/app.xml"/>'
            "</Relationships>"),
        "docProps/core.xml": (
            _XML + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
            'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            "<dc:title>Progettazione Territoriale CdC - modello a stella</dc:title>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{adesso}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{adesso}</dcterms:modified>'
            "</cp:coreProperties>"),
        "docProps/app.xml": (
            _XML + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
            f"<Application>ptcdc {_escape_xml(__version__)}</Application></Properties>"),
        "xl/workbook.xml": (
            _XML + f'<workbook xmlns="{_NS_FOGLIO}" xmlns:r="{_NS_REL_DOC}">'
            f'<bookViews><workbookView activeTab="0"/></bookViews><sheets>{fogli}</sheets></workbook>'),
        "xl/_rels/workbook.xml.rels": (
            _XML + f'<Relationships xmlns="{_NS_REL_PKG}">{rel_fogli}'
            f'<Relationship Id="rId{n + 1}" Type="{_NS_REL_DOC}/styles" Target="styles.xml"/></Relationships>'),
        "xl/styles.xml": _STILI,
    }


def _fogli_excel(tabelle: Mapping[str, pd.DataFrame], diz: pd.DataFrame,
                 righe_leggimi: list[str]) -> list[tuple[str, pd.DataFrame, bool]]:
    """(nome del foglio, contenuto, con intestazione) per ogni foglio, nell'ordine del file."""
    usati: set[str] = set()
    fogli = [(_nome_foglio("LEGGIMI", usati), pd.DataFrame({"testo": pd.Series(righe_leggimi, dtype="string")}),
              False),
             (_nome_foglio("dizionario_dati", usati), diz, True)]
    limite = RIGHE_MAX_EXCEL
    for nome, df in tabelle.items():
        if len(df) > limite:
            testo = (f"La tabella {nome} ha {len(df):,} righe e supera il limite di Excel ({limite:,} righe)."
                     .replace(",", "."))
            nota = pd.DataFrame({"nota": pd.Series([testo, "Usa l'esportazione Parquet o CSV per questa tabella."],
                                                   dtype="string")})
            fogli.append((_nome_foglio(nome, usati), nota, True))
        else:
            fogli.append((_nome_foglio(nome, usati), df, True))
    return fogli


def _scrivi_xlsx(tabelle: Mapping[str, pd.DataFrame], diz: pd.DataFrame, righe_leggimi: list[str],
                 dest: IO[bytes]) -> None:
    fogli = _fogli_excel(tabelle, diz, righe_leggimi)
    # lo zip dell'xlsx ha bisogno di spostarsi nel file: si costruisce in memoria e poi si copia
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=_LIVELLO_ZIP_EXCEL,
                         allowZip64=True) as zf:
        for parte, testo in _parti_pacchetto([f[0] for f in fogli]).items():
            zf.writestr(parte, testo)
        for i, (_, df, intestazione) in enumerate(fogli, start=1):
            _scrivi_foglio(zf, f"xl/worksheets/sheet{i}.xml", df, intestazione)
    dest.write(buffer.getbuffer())


def esporta_excel(risultato: Any, pubblicabile: bool = False, *, k: int | None = None,
                  metodo: str = "oscura") -> bytes:
    """File Excel in memoria: foglio LEGGIMI, dizionario dati e un foglio per tabella.

    Una tabella con più righe del limite di Excel diventa un foglio con una nota (usare Parquet o CSV).
    I codici restano testo (con gli zeri iniziali), le date hanno il formato AAAA-MM-GG.
    """
    raccolta = _raccogli(risultato, pubblicabile, k, metodo)
    creato = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    diz = _dizionario(raccolta.tabelle, raccolta.note)
    righe = _righe_leggimi(raccolta.tabelle, ("xlsx",), pubblicabile, False, creato, raccolta)
    buffer = io.BytesIO()
    _scrivi_xlsx(raccolta.tabelle, diz, righe, buffer)
    return buffer.getvalue()


__all__ = [
    "FORMATI", "RIGHE_MAX_EXCEL", "TABELLE_PERSONALI", "VERSIONE_SCHEMA",
    "dizionario_dati", "esporta_cartella", "esporta_excel", "esporta_zip", "tabelle_esportabili",
    "tabelle_pubblicabili",
]
