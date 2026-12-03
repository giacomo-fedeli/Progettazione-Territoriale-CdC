"""Progettazione territoriale CdC: punto di ingresso dell'app Streamlit.

Avvio in locale:  streamlit run streamlit_app.py
Demo online:      PTCDC_DEMO=1 streamlit run streamlit_app.py   (solo dati sintetici)

Qui si configurano la pagina, lo stato della sessione, la navigazione e la barra laterale.
Le pagine stanno in app_pages/, le funzioni condivise in app_lib/, i calcoli nella libreria ptcdc (src/).
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

RADICE = Path(__file__).resolve().parent
try:
    import ptcdc  # noqa: F401  (installato con `pip install -e .`)
except ImportError:  # es. Streamlit Community Cloud: la libreria sta in src/
    sys.path.insert(0, str(RADICE / "src"))

from app_lib import componenti, filtri, stato  # noqa: E402

st.set_page_config(page_title="Progettazione territoriale CdC", page_icon=":material/home_health:",
                   layout="wide")
stato.inizializza()


def _pagina(file: str, titolo: str, icona: str, aiuto: str, **altro) -> st.Page:
    return st.Page(f"app_pages/{file}", title=titolo, icon=f":material/{icona}:", help=aiuto, **altro)


SEZIONI: dict[str, list] = {
    "": [
        _pagina("home.py", "Home", "home", "A cosa serve lo strumento, come funziona in quattro passi, privacy e "
                "stato dei dati caricati. Da qui si provano anche i dati dimostrativi.", default=True),
        _pagina("guida_colonne.py", "Guida alle colonne", "view_column", "Quali colonne servono, con quali "
                "nomi vengono riconosciute e quali analisi abilitano. Si scarica il modello Excel o CSV."),
    ],
    "Dati": [
        _pagina("dati_carica.py", "Carica", "upload_file", "Carica il file degli accessi (CSV, Excel, Parquet) "
                "oppure i dati dimostrativi. Si vedono solo intestazioni e tipi, mai le righe."),
        _pagina("dati_mappatura.py", "Mappatura", "account_tree", "Collega le colonne del file ai campi dello "
                "strumento, corregge codifiche e valori non riconosciuti, salva o carica il profilo."),
        _pagina("dati_compatibilita.py", "Compatibilità", "fact_check", "Punteggio e verdetto di compatibilità, "
                "stato dei campi, controlli logici e analisi abilitate dalla tabella."),
        _pagina("dati_elaborazione.py", "Elaborazione", "play_circle", "Sceglie preset CdC, pseudonimizzazione, "
                "parametri principali e strutture, poi elabora i dati e mostra passi e anomalie."),
    ],
    "Analisi": [
        _pagina("analisi_panoramica.py", "Panoramica", "dashboard", "Indicatori principali, andamento "
                "giornaliero e mensile, triage ed esiti nel periodo scelto."),
        _pagina("analisi_flussi.py", "Flussi", "alt_route", "Arrivi per ora e giorno, percorsi dall'arrivo "
                "all'esito, piramide per età e sesso, cittadinanza e invio."),
        _pagina("analisi_attese.py", "Attese e permanenza", "hourglass_bottom", "Attese e permanenze per triage "
                "e struttura, rispetto delle attese massime, soglie di permanenza, presenze orarie."),
        _pagina("analisi_territorio.py", "Territorio", "map", "Mappa dei tassi di accesso per 1.000 abitanti "
                "per comune di residenza, tabella per comune e concentrazione."),
        _pagina("analisi_pazienti.py", "Pazienti e diagnosi", "diagnosis", "Ritorni entro 72 ore, utenti "
                "frequenti (solo aggregati), capitoli e diagnosi più frequenti."),
    ],
    "Case della Comunità": [
        _pagina("cdc_domanda.py", "Domanda potenziale", "home_health", "Accessi compatibili con la Casa della "
                "Comunità: preset e criteri, imbuto, classi, motivi, scenari e orari."),
        _pagina("cdc_rete.py", "Rete delle sedi", "hub", "Sedi ottimali delle CdC sul territorio: candidati, "
                "frontiera del numero di sedi, bacini sulla mappa, costi per sede."),
        _pagina("cdc_confronto.py", "Confronto con una rete", "compare_arrows", "Valuta una rete di riferimento "
                "(comuni sede) con le stesse regole e mostra lo scarto rispetto alla proposta."),
        _pagina("cdc_code.py", "Code e personale", "groups", "Modelli di coda per struttura e turno, medici "
                "minimi, profilo orario e scenario con deviazione verso le CdC."),
    ],
    "Esporta": [
        _pagina("esporta.py", "Esporta", "download", "Scarica il modello a stella (Parquet o CSV con dizionario "
                "dati), il file Excel e la versione pubblicabile con le celle piccole oscurate."),
    ],
    "Informazioni": [
        _pagina("info_metodo.py", "Metodo e fonti", "menu_book", "Definizioni degli indicatori, regole CdC, rete, "
                "code, limiti dello strumento e fonti normative e dei dati."),
        _pagina("info_parametri.py", "Parametri", "tune", "Registro dei parametri con fonte e stato, modifica dei "
                "valori principali, download e caricamento in YAML."),
        _pagina("info_privacy.py", "Privacy", "privacy_tip", "Cosa succede ai dati caricati, demo online e uso "
                "locale, pseudonimizzazione e soglia per le celle piccole."),
    ],
}
# Pagine con i filtri globali (periodo e strutture) nella barra laterale
CON_FILTRI = {p.url_path for sezione in ("Analisi", "Case della Comunità") for p in SEZIONI[sezione]}

pagina = st.navigation(SEZIONI, position="sidebar", expanded=True)

with st.sidebar:
    componenti.riquadro_dati()
    if pagina.url_path in CON_FILTRI:
        filtri.filtri_globali()
    if stato.dati_dimostrativi():
        st.caption(":material/science: Dati sintetici: nessun paziente reale.")
    elif stato.modalita_demo():
        st.caption(":material/public: Demo online: usare solo dati sintetici.")

pagina.run()
