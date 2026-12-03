"""Pagine Esporta, Metodo e fonti, Parametri e Privacy dell'app Streamlit.

Usa `streamlit.testing.v1.AppTest` (nessun browser). I dati dimostrativi si preparano una volta sola con
`app_lib.stato.prepara_demo()` e si copiano nello stato di ogni app di prova. I pulsanti «Prepara …» della
pagina Esporta si premono davvero: i file pronti restano in `st.session_state` e si controllano da lì; le
funzioni di esportazione della libreria si provano anche direttamente.
"""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
if str(RADICE) not in sys.path:
    sys.path.insert(0, str(RADICE))

from streamlit.testing.v1 import AppTest  # noqa: E402

from app_lib import stato  # noqa: E402
from ptcdc import config, export  # noqa: E402

APP = str(RADICE / "streamlit_app.py")
ESPORTA = "app_pages/esporta.py"
METODO = "app_pages/info_metodo.py"
PARAMETRI = "app_pages/info_parametri.py"
PRIVACY = "app_pages/info_privacy.py"
ELABORAZIONE = "app_pages/dati_elaborazione.py"
PAGINE = [ESPORTA, METODO, PARAMETRI, PRIVACY]
TEMPO = 120          # secondi per ogni esecuzione dell'app (la prima importazione è lenta)
TEMPO_LUNGO = 300    # esecuzioni che elaborano i dati dimostrativi


@pytest.fixture(scope="module")
def demo() -> dict:
    """Stato con i dati dimostrativi già elaborati (una volta per il modulo)."""
    return stato.prepara_demo(segreto=b"segreto-di-prova-per-i-test-0123")


def _app(valori: dict | None = None, pagina: str | None = None) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=TEMPO)
    for chiave, valore in (valori or {}).items():
        at.session_state[chiave] = valore
    at.run()
    assert not at.exception, _errori(at)
    if pagina:
        at.switch_page(pagina).run()
    return at


def _stato_demo(demo: dict, **altro) -> dict:
    """Copia superficiale dello stato demo (gli oggetti grandi sono condivisi e non vanno modificati)."""
    valori = dict(demo)
    valori["rete"] = {}
    valori["filtri"] = dict(demo["filtri"])
    valori.update(altro)
    return valori


def _errori(at: AppTest) -> list[str]:
    return [str(e.value) for e in at.exception]


def _testo(at: AppTest) -> str:
    """Tutto il testo della pagina (markdown, didascalie, avvisi, titoli) in una stringa."""
    parti: list[str] = []
    for elementi in (at.markdown, at.caption, at.info, at.warning, at.error, at.success, at.subheader, at.title):
        for e in elementi:
            parti.append(str(e.value))
            titolo = getattr(e.proto, "title", "") if hasattr(e, "proto") else ""
            if titolo:
                parti.append(str(titolo))
    for tabella in at.table:
        parti.extend(tabella.value.astype(str).to_numpy().ravel().tolist())
    return "\n".join(parti)


# Le tabelle si cercano dal testo alternativo (`alt=`): AppTest non registra la chiave dei dataframe.
ALT = {
    "esporta_elenco": "Tabelle dell'esportazione",
    "esporta_dizionario": "Dizionario dei dati",
    "esporta_relazioni": "Relazioni da creare in Power BI",
    "par_registro": "Registro dei parametri",
    "metodo_triage": "Livelli di triage 2019",
    "metodo_preset": "Preset delle regole CdC",
}


def _elemento(at: AppTest, chiave: str):
    trovati = [d for d in at.dataframe if d.proto.alt.startswith(ALT[chiave])]
    assert len(trovati) == 1, f"tabella {chiave}: {len(trovati)} trovate"
    return trovati[0]


def _tabella(at: AppTest, chiave: str) -> pd.DataFrame:
    return _elemento(at, chiave).value


