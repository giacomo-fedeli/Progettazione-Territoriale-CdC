"""Guida alle colonne: campi riconosciuti (da ptcdc.schema), analisi abilitate e modelli da scaricare."""
import pandas as pd
import streamlit as st

from app_lib import componenti, stato
from ptcdc import schema

componenti.titolo(
    "Guida alle colonne",
    "Quali colonne servono, con quali nomi vengono riconosciute e quali analisi rendono possibili.",
)

st.markdown(
    "Il file deve avere **una riga per ogni accesso** in Pronto Soccorso. I nomi delle colonne possono essere "
    "diversi da quelli indicati: lo strumento li riconosce dai nomi alternativi (alias) e, se serve, dai "
    "valori. Data e ora possono stare nella stessa colonna oppure in due colonne separate. I **codici** "
    "(ISTAT, ICD-9-CM, struttura, esito, triage) vanno lasciati come testo: gli zeri iniziali contano."
)

# --- modelli da scaricare ----------------------------------------------------------------------
MIME = {".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".csv": "text/csv"}
DESCRIZIONI = {".xlsx": "Modello Excel", ".csv": "Modello CSV"}
modelli = sorted(p for p in stato.CARTELLA_MODELLI.glob("*") if p.is_file() and p.suffix.lower() in MIME)
if modelli:
    st.markdown("**Modelli da compilare** (intestazioni canoniche e tre righe di esempio inventate):")
    with st.container(horizontal=True):
        for percorso in modelli:
            st.download_button(f"{DESCRIZIONI.get(percorso.suffix.lower(), 'Modello')} ({percorso.name})",
                               percorso.read_bytes(), file_name=percorso.name, mime=MIME[percorso.suffix.lower()],
                               icon=":material/download:", key=f"modello_{percorso.name}", on_click="ignore")

# --- campi per livello -------------------------------------------------------------------------
st.subheader("Campi")
LIVELLI = {
    schema.OBBLIGATORIO: ("Obbligatori", "Senza questi campi non si può elaborare."),
    schema.CONSIGLIATO: ("Consigliati", "Attivano le analisi principali."),
    schema.FACOLTATIVO: ("Facoltativi", "Arricchiscono i risultati."),
}
GRUPPI = {"identificazione": "Identificazione", "paziente": "Paziente", "tempi": "Tempi", "accesso": "Accesso",
          "clinica": "Clinica", "economia": "Economia"}
TIPI = {schema.DATETIME: "data e ora", schema.DATE: "data", schema.TIME: "ora", schema.CODE: "codice (testo)",
        schema.ID: "identificativo", schema.INT: "numero intero", schema.FLOAT: "numero"}

st.caption("Gruppi alternativi: per arrivo, presa in carico e dimissione basta una colonna con data e ora "
           "oppure due colonne (data e ora). Per l'età basta una tra età, anno di nascita e data di nascita.")

schede = st.tabs([f"{nome} ({sum(c.livello == liv for c in schema.CAMPI)})" for liv, (nome, _) in LIVELLI.items()])
for scheda, (livello, (_nome, spiegazione)) in zip(schede, LIVELLI.items(), strict=True):
    with scheda:
        st.caption(spiegazione)
        righe = [{
            "Campo": c.etichetta,
            "Nome canonico": c.nome,
            "Gruppo": GRUPPI.get(c.gruppo, c.gruppo),
            "Tipo": TIPI.get(c.tipo, c.tipo),
            "Descrizione": c.descrizione,
            "Esempio": c.esempio,
            "Nomi riconosciuti": ", ".join(c.alias[:8]) + (" …" if len(c.alias) > 8 else ""),
        } for c in schema.CAMPI if c.livello == livello]
        st.dataframe(pd.DataFrame(righe), hide_index=True, alt=f"Campi di livello {livello}",
                     column_config={"Descrizione": st.column_config.TextColumn(width="large"),
                                    "Nomi riconosciuti": st.column_config.TextColumn(width="large")})

# --- analisi abilitate -------------------------------------------------------------------------
st.subheader("Analisi abilitate")
st.caption("Ogni analisi si attiva quando ci sono i campi richiesti; i campi consigliati la completano.")

ETICHETTE_GRUPPI = {"arrivo": "data e ora di arrivo", "presa_carico": "presa in carico",
                    "dimissione": "dimissione", "eta": "età (o anno o data di nascita)"}


def _requisito(alternative: tuple[str, ...]) -> str:
    parti = [ETICHETTE_GRUPPI.get(a) or schema.CAMPI_PER_NOME[a].etichetta.lower() for a in alternative]
    return " o ".join(parti)


moduli = pd.DataFrame([{
    "Analisi": m.etichetta,
    "Cosa mostra": m.descrizione,
    "Campi richiesti": "; ".join(_requisito(r) for r in m.requisiti),
    "Campi consigliati": "; ".join(_requisito(r) for r in m.consigliati) or "–",
} for m in schema.MODULI])
st.dataframe(moduli, hide_index=True, alt="Analisi abilitate e campi necessari",
             column_config={"Cosa mostra": st.column_config.TextColumn(width="large")})

st.page_link(componenti.PAGINA_CARICA, label="Carica il tuo file", icon=":material/upload_file:")
