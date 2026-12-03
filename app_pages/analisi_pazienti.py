"""Pazienti e diagnosi: ritorni entro 72 ore, utenti frequenti, capitoli e diagnosi più frequenti.

Solo numeri aggregati: nessun paziente compare a schermo. I conteggi per paziente servono solo a formare le
classi (1 accesso, 2 accessi, ...) e restano in memoria. Calcoli con `ptcdc.kpi` sulla fact filtrata.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st

from app_lib import componenti, filtri, formati, grafici, stato
from ptcdc import config, kpi

PRIMI_N = 20


def _con_articolo(q: float, maiuscola: bool = False) -> str:
    """Quota con l'articolo giusto: "il 72,1%", "l'81,4%", "l'11,0%", "lo 0,4%"."""
    testo = formati.percentuale(q)
    intero = testo.split(",")[0].rstrip("%")
    articolo = "l'" if intero in ("1", "11") or intero.startswith("8") else "lo " if intero == "0" else "il "
    return (articolo.capitalize() if maiuscola else articolo) + testo


def _scheda(titolo: str, sottotitolo: str) -> None:
    """Titolo (una frase che dice cosa mostra il grafico) e riga di spiegazione."""
    st.subheader(titolo, anchor=False)
    st.caption(sottotitolo)


def _classi_frequenza(ids: pd.Series, soglia: int) -> pd.DataFrame:
    """Pazienti e accessi per numero di accessi nel periodo (1, 2, 3, 4, 5-9, 10 e più, più la soglia).

    Restituisce solo righe aggregate: classe, pazienti, accessi, quote e se la classe è "frequente".
    """
    conteggi = np.bincount(pd.factorize(ids.dropna())[0])
    limiti = sorted({1, 2, 3, 4, 5, 10, int(soglia)})
    righe = []
    for i, basso in enumerate(limiti):
        alto = limiti[i + 1] - 1 if i + 1 < len(limiti) else None
        sel = conteggi >= basso if alto is None else (conteggi >= basso) & (conteggi <= alto)
        if alto is None:
            classe = f"{basso} e più"
        elif alto == basso:
            classe = str(basso)
        else:
            classe = f"{basso}–{alto}"
        righe.append({"classe": classe, "pazienti": int(sel.sum()), "accessi": int(conteggi[sel].sum()),
                      "frequente": basso >= soglia})
    out = pd.DataFrame(righe)
    out["quota_pazienti"] = out["pazienti"] / max(int(conteggi.size), 1)
    out["quota_accessi"] = out["accessi"] / max(int(conteggi.sum()), 1)
    return out


componenti.titolo("Pazienti e diagnosi", "Quanti pazienti tornano in PS, quanto pesano gli utenti frequenti e "
                  "quali diagnosi sono più comuni. Solo numeri aggregati.", icona=":material/diagnosis:")

ris = stato.risultato()
if ris is None:
    componenti.stato_vuoto(chiave="pazienti_vuoto")
    st.stop()

fact = filtri.fact_filtrata(ris)
st.caption(f":material/filter_alt: {filtri.descrizione(ris)}")
if fact.empty:
    st.warning("Nessun accesso con i filtri scelti. Allarga il periodo o togli la scelta delle strutture nella "
               "barra laterale.", icon=":material/filter_alt_off:")
    st.stop()

# Avvisi sulle analisi che mancano (una volta sola, in alto), poi le sezioni disponibili
componenti.richiede_moduli(ris, ["pazienti", "diagnosi"])
stati = ris.meta.get("moduli") or {}
ok_pazienti = stati.get("pazienti") != "non disponibile" and bool(fact["id_paziente"].notna().any())
ok_diagnosi = stati.get("diagnosi") != "non disponibile" and bool(fact["diagnosi_capitolo"].notna().any())
if not (ok_pazienti or ok_diagnosi):
    st.info("Senza l'identificativo del paziente e senza la diagnosi questa pagina non ha dati da mostrare. Le "
            "altre analisi restano disponibili.", icon=":material/info:")
    st.stop()