def _scarica(at: AppTest, chiave: str) -> bytes:
    pronto = at.session_state[chiave]
    assert pronto is not None and pronto["dati"], f"file {chiave} non preparato"
    return pronto["dati"]


# --------------------------------------------------------------------------------------------
# Tutte le pagine
# --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("pagina", PAGINE)
def test_pagina_senza_dati(pagina):
    at = _app(pagina=pagina)
    assert not at.exception, _errori(at)
    assert at.title and at.title[0].value


def test_esporta_senza_dati_mostra_stato_vuoto():
    at = _app(pagina=ESPORTA)
    assert any("Nessun dato elaborato" in (i.proto.title or "") for i in at.info)
    assert at.button(key="pulsante_esporta_vuoto")
    assert not at.download_button


def test_pagine_informative_si_leggono_senza_dati():
    at = _app(pagina=METODO)
    assert len(at.tabs) == 7
    testo = _testo(at)
    for parola in ("Mediana e 90° percentile", "ESP 2013", "p-median", "Erlang C", "DM 77/2022",
                   "Nessuna relazione di causa", "Il valore tariffario non è un risparmio", "CC BY 4.0"):
        assert parola in testo, parola
    at = _app(pagina=PRIVACY)
    testo = _testo(at)
    for parola in ("HMAC-SHA256", "solo dati aggregati", "Non è un dispositivo medico", "pip install"):
        assert parola.lower() in testo.lower() or any(parola in c.value for c in at.code), parola
    assert at.table, "manca il riepilogo della sessione"
    at = _app(pagina=PARAMETRI)
    assert len(_tabella(at, "par_registro")) == len(config.registro())


@pytest.mark.parametrize("pagina", PAGINE)
def test_pagina_con_demo_solo_aggregati(demo, pagina):
    at = _app(_stato_demo(demo), pagina)
    assert not at.exception, _errori(at)
    righe = len(demo["grezzo"])
    pseudonimi = set(demo["risultato"].fact["id_paziente"].dropna().astype(str))
    for elemento in [*at.dataframe, *at.table]:
        df = elemento.value
        assert len(df) < righe / 10, f"tabella troppo lunga in {pagina}: {len(df)} righe"
        celle = set(df.astype(str).to_numpy().ravel().tolist())
        assert not celle & pseudonimi, f"identificativi di pazienti a schermo in {pagina}"


# --------------------------------------------------------------------------------------------
# Esporta
# --------------------------------------------------------------------------------------------

def test_esporta_elenco_e_dizionario(demo):
    at = _app(_stato_demo(demo), ESPORTA)
    elenco = _tabella(at, "esporta_elenco")
    assert elenco["Tabella"].iloc[0] == "fact_accessi"
    assert elenco.set_index("Tabella").loc["fact_accessi", "Righe"] == "90.842"
    assert {"dim_calendario", "dim_comune", "dim_cdc_classe"} <= set(elenco["Tabella"])
    dizionario = _tabella(at, "esporta_dizionario")
    assert list(dizionario.columns) == ["Tabella", "Colonna", "Tipo", "Descrizione"]
    assert len(dizionario) == len(export.dizionario_dati(demo["risultato"]))
    relazioni = _tabella(at, "esporta_relazioni")
    assert ("fact_accessi", "data_arrivo", "dim_calendario", "data") in set(map(tuple, relazioni.to_numpy()))
    # nessun file preparato prima di un clic
    assert at.session_state.get("esporta_file_zip") is None
    assert at.session_state.get("esporta_file_excel") is None
    assert [b.label for b in at.download_button] == ["Scarica il dizionario (CSV)"]


