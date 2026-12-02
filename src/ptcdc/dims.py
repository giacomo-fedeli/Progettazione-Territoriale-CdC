"""Dimensioni del modello a stella costruite dalla fact standardizzata.

`costruisci_dimensioni(fact)` restituisce {nome: DataFrame} con i nomi di `contract.DIMENSIONI`:
calendario, ore e turni, fasce d'età, strutture, pazienti (solo se c'è l'identificativo), comuni,
cittadinanza, codifiche (triage, esiti, arrivi, invii, problema principale, reparti) e diagnosi.

Regole:
- ogni dimensione ha una chiave unica, con lo stesso tipo della colonna della fact;
- ogni valore della fact ha la sua riga: i codici fuori dalle codifiche ricevono l'etichetta
  "Codice non previsto" (nessun accesso resta senza riga);
- periodo, anni, festivi, province e strutture vengono dai dati; soglie, fasce e turni dai parametri;
- si lavora sui valori distinti o con operazioni per gruppo: resta veloce anche con milioni di accessi.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from .contract import DIMENSIONI, DTYPE_FACT

CODICE_NON_PREVISTO = "Codice non previsto"
GRUPPO_NON_PREVISTO = "Altro"   # come esito_gruppo e modalita_arrivo_gruppo della fact per i codici ignoti

MESI: tuple[str, ...] = ("Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno", "Luglio", "Agosto",
                         "Settembre", "Ottobre", "Novembre", "Dicembre")
MESI_BREVI: tuple[str, ...] = ("Gen", "Feb", "Mar", "Apr", "Mag", "Giu", "Lug", "Ago", "Set", "Ott", "Nov", "Dic")
GIORNI: tuple[str, ...] = ("Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica")
GIORNI_BREVI: tuple[str, ...] = ("Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom")

TIPO_FERIALE = "Feriale"
TIPO_SABATO = "Sabato"
TIPO_FESTIVO = "Domenica o festivo"
TIPI_GIORNO: tuple[str, ...] = (TIPO_FERIALE, TIPO_SABATO, TIPO_FESTIVO)

# Festività nazionali a data fissa (mese, giorno, nome). Regole in vigore dal 2001.
FESTIVI_FISSI: tuple[tuple[int, int, str], ...] = (
    (1, 1, "Capodanno"), (1, 6, "Epifania"), (4, 25, "Festa della Liberazione"), (5, 1, "Festa del Lavoro"),
    (6, 2, "Festa della Repubblica"), (8, 15, "Ferragosto"), (11, 1, "Ognissanti"),
    (12, 8, "Immacolata Concezione"), (12, 25, "Natale"), (12, 26, "Santo Stefano"),
)
# Il 4 ottobre (San Francesco d'Assisi, patrono d'Italia) è di nuovo festa nazionale dal 2026.
ANNO_INIZIO_4_OTTOBRE = 2026
FESTIVO_AGGIUNTIVO = "Festivo aggiuntivo"

# Classi d'età: (età minima, etichetta). Una fascia va nella classe della sua età minima.
CLASSI_ETA: tuple[tuple[int, str], ...] = ((0, "Pediatrico (0-14)"), (15, "Adulto (15-64)"), (65, "Anziano (65+)"))

# Tipo di struttura dedotto dai dati, quando la tabella delle strutture non lo indica.
TIPO_GENERALE = "Generale"
TIPO_PEDIATRICO = "Pediatrico"
TIPO_OSTETRICO = "Ostetrico-ginecologico"
TIPO_DA_TABELLA = "tabella utente"
TIPO_DEDOTTO = "dedotto dai dati"
TIPO_PREDEFINITO = "predefinito"                  # struttura senza accessi e senza tipo nella tabella
# Parametri facoltativi (non ancora nel registro): percorso -> valore predefinito.
SOGLIE_TIPO_STRUTTURA: dict[str, float] = {
    "strutture.eta_pediatrica_max": 14,          # età massima dei pazienti pediatrici (anni)
    "strutture.quota_pediatrici_min": 0.80,      # quota di accessi pediatrici (su quelli con età nota)
    "strutture.quota_ostetrici_min": 0.60,       # quota di accessi del capitolo gravidanza o problema "19"
}
PROBLEMA_OSTETRICO = "19"                         # problema principale: disturbi ostetrico-ginecologici
DIAGNOSI_GRAVIDANZA = "650"                       # un codice del capitolo gravidanza, parto e puerperio

_SINONIMI_TIPO: dict[str, str] = {
    "generale": TIPO_GENERALE, "general": TIPO_GENERALE, "adulti": TIPO_GENERALE,
    "pediatrico": TIPO_PEDIATRICO, "pediatrica": TIPO_PEDIATRICO, "pediatria": TIPO_PEDIATRICO,
    "paediatric": TIPO_PEDIATRICO, "pediatric": TIPO_PEDIATRICO,
    "ostetrico": TIPO_OSTETRICO, "ostetrica": TIPO_OSTETRICO, "ginecologico": TIPO_OSTETRICO,
    "ostetrico_ginecologico": TIPO_OSTETRICO, "ostetricia": TIPO_OSTETRICO, "ostetricia_e_ginecologia": TIPO_OSTETRICO,
    "obstetric": TIPO_OSTETRICO,
}

# Colonne riconosciute nella tabella delle strutture dell'utente (nome canonico -> alias normalizzati).
_ALIAS_STRUTTURE: dict[str, tuple[str, ...]] = {
    "codice_struttura": ("codice_struttura", "codice", "cod_struttura", "id_struttura", "struttura",
                         "codice_istituto", "codice_ps", "cod_ps", "facility", "facility_id", "facility_code"),
    "nome": ("nome", "nome_struttura", "denominazione", "etichetta", "etichetta_breve", "descrizione", "name"),
    "comune_sede": ("comune_sede", "cod_istat_comune", "codice_comune", "cod_istat", "istat_comune", "comune",
                    "sede", "municipality"),
    "tipo": ("tipo", "tipo_ps", "tipologia", "tipo_struttura", "type"),
    "lat": ("lat", "latitudine", "latitude"),
    "lon": ("lon", "lng", "long", "longitudine", "longitude"),
}

# Dimensioni delle codifiche: nome -> (sistema in codes, colonna della fact).
DIMENSIONI_CODIFICATE: dict[str, tuple[str, str]] = {
    "dim_triage_ingresso": ("triage", "triage_ingresso"),
    "dim_triage_uscita": ("triage", "triage_uscita"),
    "dim_esito": ("esito", "esito"),
    "dim_modalita_arrivo": ("modalita_arrivo", "modalita_arrivo"),
    "dim_responsabile_invio": ("responsabile_invio", "responsabile_invio"),
    "dim_problema_principale": ("problema_principale", "problema_principale"),
    "dim_reparto": ("reparto", "reparto_ricovero"),
}
_COLONNE_TRIAGE: tuple[str, ...] = ("codice", "etichetta", "descrizione", "livello", "gruppo", "minore", "ordine")
_COLONNE_CODIFICA: tuple[str, ...] = ("codice", "etichetta", "descrizione", "gruppo", "ordine")


# --------------------------------------------------------------------------------------------
# Strumenti
# --------------------------------------------------------------------------------------------

def _parametri(parametri: Mapping | None) -> dict:
    from .config import carica_parametri

    return carica_parametri(dict(parametri) if parametri is not None else None)


def _valore(parametri: Mapping, percorso: str, predefinito: Any = None) -> Any:
    from .config import valore

    return valore(parametri, percorso, predefinito)


def _colonna(fact: pd.DataFrame, nome: str) -> pd.Series:
    """Colonna della fact con il tipo del contratto (tutta vuota se manca)."""
    dtype = DTYPE_FACT.get(nome, "string")
    if nome in fact.columns:
        s = fact[nome]
        return s if str(s.dtype) == dtype else s.astype(dtype)
    return pd.Series(pd.array([pd.NA] * len(fact), dtype=dtype) if dtype != "datetime64[us]"
                     else np.full(len(fact), np.datetime64("NaT"), dtype="datetime64[us]"), index=fact.index)


def _testo_valore(x: Any) -> Any:
    if x is None or x is pd.NA or x is pd.NaT:
        return pd.NA
    if isinstance(x, str):
        return x
    if isinstance(x, (bool, np.bool_)):
        return str(x)
    if isinstance(x, (int, np.integer)):
        return str(int(x))
    if isinstance(x, (float, np.floating)):
        if math.isnan(x):
            return pd.NA
        return str(int(x)) if float(x).is_integer() else repr(float(x))
    return str(x)


def _come_testo(s: pd.Series) -> pd.Series:
    """Qualsiasi colonna come testo pulito ("string"): spazi tolti, vuoti come NA, 12.0 -> "12"."""
    if isinstance(s.dtype, pd.StringDtype):
        t = s.astype("string")
    else:
        codici, unici = pd.factorize(s, use_na_sentinel=True)
        u = pd.array([_testo_valore(x) for x in unici], dtype="string")
        t = pd.Series(u.take(codici, allow_fill=True) if len(unici) else pd.array([pd.NA] * len(s), dtype="string"),
                      index=s.index)
    t = t.str.strip()
    return t.mask(t == "")


def _unici(s: pd.Series) -> pd.Series:
    """Valori distinti non vuoti, nell'ordine di comparsa."""
    v = s.dropna()
    return pd.Series(pd.unique(v), dtype=s.dtype) if len(v) else pd.Series([], dtype=s.dtype)