par = ris.parametri
ore = float(config.valore(par, "pazienti.ritorno_entro_ore", 72))
soglia_anno = float(config.valore(par, "pazienti.utente_frequente_accessi_anno", 4))
testo_ore = formati.numero_auto(ore)

# --- ritorni --------------------------------------------------------------------------------------
if ok_pazienti:
    rit = kpi.ritorni(fact, ore=ore)
    freq = kpi.utenti_frequenti(fact, soglia_anno=soglia_anno)
    with st.container(border=True):
        if rit["accessi_con_ritorno"]:
            titolo = (f"{_con_articolo(rit['quota'], True)} degli accessi è seguito da un nuovo accesso entro "
                      f"{testo_ore} ore; {_con_articolo(rit['quota_ritorni_con_ricovero'])} di questi ritorni finisce "
                      "in ricovero")
        else:
            titolo = f"Nessun accesso è seguito da un nuovo accesso entro {testo_ore} ore"
        _scheda(titolo, f"Un ritorno è un nuovo accesso della stessa persona, in qualsiasi struttura, entro {testo_ore} "
                        "ore dalla dimissione precedente. Un ritorno precoce può indicare una dimissione affrettata "
                        "o un bisogno non risolto fuori dall'ospedale.")
        componenti.riga_kpi([
            ("Accessi seguiti da un ritorno", formati.numero(rit["accessi_con_ritorno"]),
             f"Accessi dopo i quali la stessa persona è tornata in PS entro {testo_ore} ore."),
            (f"Ritorni entro {testo_ore} ore", formati.percentuale(rit["quota"]),
             f"Quota sugli {formati.numero(rit['accessi_valutati'])} accessi con paziente e orario di arrivo."),
            ("Pazienti con almeno un ritorno", formati.numero(rit["pazienti_con_ritorno"]),
             "Persone distinte che sono tornate almeno una volta."),
            ("Ritorni con ricovero", formati.percentuale(rit["quota_ritorni_con_ricovero"]),
             f"Quota dei ritorni conclusi con un ricovero ({formati.numero(rit['ritorni_con_ricovero'])})."),
        ])
        note = []
        if not fact["dt_dimissione"].notna().any():
            note.append("Manca l'orario di dimissione: le ore si contano dall'arrivo dell'accesso precedente.")
        if rit["accessi_sovrapposti"]:
            note.append(f"{formati.numero(rit['accessi_sovrapposti'])} accessi iniziano prima della fine del "
                        "precedente (per esempio trasferimenti) e non sono contati come ritorni.")
        for nota in note:
            st.caption(f":material/info: {nota}")

    # --- utenti frequenti -------------------------------------------------------------------------
    with st.container(border=True):
        soglia = int(freq["soglia_periodo"])
        if freq["pazienti"]:
            titolo = (f"{_con_articolo(freq['quota_pazienti'], True)} dei pazienti, gli utenti frequenti, fa "
                      f"{_con_articolo(freq['quota_accessi'])} degli accessi")
        else:
            titolo = f"Nessun paziente arriva a {soglia} accessi nel periodo"
        if soglia_anno.is_integer() and soglia == int(soglia_anno) and 360 <= freq["giorni"] <= 370:
            spiegazione = f"Utente frequente: almeno {soglia} accessi in un anno."
        else:
            spiegazione = (f"Utente frequente: almeno {formati.numero_auto(soglia_anno)} accessi l'anno, cioè almeno "
                           f"{soglia} accessi nei {formati.numero(freq['giorni'])} giorni del periodo.")
        _scheda(titolo, f"{spiegazione} La soglia si cambia nei parametri (pazienti.utente_frequente_accessi_anno).")
        sinistra, destra = st.columns([1, 2], vertical_alignment="center")
        with sinistra:
            st.metric("Utenti frequenti", formati.numero(freq["pazienti"]), border=True,
                      help=f"Persone con almeno {soglia} accessi nel periodo, su "
                           f"{formati.numero(freq['pazienti_totali'])} pazienti.")
            st.metric("Quota dei pazienti", formati.percentuale(freq["quota_pazienti"]), border=True,
                      help="Utenti frequenti sul totale delle persone distinte.")
            st.metric("Quota degli accessi", formati.percentuale(freq["quota_accessi"]), border=True,
                      help=f"Accessi degli utenti frequenti ({formati.numero(freq['accessi'])}) sugli accessi con "
                           "paziente noto.")
        with destra:
            classi = _classi_frequenza(fact["id_paziente"], soglia)
            classi = classi[classi["pazienti"] > 0]
            grafico = pd.DataFrame({
                "Accessi nel periodo": classi["classe"].to_numpy(),
                "Quota dei pazienti": classi["quota_pazienti"].to_numpy(),
                "Quota degli accessi": classi["quota_accessi"].to_numpy(),
            })
            colori = grafici.palette("categorica")
            opzioni = grafici.barre(grafico, "Accessi nel periodo", ["Quota dei pazienti", "Quota degli accessi"],
                                    formato="percentuale", colori=[colori[0], colori[3]])
            # Asse in percentuale: i tooltip usano già il testo formattato, qui si scala solo il valore disegnato
            sorgente = opzioni["dataset"]["source"]
            for colonna in ("Quota dei pazienti", "Quota degli accessi"):
                sorgente[colonna] = sorgente[colonna] * 100
            opzioni["yAxis"]["axisLabel"] = {"formatter": "{value}%"}
            opzioni["xAxis"].update({"name": "Accessi della persona nel periodo", "nameLocation": "middle",
                                     "nameGap": 30})
            frequenti = classi.loc[classi["frequente"], "classe"].tolist()
            if frequenti:
                # Fascia evidenziata sulle classi degli utenti frequenti (categorie come testo)
                opzioni["series"][0]["markArea"] = {
                    "silent": True, "itemStyle": {"color": "rgba(148, 163, 184, 0.15)"},
                    "label": {"show": True, "position": "insideTop", "formatter": "Utenti frequenti"},
                    "data": [[{"xAxis": frequenti[0]}, {"xAxis": frequenti[-1]}]],
                }
            st.caption("Quota dei pazienti e quota degli accessi per numero di accessi della persona nel periodo.")
            grafici.mostra(opzioni, alt=f"Quota dei pazienti e degli accessi per numero di accessi a persona. "
                                        f"{titolo}.", height=320)