def test_esporta_zip_ed_excel(demo):
    at = _app(_stato_demo(demo), ESPORTA)
    at.button(key="esporta_prepara_zip").click().run()
    assert not at.exception, _errori(at)
    dati = _scarica(at, "esporta_file_zip")
    with zipfile.ZipFile(io.BytesIO(dati)) as zf:
        nomi = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
        fact = pd.read_parquet(io.BytesIO(zf.read("fact_accessi.parquet")))
    assert {"manifest.json", "dizionario_dati.csv", "LEGGIMI.txt", "fact_accessi.parquet",
            "fact_accessi.csv", "dim_calendario.parquet"} <= nomi
    assert manifest["pubblicabile"] is False and manifest["csv"]["separatore"] == ";"
    assert len(fact) == 90842
    assert any(b.label.startswith("Scarica lo zip") for b in at.download_button)

    at.button(key="esporta_prepara_excel").click().run()
    assert not at.exception, _errori(at)
    xlsx = _scarica(at, "esporta_file_excel")
    assert xlsx[:2] == b"PK"
    with zipfile.ZipFile(io.BytesIO(xlsx)) as zf:
        assert "xl/workbook.xml" in zf.namelist()
    assert any(b.label.startswith("Scarica il file Excel") for b in at.download_button)
    # lo zip preparato prima resta disponibile
    assert any(b.label.startswith("Scarica lo zip") for b in at.download_button)


def test_esporta_pubblicabile_solo_aggregati(demo):
    at = _app(_stato_demo(demo), ESPORTA)
    at.button(key="esporta_prepara_zip").click().run()
    assert at.session_state["esporta_file_zip"] is not None
    at.toggle(key="esporta_pubblicabile").set_value(True).run()
    assert not at.exception, _errori(at)
    # il file preparato con le scelte precedenti non è più offerto
    assert at.session_state.get("esporta_file_zip") is None
    assert not any(b.label.startswith("Scarica lo zip") for b in at.download_button)
    elenco = set(_tabella(at, "esporta_elenco")["Tabella"])
    assert not elenco & {"fact_accessi", "dim_paziente"}
    assert {"agg_accessi_giorno", "agg_residenza", "agg_cdc_motivi"} <= elenco
    assert "k = 10" in _testo(at)

    at.button(key="esporta_prepara_zip").click().run()
    dati = _scarica(at, "esporta_file_zip")
    with zipfile.ZipFile(io.BytesIO(dati)) as zf:
        nomi = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
        agg = pd.read_parquet(io.BytesIO(zf.read("agg_accessi_giorno.parquet")))
    assert not any(n.split(".")[0] in export.TABELLE_PERSONALI for n in nomi)
    assert manifest["pubblicabile"] is True and manifest["protezione"]["k_min_celle"] == 10
    accessi = pd.to_numeric(agg["accessi"], errors="coerce").dropna()
    assert not ((accessi > 0) & (accessi < 10)).any()
    assert agg["accessi"].isna().any()                      # qualche cella è stata davvero oscurata

    at.button(key="esporta_prepara_excel").click().run()
    assert _scarica(at, "esporta_file_excel")[:2] == b"PK"


def test_esporta_k_dai_parametri_e_arrotondamento(demo):
    parametri = config.carica_parametri({"generale.k_min_celle": 5})
    at = _app(_stato_demo(demo, parametri=parametri), ESPORTA)
    at.toggle(key="esporta_pubblicabile").set_value(True).run()
    assert "k = 5" in _testo(at)
    at.segmented_control(key="esporta_metodo").set_value("arrotonda5").run()
    assert not at.exception, _errori(at)
    at.button(key="esporta_prepara_zip").click().run()
    with zipfile.ZipFile(io.BytesIO(_scarica(at, "esporta_file_zip"))) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        agg = pd.read_parquet(io.BytesIO(zf.read("agg_accessi_giorno.parquet")))
    assert manifest["protezione"]["k_min_celle"] == 5
    assert manifest["protezione"]["metodo"] == "arrotonda5"
    accessi = pd.to_numeric(agg["accessi"], errors="coerce").dropna()
    piccoli = accessi[accessi < 5]
    assert ((piccoli == 0) | (piccoli % 5 == 0)).all()


