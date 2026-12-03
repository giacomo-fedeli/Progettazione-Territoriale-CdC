"""Panoramica: indicatori principali, andamento giornaliero e mensile, triage ed esiti.

Solo dati aggregati: la fact filtrata entra nelle funzioni di `ptcdc.kpi` e a schermo arrivano conteggi,
quote e tempi. Ogni grafico ha un titolo che dice cosa si vede (calcolato dai dati) e un testo `alt`.
"""
from __future__ import annotations

import streamlit as st

from app_lib import componenti, filtri, formati, grafici, stato
from ptcdc import kpi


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


componenti.titolo("Panoramica", "Indicatori principali del periodo, andamento degli accessi, triage ed esiti.",
                  icona=":material/dashboard:")

ris = stato.risultato()
if ris is None:
    componenti.stato_vuoto(chiave="panoramica_vuoto")
    st.stop()

fact = filtri.fact_filtrata(ris)
st.caption(f":material/filter_alt: {filtri.descrizione(ris)}")
if fact.empty:
    st.warning("Nessun accesso con i filtri scelti. Allarga il periodo o togli la scelta delle strutture nella "
               "barra laterale.", icon=":material/filter_alt_off:")
    st.stop()

par = ris.parametri
variante = ris.meta.get("triage_sistema")
p = kpi.panoramica(fact, par)

# --- indicatori principali ------------------------------------------------------------------------
manca = "Dato non presente nella tabella."
componenti.riga_kpi([
    ("Accessi", formati.numero(p["accessi"]),
     f"Accessi in Pronto Soccorso nel periodo scelto ({formati.numero(p['giorni'])} giorni)."),
    ("Accessi al giorno", formati.numero(p["accessi_giorno"], 1),
     "Media degli accessi per giorno di calendario, festivi compresi."),
    ("Pazienti", formati.numero(p["pazienti"]),
     manca if formati.mancante(p["pazienti"]) else
     f"Persone distinte. In media {formati.numero(p['accessi_per_paziente'], 2)} accessi a persona."),
    ("Attesa mediana", formati.minuti(p["attesa_mediana"]),
     manca if formati.mancante(p["attesa_mediana"]) else
     "Tempo dall'arrivo alla presa in carico: metà dei pazienti aspetta meno di così."),
    ("Permanenza mediana", formati.minuti(p["permanenza_mediana"]),
     manca if formati.mancante(p["permanenza_mediana"]) else
     "Tempo dall'arrivo alla dimissione: metà dei pazienti resta in PS meno di così."),
    ("Ricoveri", formati.percentuale(p["quota_ricoveri"]),
     manca if formati.mancante(p["quota_ricoveri"]) else
     "Quota di accessi conclusi con un ricovero, sugli accessi con esito indicato."),
    ("Codici minori", formati.percentuale(p["quota_codici_minori_ingresso"]),
     manca if formati.mancante(p["quota_codici_minori_ingresso"]) else
     "Quota di accessi con triage verde o bianco all'ingresso (livelli 4 e 5)."),
    ("Valore delle prestazioni", formati.euro(p["valore_totale"]),
     manca if formati.mancante(p["valore_totale"]) else
     f"Somma del valore delle prestazioni erogate. In media {formati.euro(p['valore_medio'])} per accesso."),
])

# --- andamento giornaliero e mensile --------------------------------------------------------------
giornaliera = kpi.serie_giornaliera(fact)
mensile = kpi.serie_mensile(fact)

sinistra, destra = st.columns([3, 2])
with sinistra, st.container(border=True, height="stretch"):
    if giornaliera.empty:
        st.info("Nessuna data di arrivo leggibile nel periodo scelto.", icon=":material/info:")
    else:
        picco = giornaliera.loc[giornaliera["accessi"].idxmax()]
        titolo = (f"In media {formati.numero(p['accessi_giorno'])} accessi al giorno; il picco il "
                  f"{formati.data(picco['data'])} con {formati.numero(picco['accessi'])}")
        _scheda(titolo, "Accessi per giorno e media mobile degli ultimi 7 giorni. Trascina la barra sotto il "
                        "grafico per ingrandire un periodo.")
        tab = giornaliera.rename(columns={"data": "Giorno", "accessi": "Accessi",
                                          "media_mobile_7": "Media mobile 7 giorni"})
        opzioni = grafici.linee(tab, "Giorno", ["Accessi", "Media mobile 7 giorni"],
                                tratteggiate=["Media mobile 7 giorni"], formato="numero")
        grafici.mostra(opzioni, alt=f"Accessi per giorno con media mobile a 7 giorni. {titolo}.")

