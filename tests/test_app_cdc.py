"""Pagine «Case della Comunità» dell'app: Domanda potenziale, Rete delle sedi, Confronto, Code e personale.

Usa `streamlit.testing.v1.AppTest` (nessun browser). I dati dimostrativi si preparano una volta sola con
`app_lib.stato.prepara_demo()` e si copiano nello stato di ogni app di prova. Le prove sulla rete usano pochi
k e nessun limite di distanza, così restano veloci.
"""
from __future__ import annotations

import copy
import dataclasses
import sys
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parent.parent
if str(RADICE) not in sys.path:
    sys.path.insert(0, str(RADICE))

from streamlit.testing.v1 import AppTest  # noqa: E402

from app_lib import stato  # noqa: E402

APP = str(RADICE / "streamlit_app.py")
DOMANDA = "app_pages/cdc_domanda.py"
RETE = "app_pages/cdc_rete.py"
CONFRONTO = "app_pages/cdc_confronto.py"
CODE = "app_pages/cdc_code.py"
PAGINE_CDC = [DOMANDA, RETE, CONFRONTO, CODE]
TEMPO = 180


@pytest.fixture(scope="module")
def demo() -> dict:
    """Stato con i dati dimostrativi già elaborati (una volta per il modulo)."""
    return stato.prepara_demo(segreto=b"segreto-di-prova-per-i-test-0123")


def _copia(demo: dict) -> dict:
    return {k: copy.deepcopy(v) for k, v in demo.items()}


def _app(valori: dict, pagina: str) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=TEMPO)
    for chiave, valore in valori.items():
        at.session_state[chiave] = valore
    at.run()
    assert not at.exception, _errori(at)
    at.switch_page(pagina).run()
    return at


def _errori(at: AppTest) -> list[str]:
    return [str(e.value) for e in at.exception]


def _solo_aggregati(at: AppTest, righe: int) -> None:
    """Nessuna tabella a livello di accesso: le tabelle a schermo hanno poche righe."""
    for df in at.dataframe:
        assert len(df.value) < righe / 10, f"tabella troppo lunga: {len(df.value)} righe"


def _testi(at: AppTest) -> str:
    parti = [m.value for m in at.markdown] + [c.value for c in at.caption]
    for tipo in ("warning", "info", "error", "success"):
        parti += [str(x.value) for x in getattr(at, tipo)]
    return " ".join(parti)


def _pulsante(at: AppTest, etichetta: str):
    return next(b for b in at.button if b.label == etichetta)


def _calcola_rete(at: AppTest, k: int = 2, dmax: int = 0) -> AppTest:
    """Calcola nella pagina Rete una rete di `k` sedi senza limite di distanza."""
    v = at.session_state["versione_dati"]
    at.number_input(key=f"rete_dmax_{v}").set_value(dmax)
    at.number_input(key=f"rete_k_{v}").set_value(k)
    _pulsante(at, "Calcola la rete").click().run()
    assert not at.exception, _errori(at)
    return at


# --------------------------------------------------------------------------------------------
# Tutte le pagine
# --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("pagina", PAGINE_CDC)
def test_pagina_senza_dati(pagina):
    at = AppTest.from_file(APP, default_timeout=TEMPO).run()
    at.switch_page(pagina).run()
    assert not at.exception, _errori(at)


@pytest.mark.parametrize("pagina", PAGINE_CDC)
def test_pagina_con_demo(demo, pagina):
    at = _app(demo, pagina)
    assert not at.exception, _errori(at)
    _solo_aggregati(at, len(demo["grezzo"]))


# --------------------------------------------------------------------------------------------
# Rete delle sedi
# --------------------------------------------------------------------------------------------

def test_rete_territorio(demo):
    at = _app(demo, RETE)
    etichette = [m.label for m in at.metric]
    assert "Comuni nel territorio" in etichette
    assert "Domanda compatibile all'anno" in etichette
    assert at.session_state["rete"] == {}