def test_esporta_un_solo_tipo_di_csv(demo):
    at = _app(_stato_demo(demo), ESPORTA)
    assert sorted(at.session_state["esporta_formati"]) == ["CSV italiano", "Parquet"]
    at.pills(key="esporta_formati").set_value(["Parquet", "CSV italiano", "CSV"]).run()
    assert not at.exception, _errori(at)
    assert sorted(at.session_state["esporta_formati"]) == ["CSV", "Parquet"]
    at.pills(key="esporta_formati").set_value([]).run()
    assert at.button(key="esporta_prepara_zip").disabled


def test_esporta_risultati_rete_senza_toccare_il_risultato(demo):
    rete = {
        "valutazione": {
            "kpi": {"sedi": 2, "km_medio": 5.2, "preset_costi": "base"},
            "sedi": pd.DataFrame({"sede": pd.Series(["016024", "016091"], dtype="string"),
                                  "tipo": ["Hub", "Spoke"], "abitanti": [52000, 18000]}),
        },
        "sedi_scelte": ["016024", "016091"],
    }
    at = _app(_stato_demo(demo, rete=rete), ESPORTA)
    elenco = set(_tabella(at, "esporta_elenco")["Tabella"])
    assert {"rete_valutazione_kpi", "rete_valutazione_sedi", "rete_sedi_scelte"} <= elenco
    at.button(key="esporta_prepara_zip").click().run()
    with zipfile.ZipFile(io.BytesIO(_scarica(at, "esporta_file_zip"))) as zf:
        sedi = pd.read_parquet(io.BytesIO(zf.read("rete_valutazione_sedi.parquet")))
        manifest = json.loads(zf.read("manifest.json"))
    assert sedi["sede"].tolist() == ["016024", "016091"]          # codici con lo zero iniziale
    assert "rete_valutazione_sedi" in manifest["tabelle_extra"]
    # l'oggetto risultato condiviso non è stato modificato
    assert "tabelle_extra" not in demo["risultato"].meta


def test_funzioni_di_esportazione_dirette(demo):
    ris = demo["risultato"]
    zip_completo = export.esporta_zip(ris, ("parquet",), False)
    zip_pubblicabile = export.esporta_zip(ris, ("csv",), True, csv_italiano=True, k=10)
    excel = export.esporta_excel(ris, True, k=10)
    for dati in (zip_completo, zip_pubblicabile, excel):
        assert len(dati) > 1000 and dati[:2] == b"PK"
    with zipfile.ZipFile(io.BytesIO(zip_pubblicabile)) as zf:
        assert "agg_accessi_mese.csv" in zf.namelist()
        assert "fact_accessi.csv" not in zf.namelist()


# --------------------------------------------------------------------------------------------
# Parametri
# --------------------------------------------------------------------------------------------

def test_parametri_modifica_e_ripristino():
    at = _app(pagina=PARAMETRI)
    v = at.session_state["par_versione"]
    at.number_input(key=f"par_k_{v}").set_value(5)
    at.text_input(key=f"par_fasce_{v}").set_value("0, 18, 65")
    at.text_input(key=f"par_soglie_{v}").set_value("4; 6.5; 12")
    at.number_input(key=f"par_ritorno_{v}").set_value(48)
    at.segmented_control(key=f"par_costi_{v}").set_value("alto")
    at.form_submit_button(key=f"par_applica_{v}").click().run()
    assert not at.exception, _errori(at)
    par = at.session_state["parametri"]
    assert par["generale"]["k_min_celle"] == 5
    assert par["eta"]["fasce"] == [0, 18, 65]
    assert par["tempi"]["soglie_permanenza_ore"] == [4, 6.5, 12]
    assert par["pazienti"]["ritorno_entro_ore"] == 48
    assert par["costi"]["preset"] == "alto"
    assert any("Parametri aggiornati" in s.value for s in at.success)
    assert at.session_state["par_versione"] == v + 1
    # le modifiche si vedono nel registro e nella pagina Metodo
    registro = _tabella(at, "par_registro")
    assert registro.set_index("Parametro").loc["generale.k_min_celle", "Modificato"]
    at.switch_page(METODO).run()
    assert "Ritorni entro 48 ore" in _testo(at)
    # ripristino dei predefiniti
    at.switch_page(PARAMETRI).run()
    at.button(key="par_ripristina").click().run()
    assert not at.exception, _errori(at)
    assert at.session_state["parametri"] == config.carica_parametri()


