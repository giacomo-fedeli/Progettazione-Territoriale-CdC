"""Stato della sessione: dati caricati, mappatura, compatibilità, risultato dell'elaborazione.

Tutto lo stato dell'utente vive in `st.session_state` (una copia per ogni scheda del browser) ed è
inizializzato in un solo punto, `inizializza()`, chiamato da `streamlit_app.py` a ogni esecuzione.

Chiavi di `st.session_state` (vedi docs/sviluppo/app.md §3):

| Chiave                 | Contenuto                                                              |
|------------------------|------------------------------------------------------------------------|
| `grezzo`               | DataFrame letto dal file (mai mostrato a schermo)                      |
| `nome_file`            | nome del file oppure "dati dimostrativi"                              |
| `demo`                 | True se i dati caricati sono quelli dimostrativi (sintetici)          |
| `mappatura`            | `ptcdc.mapping.Mappatura` corrente                                     |
| `suggerimenti`         | elenco di `ptcdc.mapping.Suggerimento` della proposta automatica       |
| `mappatura_confermata` | True dopo che l'utente ha salvato la mappatura                         |
| `rapporto`             | `ptcdc.validate.Rapporto` (controllo di compatibilità)                 |
| `risultato`            | `ptcdc.pipeline.Risultato` (dopo "Elabora")                            |
| `parametri`            | dict dei parametri correnti (valori, senza metadati)                   |
| `segreto`              | bytes per la pseudonimizzazione (uno per sessione, mai mostrato)       |
| `strutture`            | tabella delle strutture (codice_struttura, nome, comune_sede, tipo)    |
| `rete`                 | ultimi risultati della rete delle sedi (dict, li scrivono le pagine)   |
| `filtri`               | {"periodo": (inizio, fine) o None, "strutture": [codici]}              |
| `versione_dati`        | contatore: cambia a ogni nuovo file o nuova elaborazione               |
| `versione_mappatura`   | contatore: cambia quando la mappatura va ridisegnata nei widget        |
| `firma_rapporto`       | firma della mappatura usata per il rapporto                            |
| `firma_risultato`      | firma della mappatura usata per il risultato                           |

Regole:
- il cambio del file azzera mappatura, rapporto, risultato, rete e filtri (`reset_dati`);
- `st.cache_data` è condiviso tra tutti gli utenti: si usa solo per i dati di riferimento e per i dati
  dimostrativi (sintetici e uguali per tutti); file caricati e risultati restano in `st.session_state`;
- le funzioni lente (`valida`, `elabora`, `carica_demo`) vanno chiamate solo dopo un pulsante.

Le funzioni `prepara_demo()` e `descrivi_colonne()` non usano Streamlit: si possono chiamare anche nei test.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from streamlit import runtime

from ptcdc import config, io, mapping, pipeline, privacy, validate
from ptcdc.mapping import Mappatura
from ptcdc.pipeline import Risultato
from ptcdc.validate import Rapporto

RADICE = Path(__file__).resolve().parent.parent
CARTELLA_DEMO = RADICE / "data" / "sample"
FILE_DEMO = CARTELLA_DEMO / "accessi_demo_emur.csv.gz"
FILE_STRUTTURE_DEMO = CARTELLA_DEMO / "strutture_demo.csv"
CARTELLA_MODELLI = RADICE / "data" / "templates"
NOME_DEMO = "dati dimostrativi"
PRESET_PREDEFINITO = "originale"
COLONNE_STRUTTURE: tuple[str, ...] = ("codice_struttura", "nome", "comune_sede", "tipo")

# Chiavi che dipendono dal file caricato: si azzerano con reset_dati()
CHIAVI_DATI: tuple[str, ...] = ("grezzo", "nome_file", "demo", "mappatura", "suggerimenti", "mappatura_confermata",
                                "rapporto", "risultato", "strutture", "rete", "filtri", "firma_rapporto",
                                "firma_risultato")
FILTRI_VUOTI: dict[str, Any] = {"periodo": None, "strutture": []}


# --------------------------------------------------------------------------------------------
# Inizializzazione
# --------------------------------------------------------------------------------------------

def _valori_iniziali() -> dict[str, Any]:
    return {
        "grezzo": None, "nome_file": None, "demo": False, "mappatura": None, "suggerimenti": [],
        "mappatura_confermata": False, "rapporto": None, "risultato": None, "strutture": None, "rete": {},
        "filtri": dict(FILTRI_VUOTI), "firma_rapporto": None, "firma_risultato": None,
    }


def inizializza() -> None:
    """Crea le chiavi mancanti di `st.session_state`. Si chiama a ogni esecuzione (costa pochissimo)."""
    ss = st.session_state
    for chiave, valore in _valori_iniziali().items():
        if chiave not in ss:
            ss[chiave] = valore
    if "parametri" not in ss:
        ss["parametri"] = config.carica_parametri()
    if "segreto" not in ss:
        ss["segreto"] = privacy.nuovo_segreto()
    ss.setdefault("versione_dati", 0)
    ss.setdefault("versione_mappatura", 0)


def reset_dati() -> None:
    """Dimentica il file caricato e tutto quello che ne deriva (mappatura, rapporto, risultato, rete, filtri).

    I parametri e il segreto della sessione restano.
    """
    inizializza()
    for chiave, valore in _valori_iniziali().items():
        st.session_state[chiave] = valore
    st.session_state["versione_dati"] += 1
    st.session_state["versione_mappatura"] += 1


# --------------------------------------------------------------------------------------------
# Lettura dello stato
# --------------------------------------------------------------------------------------------

def grezzo() -> pd.DataFrame | None:
    """Tabella letta dal file (da non mostrare: contiene righe di accessi)."""
    return st.session_state.get("grezzo")


def mappatura() -> Mappatura | None:
    """Mappatura corrente delle colonne."""
    return st.session_state.get("mappatura")


def rapporto() -> Rapporto | None:
    """Ultimo rapporto di compatibilità (può riferirsi a una mappatura precedente: vedi `rapporto_aggiornato`)."""
    return st.session_state.get("rapporto")


def risultato() -> Risultato | None:
    """Risultato dell'ultima elaborazione, oppure None se non c'è ancora."""
    return st.session_state.get("risultato")


def parametri() -> dict:
    """Parametri correnti (dizionario annidato di soli valori, come `config.carica_parametri()`)."""
    par = st.session_state.get("parametri")
    if par is None:
        par = config.carica_parametri()
        st.session_state["parametri"] = par
    return par


def imposta_parametri(nuovi: Mapping) -> dict:
    """Sostituisce i parametri correnti (completati con i predefiniti) e li restituisce.

    Non rielabora i dati: il nuovo valore vale dalla prossima elaborazione.
    """
    par = config.carica_parametri(dict(nuovi))
    st.session_state["parametri"] = par
    return par


def ha_dati() -> bool:
    """Vero se c'è un file caricato."""
    return st.session_state.get("grezzo") is not None


