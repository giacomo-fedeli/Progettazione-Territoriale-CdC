"""Struttura dell'app Streamlit: ogni pagina si apre senza errori, senza dati e con i dati dimostrativi.

Usa `streamlit.testing.v1.AppTest` (nessun browser). I dati dimostrativi si preparano una volta sola con
`app_lib.stato.prepara_demo()` e si copiano nello stato di ogni app di prova.
"""
from __future__ import annotations

import copy
import io
import sys
from pathlib import Path

import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
if str(RADICE) not in sys.path:
    sys.path.insert(0, str(RADICE))

from streamlit.testing.v1 import AppTest  # noqa: E402

from app_lib import formati, stato  # noqa: E402

APP = str(RADICE / "streamlit_app.py")
PAGINE = sorted(f"app_pages/{p.name}" for p in (RADICE / "app_pages").glob("*.py"))
PAGINE_DATI = ["app_pages/dati_carica.py", "app_pages/dati_mappatura.py", "app_pages/dati_compatibilita.py",
               "app_pages/dati_elaborazione.py"]
TEMPO = 120          # secondi per ogni esecuzione dell'app (la prima importazione è lenta)
TEMPO_LUNGO = 300    # esecuzioni che elaborano i dati dimostrativi


@pytest.fixture(scope="module")
def demo() -> dict:
    """Stato con i dati dimostrativi già elaborati (circa 10 secondi, una volta per il modulo)."""
    return stato.prepara_demo(segreto=b"segreto-di-prova-per-i-test-0123")


def _app(valori: dict | None = None, pagina: str | None = None) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=TEMPO)
    for chiave, valore in (valori or {}).items():
        at.session_state[chiave] = valore
    at.run()
    assert not at.exception, at.exception
    if pagina:
        at.switch_page(pagina).run()
    return at


def _con_copia(demo: dict) -> dict:
    """Copia dello stato demo per le prove che lo modificano."""
    return {k: copy.deepcopy(v) for k, v in demo.items()}


def _errori(at: AppTest) -> list[str]:
    return [str(e.value) for e in at.exception]


# --------------------------------------------------------------------------------------------
# Pagine
# --------------------------------------------------------------------------------------------

def test_elenco_pagine_completo():
    attese = {"home", "guida_colonne", "dati_carica", "dati_mappatura", "dati_compatibilita", "dati_elaborazione",
              "analisi_panoramica", "analisi_flussi", "analisi_attese", "analisi_territorio", "analisi_pazienti",
              "cdc_domanda", "cdc_rete", "cdc_confronto", "cdc_code", "esporta", "info_metodo", "info_parametri",
              "info_privacy"}
    assert attese <= {Path(p).stem for p in PAGINE}


def test_entrypoint_senza_dati():
    at = _app()
    assert at.session_state["risultato"] is None
    assert at.session_state["segreto"] and len(at.session_state["segreto"]) >= 16
    assert any("Nessun dato caricato" in m.value for m in at.sidebar.markdown)


@pytest.mark.parametrize("pagina", PAGINE)
def test_pagina_senza_dati(pagina):
    at = _app(pagina=pagina)
    assert not at.exception, _errori(at)


@pytest.mark.parametrize("pagina", PAGINE)
def test_pagina_con_demo(demo, pagina):
    at = _app(demo, pagina)
    assert not at.exception, _errori(at)
    # nessuna tabella a livello di accesso: le tabelle a schermo sono aggregate (poche righe)
    righe = len(demo["grezzo"])
    for df in at.dataframe:
        assert len(df.value) < righe / 10, f"tabella troppo lunga in {pagina}: {len(df.value)} righe"


def test_sidebar_con_demo(demo):
    at = _app(demo, "app_pages/analisi_panoramica.py")
    testi = " ".join(m.value for m in at.sidebar.markdown) + " ".join(c.value for c in at.sidebar.caption)
    assert stato.NOME_DEMO in testi
    assert "Dati sintetici" in testi
    assert "90.842 righe" in testi
    # filtri globali solo nelle pagine di analisi
    assert len(at.sidebar.date_input) == 1
    assert len(at.sidebar.multiselect) == 1
    at.switch_page("app_pages/dati_carica.py").run()
    assert len(at.sidebar.date_input) == 0


# --------------------------------------------------------------------------------------------
# Flusso dei dati
# --------------------------------------------------------------------------------------------

def test_home_carica_demo():
    at = _app()
    pulsante = at.button(key="pulsante_home")
    pulsante.click().run(timeout=TEMPO_LUNGO)
    assert not at.exception, _errori(at)
    ris = at.session_state["risultato"]
    assert ris is not None and len(ris.fact) == 90842
    assert at.session_state["demo"] is True
    assert at.session_state["nome_file"] == stato.NOME_DEMO