def test_parametri_valori_non_validi():
    at = _app(pagina=PARAMETRI)
    v = at.session_state["par_versione"]
    at.text_input(key=f"par_soglie_{v}").set_value("4, sei")
    at.form_submit_button(key=f"par_applica_{v}").click().run()
    assert not at.exception, _errori(at)
    assert any("non è un numero" in e.value for e in at.error)
    assert at.session_state["parametri"] == config.carica_parametri()


def test_parametri_filtri_del_registro():
    at = _app(pagina=PARAMETRI)
    at.multiselect(key="par_filtro_sezioni").set_value(["costi"]).run()
    registro = _tabella(at, "par_registro")
    assert len(registro) and registro["Parametro"].str.startswith("costi.").all()
    at.pills(key="par_filtro_stati").set_value(["Fonte"]).run()
    registro = _tabella(at, "par_registro")
    assert len(registro) and all(list(s) == ["Fonte"] for s in registro["Stato"])


def test_parametri_file_yaml():
    at = _app(pagina=PARAMETRI)
    assert any(b.label == "Scarica i parametri (YAML)" for b in at.download_button)
    v = at.session_state["par_versione"]
    testo = (b"generale:\n  k_min_celle: 7\nrete:\n  fattore_strada: 1.4\n"
             b"code:\n  tempo_visita_min: 999\nsconosciuto: 3\n")
    at.file_uploader(key=f"par_file_{v}").upload("parametri.yaml", testo, "application/x-yaml")
    at.run()
    at.button(key="par_applica_file").click().run()
    assert not at.exception, _errori(at)
    par = at.session_state["parametri"]
    predefiniti = config.carica_parametri()
    assert par["generale"]["k_min_celle"] == 7
    assert par["rete"]["fattore_strada"] == 1.4
    assert par["code"]["tempo_visita_min"] == predefiniti["code"]["tempo_visita_min"]   # fuori dall'intervallo
    avvisi = " ".join(w.value for w in at.warning)
    assert "Caricati 2 valori" in avvisi and "sconosciuto" in avvisi and "fuori dall'intervallo" in avvisi


def test_parametri_file_scaricato_si_ricarica(tmp_path):
    # la pagina scarica i parametri con config.salva_parametri: lo stesso file si ricarica senza scarti
    modificati = config.carica_parametri({"generale.k_min_celle": 6, "eta.fasce": [0, 18, 65],
                                          "triage.attesa_massima_min": {3: 45}})
    file = config.salva_parametri(modificati, tmp_path / "parametri.yaml")
    at = _app(pagina=PARAMETRI)
    v = at.session_state["par_versione"]
    at.file_uploader(key=f"par_file_{v}").upload("parametri.yaml", file.read_bytes(), "application/x-yaml")
    at.run()
    at.button(key="par_applica_file").click().run()
    assert not at.exception, _errori(at)
    assert any("Caricati" in s.value for s in at.success), [w.value for w in at.warning]
    assert at.session_state["parametri"] == modificati


def test_parametri_yaml_non_valido():
    at = _app(pagina=PARAMETRI)
    v = at.session_state["par_versione"]
    at.file_uploader(key=f"par_file_{v}").upload("rotto.yaml", b"generale: [1, 2\n", "application/x-yaml")
    at.run()
    at.button(key="par_applica_file").click().run()
    assert not at.exception, _errori(at)
    assert any("non si può usare" in e.value for e in at.error)


