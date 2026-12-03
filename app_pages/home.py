"""Home: a cosa serve lo strumento, i quattro passi, la privacy e lo stato dei dati."""
import streamlit as st

from app_lib import componenti, formati, stato

componenti.titolo(
    "Progettazione territoriale delle Case della Comunità",
    "Dagli accessi di Pronto Soccorso alla domanda potenziale, alla rete delle sedi e al personale.",
)

st.markdown(
    "Lo strumento legge la tabella degli **accessi in Pronto Soccorso** (una riga per accesso), controlla se "
    "è completa, la pulisce e calcola gli indicatori utili a chi programma l'assistenza sul territorio: "
    "volumi, attese, permanenza, provenienza dei pazienti e, soprattutto, quanti accessi potrebbero essere "
    "gestiti da una **Casa della Comunità** (DM 77/2022), dove collocare le sedi e quanto personale serve."
)

st.subheader("Come funziona")
PASSI = [
    ("upload_file", "1. Carica", "Il file degli accessi: CSV, Excel o Parquet. Anche con nomi di colonne diversi.",
     componenti.PAGINA_CARICA, "Carica i dati"),
    ("account_tree", "2. Controlla", "Lo strumento riconosce le colonne e dice cosa manca e quali analisi si "
     "possono fare.", componenti.PAGINA_MAPPATURA, "Vai alla mappatura"),
    ("play_circle", "3. Elabora", "Pulizia, codifiche, modello a stella e classificazione CdC in pochi secondi.",
     componenti.PAGINA_ELABORAZIONE, "Vai all'elaborazione"),
    ("dashboard", "4. Esplora ed esporta", "Analisi, domanda CdC, rete delle sedi, code ed esportazione per "
     "Power BI.", componenti.PAGINA_PANORAMICA, "Vai alle analisi"),
]
with st.grid(4, min_column_width=220, gap="small"):
    for icona, titolo, testo, pagina, link in PASSI:
        with st.container(border=True, height="stretch"):
            st.markdown(f":material/{icona}: **{titolo}**")
            st.caption(testo)
            st.space("stretch")
            st.page_link(pagina, label=link, icon=":material/arrow_forward:")

st.subheader("I tuoi dati")
r = stato.riepilogo()
if r["caricato"]:
    componenti.riga_kpi([
        ("File", r["nome"], "Nome del file caricato"),
        ("Accessi", formati.numero(r["righe"]), "Righe della tabella (una per accesso)"),
        ("Periodo", formati.periodo(r["periodo"]) if r["periodo"] else formati.MANCANTE,
         "Primo e ultimo giorno di arrivo"),
        ("Compatibilità", (r["verdetto"] or "da controllare").capitalize(),
         "Verdetto del controllo di compatibilità"),
    ])
    if r["elaborato"]:
        st.success("I dati sono elaborati: puoi aprire le pagine di analisi e delle Case della Comunità.",
                   icon=":material/task_alt:")
        with st.container(horizontal=True):
            st.page_link(componenti.PAGINA_PANORAMICA, label="Panoramica", icon=":material/dashboard:")
            st.page_link("app_pages/cdc_domanda.py", label="Domanda potenziale CdC", icon=":material/home_health:")
    else:
        st.info("Il file è caricato ma non ancora elaborato.", icon=":material/pending:")
        st.page_link(componenti.PAGINA_ELABORAZIONE, label="Vai all'elaborazione", icon=":material/play_circle:")
else:
    st.markdown("Nessun file caricato. Puoi provare subito lo strumento con i **dati dimostrativi**: circa "
                "90.000 accessi sintetici di un anno in tre strutture, creati da un generatore (nessun paziente "
                "reale).")
    with st.container(horizontal=True, vertical_alignment="center"):
        componenti.pulsante_demo("home", "Prova con i dati dimostrativi", primario=True)
        st.page_link(componenti.PAGINA_CARICA, label="Carica un file", icon=":material/upload_file:")

st.subheader("Privacy")
testo_privacy = (
    "- I dati caricati restano nella memoria di questa sessione: non vengono salvati su disco né inviati ad "
    "altri servizi, e spariscono quando chiudi la scheda.\n"
    "- Gli identificativi dei pazienti vengono **pseudonimizzati** con una chiave casuale diversa per ogni "
    "sessione.\n"
    "- A schermo compaiono solo **numeri aggregati**: mai le righe dei singoli accessi.\n"
    "- Nelle esportazioni «pubblicabili» i conteggi piccoli vengono oscurati."
)
if stato.modalita_demo():
    st.warning(testo_privacy + "\n- Questa è la **demo online**: usa solo dati sintetici, mai dati reali di "
               "pazienti. Per i dati reali installa lo strumento sul tuo computer.",
               title="Demo online", icon=":material/public:")
else:
    st.info(testo_privacy, title="Dati personali", icon=":material/privacy_tip:")
st.page_link("app_pages/info_privacy.py", label="Leggi di più sulla privacy", icon=":material/arrow_forward:")