def _riga_tipo(dtype: Any, valore: Any, n: int) -> pd.Series:
    """`n` copie di `valore` con il tipo indicato (NA se `valore` è None)."""
    if valore is None:
        if str(dtype).startswith("datetime64"):
            return pd.Series(np.full(n, np.datetime64("NaT"), dtype=dtype))
        if pd.api.types.is_float_dtype(dtype) and not isinstance(dtype, pd.api.extensions.ExtensionDtype):
            return pd.Series(np.full(n, np.nan), dtype=dtype)
        return pd.Series([pd.NA] * n, dtype=dtype if isinstance(dtype, pd.api.extensions.ExtensionDtype)
                         else "object")
    return pd.Series([valore] * n).astype(dtype)


def _completa(dim: pd.DataFrame, chiave: str, valori: pd.Series, riempi: Mapping[str, Any] | None = None,
              da_chiave: Any = None) -> pd.DataFrame:
    """Chiavi uniche e una riga per ogni valore della fact che manca nella dimensione.

    `riempi`: valori fissi per le colonne delle righe aggiunte; `da_chiave(chiavi) -> dict` può calcolare
    colonne a partire dalla chiave (per esempio i limiti di una fascia d'età).
    """
    dim = dim[dim[chiave].notna()].drop_duplicates(chiave, keep="first").reset_index(drop=True)
    presenti = _unici(valori)
    if presenti.empty:
        return dim
    mancanti = presenti[~presenti.isin(dim[chiave])]
    if mancanti.empty:
        return dim
    k = len(mancanti)
    for c in dim.columns:   # interi e booleani numpy diventano nullable per accogliere i vuoti
        if pd.api.types.is_bool_dtype(dim[c].dtype) and not isinstance(dim[c].dtype, pd.BooleanDtype):
            dim[c] = dim[c].astype("boolean")
        elif pd.api.types.is_integer_dtype(dim[c].dtype) and not isinstance(dim[c].dtype,
                                                                             pd.api.extensions.ExtensionDtype):
            dim[c] = dim[c].astype("Int64")
    nuove = {}
    calcolate = da_chiave(mancanti.reset_index(drop=True)) if da_chiave is not None else {}
    for c in dim.columns:
        if c == chiave:
            nuove[c] = mancanti.astype(dim[c].dtype).reset_index(drop=True)
        elif c in calcolate:
            nuove[c] = pd.Series(calcolate[c]).reset_index(drop=True).astype(dim[c].dtype)
        else:
            nuove[c] = _riga_tipo(dim[c].dtype, (riempi or {}).get(c), k)
    aggiunte = pd.DataFrame(nuove)
    if dim.empty:
        return aggiunte.astype(dim.dtypes.to_dict())
    return pd.concat([dim, aggiunte], ignore_index=True)


def _primo_per_chiave(chiave: pd.Series, valore: pd.Series) -> pd.Series:
    """Primo valore non vuoto di `valore` per ogni chiave (indice = chiave)."""
    ok = (chiave.notna() & valore.notna()).to_numpy(dtype=bool)
    if not ok.any():
        return pd.Series([], dtype=valore.dtype)
    k = chiave[ok]
    codici, unici = pd.factorize(k)
    _, primi = np.unique(codici, return_index=True)
    out = valore[ok].iloc[primi]
    out.index = pd.Index(np.asarray(unici, dtype=object)[codici[primi]])
    return out


def _ora_numero(x: Any) -> float:
    """Ora dai parametri: 7, 7.5, "07", "07:30" -> numero di ore."""
    if isinstance(x, str):
        t = x.strip()
        if ":" in t:
            h, m = t.split(":")[:2]
            return int(h) + int(m) / 60
        return float(t)
    return float(x)


def _normalizza_nome(x: str) -> str:
    s = unicodedata.normalize("NFKD", str(x)).encode("ascii", "ignore").decode()
    return re.sub(r"[^0-9a-z]+", "", s.lower())


def _normalizza_intestazione(x: Any) -> str:
    s = unicodedata.normalize("NFKD", str(x)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^0-9a-zA-Z]+", "_", s).strip("_").lower()
    return re.sub(r"_+", "_", s)


# --------------------------------------------------------------------------------------------
# Festivi
# --------------------------------------------------------------------------------------------

def pasqua(anno: int) -> date:
    """Domenica di Pasqua del calendario gregoriano (algoritmo anonimo di Meeus/Jones/Butcher)."""
    a = anno % 19
    b, c = divmod(anno, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ll = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ll) // 451
    mese, giorno = divmod(h + ll - 7 * m + 114, 31)
    return date(anno, mese, giorno + 1)


def _date_aggiuntive(anni: list[int], aggiuntivi: Iterable[Any]) -> list[date]:
    """Date aggiuntive: "MM-GG" (ogni anno), "AAAA-MM-GG" o oggetti data (solo se l'anno è tra gli anni)."""
    if isinstance(aggiuntivi, (str, date)):
        aggiuntivi = [aggiuntivi]
    out: list[date] = []
    insieme = set(anni)
    for voce in aggiuntivi or ():
        if isinstance(voce, datetime):
            voce = voce.date()
        if isinstance(voce, date):
            if voce.year in insieme:
                out.append(voce)
            continue
        t = str(voce).strip()
        if re.fullmatch(r"\d{1,2}-\d{1,2}", t):
            mese, giorno = (int(x) for x in t.split("-"))
            if not (1 <= mese <= 12 and 1 <= giorno <= 31):
                raise ValueError(f"Festivo aggiuntivo non valido: {t!r} (usare MM-GG o AAAA-MM-GG)")
            for a in anni:
                try:
                    out.append(date(a, mese, giorno))
                except ValueError:          # per esempio 02-29 negli anni non bisestili
                    continue
        elif re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", t):
            try:
                d = date(*(int(x) for x in t.split("-")))
            except ValueError:
                raise ValueError(f"Festivo aggiuntivo non valido: {t!r}") from None
            if d.year in insieme:
                out.append(d)
        else:
            raise ValueError(f"Festivo aggiuntivo non valido: {t!r} (usare MM-GG o AAAA-MM-GG)")
    return out