def test_carica_file_csv():
    at = _app(pagina="app_pages/dati_carica.py")
    contenuto = (RADICE / "data" / "templates" / "modello_accessi.csv").read_bytes()
    at.file_uploader(key="carica_file").upload("modello_accessi.csv", contenuto, "text/csv")
    at.run()
    at.button(key="carica_leggi").click().run()
    assert not at.exception, _errori(at)
    assert at.session_state["nome_file"] == "modello_accessi.csv"
    assert at.session_state["rapporto"] is not None
    # si vedono le colonne del file (una riga per colonna), non le righe dei pazienti
    tabella = at.dataframe[0].value
    assert "colonna" in tabella.columns and len(tabella) == 31
    assert not tabella.astype(str).apply(lambda s: s.str.contains("P0000001")).any().any()


def test_carica_excel_con_foglio():
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.title = "Note"
    wb.active.append(["solo una nota"])
    ws = wb.create_sheet("Accessi")
    modello = pd.read_csv(RADICE / "data" / "templates" / "modello_accessi.csv", dtype=str)
    ws.append(list(modello.columns))
    for riga in modello.itertuples(index=False):
        ws.append([None if pd.isna(x) else x for x in riga])
    buf = io.BytesIO()
    wb.save(buf)
    at = _app(pagina="app_pages/dati_carica.py")
    at.file_uploader(key="carica_file").upload("accessi.xlsx", buf.getvalue(),
                                                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    at.run()
    assert not at.exception, _errori(at)
    foglio = [s for s in at.selectbox if s.label == "Foglio di Excel"][0]
    foglio.select("Accessi").run()
    at.button(key="carica_leggi").click().run()
    assert not at.exception, _errori(at)
    assert at.session_state["grezzo"].shape == (3, 31)


def test_modalita_demo_online(monkeypatch):
    monkeypatch.setenv("PTCDC_DEMO", "1")
    at = _app(pagina="app_pages/dati_carica.py")
    assert any("solo dati sintetici" in (e.proto.title or "").lower() or "demo" in e.value.lower()
               for e in at.error)
    assert at.file_uploader(key="carica_file").disabled
    at.checkbox(key="carica_consenso").check().run()
    assert not at.file_uploader(key="carica_file").disabled


def test_mappatura_salva(demo):
    at = _app(_con_copia(demo), "app_pages/dati_mappatura.py")
    v = at.session_state["versione_mappatura"]
    # togliere la diagnosi secondaria e salvare
    at.selectbox(key=f"mappa_{v}_diagnosi_secondaria").select("— nessuna colonna —")
    at.button(key=f"mappatura_salva_{v}").click().run()
    assert not at.exception, _errori(at)
    m = at.session_state["mappatura"]
    assert "diagnosi_secondaria" not in m.colonne
    assert m.colonne["data_arrivo"] == "data"
    assert any("Mappatura salvata" in s.value for s in at.success)
    # il rapporto ora è da aggiornare
    at.switch_page("app_pages/dati_compatibilita.py").run()
    assert not at.exception, _errori(at)
    assert any("Controllo da aggiornare" in (w.proto.title or "") for w in at.warning)


def test_mappatura_colonna_doppia(demo):
    at = _app(_con_copia(demo), "app_pages/dati_mappatura.py")
    v = at.session_state["versione_mappatura"]
    at.selectbox(key=f"mappa_{v}_triage_uscita").select("triage_ingresso")
    at.button(key=f"mappatura_salva_{v}").click().run()
    assert not at.exception, _errori(at)
    assert any("un solo campo" in e.value for e in at.error)
    assert at.session_state["mappatura"].colonne["triage_uscita"] == "triage_uscita"


def test_elaborazione_con_parametri(demo):
    at = _app(_con_copia(demo), "app_pages/dati_elaborazione.py")
    v = at.session_state["versione_dati"]
    at.text_input(key=f"elab_fasce_{v}").set_value("0, 18, 65")
    at.button(key=f"elab_avvia_{v}").click().run(timeout=TEMPO_LUNGO)
    assert not at.exception, _errori(at)
    ris = at.session_state["risultato"]
    assert at.session_state["versione_dati"] == v + 1
    assert set(ris.fact["fascia_eta"].dropna().unique()) == {"0-17", "18-64", "65+"}
    assert at.session_state["parametri"]["eta"]["fasce"] == [0, 18, 65]
    assert ris.meta["pseudonimizzato"] is True


def test_elaborazione_errore_parametri(demo):
    at = _app(_con_copia(demo), "app_pages/dati_elaborazione.py")
    v = at.session_state["versione_dati"]
    at.text_input(key=f"elab_soglie_{v}").set_value("4, sei")
    at.button(key=f"elab_avvia_{v}").click().run()
    assert not at.exception, _errori(at)
    assert any("non è un numero" in e.value for e in at.error)
    assert at.session_state["versione_dati"] == v


def test_filtri_globali(demo):
    from app_lib import filtri  # noqa: F401  (il modulo si importa senza errori)

    at = _app(demo, "app_pages/analisi_panoramica.py")
    v = at.session_state["versione_dati"]
    at.multiselect(key=f"filtro_strutture_{v}").select("PS01").run()
    assert not at.exception, _errori(at)
    assert at.session_state["filtri"]["strutture"] == ["PS01"]
    assert at.session_state["filtri"]["periodo"] is None


# --------------------------------------------------------------------------------------------
# Funzioni senza interfaccia
# --------------------------------------------------------------------------------------------

def test_formati():
    assert formati.numero(12345) == "12.345"
    assert formati.numero(1234567.891, 2) == "1.234.567,89"
    assert formati.numero(-0.0001, 1) == "0,0"
    assert formati.percentuale(0.35) == "35,0%"
    assert formati.euro(1_230_000) == "1,23 mln €"
    assert formati.euro(1234) == "1.234 €"
    assert formati.euro(25.5) == "25,50 €"
    assert formati.minuti(25) == "25 min"
    assert formati.minuti(100) == "1 h 40 min"
    assert formati.minuti(120) == "2 h"
    assert formati.data("2025-03-14") == "14/03/2025"
    assert formati.periodo(("2025-01-01", "2025-12-31")) == "01/01/2025 – 31/12/2025"
    assert formati.mese_anno("2025-03") == "mar 2025"
    assert formati.numero_breve(90842) == "90,8 mila"
    for f in (formati.numero, formati.percentuale, formati.euro, formati.minuti, formati.data):
        assert f(None) == formati.MANCANTE
        assert f(float("nan")) == formati.MANCANTE
        assert f(pd.NA) == formati.MANCANTE


def test_descrivi_colonne_senza_valori(demo):
    desc = stato.descrivi_colonne(demo["grezzo"], demo["mappatura"])
    assert list(desc.columns) == ["n", "colonna", "tipo", "vuoti", "campo"]
    assert len(desc) == demo["grezzo"].shape[1]
    tipi = dict(zip(desc["colonna"], desc["tipo"], strict=True))
    assert tipi["data"] == "data"
    assert tipi["ora"] == "ora"
    assert tipi["residenza"] == "codice (con zeri iniziali)"


def test_grafici_e_mappe(demo):
    from app_lib import grafici, mappe
    from ptcdc import cdc, kpi

    fact = demo["risultato"].fact
    mensile = kpi.serie_mensile(fact).rename(columns={"accessi": "Accessi"})
    op = grafici.barre(mensile, "anno_mese", "Accessi", formato="intero")
    assert op["dataset"]["source"]["Accessi (testo)"].iloc[0].count(".") >= 1
    triage = kpi.per_triage(fact).fillna({"codice": "Non indicato"})
    op = grafici.barre(triage, "codice", "accessi", colori=grafici.colori_triage("colori_4"))
    assert op["series"][0]["data"][0]["itemStyle"]["color"].startswith("#")
    grafici.linee(kpi.serie_giornaliera(fact), "data", ["accessi", "media_mobile_7"])
    grafici.heatmap(kpi.matrice_ora_giorno(fact), "ora", "giorno_settimana", "accessi_medi", formato="decimale")
    grafici.sankey(kpi.flussi(fact))
    grafici.imbuto(cdc.imbuto(fact))
    grafici.piramide(kpi.piramide(fact))
    grafici.anello(cdc.riepilogo_classi(fact), "classe", "accessi", colori=grafici.COLORI_CLASSI_CDC)
    per_comune = fact["comune_residenza"].value_counts().rename_axis("cod_istat").reset_index(name="accessi")
    strato = mappe.coropleta_comuni(per_comune, valore="accessi", regioni=[3], etichetta="Accessi")
    assert strato.data["features"]
    assert "Colore più chiaro" in mappe.legenda(per_comune["accessi"])
    sedi = mappe.punti_sedi(demo["risultato"].dimensioni["dim_struttura"])
    assert len(sedi.data) == 3