# --- diagnosi -------------------------------------------------------------------------------------
if ok_diagnosi:
    totale = float(len(fact))
    sinistra, destra = st.columns(2)
    with sinistra, st.container(border=True, height="stretch"):
        capitoli = kpi.diagnosi_frequenti(fact, n=50, per="capitolo")
        con_capitolo = float(capitoli["accessi"].sum())
        top = capitoli.iloc[0]
        titolo = (f"{_con_articolo(top['quota'], True)} degli accessi ha una diagnosi del capitolo "
                  f"«{top['diagnosi_capitolo']}»")
        _scheda(titolo, "Accessi per capitolo ICD-9-CM della diagnosi principale; tra parentesi la quota su tutti "
                        "gli accessi del periodo.")
        tab = capitoli.rename(columns={"diagnosi_capitolo": "Capitolo", "accessi": "Accessi"})
        grafici.mostra(grafici.barre(tab, "Capitolo", "Accessi", orizzontale=True, etichette=True,
                                     formato=lambda v: f"{formati.numero(v)} ({formati.percentuale(v / totale)})"),
                       alt=f"Accessi per capitolo ICD-9-CM. {titolo}.", height=max(300, 30 * len(tab) + 60))
        senza = totale - con_capitolo
        if senza > 0:
            st.caption(f":material/info: {formati.numero(senza)} accessi ({formati.percentuale(senza / totale)}) non "
                       "hanno una diagnosi valida e non compaiono nel grafico; restano nei totali.")

    with destra, st.container(border=True, height="stretch"):
        diagnosi = kpi.diagnosi_frequenti(fact, n=PRIMI_N, per="codice")
        dim = ris.dimensioni.get("dim_diagnosi")
        puntati: dict[str, str] = {}
        descrizioni: dict[str, str] = {}
        if dim is not None and not dim.empty:
            codici_dim = dim["codice"].astype(str)
            if "codice_puntato" in dim.columns:
                puntati = {c: str(p) for c, p in zip(codici_dim, dim["codice_puntato"], strict=True)
                           if not formati.mancante(p)}
            if "descrizione" in dim.columns:
                descrizioni = {c: str(d) for c, d in zip(codici_dim, dim["descrizione"], strict=True)
                               if not formati.mancante(d) and str(d).strip()}
        codici = diagnosi["diagnosi_principale"].astype(str).tolist()
        vista = pd.DataFrame({"Codice": [puntati.get(c, c) for c in codici]})
        con_descrizione = any(c in descrizioni for c in codici)
        if con_descrizione:
            vista["Descrizione"] = [descrizioni.get(c, formati.MANCANTE) for c in codici]
        vista["Capitolo"] = diagnosi["diagnosi_capitolo"].astype("string").fillna(formati.MANCANTE).to_numpy()
        vista["Accessi"] = diagnosi["accessi"].to_numpy()
        vista["Quota"] = diagnosi["quota"].to_numpy()
        prima = diagnosi.iloc[0]
        nome_prima = descrizioni.get(str(prima["diagnosi_principale"])) or str(prima["diagnosi_capitolo"])
        titolo = (f"Le {len(vista)} diagnosi più frequenti coprono {_con_articolo(diagnosi['quota'].sum())} degli "
                  f"accessi; la prima è {puntati.get(str(prima['diagnosi_principale']), prima['diagnosi_principale'])}"
                  f" ({nome_prima})")
        _scheda(titolo, "Codici ICD-9-CM della diagnosi principale con più accessi."
                + ("" if con_descrizione else " Le descrizioni dei codici non sono disponibili: si può caricare "
                                              "un elenco codice-descrizione nei parametri."))
        testo = formati.tabella(vista, {"Accessi": "intero", "Quota": "percentuale"})
        destra_num = st.column_config.TextColumn
        st.dataframe(
            testo, hide_index=True, key="pazienti_diagnosi",
            alt=f"Tabella delle {len(vista)} diagnosi principali più frequenti. {titolo}.",
            column_config={
                "Codice": st.column_config.TextColumn(pinned=True, width="small"),
                "Accessi": destra_num(alignment="right"),
                "Quota": destra_num(alignment="right", help="Quota su tutti gli accessi del periodo"),
            },
        )

# --- metodo ---------------------------------------------------------------------------------------
componenti.nota_metodo(
    f"- **Ritorno entro {testo_ore} ore**: accesso successivo della stessa persona (in qualsiasi struttura) che "
    f"arriva entro {testo_ore} ore dalla dimissione precedente, o dall'arrivo se la dimissione manca. Gli accessi "
    "vicini alla fine del periodo hanno meno tempo per un ritorno: la quota è un po' sottostimata.\n"
    f"- **Utente frequente**: persona con almeno {formati.numero_auto(soglia_anno)} accessi l'anno; con periodi più "
    "corti o più lunghi di un anno la soglia viene riportata alla durata del periodo (mai sotto 2).\n"
    "- **Diagnosi**: diagnosi principale in ICD-9-CM, raggruppata per capitolo. Le diagnosi mancanti o non valide "
    "non entrano nei grafici ma restano nei totali, che sono il denominatore delle quote.\n"
    "- **Privacy**: la pagina mostra solo conteggi e quote. Gli identificativi dei pazienti sono pseudonimizzati e "
    "non compaiono mai."
)