def dati_dimostrativi() -> bool:
    """Vero se i dati caricati sono quelli dimostrativi (sintetici)."""
    return bool(st.session_state.get("demo")) and ha_dati()


def modalita_demo() -> bool:
    """Vero nella demo online (variabile d'ambiente `PTCDC_DEMO=1`): solo dati sintetici."""
    return os.environ.get("PTCDC_DEMO", "").strip() == "1"


def versione_dati() -> int:
    """Contatore da usare nelle chiavi dei widget che dipendono dai dati (cambia con file ed elaborazione)."""
    return int(st.session_state.get("versione_dati", 0))


def versione_mappatura() -> int:
    """Contatore da usare nelle chiavi dei widget della mappatura."""
    return int(st.session_state.get("versione_mappatura", 0))


def firma_mappatura(m: Mappatura | None) -> str | None:
    """Impronta breve di una mappatura (serve a capire se rapporto e risultato sono aggiornati)."""
    if m is None:
        return None
    testo = json.dumps(m.to_dict(), sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(testo.encode("utf-8")).hexdigest()[:16]


def rapporto_aggiornato() -> bool:
    """Vero se il rapporto esiste ed è stato calcolato con la mappatura corrente."""
    return (st.session_state.get("rapporto") is not None
            and st.session_state.get("firma_rapporto") == firma_mappatura(mappatura()))


def risultato_aggiornato() -> bool:
    """Vero se il risultato esiste ed è stato calcolato con la mappatura corrente."""
    return (st.session_state.get("risultato") is not None
            and st.session_state.get("firma_risultato") == firma_mappatura(mappatura()))


def riepilogo() -> dict[str, Any]:
    """Stato dei dati in breve (per la barra laterale e la home).

    Chiavi: caricato, nome, demo, righe, colonne, periodo (tupla di date o None), verdetto, punteggio,
    elaborato, aggiornato, preset_cdc.
    """
    g = grezzo()
    rap = rapporto()
    ris = risultato()
    periodo = None
    if ris is not None:
        periodo = ris.meta.get("periodo")
    if periodo is None and rap is not None:
        periodo = rap.periodo
    return {
        "caricato": g is not None,
        "nome": st.session_state.get("nome_file"),
        "demo": dati_dimostrativi(),
        "righe": int(len(g)) if g is not None else None,
        "colonne": int(g.shape[1]) if g is not None else None,
        "periodo": periodo,
        "verdetto": rap.verdetto if rap is not None else None,
        "punteggio": rap.punteggio if rap is not None else None,
        "elaborato": ris is not None,
        "aggiornato": risultato_aggiornato(),
        "preset_cdc": ris.preset_cdc if ris is not None else None,
    }


# --------------------------------------------------------------------------------------------
# Caricamento
# --------------------------------------------------------------------------------------------

def _imposta_grezzo(df: pd.DataFrame, nome: str, demo: bool) -> None:
    reset_dati()
    st.session_state["grezzo"] = df
    st.session_state["nome_file"] = nome
    st.session_state["demo"] = demo


def carica_file(sorgente: Any, foglio: str | int | None = None, nome_file: str | None = None, *,
                valida_subito: bool = True) -> pd.DataFrame:
    """Legge un file (UploadedFile di Streamlit, percorso o bytes), propone la mappatura e la controlla.

    - `foglio`: per Excel, nome o numero del foglio (None = il primo);
    - `nome_file`: nome da mostrare (predefinito: quello del file);
    - `valida_subito`: calcola anche il rapporto di compatibilità (qualche secondo sui file grandi).

    Azzera tutto quello che derivava dal file precedente. Solleva `ptcdc.io.ErroreLettura` (un ValueError)
    se il file non si legge. Restituisce la tabella letta.
    """
    nome = nome_file or getattr(sorgente, "name", None) or (Path(sorgente).name if isinstance(sorgente, (str, Path))
                                                            else "file caricato")
    df = io.leggi_tabella(sorgente, nome_file=str(nome), foglio=foglio)
    if df.shape[1] == 0 or len(df) == 0:
        raise io.ErroreLettura("Il file non contiene righe di dati.")
    _imposta_grezzo(df, str(nome), demo=False)
    proponi()
    if valida_subito:
        valida()
    return df


def _leggi_demo() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Accessi e strutture dimostrativi letti dal disco (senza cache)."""
    accessi = io.leggi_tabella(FILE_DEMO)
    strutture = io.leggi_tabella(FILE_STRUTTURE_DEMO)
    return accessi, strutture


@st.cache_data(show_spinner=False, max_entries=1)
def _leggi_demo_cache() -> tuple[pd.DataFrame, pd.DataFrame]:
    # Dati sintetici uguali per tutti: si possono condividere tra le sessioni.
    return _leggi_demo()


def _demo() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Dati dimostrativi: dalla cache condivisa quando l'app gira, dal disco altrimenti (test, script)."""
    return _leggi_demo_cache() if runtime.exists() else _leggi_demo()


def tabella_strutture(df: pd.DataFrame | None) -> pd.DataFrame:
    """Tabella delle strutture con le quattro colonne `COLONNE_STRUTTURE` (testo), righe senza codice tolte."""
    if df is None or df.empty:
        return pd.DataFrame({c: pd.Series(dtype="string") for c in COLONNE_STRUTTURE})
    out = pd.DataFrame(index=df.index)
    for c in COLONNE_STRUTTURE:
        if c in df.columns:
            s = df[c].astype("string").str.strip()
            out[c] = s.mask(s.eq("").fillna(False))
        else:
            out[c] = pd.Series(pd.NA, index=df.index, dtype="string")
    out = out[out["codice_struttura"].notna()].drop_duplicates("codice_struttura")
    return out.reset_index(drop=True).astype("string")


def prepara_demo(segreto: bytes | None = None, preset: str | None = PRESET_PREDEFINITO,
                 parametri: Mapping | None = None) -> dict[str, Any]:
    """Legge i dati dimostrativi, propone la mappatura ed elabora tutto. Non tocca `st.session_state`.

    Restituisce le voci da copiare in `st.session_state` (grezzo, nome_file, demo, mappatura, suggerimenti,
    rapporto, risultato, strutture, firme). Il rapporto è quello calcolato dalla pipeline (una sola volta).
    Utile anche nei test: `for k, v in prepara_demo().items(): at.session_state[k] = v`.
    """
    accessi, strutture = _demo()
    m, suggerimenti = mapping.proponi_mappatura(accessi)
    par = config.carica_parametri(dict(parametri) if parametri else None)
    segreto = segreto if segreto is not None else privacy.nuovo_segreto()
    tab_strutture = tabella_strutture(strutture)
    ris = pipeline.esegui(accessi, m, par, preset, segreto, tab_strutture)
    firma = firma_mappatura(m)
    return {
        "grezzo": accessi, "nome_file": NOME_DEMO, "demo": True, "mappatura": m, "suggerimenti": suggerimenti,
        "mappatura_confermata": True, "rapporto": ris.rapporto, "risultato": ris, "strutture": tab_strutture,
        "rete": {}, "filtri": dict(FILTRI_VUOTI), "firma_rapporto": firma, "firma_risultato": firma,
    }


def carica_demo(preset: str | None = PRESET_PREDEFINITO) -> Risultato:
    """Carica i dati dimostrativi e li elabora subito (circa 10 secondi). Restituisce il Risultato.

    Usa il segreto della sessione per la pseudonimizzazione e i parametri correnti.
    """
    inizializza()
    valori = prepara_demo(st.session_state["segreto"], preset, parametri())
    reset_dati()
    for chiave, valore in valori.items():
        st.session_state[chiave] = valore
    return valori["risultato"]


# --------------------------------------------------------------------------------------------
# Mappatura e compatibilità
# --------------------------------------------------------------------------------------------

def proponi() -> Mappatura:
    """Proposta automatica della mappatura sul file caricato (pochi decimi di secondo)."""
    g = grezzo()
    if g is None:
        raise ValueError("Nessun file caricato.")
    m, suggerimenti = mapping.proponi_mappatura(g)
    st.session_state["mappatura"] = m
    st.session_state["suggerimenti"] = suggerimenti
    st.session_state["mappatura_confermata"] = False
    st.session_state["versione_mappatura"] = versione_mappatura() + 1
    return m


def imposta_mappatura(m: Mappatura, *, confermata: bool = True, ridisegna: bool = False) -> None:
    """Salva una nuova mappatura. Rapporto e risultato restano, ma risultano "non aggiornati".

    `ridisegna=True` fa ripartire i widget della pagina Mappatura dai nuovi valori (profilo caricato).
    """
    st.session_state["mappatura"] = m
    st.session_state["mappatura_confermata"] = bool(confermata)
    if ridisegna:
        st.session_state["versione_mappatura"] = versione_mappatura() + 1


def valida() -> Rapporto:
    """Calcola il rapporto di compatibilità con la mappatura corrente (alcuni secondi sui file grandi)."""
    g, m = grezzo(), mappatura()
    if g is None or m is None:
        raise ValueError("Serve un file caricato con la sua mappatura.")
    rap = validate.rapporto_compatibilita(g, m, parametri())
    st.session_state["rapporto"] = rap
    st.session_state["firma_rapporto"] = firma_mappatura(m)
    return rap


# --------------------------------------------------------------------------------------------
# Elaborazione
# --------------------------------------------------------------------------------------------

def _imposta_percorso(d: dict, percorso: str, valore: Any) -> None:
    parti = percorso.split(".")
    nodo = d
    for p in parti[:-1]:
        if not isinstance(nodo.get(p), dict):
            nodo[p] = {}
        nodo = nodo[p]
    nodo[parti[-1]] = valore


def unisci_parametri(base: Mapping, sovrascritture: Mapping | None) -> dict:
    """Copia di `base` con le sovrascritture (chiavi annidate o puntate, es. "eta.fasce"): i dizionari si
    uniscono, liste e valori semplici si sostituiscono."""
    out = copy.deepcopy(dict(base))
    for chiave, valore in (sovrascritture or {}).items():
        if isinstance(valore, Mapping) and "." not in str(chiave) and isinstance(out.get(chiave), dict):
            out[chiave] = unisci_parametri(out[chiave], valore)
        else:
            _imposta_percorso(out, str(chiave), copy.deepcopy(valore))
    return out


def elabora(preset: str | None = PRESET_PREDEFINITO, parametri_utente: Mapping | None = None,
            strutture: pd.DataFrame | None = None, pseudonimizza: bool | None = None) -> Risultato:
    """Esegue la pipeline completa sul file caricato e salva il Risultato nella sessione.

    - `preset`: preset CdC (None = nessuna classificazione CdC);
    - `parametri_utente`: sovrascritture dei parametri correnti (es. {"eta.fasce": [0, 15, 65]});
      diventano i nuovi parametri della sessione;
    - `strutture`: tabella delle strutture (codice_struttura, nome, comune_sede, tipo); None = quella salvata;
    - `pseudonimizza`: True/False per attivare o no la pseudonimizzazione dei pazienti; None = parametro.

    Solleva `ptcdc.pipeline.TabellaNonCompatibile` se la tabella non si può elaborare (il rapporto allegato
    all'errore viene salvato nella sessione). Azzera rete e filtri.
    """
    g, m = grezzo(), mappatura()
    if g is None or m is None:
        raise ValueError("Serve un file caricato con la sua mappatura.")
    sovra = dict(parametri_utente or {})
    if pseudonimizza is not None:
        sovra["generale.pseudonimizza_pazienti"] = bool(pseudonimizza)
    par = config.carica_parametri(unisci_parametri(parametri(), sovra))
    if strutture is not None:
        st.session_state["strutture"] = tabella_strutture(strutture)
    tab = st.session_state.get("strutture")
    tab = tabella_strutture(tab) if tab is not None and len(tab) else None
    attiva = bool(config.valore(par, "generale.pseudonimizza_pazienti", True))
    segreto = st.session_state["segreto"] if attiva else None
    try:
        ris = pipeline.esegui(g, m, par, preset, segreto, tab)
    except pipeline.TabellaNonCompatibile as errore:
        if errore.rapporto is not None:
            st.session_state["rapporto"] = errore.rapporto
            st.session_state["firma_rapporto"] = firma_mappatura(m)
        raise
    firma = firma_mappatura(m)
    st.session_state["parametri"] = par
    st.session_state["risultato"] = ris
    st.session_state["rapporto"] = ris.rapporto
    st.session_state["firma_rapporto"] = firma
    st.session_state["firma_risultato"] = firma
    st.session_state["rete"] = {}
    st.session_state["filtri"] = dict(FILTRI_VUOTI)
    st.session_state["versione_dati"] = versione_dati() + 1
    return ris


def strutture_iniziali() -> pd.DataFrame:
    """Tabella delle strutture da proporre nella pagina Elaborazione.

    Ordine di scelta: tabella già salvata nella sessione; per i dati dimostrativi il file delle strutture;
    altrimenti i codici distinti della colonna struttura del file (nome, comune e tipo vuoti);
    senza colonna struttura, una sola riga con il codice predefinito dei parametri.
    """
    salvata = st.session_state.get("strutture")
    if salvata is not None and len(salvata):
        return tabella_strutture(salvata)
    if dati_dimostrativi():
        _, strutture = _demo()
        return tabella_strutture(strutture)
    g, m = grezzo(), mappatura()
    colonna = m.colonna("codice_struttura") if m is not None else None
    if g is not None and colonna and colonna in g.columns:
        codici = g[colonna].dropna().astype("string").str.strip()
        codici = codici[codici != ""].value_counts().index.tolist()
    else:
        codici = [str(config.valore(parametri(), "generale.struttura_predefinita", "PS1"))]
    return tabella_strutture(pd.DataFrame({"codice_struttura": codici}))


# --------------------------------------------------------------------------------------------
# Descrizione delle colonne (solo intestazioni e tipi, mai valori)
# --------------------------------------------------------------------------------------------

_RE_TIPI: tuple[tuple[str, str], ...] = (
    ("data e ora", r"(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})[ T]\d{1,2}[:.]\d{2}(?::\d{2})?(?:\.\d+)?"),
    ("data", r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}"),
    ("ora", r"\d{1,2}[:.]\d{2}(?::\d{2})?"),
    ("numero intero", r"[+-]?\d+"),
    ("numero decimale", r"[+-]?\d+[.,]\d+|[+-]?\d{1,3}(?:\.\d{3})+(?:,\d+)?"),
)


def tipo_colonna(s: pd.Series, campione: int = 2000) -> str:
    """Tipo dedotto di una colonna: data, data e ora, ora, numero intero, numero decimale, codice, testo, vuota.

    Guarda solo un campione dei valori e restituisce solo il nome del tipo.
    """
    valori = s.dropna()
    if valori.empty:
        return "vuota"
    if pd.api.types.is_bool_dtype(valori):
        return "vero/falso"
    if pd.api.types.is_datetime64_any_dtype(valori):
        return "data e ora"
    if pd.api.types.is_integer_dtype(valori):
        return "numero intero"
    if pd.api.types.is_float_dtype(valori):
        v = valori.to_numpy(dtype="float64")
        return "numero intero" if (v == v.round()).all() else "numero decimale"
    if len(valori) > campione:
        valori = valori.sample(campione, random_state=0)
    oggetti = valori.tolist()
    if all(hasattr(x, "year") and hasattr(x, "month") for x in oggetti):
        return "data e ora" if any(getattr(x, "hour", 0) or getattr(x, "minute", 0) for x in oggetti) else "data"
    if all(hasattr(x, "hour") and not hasattr(x, "year") for x in oggetti):
        return "ora"
    testo = pd.Series([str(x).strip() for x in oggetti], dtype="string")
    testo = testo[testo != ""]
    if testo.empty:
        return "vuota"
    for nome, regex in _RE_TIPI:
        if testo.str.fullmatch(regex).fillna(False).mean() >= 0.9:
            if nome == "numero intero" and testo.str.match(r"0\d").fillna(False).any():
                return "codice (con zeri iniziali)"
            return nome
    if testo.str.fullmatch(r"[0-9A-Za-z.\-_/]{1,12}").fillna(False).mean() >= 0.9:
        return "codice"
    return "testo"


def descrivi_colonne(df: pd.DataFrame, m: Mappatura | None = None) -> pd.DataFrame:
    """Una riga per colonna: posizione, colonna, tipo dedotto, quota di celle vuote, campo proposto.

    Solo nomi e conteggi: nessun valore delle righe.
    """
    campi = {str(col): campo for campo, col in ((m.colonne if m else {}) or {}).items() if col}
    righe = []
    for i, col in enumerate(df.columns, start=1):
        s = df[col]
        righe.append({"n": i, "colonna": str(col), "tipo": tipo_colonna(s),
                      "vuoti": float(s.isna().mean()) if len(s) else 0.0,
                      "campo": campi.get(str(col))})
    out = pd.DataFrame(righe, columns=["n", "colonna", "tipo", "vuoti", "campo"])
    return out.astype({"colonna": "string", "tipo": "string", "campo": "string"})


def nome_file_sicuro(testo: str) -> str:
    """Nome di file senza caratteri problematici (per i download)."""
    return re.sub(r"[^0-9A-Za-z._-]+", "_", testo).strip("_") or "file"
