"""Carica: file degli accessi o dati dimostrativi. Si mostrano solo forma, nomi e tipi delle colonne."""
import streamlit as st

from app_lib import componenti, formati, stato
from ptcdc import io

componenti.titolo(
    "Carica i dati",
    "Un file con una riga per accesso in Pronto Soccorso: CSV (anche .gz), TXT, TSV, Excel o Parquet.",
)

TIPI_FILE = ["csv", "gz", "txt", "tsv", "xlsx", "xlsm", "xls", "parquet"]

# --- demo online: avviso forte e conferma prima di caricare --------------------------------------
consenso = True
if stato.modalita_demo():
    st.error(
        "Questa è una **demo pubblica** che gira su server esterni. **Non caricare dati reali di pazienti**, "
        "nemmeno pseudonimizzati: usa i dati dimostrativi oppure file sintetici. Per i dati reali installa lo "
        "strumento sul tuo computer o sui server del tuo ente.",
        title="Demo online: solo dati sintetici", icon=":material/gpp_bad:",
    )
    consenso = st.checkbox("Confermo che il file non contiene dati personali reali.", key="carica_consenso")

# --- file dell'utente ------------------------------------------------------------------------
with st.container(border=True):
    st.markdown(":material/upload_file: **Il tuo file**")
    file = st.file_uploader("File degli accessi", type=TIPI_FILE, key="carica_file", disabled=not consenso,
                            help="I codici (ISTAT, ICD-9-CM, struttura) restano testo: gli zeri iniziali "
                                 "contano. Il file resta solo nella memoria di questa sessione.")
    foglio = None
    if file is not None:
        nome = file.name.lower()
        if nome.endswith((".xlsx", ".xlsm", ".xls")):
            chiave_fogli = f"fogli_{file.file_id}"
            if chiave_fogli not in st.session_state:
                try:
                    st.session_state[chiave_fogli] = io.fogli_excel(file)
                except ValueError as e:
                    st.session_state[chiave_fogli] = []
                    st.error(str(e), icon=":material/error:")
            fogli = st.session_state[chiave_fogli]
            if len(fogli) > 1:
                foglio = st.selectbox("Foglio di Excel", fogli, key=f"carica_foglio_{file.file_id}",
                                      help="Il foglio con la tabella degli accessi.")
            elif fogli:
                foglio = fogli[0]
        if st.button("Leggi il file", type="primary", icon=":material/play_arrow:", key="carica_leggi",
                     disabled=not consenso):
            try:
                with st.status(f"Leggo «{file.name}»…", expanded=True) as s:
                    st.write("Lettura del file e riconoscimento delle colonne…")
                    stato.carica_file(file, foglio=foglio, nome_file=file.name, valida_subito=False)
                    st.write("Controllo di compatibilità…")
                    stato.valida()
                    s.update(label=f"File letto: {formati.numero(len(stato.grezzo()))} righe", state="complete")
            except (ValueError, TypeError, OSError) as e:
                st.error(f"Il file non si può leggere: {e}", title="Errore di lettura", icon=":material/error:")

# --- dati dimostrativi ---------------------------------------------------------------------------
with st.container(border=True):
    st.markdown(":material/science: **Dati dimostrativi**")
    st.caption("Circa 90.000 accessi sintetici del 2025 in tre strutture (tracciato EMUR), creati da un "
               "generatore: nessun paziente reale. Vengono caricati ed elaborati subito.")
    componenti.pulsante_demo("carica", "Usa i dati dimostrativi")

# --- cosa è stato caricato (solo struttura, mai righe) -------------------------------------------
g = stato.grezzo()
if g is not None:
    st.subheader("File caricato")
    r = stato.riepilogo()
    m = stato.mappatura()
    mappati = len([c for c in (m.colonne if m else {}).values() if c])
    componenti.riga_kpi([
        ("Nome", r["nome"], "Nome del file"),
        ("Righe", formati.numero(r["righe"]), "Una riga per accesso"),
        ("Colonne", formati.numero(r["colonne"]), "Colonne del file"),
        ("Colonne riconosciute", formati.numero(mappati), "Colonne collegate a un campo dello strumento"),
    ])
    st.caption("Per proteggere i dati non si mostrano le righe: solo il nome delle colonne, il tipo dedotto da "
               "un campione di valori, la quota di celle vuote e il campo proposto.")
    descrizione = stato.descrivi_colonne(g, m)
    descrizione["vuoti"] = [formati.percentuale(v) for v in descrizione["vuoti"]]
    descrizione["campo"] = descrizione["campo"].fillna("—")
    st.dataframe(
        descrizione, hide_index=True, alt="Colonne del file con tipo dedotto e campo proposto",
        column_config={
            "n": st.column_config.NumberColumn("N.", width="small"),
            "colonna": st.column_config.TextColumn("Colonna"),
            "tipo": st.column_config.TextColumn("Tipo dedotto"),
            "vuoti": st.column_config.TextColumn("Celle vuote", alignment="right"),
            "campo": st.column_config.TextColumn("Campo proposto"),
        },
    )
    if stato.dati_dimostrativi():
        st.success("Dati dimostrativi caricati ed elaborati.", icon=":material/task_alt:")
        with st.container(horizontal=True):
            st.page_link(componenti.PAGINA_PANORAMICA, label="Vai alla panoramica", icon=":material/dashboard:")
            st.page_link(componenti.PAGINA_MAPPATURA, label="Guarda la mappatura", icon=":material/account_tree:")
    else:
        st.page_link(componenti.PAGINA_MAPPATURA, label="Prossimo passo: controlla la mappatura",
                     icon=":material/arrow_forward:")
