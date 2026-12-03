"""Privacy: cosa succede ai dati, demo online e uso locale, pseudonimizzazione, aggregati, celle piccole.

La pagina si legge anche senza dati. Mostra lo stato della sessione (dati caricati, pseudonimizzazione,
soglia k) e offre un pulsante per dimenticare i dati: azzera file e risultati (`stato.reset_dati`), toglie i
file di esportazione già preparati e crea una nuova chiave di pseudonimizzazione.
"""
import streamlit as st

from app_lib import componenti, formati, stato
from ptcdc import config, export, privacy

PAGINA_ESPORTA = "app_pages/esporta.py"
PAGINA_PARAMETRI = "app_pages/info_parametri.py"
PAGINA_ELABORAZIONE = componenti.PAGINA_ELABORAZIONE
MESSAGGIO = "privacy_messaggio"


def _dimentica() -> None:
    """Dimentica file e risultati della sessione e cambia la chiave di pseudonimizzazione."""
    stato.reset_dati()
    for chiave in [k for k in st.session_state if str(k).startswith("esporta_file") or k == "esporta_anteprima"]:
        del st.session_state[chiave]
    st.session_state["segreto"] = privacy.nuovo_segreto()
    st.session_state[MESSAGGIO] = True


componenti.titolo(
    "Privacy",
    "Cosa succede ai dati che carichi, come vengono protetti i pazienti e come usare lo strumento con dati reali.",
)

par = stato.parametri()
ris = stato.risultato()
k = max(int(config.valore(par, "generale.k_min_celle", export.K_PREDEFINITO)), 0)

if st.session_state.pop(MESSAGGIO, False):
    st.success("I dati di questa sessione sono stati dimenticati e la chiave di pseudonimizzazione è nuova.",
               icon=":material/check_circle:")

if stato.modalita_demo():
    st.error("Questa è la demo online: gira su un servizio di hosting pubblico, fuori dalla rete del tuo ente e "
             "anche fuori dall'Unione europea. Carica solo dati sintetici, mai dati reali di pazienti.",
             title="Demo online: solo dati sintetici", icon=":material/public:")
elif stato.dati_dimostrativi():
    st.info("Stai usando i dati dimostrativi: sono sintetici, nessun paziente reale.", icon=":material/science:")

# --------------------------------------------------------------------------------------------
# In breve
# --------------------------------------------------------------------------------------------

st.subheader("In breve")
SCHEDE = (
    (":material/memory:", "Solo in memoria",
     "Il file resta nella memoria della tua sessione. Non viene salvato su disco né inviato ad altri servizi."),
    (":material/fingerprint:", "Pazienti pseudonimizzati",
     "Gli identificativi dei pazienti diventano codici calcolati con una chiave segreta della sessione."),
    (":material/table_chart:", "A schermo solo aggregati",
     "Conteggi, quote, mediane e tassi: mai le righe dei singoli accessi o pazienti."),
    (":material/shield:", "Celle piccole protette",
     f"Nell'esportazione pubblicabile i conteggi sotto {formati.numero(k)} vengono oscurati."),
)
griglia = st.grid(4, min_column_width=220, gap="small")
for icona, titolo, testo in SCHEDE:
    with griglia.container(border=True, height="stretch"):
        st.markdown(f"{icona} **{titolo}**")
        st.caption(testo)

# --------------------------------------------------------------------------------------------
# Stato della sessione
# --------------------------------------------------------------------------------------------

st.subheader("Questa sessione")
riepilogo = stato.riepilogo()
if not riepilogo["caricato"]:
    dati = "Nessun file caricato"
elif riepilogo["demo"]:
    dati = f"{riepilogo['nome']} (sintetici)"
else:
    dati = f"{riepilogo['nome']} · {formati.numero(riepilogo['righe'])} righe"

pseudo_parametro = bool(config.valore(par, "generale.pseudonimizza_pazienti", True))
if ris is not None:
    colonna_id = ris.mappatura.colonna("id_paziente") if ris.mappatura is not None else None
    if ris.meta.get("pseudonimizzato"):
        pseudo = ":green-badge[Attiva] nei dati elaborati (HMAC-SHA256)"
    elif not colonna_id:
        pseudo = ":gray-badge[Non serve] il file non ha l'identificativo del paziente"
    else:
        pseudo = ":orange-badge[Non attiva] gli identificativi sono quelli del file"
else:
    pseudo = (":green-badge[Prevista] alla prossima elaborazione" if pseudo_parametro
              else ":orange-badge[Spenta] nei parametri")

