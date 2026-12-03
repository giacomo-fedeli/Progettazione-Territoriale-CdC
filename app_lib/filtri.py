"""Filtri globali (periodo e strutture) e fact filtrata.

Uso nelle pagine di analisi:

    from app_lib import componenti, filtri

    ris = componenti.richiede_risultato()
    if ris is None:
        st.stop()
    fact = filtri.fact_filtrata()          # fact del risultato con periodo e strutture scelti
    st.caption(filtri.descrizione())       # "Periodo: 01/01/2025 – 31/12/2025 · tutte le strutture"

I widget stanno nella barra laterale e li disegna `streamlit_app.py` con `filtri_globali()` solo nelle
pagine di analisi e delle Case della Comunità. La scelta resta in `st.session_state["filtri"]`
({"periodo": (inizio, fine) oppure None, "strutture": [codici]}) anche quando si cambia pagina.

Regola: con il periodo completo e nessuna struttura scelta non si filtra niente (restano anche gli accessi
senza data leggibile), così i totali coincidono con quelli dell'elaborazione.
La fact restituita non va modificata sul posto: è quella del risultato (o una sua parte).
"""
from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from app_lib import formati, stato
from ptcdc.pipeline import Risultato


def _filtri() -> dict[str, Any]:
    f = st.session_state.get("filtri")
    if not isinstance(f, dict):
        f = dict(stato.FILTRI_VUOTI)
        st.session_state["filtri"] = f
    return f


def _come_data(x: Any) -> date | None:
    if x is None or formati.mancante(x):
        return None
    try:
        return pd.Timestamp(x).date()
    except (TypeError, ValueError):
        return None


def periodo_dati(risultato: Risultato | None = None) -> tuple[date, date] | None:
    """Primo e ultimo giorno con accessi nel risultato (None se non ci sono date)."""
    ris = risultato if risultato is not None else stato.risultato()
    if ris is None:
        return None
    p = ris.meta.get("periodo") if isinstance(ris.meta, dict) else None
    if p and len(p) == 2 and _come_data(p[0]) and _come_data(p[1]):
        return _come_data(p[0]), _come_data(p[1])
    d = ris.fact["data_arrivo"].dropna() if "data_arrivo" in ris.fact.columns else pd.Series(dtype="datetime64[us]")
    if d.empty:
        return None
    return d.min().date(), d.max().date()


def nomi_strutture(risultato: Risultato | None = None) -> dict[str, str]:
    """Codice struttura -> nome da mostrare (il nome della tabella delle strutture, altrimenti il codice)."""
    ris = risultato if risultato is not None else stato.risultato()
    if ris is None:
        return {}
    dim = ris.dimensioni.get("dim_struttura")
    if dim is None or dim.empty:
        codici = ris.fact["codice_struttura"].dropna().unique().tolist() if "codice_struttura" in ris.fact else []
        return {str(c): str(c) for c in codici}
    out: dict[str, str] = {}
    for codice, nome in zip(dim["codice_struttura"].tolist(), dim["nome"].tolist(), strict=True):
        if formati.mancante(codice):
            continue
        out[str(codice)] = str(nome) if not formati.mancante(nome) and str(nome) != str(codice) else str(codice)
    return out


def etichetta_struttura(codice: Any, nomi: dict[str, str] | None = None) -> str:
    """Testo per una struttura: "Nome (codice)" se c'è un nome, altrimenti il codice."""
    nomi = nomi if nomi is not None else nomi_strutture()
    c = str(codice)
    nome = nomi.get(c, c)
    return c if nome == c else f"{nome} ({c})"


def filtri_globali() -> dict[str, Any]:
    """Disegna i filtri (periodo, strutture) nel contenitore corrente e salva la scelta nella sessione.

    Da chiamare dentro `with st.sidebar:`. Senza risultato non disegna niente. Restituisce i filtri.
    """
    ris = stato.risultato()
    f = _filtri()
    if ris is None:
        return f
    v = stato.versione_dati()
    st.markdown("**Filtri**")
    limiti = periodo_dati(ris)
    if limiti is not None:
        inizio, fine = limiti
        chiave = f"filtro_periodo_{v}"
        attuale = st.session_state.get(chiave)
        if attuale is not None and not all(inizio <= d <= fine for d in attuale if isinstance(d, date)):
            del st.session_state[chiave]            # valore rimasto da dati precedenti
        scelta = st.date_input("Periodo", value=(inizio, fine), min_value=inizio, max_value=fine,
                               format="DD/MM/YYYY", key=chiave, persist_state="session",
                               help="Primo e ultimo giorno di arrivo da considerare.")
        date_scelte = [d for d in (scelta if isinstance(scelta, (tuple, list)) else [scelta]) if d is not None]
        if len(date_scelte) == 2 and (date_scelte[0], date_scelte[1]) != (inizio, fine):
            f["periodo"] = (min(date_scelte), max(date_scelte))
        else:
            f["periodo"] = None                     # periodo completo (o scelta a metà): nessun filtro
    nomi = nomi_strutture(ris)
    if len(nomi) > 1:
        scelte = st.multiselect("Strutture", list(nomi), format_func=lambda c: etichetta_struttura(c, nomi),
                                key=f"filtro_strutture_{v}", persist_state="session",
                                placeholder="Tutte le strutture",
                                help="Lasciare vuoto per considerare tutte le strutture.")
        f["strutture"] = [str(c) for c in scelte]
    else:
        f["strutture"] = []
    st.session_state["filtri"] = f
    return f


def filtri_attivi() -> bool:
    """Vero se periodo o strutture restringono i dati."""
    f = _filtri()
    return bool(f.get("periodo")) or bool(f.get("strutture"))


def fact_filtrata(risultato: Risultato | None = None) -> pd.DataFrame:
    """Fact del risultato con i filtri globali applicati (calcolo veloce, non in cache).

    Senza filtri attivi restituisce la fact del risultato così com'è. Fact vuota se non c'è un risultato.
    """
    ris = risultato if risultato is not None else stato.risultato()
    if ris is None:
        from ptcdc.contract import fact_vuota

        return fact_vuota()
    fact = ris.fact
    f = _filtri()
    maschera = np.ones(len(fact), dtype=bool)
    periodo = f.get("periodo")
    if periodo:
        inizio, fine = pd.Timestamp(periodo[0]), pd.Timestamp(periodo[1])
        d = fact["data_arrivo"]
        maschera &= ((d >= inizio) & (d <= fine)).fillna(False).to_numpy(dtype=bool)
    strutture = f.get("strutture") or []
    if strutture:
        maschera &= fact["codice_struttura"].isin(list(strutture)).fillna(False).to_numpy(dtype=bool)
    if maschera.all():
        return fact
    return fact.loc[maschera]


def descrizione(risultato: Risultato | None = None) -> str:
    """Frase breve sui filtri in uso, da mettere sotto i titoli: "Periodo: … · tutte le strutture"."""
    f = _filtri()
    ris = risultato if risultato is not None else stato.risultato()
    periodo = f.get("periodo") or periodo_dati(ris)
    testo = f"Periodo: {formati.periodo(periodo)}" if periodo else "Periodo: tutti i dati"
    strutture = f.get("strutture") or []
    if strutture:
        nomi = nomi_strutture(ris)
        testo += " · " + formati.elenco(etichetta_struttura(c, nomi) for c in strutture)
    else:
        testo += " · tutte le strutture"
    return testo