def test_rete_frontiera_e_rete(demo):
    at = _app(_copia(demo), RETE)
    v = at.session_state["versione_dati"]
    at.number_input(key=f"rete_k_max_{v}").set_value(3)
    at.number_input(key=f"rete_dmax_{v}").set_value(0)
    next(b for b in at.button if b.label == "Calcola la frontiera").click().run()
    assert not at.exception, _errori(at)
    rete = at.session_state["rete"]
    fr = rete["frontiera"]
    assert list(fr["k"]) == [1, 2, 3]
    assert fr["stato"].isin(["ottimo", "ammissibile", "euristica"]).all()
    assert len(at.get("echarts_chart")) >= 2

    at.number_input(key=f"rete_k_{v}").set_value(2)
    next(b for b in at.button if b.label == "Calcola la rete").click().run()
    assert not at.exception, _errori(at)
    rete = at.session_state["rete"]
    assert rete["soluzione"]["k"] == 2
    kpi = rete["proposta"]["kpi"]
    assert kpi["n_sedi"] == 2
    assert kpi["gestite"] > 0
    assert len(at.get("deck_gl_json_chart")) == 1
    etichette = [m.label for m in at.metric]
    for attesa in ("Sedi", "Hub", "Distanza media", "Visite gestite all'anno", "Riduzione accessi PS", "Costo annuo",
                   "Costo per visita"):
        assert attesa in etichette
    _solo_aggregati(at, len(demo["grezzo"]))


def test_rete_servono_piu_sedi_spiega_perche(demo):
    at = _app(_copia(demo), RETE)
    v = at.session_state["versione_dati"]
    at.number_input(key=f"rete_k_max_{v}").set_value(2)
    next(b for b in at.button if b.label == "Calcola la frontiera").click().run()
    assert not at.exception, _errori(at)
    fr = at.session_state["rete"]["frontiera"]
    assert fr.attrs["k_esteso"] and fr["k"].min() == fr.attrs["k_minimo"] > 2
    assert "ne servono almeno" in _testi(at)
    assert "aree senza altri candidati" in _testi(at)         # comuni piccoli aggiunti come candidati
    assert at.session_state[f"rete_k_{v}"] == fr.attrs["k_consigliato"]


# --------------------------------------------------------------------------------------------
# Domanda potenziale
# --------------------------------------------------------------------------------------------

SCHEDE = ["Imbuto e classi", "Motivi", "Scenari", "Orari", "Confronto tra preset"]


@pytest.mark.parametrize("scheda", SCHEDE)
def test_domanda_schede(demo, scheda):
    at = AppTest.from_file(APP, default_timeout=TEMPO)
    for chiave, valore in demo.items():
        at.session_state[chiave] = valore
    at.run()
    at.switch_page(DOMANDA).run()
    at.session_state["cdc_domanda_scheda"] = scheda
    at.run()
    assert not at.exception, _errori(at)
    _solo_aggregati(at, len(demo["grezzo"]))
    if scheda == "Imbuto e classi":
        etichette = [m.label for m in at.metric]
        assert {"Compatibili", "Non classificabili", "Non compatibili"} <= set(etichette)
        assert len(at.get("echarts_chart")) >= 2
    if scheda == "Scenari":
        assert at.session_state["cdc_quota"] == pytest.approx(0.5)
        at.slider(key="cdc_quota_presa").set_value(70).run()
        assert not at.exception, _errori(at)
        assert at.session_state["cdc_quota"] == pytest.approx(0.7)
    if scheda == "Orari":
        assert any(m.label == "Orario spoke" for m in at.metric)
    if scheda == "Confronto tra preset":
        _pulsante(at, "Confronta").click().run()
        assert not at.exception, _errori(at)
        assert at.session_state["cdc_confronto_preset"]["esito"]["riepilogo"].shape[0] == 2
        assert any(m.label == "Stessa classe con i due preset" for m in at.metric)