def festivita(anni: Iterable[int], aggiuntivi: Iterable[Any] = (), nazionali: bool = True) -> dict[date, str]:
    """Festivi degli anni indicati con il loro nome: {data: nome}.

    Nazionali: 1/1, 6/1, Pasqua, Lunedì dell'Angelo, 25/4, 1/5, 2/6, 15/8, 1/11, 8/12, 25/12, 26/12
    e, dal 2026, il 4 ottobre. `aggiuntivi`: date "MM-GG" (per esempio il santo patrono) o "AAAA-MM-GG".
    """
    elenco = sorted({int(a) for a in anni})
    out: dict[date, str] = {}
    if nazionali:
        for a in elenco:
            for mese, giorno, nome in FESTIVI_FISSI:
                out[date(a, mese, giorno)] = nome
            if a >= ANNO_INIZIO_4_OTTOBRE:
                out[date(a, 10, 4)] = "San Francesco d'Assisi"
            p = pasqua(a)
            out[p] = "Pasqua"
            out[p + timedelta(days=1)] = "Lunedì dell'Angelo"
    for d in _date_aggiuntive(elenco, aggiuntivi):
        out.setdefault(d, FESTIVO_AGGIUNTIVO)
    return dict(sorted(out.items()))


def festivi_italiani(anni: Iterable[int], aggiuntivi: Iterable[Any] = ()) -> set[date]:
    """Festivi nazionali italiani (Pasqua e Pasquetta comprese) per qualsiasi anno, più le date aggiuntive.

    `aggiuntivi`: "MM-GG" ripetuto ogni anno (per esempio il santo patrono) o "AAAA-MM-GG".
    Le domeniche non sono incluse: il tipo di giorno le tratta a parte.
    """
    return set(festivita(anni, aggiuntivi))


# --------------------------------------------------------------------------------------------
# Calendario
# --------------------------------------------------------------------------------------------

_DTYPE_CALENDARIO: dict[str, str] = {
    "data": "datetime64[us]", "anno": "Int64", "trimestre": "Int64", "mese": "Int64", "mese_nome": "string",
    "mese_breve": "string", "anno_mese": "string", "anno_mese_num": "Int64", "mese_anno": "string",
    "settimana_iso": "Int64", "anno_iso": "Int64", "giorno": "Int64", "giorno_settimana": "Int64",
    "giorno_nome": "string", "giorno_breve": "string", "festivo": "boolean", "festivita": "string",
    "tipo_giorno": "string", "in_periodo": "boolean",
}


def _vuota(dtypes: Mapping[str, str]) -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in dtypes.items()})


def dim_calendario(fact: pd.DataFrame, parametri: Mapping | None = None) -> pd.DataFrame:
    """Un giorno per riga, per gli anni interi del periodo dei dati (`in_periodo` = tra prima e ultima data)."""
    p = _parametri(parametri)
    date_arrivo = _colonna(fact, "data_arrivo").dropna()
    if date_arrivo.empty:
        return _vuota(_DTYPE_CALENDARIO)
    inizio, fine = date_arrivo.min().normalize(), date_arrivo.max().normalize()
    giorni = pd.date_range(f"{inizio.year}-01-01", f"{fine.year}-12-31", freq="D", unit="us")
    nazionali = bool(_valore(p, "tempi.festivi_nazionali", True))
    aggiuntivi = _valore(p, "tempi.festivi_aggiuntivi", []) or []
    feste = festivita(range(inizio.year, fine.year + 1), aggiuntivi, nazionali=nazionali)
    giorno_d = giorni.values.astype("datetime64[D]")
    date_feste = np.array(list(feste), dtype="datetime64[D]")
    festivo = np.isin(giorno_d, date_feste)
    nomi_feste = pd.Series(list(feste.values()), index=pd.DatetimeIndex(date_feste).as_unit("us"), dtype="string")
    dow = np.asarray(giorni.day_of_week) + 1
    tipo = np.select([festivo | (dow == 7), dow == 6], [TIPO_FESTIVO, TIPO_SABATO], TIPO_FERIALE)
    anno = np.asarray(giorni.year)
    mese = np.asarray(giorni.month)
    iso = giorni.isocalendar()
    mesi = np.array(MESI, dtype=object)
    mesi_b = np.array(MESI_BREVI, dtype=object)
    df = pd.DataFrame({
        "data": giorni,
        "anno": anno,
        "trimestre": (mese - 1) // 3 + 1,
        "mese": mese,
        "mese_nome": mesi[mese - 1],
        "mese_breve": mesi_b[mese - 1],
        "anno_mese": [f"{a:04d}-{m:02d}" for a, m in zip(anno.tolist(), mese.tolist(), strict=True)],
        "anno_mese_num": anno * 100 + mese,
        "mese_anno": [f"{b} {a}" for b, a in zip(mesi_b[mese - 1].tolist(), anno.tolist(), strict=True)],
        "settimana_iso": iso["week"].to_numpy(dtype="int64"),
        "anno_iso": iso["year"].to_numpy(dtype="int64"),
        "giorno": np.asarray(giorni.day),
        "giorno_settimana": dow,
        "giorno_nome": np.array(GIORNI, dtype=object)[dow - 1],
        "giorno_breve": np.array(GIORNI_BREVI, dtype=object)[dow - 1],
        "festivo": festivo,
        "festivita": nomi_feste.reindex(giorni).to_numpy(dtype=object),
        "tipo_giorno": tipo,
        "in_periodo": (giorni >= inizio) & (giorni <= fine),
    })
    return df.astype(_DTYPE_CALENDARIO).reset_index(drop=True)


# --------------------------------------------------------------------------------------------
# Ore, fasce orarie e turni
# --------------------------------------------------------------------------------------------

def _fasce_orarie(p: Mapping) -> list[tuple[float, float, str]]:
    out: list[tuple[float, float, str]] = []
    for f in _valore(p, "tempi.fasce_orarie", []) or []:
        if isinstance(f, Mapping):
            a, b = f.get("inizio"), f.get("fine")
            etichetta = f.get("etichetta") or f.get("nome")
        else:
            a, b, etichetta = (list(f) + [None, None, None])[:3]
        if a is None or b is None:
            continue
        a, b = _ora_numero(a), _ora_numero(b)
        out.append((a, b, str(etichetta) if etichetta is not None else f"{int(a):02d}-{int(b):02d}"))
    return out


def _turni(p: Mapping) -> list[dict]:
    out: list[dict] = []
    for t in _valore(p, "tempi.turni", []) or []:
        if not isinstance(t, Mapping) or t.get("inizio") is None or t.get("fine") is None:
            continue
        a, b = _ora_numero(t["inizio"]), _ora_numero(t["fine"])
        codice = str(t.get("codice") or t.get("nome") or len(out) + 1)
        out.append({"codice": codice, "nome": str(t.get("nome") or codice), "inizio": a, "fine": b})
    return out


def _nell_intervallo(ore: np.ndarray, a: float, b: float) -> np.ndarray:
    """Ore (inizio dell'ora) dentro [a, b); se a >= b l'intervallo passa la mezzanotte."""
    if a == b or (a == 0 and b >= 24):
        return np.ones(len(ore), dtype=bool)
    if a < b:
        return (ore >= a) & (ore < b)
    return (ore >= a) | (ore < b)