def test_parametri_valgono_alla_prossima_elaborazione(demo):
    at = _app(_stato_demo(demo), PARAMETRI)
    v = at.session_state["par_versione"]
    at.number_input(key=f"par_ritorno_{v}").set_value(48)
    at.form_submit_button(key=f"par_applica_{v}").click().run()
    assert any("cambiati dopo l'ultima elaborazione" in w.value for w in at.warning)
    at.switch_page(ELABORAZIONE).run()
    vd = at.session_state["versione_dati"]
    at.button(key=f"elab_avvia_{vd}").click().run(timeout=TEMPO_LUNGO)
    assert not at.exception, _errori(at)
    assert at.session_state["risultato"].parametri["pazienti"]["ritorno_entro_ore"] == 48
    at.switch_page(PARAMETRI).run()
    assert not any("cambiati dopo l'ultima elaborazione" in w.value for w in at.warning)


# --------------------------------------------------------------------------------------------
# Metodo e Privacy
# --------------------------------------------------------------------------------------------

def test_metodo_triage_con_colori_della_codifica():
    from ptcdc import codes

    at = _app(pagina=METODO)
    triage = _tabella(at, "metodo_triage")
    assert len(triage) == 5
    assert list(triage["Livello 2019"].iloc[0]) == ["1 Rosso"]
    colori = {livello[0]: list(c) for livello, c in zip(triage["Livello 2019"], triage["Colori del sistema precedente"],
                                                         strict=True)}
    assert colori["2 Arancione"] == ["Giallo"] and colori["3 Azzurro"] == [] and colori["5 Bianco"] == ["Bianco"]
    assert triage["Attesa massima"].iloc[0] == "immediato"
    # i colori dei badge sono quelli della codifica di ptcdc
    configurazione = json.loads(_elemento(at, "metodo_triage").proto.columns)
    for colonna, variante in (("Livello 2019", "numerico_5"), ("Colori del sistema precedente", "colori_4")):
        opzioni = configurazione[colonna]["type_config"]["options"]
        codifica = codes.tabella_codifica("triage", variante)
        attesi = dict(zip(codifica["etichetta"].astype(str), codifica["colore"].astype(str), strict=True))
        assert {o["value"]: o["color"] for o in opzioni} == attesi


def test_metodo_con_demo_e_parametri(demo):
    parametri = config.carica_parametri({"rete.abitanti_hub": 50000, "cdc.quota_base": 0.4})
    at = _app(_stato_demo(demo, parametri=parametri), METODO)
    testo = _testo(at)
    assert "90.842 accessi elaborati" in testo
    assert "preset CdC «originale»" in testo
    assert "almeno 50.000 abitanti" in testo
    assert "quota base è 40%" in testo
    preset = _tabella(at, "metodo_preset")
    assert preset.set_index("Preset").loc["originale", "In uso"]


def test_privacy_stato_e_dimentica(demo):
    valori = _stato_demo(demo, esporta_file_zip={"firma": (), "dati": b"PK...", "nome": "prova.zip"})
    at = _app(valori, PRIVACY)
    riepilogo = at.table[0].value.astype(str).to_numpy().ravel().tolist()
    assert any("Attiva" in c for c in riepilogo)
    assert any("k = 10" in c for c in riepilogo)
    segreto = at.session_state["segreto"]
    at.button(key="privacy_dimentica").click().run()
    assert not at.exception, _errori(at)
    assert at.session_state["risultato"] is None and at.session_state["grezzo"] is None
    assert at.session_state["segreto"] != segreto and len(at.session_state["segreto"]) >= 16
    assert "esporta_file_zip" not in at.session_state
    assert any("dimenticati" in s.value for s in at.success)


def test_privacy_demo_online(monkeypatch):
    monkeypatch.setenv("PTCDC_DEMO", "1")
    at = _app(pagina=PRIVACY)
    assert any("solo dati sintetici" in (e.proto.title or "").lower() for e in at.error)
