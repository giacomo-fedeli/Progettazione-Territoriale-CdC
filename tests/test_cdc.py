"""Test del motore di regole CdC (cdc.py) con piccole tabelle scritte a mano."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from ptcdc import cdc
from ptcdc.contract import CDC_CLASSI, DTYPE_FACT, verifica_fact

COMP, NCL, NCOMP = CDC_CLASSI


def _fact(righe: list[dict]) -> pd.DataFrame:
    """Fact conforme al contratto: le colonne non indicate restano vuote."""
    n = len(righe)
    dati = pd.DataFrame(righe) if righe else pd.DataFrame()
    out = {}
    for col, dtype in DTYPE_FACT.items():
        valori = dati[col].tolist() if col in dati.columns else [None] * n
        if dtype.startswith("datetime64"):
            out[col] = pd.Series(pd.to_datetime(pd.Series(valori, dtype="object"))).astype(dtype)
        else:
            out[col] = pd.Series(valori, dtype="object").astype(dtype)
    df = pd.DataFrame(out)
    assert verifica_fact(df) == []
    return df


def _ok(**extra) -> dict:
    """Accesso che soddisfa tutti i criteri del preset originale."""
    base = {"triage_ingresso_livello": 4, "triage_uscita_livello": 4, "esito": "1",
            "diagnosi_principale": "4659", "diagnosi_secondaria": None, "trattamento_min": 30.0,
            "dt_arrivo": "2025-03-04 10:00", "data_arrivo": "2025-03-04", "valore_prestazioni_eur": 10.0,
            "responsabile_invio": "6", "modalita_arrivo_gruppo": "Autonomo", "modalita_arrivo": "3",
            "problema_principale": "23"}
    base.update(extra)
    return base


# ---------------------------------------------------------------------------------------------------------------
# Preset
# ---------------------------------------------------------------------------------------------------------------

def test_elenco_e_carica_preset():
    nomi = [p["nome"] for p in cdc.elenco_preset()]
    assert nomi[:3] == ["originale", "problema_principale", "minimo"]
    p = cdc.carica_preset("originale")
    assert [c["id"] for c in p["criteri"]] == ["triage_ingresso", "diagnosi_principale", "esito",
                                               "durata_trattamento", "triage_uscita", "diagnosi_secondaria"]
    durata = p["criteri"][3]
    assert durata["attivo"] and durata["facoltativo"] and durata["soglia"] == 120
    assert p["criteri"][5]["se_mancante"] == "ignora"
    pp = cdc.carica_preset("problema_principale")
    assert pp["criteri"][0]["valori"][0] == "01"  # codici come testo, con lo zero
    assert cdc.carica_preset(p) == p


def test_preset_non_validi():
    with pytest.raises(ValueError, match="non trovato"):
        cdc.carica_preset("inesistente")
    with pytest.raises(ValueError, match="tipo"):
        cdc.carica_preset({"criteri": [{"id": "a", "campo": "esito", "tipo": "uguale"}]})
    with pytest.raises(ValueError, match="ripetuti"):
        cdc.carica_preset({"criteri": [{"id": "a", "campo": "esito", "tipo": "in_insieme", "valori": ["1"]}] * 2})
    with pytest.raises(ValueError, match="id non valido"):
        cdc.carica_preset({"criteri": [{"id": "classe", "campo": "esito", "tipo": "in_insieme", "valori": ["1"]}]})
    with pytest.raises(ValueError, match="soglia"):
        cdc.carica_preset({"criteri": [{"id": "a", "campo": "attesa_min", "tipo": "massimo"}]})
    with pytest.raises(ValueError, match="se_mancante"):
        cdc.carica_preset({"criteri": [{"id": "a", "campo": "esito", "tipo": "in_insieme", "valori": ["1"],
                                        "se_mancante": "forse"}]})


def test_tabella_criteri_leggibile():
    t = cdc.tabella_criteri("problema_principale")
    assert list(t["id"]) == ["problema_principale", "modalita_arrivo", "triage_ingresso", "esito"]
    assert "non classificabili: 6, 7" in t.loc[3, "regola"]
    assert str(t["regola"].dtype) == "string"


# ---------------------------------------------------------------------------------------------------------------
# Regole ICD-9-CM
# ---------------------------------------------------------------------------------------------------------------

def test_valuta_icd9_prefisso_piu_lungo_e_predefinito():
    regole = pd.DataFrame({"prefisso": ["123", "1234", "12345", "034"],
                           "compatibile": ["vero", "falso", "vero", "falso"],
                           "motivo": ["base", "eccezione", "eccezione dell'eccezione", "zero iniziale"]})
    codici = pd.Series(["1231", "1234", "12349", "12345", "999", None, "12.34", "0340", "340", "AB1"],
                       index=list("abcdefghij"), dtype="string")
    r = cdc.valuta_icd9(codici, regole=regole, predefinito=True)
    assert list(r.index) == list("abcdefghij")
    assert str(r["compatibile"].dtype) == "boolean" and str(r["motivo"].dtype) == "string"
    attesi = [True, False, False, True, True, pd.NA, False, False, True, pd.NA]
    assert r["compatibile"].tolist() == attesi
    assert r.loc["a", "prefisso"] == "123" and r.loc["d", "prefisso"] == "12345"
    assert r.loc["e", "motivo"] == cdc.MOTIVO_SENZA_REGOLA
    assert r.loc["j", "motivo"] == cdc.MOTIVO_CODICE_NON_VALIDO
    # gli zeri iniziali contano: 0340 e 340 sono codici diversi
    assert r.loc["h", "motivo"] == "zero iniziale" and r.loc["i", "motivo"] == cdc.MOTIVO_SENZA_REGOLA
    # predefinito falso o non valutabile
    r2 = cdc.valuta_icd9(pd.Series(["999"]), regole=regole, predefinito=None)
    assert r2["compatibile"].isna().all()
    r3 = cdc.valuta_icd9(pd.Series(["999", "AB1"]), regole=regole, predefinito=False, se_non_valido="predefinito")
    assert r3["compatibile"].tolist() == [False, False]


def test_valuta_icd9_regole_del_pacchetto():
    r = cdc.valuta_icd9(pd.Series(["0201", "0209", "020", "800", "V700", "V27", "E930", "E800", "5304", "4659"],
                                  dtype="string"))
    assert r["compatibile"].tolist() == [False, False, False, False, True, False, True, False, False, True]


def test_regole_aggiuntive_e_preset():
    codici = pd.Series(["04331", "0430", "4659", None], dtype="string")
    base = cdc.valuta_icd9(codici)
    assert base["compatibile"].tolist() == [True, True, True, pd.NA]
    pres = cdc.valuta_icd9_preset(codici, "originale", "diagnosi_principale")
    assert pres["compatibile"].tolist() == [pd.NA, True, True, pd.NA]  # 0433x non valutabile nel preset
    assert pres.loc[0, "prefisso"] == "0433"
    with pytest.raises(ValueError):
        cdc.valuta_icd9_preset(codici, "originale", "esito")
    p = cdc.modifica_criterio("minimo", "esito", attivo=False)
    p["criteri"].append({"id": "dx", "campo": "diagnosi_principale", "tipo": "regole_icd9",
                         "regole": [{"prefisso": "465", "compatibile": "falso", "motivo": "prova"}],
                         "predefinito": None})
    out = cdc.classifica(_fact([_ok(), _ok(diagnosi_principale="0059")]), p)
    assert out["cdc_dx"].tolist() == [False, pd.NA]


# ---------------------------------------------------------------------------------------------------------------
# Classificazione
# ---------------------------------------------------------------------------------------------------------------

@pytest.fixture
def fact_esempio() -> pd.DataFrame:
    return _fact([
        _ok(),                                                     # 0 compatibile
        _ok(triage_ingresso_livello=2),                            # 1 giallo: non compatibile
        _ok(trattamento_min=None, esito="7"),                      # 2 senza dimissione: non classificabile
        _ok(triage_ingresso_livello=0, esito="9"),                 # 3 deceduto: falso, non vuoto
        _ok(triage_ingresso_livello=None, triage_uscita_livello=None),  # 4 triage mancante
        _ok(diagnosi_secondaria="V700"),                           # 5 secondaria compatibile
        _ok(diagnosi_secondaria="800"),                            # 6 secondaria trauma: non compatibile
        _ok(diagnosi_principale=None, triage_uscita_livello=2),    # 7 vuoto prima, falso dopo
        _ok(trattamento_min=180.0),                                # 8 durata lunga
        _ok(diagnosi_principale="XYZ"),                            # 9 codice non valido: non classificabile
    ])


def test_classifica_classi_e_motivi(fact_esempio):
    out = cdc.classifica(fact_esempio, "originale")
    assert list(out["cdc_classe"]) == [COMP, NCOMP, NCL, NCOMP, NCL, COMP, NCOMP, NCOMP, NCOMP, NCL]
    m = out["cdc_motivo"]
    assert m.isna()[[0, 5]].all()
    assert m[1] == "Triage in ingresso verde o bianco"
    assert m[2] == "Trattamento entro 120 minuti (criterio facoltativo)"
    assert m[3] == "Triage in ingresso verde o bianco"
    assert m[4] == "Triage in ingresso verde o bianco"
    assert m[6] == "Diagnosi secondaria compatibile (se presente)"
    assert m[7] == "Triage in uscita verde o bianco"  # il primo falso vince sul primo vuoto
    assert m[8] == "Trattamento entro 120 minuti (criterio facoltativo)"
    assert m[9] == "Diagnosi principale compatibile"
    # triage 0 (deceduto) è falso, non vuoto
    valore = out.loc[3, "cdc_triage_ingresso"]
    assert not pd.isna(valore) and not bool(valore)
    assert out["cdc_triage_ingresso"].isna().sum() == 1
    # secondaria mancante: colonna vuota ma non rende l'accesso non classificabile
    assert out.loc[0, "cdc_diagnosi_secondaria"] is pd.NA
    # tipi
    for c in [c for c in out.columns if c.startswith("cdc_") and c not in ("cdc_classe", "cdc_motivo")]:
        assert str(out[c].dtype) == "boolean"
    assert str(out["cdc_classe"].dtype) == "string" and str(out["cdc_motivo"].dtype) == "string"
    assert verifica_fact(out) == []
    # la fact di partenza non cambia
    assert not any(c.startswith("cdc_") for c in fact_esempio.columns)
    info = out.attrs["cdc"]
    assert info["preset"] == "originale" and len(info["criteri"]) == 6 and info["saltati"] == []


def test_classifica_sostituisce_colonne_cdc(fact_esempio):
    out = cdc.classifica(cdc.classifica(fact_esempio, "originale"), "minimo")
    cols = [c for c in out.columns if c.startswith("cdc_")]
    assert cols == ["cdc_triage_ingresso", "cdc_esito", "cdc_classe", "cdc_motivo"]
    assert out.attrs["cdc"]["preset"] == "minimo"


def test_criterio_saltato_se_campo_vuoto():
    fact = _fact([_ok(), _ok(trattamento_min=500.0)])
    fact["diagnosi_principale"] = pd.Series([None, None], dtype="string")
    out = cdc.classifica(fact.drop(columns=["triage_uscita_livello"]), "originale")
    saltati = {s["id"]: s["motivo"] for s in out.attrs["cdc"]["saltati"]}
    assert saltati == {"diagnosi_principale": "campo vuoto in tutta la tabella",
                       "triage_uscita": "campo assente",
                       "diagnosi_secondaria": "campo vuoto in tutta la tabella"}
    assert "cdc_diagnosi_principale" not in out.columns
    assert list(out["cdc_classe"]) == [COMP, NCOMP]


def test_nessun_criterio_valutabile():
    out = cdc.classifica(_fact([{}, {}]), "minimo")
    assert (out["cdc_classe"] == NCL).all()
    assert (out["cdc_motivo"] == cdc.MOTIVO_NESSUN_CRITERIO).all()


def test_tabella_vuota():
    out = cdc.classifica(_fact([]), "originale")
    assert len(out) == 0 and "cdc_classe" in out.columns
    assert cdc.riepilogo_classi(out)["accessi"].sum() == 0


def test_se_mancante_e_valori_non_classificabili():
    fact = _fact([_ok(esito="1"), _ok(esito="7"), _ok(esito=None), _ok(esito="2"), _ok(esito="8")])
    out = cdc.classifica(fact, "minimo")
    assert list(out["cdc_classe"]) == [COMP, NCL, NCL, NCOMP, COMP]
    base = {"id": "esito", "campo": "esito", "tipo": "in_insieme", "valori": [1, 8]}  # interi: confronto come testo
    assert list(cdc.classifica(fact, {"criteri": [{**base, "se_mancante": "vero"}]})["cdc_classe"]) == \
        [COMP, NCOMP, COMP, NCOMP, COMP]
    assert list(cdc.classifica(fact, {"criteri": [{**base, "se_mancante": "falso"}]})["cdc_classe"]) == \
        [COMP, NCOMP, NCOMP, NCOMP, COMP]
    ign = cdc.classifica(fact, {"criteri": [{**base, "se_mancante": "ignora"}]})
    assert list(ign["cdc_classe"]) == [COMP, NCOMP, COMP, NCOMP, COMP]
    assert ign["cdc_esito"].isna().tolist() == [False, False, True, False, False]


def test_codici_confrontati_come_testo():
    fact = _fact([_ok(problema_principale="01"), _ok(problema_principale="1"), _ok(problema_principale="23")])
    out = cdc.classifica(fact, {"criteri": [{"id": "pp", "campo": "problema_principale", "tipo": "non_in_insieme",
                                             "valori": ["01", "10"]}]})
    assert list(out["cdc_classe"]) == [NCOMP, COMP, COMP]
    # 23.0 scritto come numero nel preset vale "23" (mai "23.0")
    out = cdc.classifica(fact, {"criteri": [{"id": "pp", "campo": "problema_principale", "tipo": "in_insieme",
                                             "valori": [23.0]}]})
    assert list(out["cdc_classe"]) == [NCOMP, NCOMP, COMP]
    # su un campo numerico i valori testuali vengono confrontati come numeri
    out = cdc.classifica(fact, {"criteri": [{"id": "t", "campo": "triage_ingresso_livello", "tipo": "in_insieme",
                                             "valori": ["4", "5"]}]})
    assert (out["cdc_classe"] == COMP).all()


def test_orario_richiede_data_ora():
    fact = _fact([_ok(ora_arrivo=10)])
    with pytest.raises(ValueError, match="data-ora"):
        cdc.classifica(fact, {"criteri": [{"id": "o", "campo": "ora_arrivo", "tipo": "orario"}]})


def test_massimo_minimo():
    fact = _fact([_ok(attesa_min=10.0), _ok(attesa_min=60.0), _ok(attesa_min=None)])
    out = cdc.classifica(fact, {"criteri": [
        {"id": "breve", "campo": "attesa_min", "tipo": "massimo", "soglia": 30},
        {"id": "eta", "campo": "eta", "tipo": "minimo", "valore": 18, "attivo": False},
    ]})
    assert out["cdc_breve"].tolist()[:2] == [True, False] and out["cdc_breve"].isna().tolist()[2]
    assert list(out["cdc_classe"]) == [COMP, NCOMP, NCL]
    assert out.attrs["cdc"]["spenti"][0]["id"] == "eta"


def test_criterio_orario_con_festivi():
    fact = _fact([
        _ok(dt_arrivo="2025-03-03 10:00"),   # lunedì
        _ok(dt_arrivo="2025-03-09 10:00"),   # domenica
        _ok(dt_arrivo="2025-03-03 20:00"),   # lunedì, ora di chiusura (esclusa)
        _ok(dt_arrivo="2025-12-25 10:00"),   # Natale (giovedì)
        _ok(dt_arrivo="2025-04-21 10:00"),   # lunedì dell'Angelo
        _ok(dt_arrivo=None),
    ])
    out = cdc.classifica(fact, {"criteri": [{"id": "spoke", "tipo": "orario", "parametro": "cdc.orario_spoke"}]})
    assert out["cdc_spoke"].tolist()[:5] == [True, False, False, False, False]
    assert out["cdc_spoke"].isna().tolist() == [False] * 5 + [True]
    aperto = cdc.classifica(fact, {"criteri": [{"id": "h", "tipo": "orario", "giorni": [1, 2, 3, 4, 5, 6],
                                                "inizio": 8, "fine": 20, "aperto_festivi": True}]})
    assert aperto["cdc_h"].tolist()[:5] == [True, False, False, True, True]


def test_festivi_di_ripiego():
    fest = cdc._festivi_italiani([2022, 2024, 2025, 2026], ["12-07", "2025-06-24"])
    for d in (date(2022, 4, 17), date(2022, 4, 18), date(2024, 3, 31), date(2025, 4, 20), date(2026, 4, 5),
              date(2026, 4, 6), date(2026, 10, 4), date(2025, 6, 2), date(2024, 12, 7), date(2025, 6, 24)):
        assert d in fest
    assert date(2025, 10, 4) not in fest


def test_modifica_criterio_spegne_la_durata(fact_esempio):
    senza = cdc.modifica_criterio("originale", "durata_trattamento", attivo=False)
    out = cdc.classifica(fact_esempio, senza)
    assert "cdc_durata_trattamento" not in out.columns
    assert out.loc[8, "cdc_classe"] == COMP
    soglia = cdc.modifica_criterio("originale", "durata_trattamento", soglia=200)
    assert cdc.classifica(fact_esempio, soglia).loc[8, "cdc_classe"] == COMP
    with pytest.raises(ValueError):
        cdc.modifica_criterio("originale", "inesistente", attivo=False)


# ---------------------------------------------------------------------------------------------------------------
# Rapporti aggregati
# ---------------------------------------------------------------------------------------------------------------

def test_imbuto_sequenziale(fact_esempio):
    out = cdc.classifica(fact_esempio, "originale")
    imb = cdc.imbuto(out)
    assert list(imb["criterio"]) == ["tutti", "triage_ingresso", "diagnosi_principale", "esito",
                                     "durata_trattamento", "triage_uscita", "diagnosi_secondaria"]
    assert list(imb["rimasti"]) == [10, 7, 5, 5, 3, 3, 2]
    assert list(imb["esclusi"]) == [0, 3, 2, 0, 2, 0, 1]
    assert list(imb["non_valutabili"]) == [0, 1, 2, 0, 1, 0, 0]
    assert (imb["falsi"] + imb["non_valutabili"] == imb["esclusi"]).all()
    assert imb["rimasti"].iloc[-1] == (out["cdc_classe"] == COMP).sum()
    assert imb.loc[0, "quota_rimasti"] == 1.0
    # ordine di presentazione diverso, stesso punto d'arrivo
    imb2 = cdc.imbuto(out, ordine=["diagnosi_secondaria", "triage_uscita"])
    assert imb2["criterio"].iloc[1] == "diagnosi_secondaria" and imb2["rimasti"].iloc[-1] == 2
    # ricalcolo senza colonne cdc_ (stesso risultato)
    assert list(cdc.imbuto(fact_esempio, "originale")["rimasti"]) == list(imb["rimasti"])


def test_imbuto_con_preset_diverso_ricalcola(fact_esempio):
    # la tabella classificata con "minimo" ha una colonna cdc_esito con un'altra definizione
    con_minimo = cdc.classifica(fact_esempio, "minimo")
    atteso = cdc.imbuto(cdc.classifica(fact_esempio, "originale"))
    assert list(cdc.imbuto(con_minimo, "originale")["rimasti"]) == list(atteso["rimasti"])
    # senza informazioni sul preset (tabella riletta da file) si usano le colonne presenti
    riletta = cdc.classifica(fact_esempio, "originale")
    riletta.attrs = {}
    assert list(cdc.imbuto(riletta, "originale")["rimasti"]) == list(atteso["rimasti"])
    with pytest.raises(ValueError, match="Preset"):
        cdc.imbuto(riletta)


def test_dettaglio_criteri(fact_esempio):
    out = cdc.classifica(fact_esempio, "originale")
    d = cdc.dettaglio_criteri(out).set_index("criterio")
    assert d.loc["durata_trattamento", "compatibili_se_spento"] == 2  # righe 2 (vuoto) e 8 (180 min)
    assert d.loc["diagnosi_secondaria", "ignorati"] == 8
    assert d.loc["triage_ingresso", "falsi"] == 2 and d.loc["triage_ingresso", "non_valutabili"] == 1


def test_riepilogo_e_motivi(fact_esempio):
    out = cdc.classifica(fact_esempio, "originale")
    r = cdc.riepilogo_classi(out)
    assert list(r["classe"]) == list(CDC_CLASSI)
    assert list(r["accessi"]) == [2, 3, 5]
    assert r["quota"].sum() == pytest.approx(1.0)
    assert r["valore_prestazioni_eur"].tolist() == [20.0, 30.0, 50.0]
    assert r["quota_valore"].sum() == pytest.approx(1.0)
    m = cdc.motivi(out)
    assert set(m["classe"]) == {NCOMP, NCL}
    assert m["accessi"].sum() == 8
    tri = m[(m["classe"] == NCOMP) & (m["motivo"] == "Triage in ingresso verde o bianco")]
    assert int(tri["accessi"].iloc[0]) == 2 and tri["quota_classe"].iloc[0] == pytest.approx(0.4)
    with pytest.raises(ValueError, match="classificata"):
        cdc.riepilogo_classi(fact_esempio)


def test_scenari():
    righe = [_ok(data_arrivo="2025-01-01")] * 10 + [_ok(trattamento_min=None)] * 4 + \
            [_ok(triage_ingresso_livello=1, data_arrivo="2025-03-14")] * 6
    out = cdc.classifica(_fact(righe), "originale")
    s = cdc.scenari(out)
    assert list(s["quota"]) == [0.3, 0.5, 0.7, 0.7]
    assert list(s["base"]) == [False, True, False, False]
    assert s["scenario"].iloc[-1] == "Ampio"
    assert s["accessi_presi_in_carico"].tolist() == pytest.approx([3, 5, 7, 7 + 0.3 * 4])
    assert s.attrs["giorni"] == 73
    assert s["annui"].tolist() == pytest.approx([v * 5 for v in [3, 5, 7, 8.2]])
    assert s["riduzione_accessi_ps"].iloc[1] == pytest.approx(5 / 20)
    s2 = cdc.scenari(out, {"cdc": {"quote_presa_in_carico": [0.2], "quota_base": 0.4,
                                   "quota_non_classificabili_scenario_ampio": 0.5}}, giorni=365)
    assert list(s2["quota"]) == [0.2, 0.4, 0.4] and s2["base"].tolist() == [False, True, False]
    assert s2["accessi_presi_in_carico"].iloc[-1] == pytest.approx(0.4 * 10 + 0.5 * 4)
    # chiavi puntate e testo YAML come per il registro dei parametri
    s3 = cdc.scenari(out, {"cdc.quote_presa_in_carico": [0.5, 0.9]}, giorni=365)
    assert list(s3["quota"]) == [0.5, 0.9, 0.9] and s3["base"].tolist() == [True, False, False]
    s4 = cdc.scenari(out, "cdc:\n  quota_non_classificabili_scenario_ampio: 0\n")
    assert s4["accessi_presi_in_carico"].iloc[-1] == pytest.approx(7)


def test_quota_da_dati_e_orari():
    righe = [
        _ok(dt_arrivo="2025-03-03 09:00"),                                   # autonomo, lunedì mattina
        _ok(dt_arrivo="2025-03-08 19:30"),                                   # autonomo, sabato sera
        _ok(dt_arrivo="2025-03-09 10:00"),                                   # autonomo, domenica
        _ok(dt_arrivo="2025-04-21 10:00"),                                   # autonomo, festivo
        _ok(dt_arrivo="2025-03-04 23:00"),                                   # autonomo, notte
        _ok(dt_arrivo="2025-03-04 10:00", responsabile_invio="1"),           # inviato dal medico
        _ok(dt_arrivo="2025-03-04 10:00", modalita_arrivo_gruppo="Mezzo di soccorso"),
        _ok(dt_arrivo="2025-03-04 10:00", triage_ingresso_livello=2),        # non compatibile
    ]
    out = cdc.classifica(_fact(righe), "originale")
    q = cdc.quota_da_dati(out)
    assert q["compatibili"] == 7 and q["autonomi"] == 5 and q["autonomi_in_orario_spoke"] == 2
    assert q["quota_stimata"] == pytest.approx(2 / 7)
    assert [p["accessi"] for p in q["passi"]] == [7, 5, 2]
    assert q["note"] == []
    senza = cdc.quota_da_dati(out.drop(columns=["responsabile_invio"]))
    assert senza["autonomi"] == 6 and len(senza["note"]) == 1

    o = cdc.per_orario_cdc(out).set_index("fascia")
    assert o.loc["Orario spoke", "accessi"] == 4 and o.loc["Solo hub", "accessi"] == 3
    assert list(o.index) == ["Orario spoke", "Solo hub"]
    assert o["quota"].sum() == pytest.approx(1.0)

    mat = cdc.matrice_orario_cdc(out)
    pd.testing.assert_frame_equal(mat, cdc.per_orario_cdc(out, matrice=True))
    assert len(mat) == 168 and mat["accessi"].sum() == 7
    cella = mat[(mat["giorno_settimana"] == 2) & (mat["ora"] == 10)]
    assert int(cella["accessi"].iloc[0]) == 2 and bool(cella["in_orario_spoke"].iloc[0])
    assert not mat[(mat["giorno_settimana"] == 7)]["in_orario_spoke"].any()
    assert mat.groupby("giorno_settimana")["giorni"].first().sum() == 50  # dal 3 marzo al 21 aprile


def test_confronta_preset(fact_esempio):
    c = cdc.confronta_preset(fact_esempio, ["originale", "minimo"])
    r = c["riepilogo"].set_index("preset")
    assert r.loc["originale", "compatibili"] == 2
    assert (r[["compatibili", "non_classificabili", "non_compatibili"]].sum(axis=1) == 10).all()
    inc = c["incrocio"]
    assert inc.loc["Totale", "Totale"] == 10
    assert inc.loc[list(CDC_CLASSI), list(CDC_CLASSI)].to_numpy().sum() == 10
    assert inc.loc[COMP, "Totale"] == 2
    assert 0 <= c["concordanza"] <= 1
    solo = cdc.confronta_preset(fact_esempio, ["minimo"])
    assert solo["incrocio"] is None


def test_prestazioni_su_molte_righe():
    n = 200_000
    rng = np.random.default_rng(1)
    fact = _fact([_ok()])
    fact = fact.loc[np.zeros(n, dtype=int)].reset_index(drop=True)
    fact["triage_ingresso_livello"] = pd.array(rng.choice([1, 2, 4, 5], n), dtype="Int64")
    fact["diagnosi_principale"] = pd.array(rng.choice(["4659", "0059", "800", "V700", "7806"], n), dtype="string")
    fact["trattamento_min"] = rng.uniform(0, 300, n)
    out = cdc.classifica(fact, "originale")
    assert len(out) == n
    assert cdc.riepilogo_classi(out)["accessi"].sum() == n
    assert cdc.imbuto(out)["rimasti"].iloc[-1] == (out["cdc_classe"] == COMP).sum()
