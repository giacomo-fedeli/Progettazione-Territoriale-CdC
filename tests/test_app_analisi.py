"""Pagine di analisi dell'app (panoramica, flussi, attese, territorio, pazienti e diagnosi).

Con `streamlit.testing.v1.AppTest` (nessun browser) ogni pagina si apre senza errori:
- con i dati dimostrativi completi;
- con una tabella ridotta senza orari di dimissione e senza diagnosi;
- con una tabella minima (solo struttura, data e ora di arrivo).
Si controlla anche che a schermo ci siano solo tabelle aggregate e nessun identificativo di paziente.

Gli stati si preparano una volta per modulo con `app_lib.stato.prepara_demo()` (dati completi) e con
`ptcdc.pipeline.esegui()` sulle tabelle ridotte, poi si copiano nello stato di ogni app di prova.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
if str(RADICE) not in sys.path:
    sys.path.insert(0, str(RADICE))

from streamlit.testing.v1 import AppTest  # noqa: E402

from app_lib import grafici, stato  # noqa: E402
from ptcdc import config, kpi, mapping, pipeline  # noqa: E402

APP = str(RADICE / "streamlit_app.py")
PAGINE = ["app_pages/analisi_panoramica.py", "app_pages/analisi_flussi.py", "app_pages/analisi_attese.py",
          "app_pages/analisi_territorio.py", "app_pages/analisi_pazienti.py"]
TEMPO = 120                     # secondi per ogni esecuzione dell'app (la prima importazione è lenta)
SEGRETO = b"segreto-di-prova-per-i-test-0123"
RIGHE_RIDOTTE = 15_000
SENZA_DIMISSIONE_DIAGNOSI = ["data_dim", "ora_dim", "diagn_pr", "diagn_sec"]
COLONNE_MINIME = ["codice_istituto", "data", "ora"]


def _stato_da_tabella(df: pd.DataFrame, nome: str, strutture: pd.DataFrame | None) -> dict:
    """Stato della sessione per una tabella qualsiasi: mappatura automatica ed elaborazione completa."""
    m, suggerimenti = mapping.proponi_mappatura(df)
    par = config.carica_parametri()
    ris = pipeline.esegui(df, m, par, stato.PRESET_PREDEFINITO, SEGRETO, strutture)
    firma = stato.firma_mappatura(m)
    return {"grezzo": df, "nome_file": nome, "demo": False, "mappatura": m, "suggerimenti": suggerimenti,
            "mappatura_confermata": True, "rapporto": ris.rapporto, "risultato": ris, "strutture": strutture,
            "rete": {}, "filtri": dict(stato.FILTRI_VUOTI), "firma_rapporto": firma, "firma_risultato": firma}


@pytest.fixture(scope="module")
def demo() -> dict:
    """Dati dimostrativi completi già elaborati (circa 10 secondi, una volta per il modulo)."""
    return stato.prepara_demo(segreto=SEGRETO)


@pytest.fixture(scope="module")
def ridotto(demo) -> dict:
    """Parte dei dati dimostrativi senza orari di dimissione e senza diagnosi."""
    df = demo["grezzo"].sample(RIGHE_RIDOTTE, random_state=1).drop(columns=SENZA_DIMISSIONE_DIAGNOSI)
    return _stato_da_tabella(df.reset_index(drop=True), "ridotto.csv", demo["strutture"])


@pytest.fixture(scope="module")
def minimo(demo) -> dict:
    """Solo struttura, data e ora di arrivo: quasi tutte le analisi mancano."""
    df = demo["grezzo"].sample(RIGHE_RIDOTTE, random_state=2)[COLONNE_MINIME]
    return _stato_da_tabella(df.reset_index(drop=True), "minimo.csv", None)


@pytest.fixture
def stati(demo, ridotto, minimo) -> dict:
    return {"demo": demo, "ridotto": ridotto, "minimo": minimo}


def _app(valori: dict | None, pagina: str) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=TEMPO)
    for chiave, valore in (valori or {}).items():
        at.session_state[chiave] = valore
    at.run()
    assert not at.exception, _errori(at)
    at.switch_page(pagina).run()
    return at


def _errori(at: AppTest) -> list[str]:
    return [str(e.value) for e in at.exception]


def _testi(at: AppTest) -> str:
    """Titoli, didascalie e avvisi della pagina in un solo testo."""
    parti = [s.value for s in at.subheader] + [c.value for c in at.caption] + [w.value for w in at.warning]
    parti += [i.value for i in at.info]
    return "\n".join(str(p) for p in parti)


def _grafici(at: AppTest) -> list[dict]:
    """Opzioni ECharts dei grafici disegnati (senza i dataset, che viaggiano a parte)."""
    return [json.loads(e.proto.spec) for e in at.get("echarts_chart")]


def _controlla_privacy(at: AppTest, valori: dict, pagina: str) -> None:
    """Le tabelle a schermo sono aggregate e non contengono identificativi di pazienti o accessi."""
    fact = valori["risultato"].fact
    identificativi = set(fact["id_paziente"].dropna().astype(str)) | set(fact["id_accesso"].dropna().astype(str))
    for df in at.dataframe:
        tabella = df.value
        assert len(tabella) < len(fact) / 10, f"tabella troppo lunga in {pagina}: {len(tabella)} righe"
        assert not {"id_paziente", "id_accesso"} & set(map(str, tabella.columns))
        celle = set(tabella.astype(str).to_numpy().ravel().tolist())
        assert not celle & identificativi, f"identificativi a schermo in {pagina}"


# --------------------------------------------------------------------------------------------
# Tutte le pagine con tutte le tabelle
# --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("pagina", PAGINE)
def test_pagina_senza_dati(pagina):
    at = _app(None, pagina)
    assert not at.exception, _errori(at)
    # stato vuoto con il pulsante dei dati dimostrativi, niente grafici
    assert at.button(key=f"pulsante_{Path(pagina).stem.split('_')[1]}_vuoto")
    assert at.info and not at.get("echarts_chart") and not at.metric


@pytest.mark.parametrize("dati", ["demo", "ridotto", "minimo"])
@pytest.mark.parametrize("pagina", PAGINE)
def test_pagina_si_apre(stati, pagina, dati):
    valori = stati[dati]
    at = _app(valori, pagina)
    assert not at.exception, _errori(at)
    _controlla_privacy(at, valori, pagina)
    # ogni grafico ha una descrizione per i lettori di schermo
    for e in at.get("echarts_chart"):
        assert e.proto.alt and len(e.proto.alt) > 20
    for e in at.get("deck_gl_json_chart"):
        assert e.proto.alt
    for df in at.dataframe:
        assert df.proto.alt


# --------------------------------------------------------------------------------------------
# Panoramica
# --------------------------------------------------------------------------------------------

def test_panoramica_kpi_e_triage(demo):
    at = _app(demo, PAGINE[0])
    p = kpi.panoramica(demo["risultato"].fact, demo["risultato"].parametri)
    metriche = {m.label: m.value for m in at.metric}
    assert metriche["Accessi"] == "90.842"
    assert metriche["Accessi al giorno"] == f"{p['accessi_giorno']:.1f}".replace(".", ",")
    assert metriche["Pazienti"] == f"{p['pazienti']:,}".replace(",", ".")
    assert len(metriche) == 8
    assert all(m.help for m in at.metric)
    # titolo-intuizione del triage e colori fissi dalla codifica di ptcdc
    assert any("degli accessi arriva con codice verde" in s.value for s in at.subheader)
    colori = grafici.colori_triage(demo["risultato"].meta.get("triage_sistema"), per="etichetta")
    triage = next(g for g in _grafici(at) if g["series"][0].get("type") == "bar"
                  and g.get("xAxis", {}).get("data") and "Verde" in g["xAxis"]["data"])
    for nome, voce in zip(triage["xAxis"]["data"], triage["series"][0]["data"], strict=True):
        assert voce["itemStyle"]["color"] == colori.get(nome, grafici.COLORE_MANCANTE)


def test_panoramica_filtro_periodo(demo):
    at = _app(demo, PAGINE[0])
    at.sidebar.date_input[0].set_value((date(2025, 3, 1), date(2025, 3, 31))).run()
    assert not at.exception, _errori(at)
    metriche = {m.label: m.value for m in at.metric}
    fact = demo["risultato"].fact
    marzo = int(((fact["data_arrivo"] >= "2025-03-01") & (fact["data_arrivo"] <= "2025-03-31")).sum())
    assert metriche["Accessi"] == f"{marzo:,}".replace(",", ".")
    assert "01/03/2025 – 31/03/2025" in " ".join(c.value for c in at.caption)


# --------------------------------------------------------------------------------------------
# Flussi
# --------------------------------------------------------------------------------------------

def test_flussi_sankey_triage(demo):
    at = _app(demo, PAGINE[1])
    assert any(g["series"][0].get("type") == "sankey" for g in _grafici(at))
    at.segmented_control(key="flussi_percorso").set_value("Triage → esito").run()
    assert not at.exception, _errori(at)
    sankey = next(g for g in _grafici(at) if g["series"][0].get("type") == "sankey")
    nodi = {n["name"]: n.get("itemStyle", {}).get("color") for n in sankey["series"][0]["data"]}
    colori = grafici.colori_triage(demo["risultato"].meta.get("triage_sistema"), per="etichetta")
    assert nodi["Verde"] == colori["Verde"] and nodi["Rosso"] == colori["Rosso"]
    assert any("Viene ricoverato" in s.value for s in at.subheader)
    # tabella per struttura: una riga per struttura
    assert len(at.dataframe) == 1 and len(at.dataframe[0].value) == 3


# --------------------------------------------------------------------------------------------
# Attese e permanenza
# --------------------------------------------------------------------------------------------

def test_attese_completo(demo):
    at = _app(demo, PAGINE[2])
    metriche = {m.label: m.value for m in at.metric}
    assert metriche["Attesa mediana"] == "39 min"
    tipi = [g["series"][0].get("type") for g in _grafici(at)]
    assert "heatmap" in tipi          # presenze orarie
    # obiettivi 2019 disegnati come segni sopra le barre
    assert any(len(g["series"]) == 2 and g["series"][1].get("type") == "scatter" for g in _grafici(at))
    at.segmented_control(key="attese_tempo").set_value("Permanenza").run()
    at.segmented_control(key="attese_presenze").set_value("90° percentile").run()
    assert not at.exception, _errori(at)
    assert any("Come si contano i presenti" in e.label for e in at.expander)


def test_attese_senza_dimissione(ridotto):
    at = _app(ridotto, PAGINE[2])
    assert not at.exception, _errori(at)
    avvisi = " ".join(w.value for w in at.warning)
    assert "non è disponibile" in avvisi
    assert "heatmap" not in [g["series"][0].get("type") for g in _grafici(at)]
    metriche = {m.label: m.value for m in at.metric}
    assert metriche["Permanenza mediana"] == "–" and metriche["Attesa mediana"] != "–"


# --------------------------------------------------------------------------------------------
# Territorio
# --------------------------------------------------------------------------------------------

def test_territorio_mappa_e_tabella(demo):
    at = _app(demo, PAGINE[3])
    assert len(at.get("deck_gl_json_chart")) == 1
    tabella = at.dataframe[0].value
    assert list(tabella.columns) == ["Comune", "Provincia", "Accessi", "Abitanti", "Tasso", "IC 95%"]
    tassi = tabella["Tasso"].str.replace(".", "", regex=False).str.replace(",", ".", regex=False).astype(float)
    assert tassi.is_monotonic_decreasing
    assert tabella["Accessi"].iloc[0].count(".") >= 1          # migliaia con il punto
    for valore in ("Tasso standardizzato per età",):
        at.segmented_control(key="territorio_tasso").set_value(valore).run()
        assert not at.exception, _errori(at)
    at.segmented_control(key="territorio_area").set_value("Regioni intere").run()
    assert not at.exception, _errori(at)
    assert any("per non farsi ingannare" in c.value for c in at.caption)
    metriche = {m.label: m.value for m in at.metric}
    assert metriche["Residenti all'estero"] == "874"


def test_territorio_senza_eta(minimo):
    at = _app(minimo, PAGINE[3])
    assert not at.exception, _errori(at)
    assert any("non è disponibile" in w.value for w in at.warning)


# --------------------------------------------------------------------------------------------
# Pazienti e diagnosi
# --------------------------------------------------------------------------------------------

def test_pazienti_ritorni_e_diagnosi(demo):
    at = _app(demo, PAGINE[4])
    fact = demo["risultato"].fact
    rit = kpi.ritorni(fact, 72)
    metriche = {m.label: m.value for m in at.metric}
    assert metriche["Accessi seguiti da un ritorno"] == f"{rit['accessi_con_ritorno']:,}".replace(",", ".")
    assert "Utenti frequenti" in metriche
    tabella = at.dataframe[0].value
    assert len(tabella) == 20
    assert list(tabella.columns[:2]) == ["Codice", "Capitolo"]        # niente descrizioni nei dati demo
    assert tabella["Codice"].iloc[0] == "465.9"
    assert any("capitolo" in s.value for s in at.subheader)


def test_pazienti_senza_diagnosi(ridotto):
    at = _app(ridotto, PAGINE[4])
    assert not at.exception, _errori(at)
    assert any("Diagnosi" in w.value for w in at.warning)
    assert not at.dataframe
    assert any("Manca l'orario di dimissione" in c.value for c in at.caption)