st.table(
    {
        ":material/dataset: Dati caricati": dati,
        ":material/fingerprint: Pseudonimizzazione": pseudo,
        ":material/key: Chiave di sessione": "Creata all'apertura della sessione, mai mostrata né salvata",
        ":material/shield: Soglia per le celle piccole": f"k = {formati.numero(k)} (parametro `generale.k_min_celle`)",
        ":material/public: Modalità": ("Demo online: solo dati sintetici" if stato.modalita_demo()
                                       else "Installazione sul computer o sul server dell'ente"),
    },
    border="horizontal", width="content", alt="Stato della privacy in questa sessione",
)

with st.container(horizontal=True, vertical_alignment="center"):
    with st.popover("Dimentica i dati di questa sessione", icon=":material/delete_forever:",
                    disabled=not stato.ha_dati(), key="privacy_popover",
                    help="Toglie dalla memoria file, mappatura, risultati ed esportazioni preparate."):
        st.markdown("Il file caricato, la mappatura, i risultati, la rete delle sedi e i file di esportazione già "
                    "preparati vengono tolti dalla memoria. Anche la chiave di pseudonimizzazione cambia. "
                    "I parametri restano.")
        st.button("Sì, dimentica i dati", type="primary", icon=":material/delete_forever:", key="privacy_dimentica",
                  on_click=_dimentica)
    if not stato.ha_dati():
        st.caption("Nessun dato da dimenticare.")

# --------------------------------------------------------------------------------------------
# Cosa succede ai dati
# --------------------------------------------------------------------------------------------

st.subheader("Cosa succede ai dati che carichi")
st.markdown(
    "- Il file viene letto nella **memoria** del programma che fa girare l'app, solo per la tua sessione (la "
    "scheda del browser). Non viene scritto su disco, in una base di dati o nei registri del server, e non viene "
    "inviato ad altri servizi.\n"
    "- Tutto quello che deriva dal file (mappatura, controlli, risultati, rete delle sedi, esportazioni) resta "
    "nella stessa sessione. Quando chiudi la scheda la sessione finisce e la memoria viene liberata; con il "
    "pulsante qui sopra puoi farlo subito.\n"
    "- Solo i dati dimostrativi (sintetici, uguali per tutti) e i dati di riferimento pubblici (comuni, "
    "popolazione) restano in una memoria condivisa, per caricarli più in fretta.\n"
    "- L'app non raccoglie statistiche d'uso, non scarica mappe di sfondo e non usa font o servizi esterni.\n"
    "- I file che scarichi (esportazioni, profili di mappatura, parametri) li conservi tu: da quel momento "
    "la loro custodia è una tua responsabilità."
)

st.subheader("Demo online e dati reali")
col_demo, col_reali = st.columns(2, border=True)
with col_demo:
    st.markdown(":material/public: **Demo online**")
    st.markdown(
        "Serve a provare lo strumento con i **dati dimostrativi** o con altri dati sintetici. Gira su un servizio "
        "di hosting pubblico, fuori dalla rete dell'ente e anche fuori dall'Unione europea: **non caricare dati "
        "reali**. In questa modalità la pagina Carica chiede di confermare che il file non contiene dati "
        "personali."
    )
with col_reali:
    st.markdown(":material/computer: **Con dati reali**")
    st.markdown(
        "Installa lo strumento **sul tuo computer o su un server dell'ente**: i dati non escono dalla rete "
        "dell'ente. In alternativa, quando sarà disponibile, usa la **versione che gira nel browser**: i calcoli "
        "avvengono sul tuo computer e il file non viene inviato a nessun server."
    )

st.markdown("**Installare e avviare lo strumento sul proprio computer** (serve Python 3.11 o successivo). "
            "Dalla cartella del progetto scaricata dal repository:")
st.code(
    "python -m venv .venv\n"
    ".venv\\Scripts\\activate            # Windows\n"
    "source .venv/bin/activate         # macOS e Linux\n"
    "pip install -e \".[app]\"\n"
    "streamlit run streamlit_app.py --server.address=127.0.0.1",
    language="bash",
)
st.caption("Il browser si apre su `http://localhost:8501`. L'opzione `--server.address=127.0.0.1` fa sì che "
           "l'app risponda solo al tuo computer e non agli altri della rete. Con la stessa installazione si può "
           "usare anche la riga di comando (`ptcdc elabora …`), che scrive i risultati in una cartella locale.")