def test_domanda_riclassifica_con_un_criterio_spento(demo):
    at = _app(_copia(demo), DOMANDA)
    v = at.session_state["versione_dati"]
    prima = int((demo["risultato"].fact["cdc_classe"] == "Compatibile").sum())
    editor = at.data_editor[0]
    righe = editor.value
    i = int(righe.index[righe["Campo"].astype(str).eq("trattamento_min").to_numpy()][0])
    at.session_state[f"cdc_criteri_{v}_originale"] = {"edited_rows": {i: {"Attivo": False}}, "added_rows": [],
                                                      "deleted_rows": []}
    _pulsante(at, "Classifica di nuovo").click().run()
    assert not at.exception, _errori(at)
    scelta = at.session_state["cdc_classificazione"]
    assert scelta["modificato"] is True
    dopo = int((scelta["fact"]["cdc_classe"] == "Compatibile").sum())
    assert dopo > prima
    # la nuova classificazione arriva anche alla pagina Rete
    at.switch_page(RETE).run()
    assert not at.exception, _errori(at)
    assert "con modifiche" in " ".join(c.value for c in at.caption)


# --------------------------------------------------------------------------------------------
# Confronto con una rete
# --------------------------------------------------------------------------------------------

def test_confronto_senza_proposta_rimanda_alla_rete(demo):
    at = _app(demo, CONFRONTO)
    assert any("Rete delle sedi" in str(i.value) for i in at.info)
    assert any(link.value == "Vai a Rete delle sedi" for link in at.page_link)
    assert not at.text_area                    # senza proposta non si inserisce la rete di riferimento


def test_confronto_con_rete_di_riferimento(demo):
    at = _app(_copia(demo), RETE)
    _calcola_rete(at, k=3)
    proposta = at.session_state["rete"]["proposta"]
    sedi = list(proposta["kpi"]["sedi"])
    at.switch_page(CONFRONTO).run()
    assert not at.exception, _errori(at)
    v = at.session_state["versione_dati"]
    nome = str(proposta["sedi"]["comune"].iloc[0])
    at.text_area(key=f"confronto_testo_{v}").input(f"{nome}\n{sedi[1].lstrip('0')}\nComune che non esiste").run()
    assert not at.exception, _errori(at)
    assert "Comune che non esiste" in " ".join(w.value for w in at.warning)
    _pulsante(at, "Valuta e confronta").click().run()
    assert not at.exception, _errori(at)
    rete = at.session_state["rete"]
    assert sorted(rete["riferimento"]["kpi"]["sedi"]) == sorted([sedi[0], sedi[1]])
    confronto = rete["confronto"]
    assert {"proposta", "riferimento", "scarto", "migliore"} <= set(confronto.columns)
    riga = confronto.set_index("indicatore").loc["n_sedi"]
    assert riga["scarto"] == 1
    assert len(at.get("deck_gl_json_chart")) == 2
    tabella = next(df.value for df in at.dataframe if "Migliore" in df.value.columns)
    assert len(tabella) == len(confronto)
    _solo_aggregati(at, len(demo["grezzo"]))


# --------------------------------------------------------------------------------------------
# Code e personale
# --------------------------------------------------------------------------------------------

def test_code_medici_minimi_e_scenario_cdc(demo):
    at = _app(_copia(demo), CODE)
    v = at.session_state["versione_dati"]
    assert any(m.label == "Medici minimi" for m in at.metric)
    _pulsante(at, "Usa i medici minimi").click().run()
    assert not at.exception, _errori(at)
    personale = at.session_state["cdc_code_personale"]
    assert personale["medici"].notna().all()
    tabella = next(df.value for df in at.dataframe if "Stato" in df.value.columns)
    assert all(s == ["Ok"] for s in tabella["Stato"])
    assert any(m.label == "Turni critici o instabili" for m in at.metric)
    at.segmented_control(key=f"code_scenario_{v}").set_value("Con le CdC").run()
    assert not at.exception, _errori(at)
    tabella = next(df.value for df in at.dataframe if "Stato" in df.value.columns)
    assert "Accessi tolti dal PS" in tabella.columns
    _solo_aggregati(at, len(demo["grezzo"]))