with destra, st.container(border=True, height="stretch"):
    if mensile.empty:
        st.info("Nessun mese con accessi nel periodo scelto.", icon=":material/info:")
    else:
        mensile["Mese"] = [formati.mese_anno(m) for m in mensile["anno_mese"]]
        mensile = mensile.rename(columns={"accessi_giorno": "Accessi al giorno"})
        if len(mensile) == 1:
            titolo = (f"Un solo mese nel periodo: {formati.numero(mensile['Accessi al giorno'].iloc[0], 1)} "
                      "accessi al giorno")
        else:
            top = mensile.loc[mensile["Accessi al giorno"].idxmax()]
            scarto = top["Accessi al giorno"] / p["accessi_giorno"] - 1 if p["accessi_giorno"] else float("nan")
            titolo = (f"Il mese più intenso è {formati.mese_anno(top['anno_mese'], lungo=True)}: "
                      f"{formati.numero(top['Accessi al giorno'], 1)} accessi al giorno, "
                      f"{formati.percentuale(scarto, 0)} sopra la media")
        _scheda(titolo, "Media degli accessi al giorno in ogni mese, per confrontare mesi di lunghezza diversa.")
        grafici.mostra(grafici.barre(mensile, "Mese", "Accessi al giorno", formato="decimale"),
                       alt=f"Accessi medi al giorno per mese. {titolo}.")

# --- triage ed esiti ------------------------------------------------------------------------------
sinistra, destra = st.columns(2)
with sinistra, st.container(border=True, height="stretch"):
    if componenti.richiede_moduli(ris, ["triage"]):
        triage = kpi.per_triage(fact)
        etichette = grafici.etichette_triage(variante)
        triage["Triage"] = ["Non indicato" if formati.mancante(c) else etichette.get(str(c), str(c))
                            for c in triage["codice"]]
        triage = triage.rename(columns={"accessi": "Accessi"})
        totale = float(triage["Accessi"].sum())
        top = triage.loc[triage["Accessi"].idxmax()]
        if top["Triage"] == "Non indicato":
            titolo = f"{_con_articolo(top['quota'], True)} degli accessi non ha il codice di triage"
        else:
            titolo = f"{_con_articolo(top['quota'], True)} degli accessi arriva con codice {top['Triage'].lower()}"
        _scheda(titolo, "Accessi per codice di triage all'ingresso, con i colori del triage.")
        opzioni = grafici.barre(
            triage, "Triage", "Accessi", colori=grafici.colori_triage(variante, per="etichetta"), etichette=True,
            formato=lambda v: f"{formati.numero(v)} ({formati.percentuale(v / totale if totale else None)})")
        grafici.mostra(opzioni, alt=f"Accessi per codice di triage. {titolo}.")

with destra, st.container(border=True, height="stretch"):
    if componenti.richiede_moduli(ris, ["esiti"]):
        esiti = kpi.per_esito(fact)
        gruppi = (esiti.assign(Esito=esiti["esito_gruppo"].fillna("Non indicato"))
                  .groupby("Esito", dropna=False)["accessi"].sum().sort_values(ascending=False)
                  .rename("Accessi").reset_index())
        totale = float(gruppi["Accessi"].sum())
        top = gruppi.iloc[0]
        titolo = f"{_con_articolo(top['Accessi'] / totale, True)} degli accessi si chiude con esito «{top['Esito']}»"
        if top["Esito"] != kpi.GRUPPO_RICOVERO and not formati.mancante(p["quota_ricoveri"]):
            titolo += f"; i ricoveri sono {_con_articolo(p['quota_ricoveri'])}"
        _scheda(titolo, "Accessi per gruppo di esito (domicilio, ricovero, trasferimento, abbandono, …).")
        opzioni = grafici.barre(
            gruppi, "Esito", "Accessi", orizzontale=True, etichette=True,
            formato=lambda v: f"{formati.numero(v)} ({formati.percentuale(v / totale if totale else None)})")
        grafici.mostra(opzioni, alt=f"Accessi per gruppo di esito. {titolo}.")

# --- note -----------------------------------------------------------------------------------------
componenti.nota_metodo(
    "- **Accessi al giorno**: accessi divisi per i giorni di calendario del periodo (anche quelli senza accessi).\n"
    "- **Attesa** e **permanenza**: si usa la **mediana** (il valore centrale), meno sensibile della media ai "
    "pochi casi molto lunghi. I tempi mancanti o negativi non entrano nel calcolo.\n"
    "- **Quote** (ricoveri, codici minori): il denominatore conta solo gli accessi con il dato indicato.\n"
    "- **Codici minori**: triage verde o bianco (livelli 4 e 5).\n"
    "- **Media mobile 7 giorni**: media degli accessi del giorno e dei sei precedenti; toglie l'effetto del "
    "giorno della settimana."
)
if ris.meta.get("flag"):
    st.caption(":material/info: Nessuna riga è stata tolta: le anomalie (per esempio tempi mancanti) restano nei "
               "totali e sono contate nella pagina Elaborazione.")