def _testo_ora(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{int(x)}:{round((x % 1) * 60):02d}"


def durata_turno(inizio: float, fine: float) -> float:
    """Ore di un turno, anche a cavallo della mezzanotte (21-7 = 10 ore; inizio = fine vale 24 ore)."""
    d = (float(fine) - float(inizio)) % 24
    return 24.0 if d == 0 else d


def dim_ora(parametri: Mapping | None = None) -> pd.DataFrame:
    """24 righe (0-23) con etichetta, fascia oraria e turno dai parametri `tempi.fasce_orarie` e `tempi.turni`."""
    p = _parametri(parametri)
    ore = np.arange(24)
    fascia = np.full(24, None, dtype=object)
    ordine_fascia = np.full(24, None, dtype=object)
    for i, (a, b, etichetta) in enumerate(_fasce_orarie(p), start=1):
        dentro = _nell_intervallo(ore, a, b) & pd.isna(fascia)
        fascia[dentro] = etichetta
        ordine_fascia[dentro] = i
    turno = np.full(24, None, dtype=object)
    nome = np.full(24, None, dtype=object)
    etichetta_turno = np.full(24, None, dtype=object)
    ordine_turno = np.full(24, None, dtype=object)
    ore_turno = np.full(24, np.nan)
    for i, t in enumerate(_turni(p), start=1):
        dentro = _nell_intervallo(ore, t["inizio"], t["fine"]) & pd.isna(turno)
        turno[dentro] = t["codice"]
        nome[dentro] = t["nome"]
        etichetta_turno[dentro] = f"{t['nome']} ({_testo_ora(t['inizio'])}-{_testo_ora(t['fine'])})"
        ordine_turno[dentro] = i
        ore_turno[dentro] = durata_turno(t["inizio"], t["fine"])
    return pd.DataFrame({
        "ora": pd.array(ore, dtype="Int64"),
        "etichetta": pd.array([f"{h:02d}:00-{h:02d}:59" for h in ore], dtype="string"),
        "fascia_oraria": pd.array(fascia, dtype="string"),
        "ordine_fascia": pd.array(ordine_fascia, dtype="Int64"),
        "turno": pd.array(turno, dtype="string"),
        "turno_nome": pd.array(nome, dtype="string"),
        "turno_etichetta": pd.array(etichetta_turno, dtype="string"),
        "ordine_turno": pd.array(ordine_turno, dtype="Int64"),
        "ore_turno": pd.array(ore_turno, dtype="float64"),
    })


# --------------------------------------------------------------------------------------------
# Fasce d'età
# --------------------------------------------------------------------------------------------

def _classe_eta(eta_min: Any) -> Any:
    if eta_min is None or eta_min is pd.NA:
        return pd.NA
    out: Any = pd.NA
    for soglia, etichetta in CLASSI_ETA:
        if eta_min >= soglia:
            out = etichetta
    return out


def _limiti_da_etichetta(etichette: pd.Series) -> dict:
    """Limiti di fasce scritte come "15-44" o "85+" (vuoti se l'etichetta ha un'altra forma)."""
    minimi, massimi = [], []
    for e in etichette.astype("string").tolist():
        m = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", str(e)) if e is not pd.NA else None
        aperta = re.fullmatch(r"\s*(\d+)\s*\+\s*", str(e)) if e is not pd.NA else None
        if m:
            minimi.append(int(m.group(1)))
            massimi.append(int(m.group(2)))
        elif aperta:
            minimi.append(int(aperta.group(1)))
            massimi.append(pd.NA)
        else:
            minimi.append(pd.NA)
            massimi.append(pd.NA)
    return {"eta_min": pd.array(minimi, dtype="Int64"), "eta_max": pd.array(massimi, dtype="Int64"),
            "classe_eta": pd.array([_classe_eta(x) for x in minimi], dtype="string")}


def dim_fascia_eta(fact: pd.DataFrame | None = None, parametri: Mapping | None = None) -> pd.DataFrame:
    """Fasce d'età dai limiti `eta.fasce` (l'ultima è aperta, es. "85+") con la classe d'età."""
    p = _parametri(parametri)
    limiti = sorted({int(x) for x in (_valore(p, "eta.fasce", []) or [])})
    etichette, minimi, massimi = [], [], []
    for i, a in enumerate(limiti):
        if i + 1 < len(limiti):
            b = limiti[i + 1] - 1
            etichette.append(f"{a}-{b}")
            massimi.append(b)
        else:
            etichette.append(f"{a}+")
            massimi.append(pd.NA)
        minimi.append(a)
    dim = pd.DataFrame({
        "fascia_eta": pd.array(etichette, dtype="string"),
        "ordine": pd.array(range(1, len(etichette) + 1), dtype="Int64"),
        "eta_min": pd.array(minimi, dtype="Int64"),
        "eta_max": pd.array(massimi, dtype="Int64"),
        "classe_eta": pd.array([_classe_eta(x) for x in minimi], dtype="string"),
    })
    if fact is None:
        return dim
    fascia = _colonna(fact, "fascia_eta")
    # la classe scritta nella fact ha la precedenza (stesse etichette di transform)
    osservate = _primo_per_chiave(fascia, _colonna(fact, "classe_eta"))
    if not osservate.empty:
        nuove = dim["fascia_eta"].map(osservate).astype("string")
        dim["classe_eta"] = nuove.fillna(dim["classe_eta"])
    dim = _completa(dim, "fascia_eta", fascia, da_chiave=_limiti_da_etichetta)
    if not osservate.empty:
        nuove = dim["fascia_eta"].map(osservate).astype("string")
        dim["classe_eta"] = nuove.fillna(dim["classe_eta"])
    return dim


# --------------------------------------------------------------------------------------------
# Comuni
# --------------------------------------------------------------------------------------------

def _indice_nomi(rif: pd.DataFrame) -> dict[str, list[str]]:
    """Nome normalizzato -> codici ISTAT (anche i nomi alternativi e le parti dei nomi bilingui)."""
    indice: dict[str, list[str]] = {}
    for col in ("comune", "comune_alt"):
        if col not in rif.columns:
            continue
        for nome, cod in zip(rif[col].tolist(), rif["cod_istat"].tolist(), strict=True):
            if nome is pd.NA or nome is None:
                continue
            varianti = {nome, *str(nome).split("/")}
            for v in varianti:
                k = _normalizza_nome(v)
                if k and cod not in indice.setdefault(k, []):
                    indice[k].append(cod)
    return indice


def risolvi_comuni(valori: pd.Series, province_preferite: Iterable[str] = ()) -> pd.Series:
    """Codici ISTAT attuali (6 cifre) da codici (anche storici o senza zeri) o nomi di comune.

    Un nome può avere la sigla della provincia tra parentesi ("Nome (XX)"). Se un nome è di più comuni
    si sceglie quello nelle `province_preferite` (codici a 3 cifre, in ordine), altrimenti il primo codice.
    I valori non riconosciuti restano vuoti.
    """
    from .riferimenti import codici_storici, comuni

    s = _come_testo(pd.Series(valori))
    unici = _unici(s)
    if unici.empty:
        return pd.Series(pd.array([pd.NA] * len(s), dtype="string"), index=s.index)
    rif = comuni()
    attuali = set(rif["cod_istat"].tolist())
    storici = codici_storici()
    da_storico = dict(zip(storici["cod_istat_storico"].tolist(), storici["cod_istat"].tolist(), strict=True))
    sigle = dict(zip(rif["cod_istat"].tolist(), rif["sigla_prov"].tolist(), strict=True))
    preferite = [str(x) for x in province_preferite]
    indice: dict[str, list[str]] | None = None
    mappa: dict[str, Any] = {}
    for v in unici.tolist():
        t = re.sub(r"[.,]0+$", "", v)
        if t.isdigit():
            cod = t.zfill(6) if len(t) <= 6 else t
            cod = da_storico.get(cod, cod)
            mappa[v] = cod if cod in attuali else pd.NA
            continue
        if indice is None:
            indice = _indice_nomi(rif)
        sigla = None
        m = re.fullmatch(r"(.*?)\s*\(([A-Za-z]{2})\)\s*", v)
        if m:
            v_nome, sigla = m.group(1), m.group(2).upper()
        else:
            v_nome = v
        candidati = indice.get(_normalizza_nome(v_nome), [])
        if sigla:
            candidati = [c for c in candidati if sigle.get(c) == sigla] or candidati
        if len(candidati) > 1 and preferite:
            for prov in preferite:
                nella = [c for c in candidati if c[:3] == prov]
                if nella:
                    candidati = nella
                    break
        mappa[v] = sorted(candidati)[0] if candidati else pd.NA
    return s.map(mappa).astype("string")


def province_analisi(fact: pd.DataFrame, parametri: Mapping | None = None) -> list[str]:
    """Sigle delle province di analisi (la stessa regola di `network.domanda_per_comune`).

    - `territorio.province_analisi` (sigle, codici a 3 cifre o nomi), se indicato;
    - altrimenti il gruppo più piccolo di province che copre `territorio.quota_accessi_province`
      degli accessi dei residenti.
    """
    from .riferimenti import comuni

    p = _parametri(parametri)
    rif = comuni()
    richieste = _valore(p, "territorio.province_analisi", []) or []
    if isinstance(richieste, str):
        richieste = [richieste]
    if richieste:
        prov = rif.dropna(subset=["sigla_prov"]).drop_duplicates("sigla_prov")
        mappa: dict[str, str] = {}
        for sig, cod, nome in zip(prov["sigla_prov"].tolist(), prov["cod_prov"].tolist(),
                                  prov["provincia"].tolist(), strict=True):
            mappa[str(sig).upper()] = str(sig)
            if cod is not pd.NA and cod is not None:
                mappa[str(cod).zfill(3)] = str(sig)
            if nome is not pd.NA and nome is not None:
                mappa[_normalizza_nome(nome)] = str(sig)
        scelte = set()
        for x in richieste:
            t = str(x).strip()
            sig = mappa.get(t.upper()) or (mappa.get(t.zfill(3)) if t.isdigit() else None) \
                or mappa.get(_normalizza_nome(t))
            if sig:
                scelte.add(sig)
        return sorted(scelte)
    quota = float(_valore(p, "territorio.quota_accessi_province", 0.8))
    conteggi = _colonna(fact, "comune_residenza").value_counts(dropna=True)
    if conteggi.empty:
        return []
    sigle = pd.Series(conteggi.index, dtype="string").map(rif.set_index("cod_istat")["sigla_prov"])
    a = pd.Series(conteggi.to_numpy(dtype="int64")).groupby(sigle.to_numpy(dtype=object)).sum()
    a = a[a > 0]
    if a.empty:
        return []
    a = a.sort_index().sort_values(ascending=False, kind="stable")
    quote = (a.cumsum() / a.sum()).to_numpy(dtype="float64")
    n = int(np.searchsorted(quote, quota - 1e-12)) + 1
    return sorted(str(x) for x in a.index[:n])


def dim_comune(fact: pd.DataFrame, altri_comuni: Iterable[str] = (), parametri: Mapping | None = None
               ) -> pd.DataFrame:
    """Tutti i comuni delle province dei residenti (anche senza accessi) più gli altri comuni presenti.

    Colonne: tutte quelle di `riferimenti.comuni()` più `in_provincia_analisi` (vero per i comuni delle
    province di `province_analisi`, utile per filtrare le mappe). `altri_comuni`: codici da includere
    comunque (per esempio i comuni sede delle strutture).
    """
    from .riferimenti import comuni

    rif = comuni()
    residenza = _colonna(fact, "comune_residenza")
    presenti = _unici(residenza)
    extra = pd.Series([x for x in altri_comuni if x is not None and x is not pd.NA], dtype="string")
    province = set(presenti.str[:3].dropna().tolist())
    cod = rif["cod_istat"]
    sel = cod.str[:3].isin(province) | cod.isin(presenti) | cod.isin(extra)
    dim = rif[sel.fillna(False).to_numpy(dtype=bool)].sort_values("cod_istat", kind="stable")
    dim = dim.reset_index(drop=True)
    dim = _completa(dim, "cod_istat", pd.concat([residenza, extra], ignore_index=True),
                    riempi={"comune": CODICE_NON_PREVISTO})
    analisi = province_analisi(fact, parametri)
    dim["in_provincia_analisi"] = dim["sigla_prov"].isin(analisi).fillna(False).astype("boolean")
    return dim


# --------------------------------------------------------------------------------------------
# Strutture
# --------------------------------------------------------------------------------------------

def _tabella_strutture(strutture: pd.DataFrame) -> pd.DataFrame:
    """Tabella dell'utente con le colonne canoniche (codice_struttura, nome, comune_sede, tipo, lat, lon)."""
    norm = {_normalizza_intestazione(c): c for c in strutture.columns}
    scelte: dict[str, Any] = {}
    usate: set = set()
    for campo, alias in _ALIAS_STRUTTURE.items():
        for a in alias:
            c = norm.get(a)
            if c is not None and c not in usate:
                scelte[campo] = c
                usate.add(c)
                break
    if "codice_struttura" not in scelte:
        raise ValueError("Nella tabella delle strutture manca la colonna del codice (per esempio "
                         "'codice_struttura').")
    out = pd.DataFrame(index=strutture.index)
    for campo in ("codice_struttura", "nome", "comune_sede", "tipo"):
        col = scelte.get(campo)
        out[campo] = _come_testo(strutture[col]) if col is not None else pd.Series(pd.NA, index=strutture.index,
                                                                                    dtype="string")
    for campo in ("lat", "lon"):
        col = scelte.get(campo)
        if col is None:
            out[campo] = np.nan
        else:
            testo = _come_testo(strutture[col]).str.replace(",", ".", regex=False)
            out[campo] = pd.to_numeric(testo, errors="coerce").astype("float64")
    riservate = set(out.columns) | set(_DTYPE_STRUTTURA)
    for c in strutture.columns:     # le altre colonne dell'utente restano (per esempio il presidio)
        nome = _normalizza_intestazione(c)
        if c not in usate and nome and nome not in riservate:
            out[nome] = strutture[c]
            riservate.add(nome)
    out = out[out["codice_struttura"].notna()].drop_duplicates("codice_struttura", keep="first")
    return out.reset_index(drop=True)


def _abbina_codici(codici_fact: pd.Series, codici_utente: pd.Series) -> pd.Series:
    """Per ogni codice dell'utente il codice della fact: prima uguale, poi senza zeri iniziali."""
    fact_set = set(codici_fact.tolist())
    senza_zeri: dict[str, str] = {}
    for c in codici_fact.tolist():
        senza_zeri.setdefault(c.lstrip("0"), c)
    out = []
    for c in codici_utente.tolist():
        if c in fact_set:
            out.append(c)
        else:
            out.append(senza_zeri.get(c.lstrip("0"), c))
    return pd.Series(out, index=codici_utente.index, dtype="string")


def _normalizza_tipo(s: pd.Series) -> pd.Series:
    def uno(x: Any) -> Any:
        if x is pd.NA or x is None:
            return pd.NA
        return _SINONIMI_TIPO.get(_normalizza_intestazione(x), str(x).strip())

    return pd.Series([uno(x) for x in s.tolist()], index=s.index, dtype="string")


def _tipo_dedotto(fact: pd.DataFrame, codice: pd.Series, p: Mapping) -> pd.Series:
    """Tipo di struttura dai dati: Pediatrico, Ostetrico-ginecologico o Generale (indice = codice)."""
    from .codes import capitolo_icd9

    ok = codice.notna().to_numpy(dtype=bool)
    if not ok.any():
        return pd.Series([], dtype="string")
    gi, unici = pd.factorize(codice[ok])
    n = len(unici)
    eta = _colonna(fact, "eta")[ok]
    eta_nota = eta.notna().to_numpy(dtype=bool)
    eta_max = float(_valore(p, "strutture.eta_pediatrica_max", SOGLIE_TIPO_STRUTTURA["strutture.eta_pediatrica_max"]))
    pediatrico = (eta.fillna(10**6).to_numpy(dtype="float64") <= eta_max) & eta_nota
    capitolo_gravidanza = capitolo_icd9(pd.Series([DIAGNOSI_GRAVIDANZA], dtype="string")).iloc[0]
    capitolo = _colonna(fact, "diagnosi_capitolo")[ok]
    problema = _colonna(fact, "problema_principale")[ok]
    ostetrico = ((capitolo == capitolo_gravidanza).fillna(False).to_numpy(dtype=bool)
                 | (problema == PROBLEMA_OSTETRICO).fillna(False).to_numpy(dtype=bool))
    tot = np.bincount(gi, minlength=n).astype("float64")
    con_eta = np.bincount(gi, weights=eta_nota.astype("float64"), minlength=n)
    q_ped = np.divide(np.bincount(gi, weights=pediatrico.astype("float64"), minlength=n), con_eta,
                      out=np.zeros(n), where=con_eta > 0)
    q_ost = np.divide(np.bincount(gi, weights=ostetrico.astype("float64"), minlength=n), tot,
                      out=np.zeros(n), where=tot > 0)
    soglia_ped = float(_valore(p, "strutture.quota_pediatrici_min",
                               SOGLIE_TIPO_STRUTTURA["strutture.quota_pediatrici_min"]))
    soglia_ost = float(_valore(p, "strutture.quota_ostetrici_min",
                               SOGLIE_TIPO_STRUTTURA["strutture.quota_ostetrici_min"]))
    tipo = np.where(q_ped >= soglia_ped, TIPO_PEDIATRICO, np.where(q_ost >= soglia_ost, TIPO_OSTETRICO, TIPO_GENERALE))
    return pd.Series(tipo, index=pd.Index(np.asarray(unici, dtype=object)), dtype="string")


_DTYPE_STRUTTURA: dict[str, str] = {
    "codice_struttura": "string", "nome": "string", "tipo": "string", "tipo_fonte": "string",
    "comune_sede": "string", "comune_sede_nome": "string", "lat": "float64", "lon": "float64",
    "accessi": "Int64", "primo_giorno": "datetime64[us]", "ultimo_giorno": "datetime64[us]",
}


def dim_struttura(fact: pd.DataFrame, strutture: pd.DataFrame | None = None,
                  parametri: Mapping | None = None) -> pd.DataFrame:
    """Strutture della fact (e della tabella dell'utente) con nome, tipo, comune sede, coordinate e accessi.

    Tabella dell'utente (facoltativa): codice_struttura, nome, comune_sede (codice ISTAT o nome), tipo,
    eventualmente lat e lon. Se il tipo manca viene dedotto dai dati (`tipo_fonte` = "dedotto dai dati").
    """
    from .riferimenti import comuni

    p = _parametri(parametri)
    codice = _colonna(fact, "codice_struttura")
    data = _colonna(fact, "data_arrivo")
    ok = codice.notna().to_numpy(dtype=bool)
    if ok.any():
        g = pd.DataFrame({"codice_struttura": codice[ok], "data": data[ok]}).groupby("codice_struttura", sort=True)
        base = pd.DataFrame({"accessi": g.size(), "primo_giorno": g["data"].min(), "ultimo_giorno": g["data"].max()})
        base.index.name = "codice_struttura"
        base = base.reset_index()
    else:
        base = _vuota({"codice_struttura": "string", "accessi": "Int64", "primo_giorno": "datetime64[us]",
                       "ultimo_giorno": "datetime64[us]"})
    base["codice_struttura"] = base["codice_struttura"].astype("string")
    extra_utente: list[str] = []
    if strutture is not None and len(strutture.columns):
        ut = _tabella_strutture(strutture)
        ut["codice_struttura"] = _abbina_codici(base["codice_struttura"].dropna(), ut["codice_struttura"])
        ut = ut.drop_duplicates("codice_struttura", keep="first")
        extra_utente = [c for c in ut.columns if c not in _DTYPE_STRUTTURA]
        dim = base.merge(ut, on="codice_struttura", how="outer")
    else:
        dim = base.assign(nome=pd.NA, comune_sede=pd.NA, tipo=pd.NA, lat=np.nan, lon=np.nan)
    dim["accessi"] = dim["accessi"].fillna(0)
    # comune sede: codice ISTAT o nome -> codice attuale; coordinate del comune se mancano
    residenza = _colonna(fact, "comune_residenza")
    province = residenza.str[:3].value_counts().index.tolist() if residenza.notna().any() else []
    dim["comune_sede"] = risolvi_comuni(dim["comune_sede"].astype("string"), province).to_numpy()
    rif = comuni().set_index("cod_istat")
    sede = dim["comune_sede"].astype("string")
    dim["comune_sede_nome"] = sede.map(rif["comune"]).astype("string")
    for c in ("lat", "lon"):
        dim[c] = pd.to_numeric(dim[c], errors="coerce").astype("float64")
        dim[c] = dim[c].fillna(sede.map(rif[c]).astype("float64"))
    # tipo: dato dall'utente oppure dedotto
    dato = _normalizza_tipo(dim["tipo"].astype("string"))
    dedotto = dim["codice_struttura"].map(_tipo_dedotto(fact, codice, p)).astype("string")
    dim["tipo"] = dato.fillna(dedotto).fillna(TIPO_GENERALE)
    fonte = np.select([dato.notna().to_numpy(dtype=bool), dedotto.notna().to_numpy(dtype=bool)],
                      [TIPO_DA_TABELLA, TIPO_DEDOTTO], TIPO_PREDEFINITO)
    dim["tipo_fonte"] = pd.Series(fonte, index=dim.index, dtype="string")
    dim["nome"] = dim["nome"].astype("string").fillna(dim["codice_struttura"].astype("string"))
    colonne = list(_DTYPE_STRUTTURA) + extra_utente
    dim = dim[colonne].astype(_DTYPE_STRUTTURA)
    dim = dim.sort_values(["accessi", "codice_struttura"], ascending=[False, True], kind="stable")
    return _completa(dim.reset_index(drop=True), "codice_struttura", codice)


# --------------------------------------------------------------------------------------------
# Pazienti
# --------------------------------------------------------------------------------------------

def _soglia_frequenti(soglia_anno: float, giorni: int) -> int:
    try:
        from .kpi import soglia_frequenti

        return int(soglia_frequenti(soglia_anno, giorni))
    except ImportError:  # stessa regola di kpi.soglia_frequenti
        if giorni <= 0:
            return max(2, int(math.floor(float(soglia_anno) + 0.5)))
        return max(2, int(math.floor(float(soglia_anno) * giorni / 365 + 0.5)))


def dim_paziente(fact: pd.DataFrame, parametri: Mapping | None = None) -> pd.DataFrame | None:
    """Un paziente per riga (None se la fact non ha identificativi dei pazienti).

    - `sesso`: l'ultimo registrato (accesso più recente con il sesso valorizzato);
    - `eta_primo_accesso`: età del primo accesso con l'età valorizzata;
    - `classe_frequenza`: "1", "2", "3", "4+" con la soglia `pazienti.utente_frequente_accessi_anno`;
    - `utente_frequente`: come `kpi.utenti_frequenti` (soglia annua riportata alla durata del periodo).
    """
    p = _parametri(parametri)
    ids = _colonna(fact, "id_paziente")
    ok = ids.notna().to_numpy(dtype=bool)
    if not ok.any():
        return None
    dt = _colonna(fact, "dt_arrivo")[ok]
    gi, unici = pd.factorize(ids[ok])
    ordine = np.argsort(dt.to_numpy(dtype="datetime64[us]").view("int64"), kind="stable")  # vuoti per primi
    df = pd.DataFrame({
        "g": gi,
        "dt": dt.to_numpy(dtype="datetime64[us]"),
        "sesso": _colonna(fact, "sesso")[ok].array,
        "eta": _colonna(fact, "eta")[ok].array,
    }).iloc[ordine]
    g = df.groupby("g", sort=True)
    agg = pd.DataFrame({
        "n_accessi": g.size(),
        "sesso": g["sesso"].last(),
        "eta_primo_accesso": g["eta"].first(),
        "primo_accesso": g["dt"].min(),
        "ultimo_accesso": g["dt"].max(),
    })
    soglia = max(1, int(math.floor(float(_valore(p, "pazienti.utente_frequente_accessi_anno", 4)) + 0.5)))
    n = agg["n_accessi"].to_numpy(dtype="int64")
    classe = np.where(n >= soglia, f"{soglia}+", n.astype(str))
    date_arrivo = _colonna(fact, "data_arrivo").dropna()
    giorni = int((date_arrivo.max() - date_arrivo.min()).days) + 1 if len(date_arrivo) else 0
    soglia_periodo = _soglia_frequenti(float(_valore(p, "pazienti.utente_frequente_accessi_anno", 4)), giorni)
    return pd.DataFrame({
        "id_paziente": pd.array(np.asarray(unici, dtype=object)[agg.index.to_numpy()], dtype="string"),
        "sesso": agg["sesso"].astype("string").array,
        "eta_primo_accesso": agg["eta_primo_accesso"].astype("Int64").array,
        "n_accessi": pd.array(n, dtype="Int64"),
        "classe_frequenza": pd.array(classe, dtype="string"),
        "utente_frequente": pd.array(n >= soglia_periodo, dtype="boolean"),
        "primo_accesso": agg["primo_accesso"].to_numpy(dtype="datetime64[us]"),
        "ultimo_accesso": agg["ultimo_accesso"].to_numpy(dtype="datetime64[us]"),
    })


# --------------------------------------------------------------------------------------------
# Codifiche
# --------------------------------------------------------------------------------------------

def _variante_scelta(sistema: str, colonna: str, valori: pd.Series, varianti: Mapping | None) -> str | None:
    from .codes import elenco_varianti, rileva_variante

    disponibili = elenco_varianti(sistema)
    for chiave in (colonna, sistema):
        v = (varianti or {}).get(chiave)
        if v in disponibili:
            return v
    trovata, _ = rileva_variante(sistema, valori)
    return trovata


def dim_codifica(fact: pd.DataFrame, sistema: str, colonna: str, variante: str | None = None,
                 parametri: Mapping | None = None) -> pd.DataFrame:
    """Dimensione di un campo codificato: tutti i codici della variante più i codici presenti nella fact.

    Un codice presente ma non nella variante prende gli attributi da un'altra variante dello stesso
    sistema, se c'è; altrimenti etichetta "Codice non previsto". `codice_previsto` lo indica.
    Per il triage ci sono anche livello (come nella fact) e minore (livello 4 o 5).
    """
    from .codes import elenco_varianti, livello_triage, tabella_codifica, triage_minore

    valori = _colonna(fact, colonna)
    if variante is None:
        variante = _variante_scelta(sistema, colonna, valori, None)
    tab = tabella_codifica(sistema, variante)
    tab["codice_previsto"] = pd.array([True] * len(tab), dtype="boolean")
    presenti = _unici(valori)
    mancanti = presenti[~presenti.isin(tab["codice"])]
    if not mancanti.empty:
        for altra in elenco_varianti(sistema):
            if altra == variante or mancanti.empty:
                continue
            t2 = tabella_codifica(sistema, altra)
            t2 = t2[t2["codice"].isin(mancanti)]
            if t2.empty:
                continue
            t2 = t2.assign(codice_previsto=pd.array([True] * len(t2), dtype="boolean"))
            base_ordine = int(tab["ordine"].max()) if tab["ordine"].notna().any() else 0
            t2["ordine"] = pd.array(base_ordine + np.arange(1, len(t2) + 1), dtype="Int64")
            tab = pd.concat([tab, t2.reindex(columns=tab.columns).astype(tab.dtypes.to_dict())], ignore_index=True)
            mancanti = mancanti[~mancanti.isin(t2["codice"])]
    base_ordine = int(tab["ordine"].max()) if tab["ordine"].notna().any() else 0
    tab = _completa(tab, "codice", valori, riempi={
        "etichetta": CODICE_NON_PREVISTO, "descrizione": CODICE_NON_PREVISTO, "gruppo": GRUPPO_NON_PREVISTO,
        "ordine": base_ordine + 1, "codice_previsto": False})
    if sistema == "triage":
        p = _parametri(parametri)
        livello = livello_triage(tab["codice"], variante, p).astype("Int64")
        osservati = _primo_per_chiave(valori, _colonna(fact, f"{colonna}_livello"))
        if not osservati.empty:   # i livelli della fact hanno la precedenza (stessa logica di transform)
            livello = tab["codice"].map(osservati).astype("Int64").fillna(livello)
        tab["livello"] = livello.astype("Int64").array
        tab["minore"] = triage_minore(tab["livello"]).astype("boolean").array
        principali = list(_COLONNE_TRIAGE)
    else:
        principali = list(_COLONNE_CODIFICA)
    altre = [c for c in tab.columns if c not in principali]
    return tab[principali + altre].reset_index(drop=True)


def dim_cittadinanza(fact: pd.DataFrame) -> pd.DataFrame:
    """Stati (codice ISTAT a 3 cifre) con paese, area e continente, più i codici presenti non in elenco.

    Un codice non in elenco ha paese "Codice non previsto" e `codice_previsto` falso; area e continente
    vengono dalla prima cifra del codice, come `codes.area_cittadinanza` nella fact.
    """
    from .codes import tabella_cittadinanza

    valori = _colonna(fact, "cittadinanza")
    tutti = tabella_cittadinanza().astype("string")
    tutti["codice_previsto"] = pd.array([True] * len(tutti), dtype="boolean")
    presenti = _unici(valori)
    nuovi = presenti[~presenti.isin(tutti["codice"])]
    if not nuovi.empty:
        extra = tabella_cittadinanza(nuovi).astype("string")
        extra = extra[extra["codice"].isin(nuovi)]      # solo codici uguali a quelli della fact
        extra = extra.assign(paese=pd.array([CODICE_NON_PREVISTO] * len(extra), dtype="string"),
                             codice_previsto=pd.array([False] * len(extra), dtype="boolean"))
        tutti = pd.concat([tutti, extra], ignore_index=True)
    return _completa(tutti, "codice", valori, riempi={"paese": CODICE_NON_PREVISTO, "codice_previsto": False})


# --------------------------------------------------------------------------------------------
# Diagnosi
# --------------------------------------------------------------------------------------------

def _descrizioni_diagnosi(codebook: pd.DataFrame | None) -> pd.Series:
    """{codice normalizzato: descrizione} dal codebook dell'utente (colonne codice e descrizione)."""
    from .codes import normalizza_icd9

    if codebook is None or len(codebook.columns) < 2:
        return pd.Series([], dtype="string")
    norm = {_normalizza_intestazione(c): c for c in codebook.columns}
    c_cod = next((norm[a] for a in ("codice", "code", "codice_diagnosi", "icd9", "diagnosi") if a in norm),
                 codebook.columns[0])
    c_des = next((norm[a] for a in ("descrizione", "description", "desc", "etichetta", "nome") if a in norm),
                 next(c for c in codebook.columns if c != c_cod))
    cod = normalizza_icd9(_come_testo(codebook[c_cod]))
    des = _come_testo(codebook[c_des])
    t = pd.DataFrame({"c": cod, "d": des}).dropna(subset=["c"]).drop_duplicates("c", keep="first")
    return pd.Series(t["d"].to_numpy(), index=pd.Index(t["c"].to_numpy(dtype=object)), dtype="string")


def _valuta_cdc(codici: pd.Series, preset: Any) -> pd.DataFrame:
    """Regola diagnostica CdC per codice: con il preset (se ha il criterio), altrimenti le regole del pacchetto."""
    vuoto = pd.DataFrame({"compatibile": pd.array([pd.NA] * len(codici), dtype="boolean"),
                          "motivo": pd.array([pd.NA] * len(codici), dtype="string")}, index=codici.index)
    try:
        from .cdc import valuta_icd9, valuta_icd9_preset
    except ImportError:
        return vuoto
    try:
        if preset is not None:
            try:
                return valuta_icd9_preset(codici, preset)
            except (ValueError, KeyError, FileNotFoundError):
                pass   # preset senza criterio diagnostico: regole del pacchetto
        return valuta_icd9(codici)
    except NotImplementedError:
        return vuoto


def dim_diagnosi(fact: pd.DataFrame, parametri: Mapping | None = None, diagnosi_codebook: pd.DataFrame | None = None,
                 preset_cdc: Any = None) -> pd.DataFrame:
    """Codici ICD-9-CM presenti (diagnosi principale e secondaria) con punto, categoria, capitolo e regola CdC.

    `descrizione` resta vuota senza un codebook dell'utente (DataFrame con codice e descrizione).
    La regola CdC usa il criterio diagnostico del preset (`preset_cdc` o `cdc.preset` dei parametri).
    """
    from .codes import capitolo_icd9, categoria_icd9, icd9_puntato, icd9_valido

    principale = _colonna(fact, "diagnosi_principale")
    secondaria = _colonna(fact, "diagnosi_secondaria")
    codici = _unici(pd.concat([principale, secondaria], ignore_index=True)).astype("string")
    codici = codici.sort_values(kind="stable").reset_index(drop=True)
    if preset_cdc is None:
        preset_cdc = _valore(_parametri(parametri), "cdc.preset", None)
    capitolo = capitolo_icd9(codici).astype("string")
    ordine_cap = pd.to_numeric(capitolo.str.extract(r"^(\d+)", expand=False), errors="coerce").astype("Int64")
    regola = _valuta_cdc(codici, preset_cdc) if len(codici) else pd.DataFrame(
        {"compatibile": pd.Series(dtype="boolean"), "motivo": pd.Series(dtype="string")})
    descr = _descrizioni_diagnosi(diagnosi_codebook)
    return pd.DataFrame({
        "codice": codici.to_numpy(),
        "codice_puntato": icd9_puntato(codici).astype("string").to_numpy(),
        "categoria3": categoria_icd9(codici).astype("string").to_numpy(),
        "capitolo": capitolo.to_numpy(),
        "ordine_capitolo": ordine_cap.to_numpy(),
        "descrizione": codici.map(descr).astype("string").to_numpy(),
        "valido": icd9_valido(codici).astype("boolean").to_numpy(),
        "cdc_compatibile": regola["compatibile"].astype("boolean").to_numpy(),
        "cdc_motivo": regola["motivo"].astype("string").to_numpy(),
    }).astype({"codice": "string", "codice_puntato": "string", "categoria3": "string", "capitolo": "string",
               "ordine_capitolo": "Int64", "descrizione": "string", "valido": "boolean",
               "cdc_compatibile": "boolean", "cdc_motivo": "string"})


# --------------------------------------------------------------------------------------------
# Tutte le dimensioni
# --------------------------------------------------------------------------------------------

def costruisci_dimensioni(fact: pd.DataFrame, parametri: Mapping | None = None,
                          strutture: pd.DataFrame | None = None, *, varianti: Mapping | None = None,
                          preset_cdc: Any = None, diagnosi_codebook: pd.DataFrame | None = None
                          ) -> dict[str, pd.DataFrame]:
    """Tutte le dimensioni di `contract.DIMENSIONI` (dim_paziente solo se ci sono identificativi).

    - `strutture`: tabella facoltativa dell'utente (codice_struttura, nome, comune_sede, tipo);
    - `varianti`: varianti di codifica in uso (campo o sistema -> variante), per esempio `meta["varianti"]`;
      senza indicazione la variante viene riconosciuta dai valori;
    - `preset_cdc`: preset per la regola diagnostica di dim_diagnosi (predefinito `cdc.preset`);
    - `diagnosi_codebook`: DataFrame (codice, descrizione) per le descrizioni delle diagnosi; si può passare
      anche come `parametri["diagnosi_codebook"]`.
    """
    parametri = dict(parametri) if parametri is not None else {}
    codebook = parametri.pop("diagnosi_codebook", None)
    if diagnosi_codebook is None and isinstance(codebook, pd.DataFrame):
        diagnosi_codebook = codebook
    p = _parametri(parametri)
    if preset_cdc is None:
        preset_cdc = _valore(p, "cdc.preset", None)

    dims: dict[str, pd.DataFrame] = {}
    dims["dim_calendario"] = dim_calendario(fact, p)
    dims["dim_ora"] = _completa(dim_ora(p), "ora", _colonna(fact, "ora_arrivo"))
    dims["dim_fascia_eta"] = dim_fascia_eta(fact, p)
    dims["dim_struttura"] = dim_struttura(fact, strutture, p)
    paz = dim_paziente(fact, p)
    if paz is not None:
        dims["dim_paziente"] = paz
    dims["dim_comune"] = dim_comune(fact, dims["dim_struttura"]["comune_sede"].dropna().tolist(), p)
    dims["dim_cittadinanza"] = dim_cittadinanza(fact)
    for nome, (sistema, colonna) in DIMENSIONI_CODIFICATE.items():
        variante = _variante_scelta(sistema, colonna, _colonna(fact, colonna), varianti)
        dims[nome] = dim_codifica(fact, sistema, colonna, variante, p)
    dims["dim_diagnosi"] = _completa(dim_diagnosi(fact, p, diagnosi_codebook, preset_cdc), "codice",
                                     _colonna(fact, "diagnosi_principale"))
    ordinate = {n: dims[n] for n in DIMENSIONI if n in dims}
    ordinate.update({n: d for n, d in dims.items() if n not in ordinate})
    return ordinate


def verifica_dimensioni(fact: pd.DataFrame, dimensioni: Mapping[str, pd.DataFrame]) -> list[str]:
    """Controlla chiavi uniche e collegamenti con la fact. Restituisce i problemi (vuoto = ok), solo conteggi."""
    problemi: list[str] = []
    for nome, (chiave, colonna) in DIMENSIONI.items():
        dim = dimensioni.get(nome)
        if dim is None:
            continue
        if chiave not in dim.columns:
            problemi.append(f"{nome}: manca la colonna chiave {chiave}")
            continue
        if dim[chiave].duplicated().any():
            problemi.append(f"{nome}: {int(dim[chiave].duplicated().sum())} chiavi doppie")
        if colonna in fact.columns:
            valori = fact[colonna].dropna()
            fuori = int((~valori.isin(dim[chiave])).sum())
            if fuori:
                problemi.append(f"{nome}: {fuori} accessi senza riga nella dimensione")
            if str(dim[chiave].dtype) != str(fact[colonna].dtype):
                problemi.append(f"{nome}: tipo della chiave {dim[chiave].dtype} diverso da {fact[colonna].dtype}")
    return problemi
