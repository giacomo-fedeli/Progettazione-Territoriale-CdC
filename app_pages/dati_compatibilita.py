"""Compatibilità: punteggio, verdetto, stato dei campi, controlli logici e analisi abilitate."""
import pandas as pd
import streamlit as st

from app_lib import componenti, formati, stato
from ptcdc import schema, validate

componenti.titolo(
    "Compatibilità della tabella",
    "Quanto la tabella è completa e coerente, e quali analisi si possono fare. Contiene solo conteggi.",
)

if stato.grezzo() is None or stato.mappatura() is None:
    componenti.stato_vuoto("Per il controllo di compatibilità serve un file caricato.", titolo="Nessun file caricato",
                           chiave="compatibilita_vuoto")
    st.stop()


def _controlla() -> None:
    with st.status("Controllo la compatibilità…", expanded=False) as s:
        rap = stato.valida()
        s.update(label=f"Controllo completato: {rap.verdetto}", state="complete")


rap = stato.rapporto()
if rap is None:
    st.info("Il controllo non è ancora stato fatto con questa tabella.", icon=":material/info:")
    if st.button("Controlla la compatibilità", type="primary", icon=":material/fact_check:",
                 key="compatibilita_controlla"):
        _controlla()
        st.rerun()
    st.stop()
if not stato.rapporto_aggiornato():
    st.warning("La mappatura è cambiata dopo l'ultimo controllo: i risultati qui sotto si riferiscono alla "
               "mappatura precedente.", title="Controllo da aggiornare", icon=":material/sync:")
    if st.button("Aggiorna il controllo", type="primary", icon=":material/sync:", key="compatibilita_aggiorna"):
        _controlla()
        st.rerun()

# --- verdetto -------------------------------------------------------------------------------------
SPIEGAZIONI = {
    validate.COMPATIBILE: "La tabella ha tutto quello che serve: tutte le analisi sono possibili.",
    validate.CON_LIMITI: "La tabella si può elaborare, ma alcune analisi mancano o sono parziali (vedi sotto).",
    validate.NON_COMPATIBILE: "Manca la data di arrivo leggibile: la tabella non si può elaborare. Controlla la "
                              "mappatura e il formato delle date.",
}
avviso = {validate.COMPATIBILE: st.success, validate.CON_LIMITI: st.warning}.get(rap.verdetto, st.error)
avviso(SPIEGAZIONI.get(rap.verdetto, ""), title=rap.verdetto.capitalize(), icon=componenti.ICONE_STATO.get(rap.verdetto))

moduli = rap.tabella_moduli()
attivi = int((moduli["stato"] == "attivo").sum()) if not moduli.empty else 0
componenti.riga_kpi([
    ("Punteggio", f"{rap.punteggio}/100", "Completezza dei campi obbligatori (40), dei consigliati (35) e qualità "
     "dei valori (25)"),
    ("Righe", formati.numero(rap.righe), "Accessi nella tabella"),
    ("Periodo", formati.periodo(rap.periodo) if rap.periodo else formati.MANCANTE, "Primo e ultimo giorno di arrivo"),
    ("Analisi attive", f"{attivi} su {len(moduli)}", "Analisi con tutti i campi necessari"),
])

schede = st.tabs(["Analisi abilitate", "Campi", "Controlli logici"])

# --- moduli ---------------------------------------------------------------------------------------
with schede[0]:
    st.caption("Un'analisi è **attiva** con tutti i campi necessari, **parziale** se mancano campi consigliati, "
               "**non disponibile** se manca un campo richiesto.")
    tab = pd.DataFrame({
        "Analisi": moduli["etichetta"],
        "Stato": componenti.come_badge(moduli["stato"]),
        "Motivo": moduli["motivo"].str.replace("manca: ", "manca ", regex=False),
    })
    st.dataframe(tab, hide_index=True, alt="Analisi abilitate dalla tabella con stato e motivo",
                 column_config={"Stato": componenti.colonna_stato("Stato", list(validate.STATI_MODULO)),
                                "Motivo": st.column_config.TextColumn(width="large")})

# --- campi ----------------------------------------------------------------------------------------
with schede[1]:
    st.caption("**Valori validi**: quota dei valori leggibili e previsti; **vuoti**: celle vuote. "
               "Nei file grandi le quote sono stimate su un campione.")
    campi = rap.tabella_campi()
    etichette = {c.nome: c.etichetta for c in schema.CAMPI}
    mostra_assenti = st.toggle("Mostra anche i campi assenti", value=False, key="compatibilita_assenti")
    if not mostra_assenti:
        campi = campi[campi["stato"] != "assente"]
    tab = pd.DataFrame({
        "Campo": campi["campo"].map(etichette).fillna(campi["campo"]),
        "Livello": campi["livello"],
        "Colonna": campi["colonna"].fillna("—"),
        "Stato": componenti.come_badge(campi["stato"]),
        "Valori validi": [formati.percentuale(x) for x in campi["quota_valida"]],
        "Vuoti": [formati.percentuale(x) for x in campi["quota_vuoti"]],
        "Note": ["; ".join(str(n) for n in (note or [])) for note in campi["note"]],
    })
    st.dataframe(tab, hide_index=True, alt="Stato dei campi della tabella",
                 column_config={"Stato": componenti.colonna_stato("Stato", list(validate.STATI_CAMPO)),
                                "Valori validi": st.column_config.TextColumn(alignment="right"),
                                "Vuoti": st.column_config.TextColumn(alignment="right"),
                                "Note": st.column_config.TextColumn(width="large")})

# --- controlli ------------------------------------------------------------------------------------
with schede[2]:
    st.caption("Controlli di coerenza sulle righe: le anomalie non vengono cancellate, diventano segnalazioni "
               "(flag) nell'elaborazione. **Conteggio** = righe interessate.")
    controlli = rap.tabella_controlli()
    if controlli.empty:
        st.info("Nessun controllo disponibile.", icon=":material/info:")
    else:
        solo_problemi = st.toggle("Solo i controlli con segnalazioni", value=False, key="compatibilita_problemi")
        if solo_problemi:
            controlli = controlli[controlli["esito"] == validate.ESITO_ATTENZIONE]
        tab = pd.DataFrame({
            "Controllo": controlli["controllo"],
            "Esito": componenti.come_badge(controlli["esito"]),
            "Conteggio": [formati.numero(x) for x in controlli["conteggio"]],
            "Dettaglio": controlli["dettaglio"].fillna(""),
        })
        st.dataframe(tab, hide_index=True, alt="Controlli logici con il numero di righe interessate",
                     column_config={"Esito": componenti.colonna_stato("Esito", ["ok", "attenzione", "non valutabile"]),
                                    "Conteggio": st.column_config.TextColumn(alignment="right"),
                                    "Dettaglio": st.column_config.TextColumn(width="large")})

if rap.verdetto == validate.NON_COMPATIBILE:
    st.page_link(componenti.PAGINA_MAPPATURA, label="Torna alla mappatura", icon=":material/arrow_back:")
else:
    st.page_link(componenti.PAGINA_ELABORAZIONE, label="Prossimo passo: elabora i dati",
                 icon=":material/arrow_forward:")