# --------------------------------------------------------------------------------------------
# Pseudonimizzazione
# --------------------------------------------------------------------------------------------

st.subheader("Pseudonimizzazione dei pazienti")
st.markdown(
    "- All'apertura della sessione viene creata una **chiave segreta casuale** (32 byte). Non viene mai "
    "mostrata, non viene salvata e non finisce nelle esportazioni.\n"
    "- Ogni identificativo di paziente viene sostituito da un codice calcolato con la chiave (HMAC-SHA256, primi "
    "16 caratteri). Lo stesso paziente ha sempre lo stesso codice nella sessione: per questo si possono contare "
    "ritorni e utenti frequenti senza conoscere chi è.\n"
    "- Senza la chiave non si torna all'identificativo originale. Quando la sessione finisce la chiave si perde: "
    "una nuova sessione dà codici diversi, quindi le esportazioni di sessioni diverse non si collegano tra loro "
    "per paziente.\n"
    "- I dati pseudonimizzati restano **dati personali** (Regolamento europeo sulla protezione dei dati, GDPR). "
    "L'esportazione completa ha una riga per accesso con identificativo dell'accesso, date e ore, età, sesso, "
    "comune di residenza e diagnosi: va trattata con le stesse cautele del file originale."
)
st.caption("La pseudonimizzazione si può spegnere nella pagina Elaborazione, per esempio se gli identificativi del "
           "file sono già pseudonimi: in quel caso l'esportazione completa contiene gli identificativi del file.")
st.page_link(PAGINA_ELABORAZIONE, label="Vai all'elaborazione", icon=":material/play_circle:")

# --------------------------------------------------------------------------------------------
# Aggregati e celle piccole
# --------------------------------------------------------------------------------------------

st.subheader("A schermo solo dati aggregati")
st.markdown(
    "- Le pagine mostrano conteggi, quote, mediane, tassi e mappe per comune: **mai le righe dei singoli accessi "
    "o pazienti**. Anche ritorni e utenti frequenti si vedono solo come totali.\n"
    "- Nella pagina Carica si vedono solo i nomi delle colonne, il tipo di dato e la quota di celle vuote.\n"
    "- A schermo un conteggio può essere piccolo (per esempio un comune con due accessi): lo vede solo chi ha "
    "accesso ai dati. Per condividere i risultati usa l'esportazione pubblicabile."
)

st.subheader("Esportazione pubblicabile: celle piccole")
modo = "oscurati (cella vuota)" if k > 1 else "lasciati come sono"
st.markdown(
    f"- La soglia attuale è **k = {formati.numero(k)}**: i conteggi da 1 a {formati.numero(max(k - 1, 0))} "
    f"vengono {modo}, oppure arrotondati a multipli di 5 se scegli questo metodo. Lo zero resta zero.\n"
    "- Mediane e altri valori calcolati su meno di k accessi vengono svuotati.\n"
    "- La tabella con una riga per accesso (`fact_accessi`) e quella dei pazienti (`dim_paziente`) non ci sono "
    "mai; al loro posto ci sono tabelle aggregate per giorno, mese, comune, fascia d'età, ora e classe CdC. "
    "Anche le tabelle con identificativi o istanti esatti di accesso vengono escluse.\n"
    "- Non c'è soppressione secondaria: prima di pubblicare controlla che un totale preso da un'altra tabella "
    "non permetta di ricalcolare una cella oscurata."
)
if k <= 1:
    st.warning("Con k uguale a 0 o 1 nessun conteggio viene protetto: alza la soglia nella pagina Parametri.",
               icon=":material/warning:")
with st.container(horizontal=True):
    st.page_link(PAGINA_ESPORTA, label="Vai all'esportazione", icon=":material/download:")
    st.page_link(PAGINA_PARAMETRI, label="Cambia la soglia k", icon=":material/tune:")

# --------------------------------------------------------------------------------------------
# Uso corretto
# --------------------------------------------------------------------------------------------

st.subheader("Non è un dispositivo medico")
st.warning(
    "Lo strumento serve alla **programmazione dei servizi a livello di popolazione** (distretto, provincia, "
    "regione). Non è un dispositivo medico: non fa diagnosi, non dà indicazioni su singoli pazienti e non va usato "
    "per decisioni cliniche. Le classi CdC descrivono gruppi di accessi già avvenuti, non dicono dove avrebbe "
    "dovuto andare una persona.",
    icon=":material/health_and_safety:",
)