def test_code_personale_scritto_a_mano(demo):
    at = _app(_copia(demo), CODE)
    v = at.session_state["versione_dati"]
    chiave = f"code_personale_{v}_{at.session_state['cdc_code_versione']}"
    n = len(at.data_editor[0].value)
    at.session_state[chiave] = {"edited_rows": {i: {"Medici": 1} for i in range(n)}, "added_rows": [],
                                "deleted_rows": []}
    _pulsante(at, "Applica").click().run()
    assert not at.exception, _errori(at)
    personale = at.session_state["cdc_code_personale"]
    assert (personale["medici"] == 1).all()
    tabella = next(df.value for df in at.dataframe if "Stato" in df.value.columns)
    stati = {s[0] for s in tabella["Stato"] if s}
    assert stati & {"Critico", "Instabile"}


# --------------------------------------------------------------------------------------------
# Casi particolari
# --------------------------------------------------------------------------------------------

def _senza_classificazione(demo: dict) -> dict:
    """Stato demo come se l'elaborazione fosse stata fatta senza preset CdC."""
    valori = _copia(demo)
    ris = valori["risultato"]
    fact = ris.fact.drop(columns=[c for c in ris.fact.columns if str(c).startswith("cdc_")])
    fact.attrs = {}
    valori["risultato"] = dataclasses.replace(ris, fact=fact, preset_cdc=None)
    return valori


def test_senza_classificazione_si_classifica_in_domanda(demo):
    valori = _senza_classificazione(demo)
    at = _app(valori, RETE)
    assert any("non sono classificati" in w.value for w in at.warning)
    assert any(link.value == "Vai a Domanda potenziale" for link in at.page_link)
    at.switch_page(CODE).run()                      # le code funzionano anche senza classificazione
    assert not at.exception, _errori(at)
    assert not at.segmented_control                 # niente scenario con le CdC
    at.switch_page(DOMANDA).run()
    assert not at.exception, _errori(at)
    assert any("non sono ancora classificati" in i.value for i in at.info)
    _pulsante(at, "Classifica di nuovo").click().run()
    assert not at.exception, _errori(at)
    assert "cdc_classe" in at.session_state["cdc_classificazione"]["fact"].columns
    at.switch_page(RETE).run()
    assert not at.exception, _errori(at)
    assert any(m.label == "Domanda compatibile all'anno" for m in at.metric)


def test_rete_con_matrice_dei_tempi_caricata(demo):
    from ptcdc import network

    ris = demo["risultato"]
    dom = network.domanda_per_comune(ris.fact, parametri=ris.parametri)
    cand = network.candidati(dom, parametri=ris.parametri)
    stima = network.matrice_distanze(dom[dom["in_territorio"]], cand, ris.parametri)
    righe = ["origine;destinazione;km;minuti"] + [
        f"{o.lstrip('0')};{d};{str(round(km * 1.1, 1)).replace('.', ',')};{round(mi * 1.2)}"
        for o, d, km, mi in zip(stima["origine"], stima["destinazione"], stima["km"], stima["minuti"], strict=True)]
    at = _app(_copia(demo), RETE)
    at.file_uploader[0].upload("tempi.csv", "\n".join(righe).encode("utf-8")).run()
    assert not at.exception, _errori(at)
    matrice = at.session_state["cdc_rete_matrice"]["dati"]
    assert len(matrice) == len(stima)
    assert matrice["km"].notna().all() and matrice["minuti"].notna().all()
    _calcola_rete(at, k=2)
    proposta = at.session_state["rete"]["proposta"]
    assert proposta["kpi"]["n_sedi"] == 2
    # le distanze usate sono quelle del file (km stimati x 1,1), non le stime
    attese = {(o, d): round(km * 1.1, 1) for o, d, km in zip(stima["origine"], stima["destinazione"], stima["km"],
                                                             strict=True)}
    ass = proposta["assegnazione"]
    for comune, sede, km in zip(ass["comune"], ass["sede"], ass["km"], strict=True):
        assert km == pytest.approx(attese[(comune, sede)])
    _pulsante(at, "Usa solo le distanze stimate").click().run()
    assert not at.exception, _errori(at)
    assert "cdc_rete_matrice" not in at.session_state
    assert not at.file_uploader[0].value
