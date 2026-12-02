"""Test delle dimensioni del modello a stella (dims.py) con piccole fact scritte a mano."""
from __future__ import annotations

import time
from datetime import date

import numpy as np
import pandas as pd
import pytest

from ptcdc import contract, dims, riferimenti


def _fact(righe: list[dict]) -> pd.DataFrame:
    """Fact del contratto riempita con le righe date (data_arrivo e ora_arrivo derivate da dt_arrivo)."""
    base = contract.fact_vuota()
    df = pd.DataFrame(righe).reindex(columns=list(base.columns))
    for c, tipo in contract.DTYPE_FACT.items():
        df[c] = pd.to_datetime(df[c]).astype(tipo) if tipo.startswith("datetime") else df[c].astype(tipo)
    arrivo = df["dt_arrivo"]
    df["data_arrivo"] = df["data_arrivo"].fillna(arrivo.dt.normalize())
    df["ora_arrivo"] = df["ora_arrivo"].fillna(arrivo.dt.hour.astype("Int64"))
    assert contract.verifica_fact(df) == []
    return df


def _lista(s: pd.Series) -> list:
    return [None if pd.isna(x) else x for x in s.tolist()]


# --- festivi ---------------------------------------------------------------------------------

@pytest.mark.parametrize("anno, attesa", [
    (2019, date(2019, 4, 21)), (2022, date(2022, 4, 17)), (2024, date(2024, 3, 31)), (2025, date(2025, 4, 20)),
    (2026, date(2026, 4, 5)), (2000, date(2000, 4, 23)), (2038, date(2038, 4, 25)), (2285, date(2285, 3, 22)),
])
def test_pasqua(anno, attesa):
    assert dims.pasqua(anno) == attesa


def test_festivi_nazionali_qualsiasi_anno():
    f = dims.festivi_italiani([2022])
    assert len(f) == 12
    assert {date(2022, 4, 17), date(2022, 4, 18), date(2022, 6, 2), date(2022, 12, 26)} <= f
    assert date(2022, 10, 4) not in f
    f26 = dims.festivi_italiani([2026])
    assert len(f26) == 13 and date(2026, 10, 4) in f26 and date(2026, 4, 6) in f26
    assert len(dims.festivi_italiani(range(2030, 2033))) == 39
    assert dims.festivi_italiani([]) == set()


def test_festivi_aggiuntivi():
    f = dims.festivi_italiani([2023, 2024], ["12-07", "2024-06-24", "2030-01-02", "02-29"])
    assert date(2023, 12, 7) in f and date(2024, 12, 7) in f
    assert date(2024, 6, 24) in f and date(2030, 1, 2) not in f      # solo gli anni richiesti
    assert date(2024, 2, 29) in f                                     # solo negli anni bisestili
    assert dims.festivita([2023], ["12-07"])[date(2023, 12, 7)] == dims.FESTIVO_AGGIUNTIVO
    assert dims.festivita([2023], [], nazionali=False) == {}
    with pytest.raises(ValueError):
        dims.festivi_italiani([2023], ["7 dicembre"])
    with pytest.raises(ValueError):
        dims.festivi_italiani([2023], ["13-01"])


# --- calendario ------------------------------------------------------------------------------

def test_calendario_anno_intero_e_periodo():
    f = _fact([{"dt_arrivo": "2022-01-01 10:00"}, {"dt_arrivo": "2022-06-30 23:59"}])
    cal = dims.dim_calendario(f)
    assert len(cal) == 365 and cal["data"].is_unique
    assert str(cal["data"].dtype) == "datetime64[us]"
    assert int(cal["in_periodo"].sum()) == 181
    assert cal["tipo_giorno"].value_counts().to_dict() == {"Feriale": 252, "Domenica o festivo": 61, "Sabato": 52}
    assert int(cal["festivo"].sum()) == 12
    riga = cal[cal["data"] == pd.Timestamp("2022-04-18")].iloc[0]
    assert riga["festivita"] == "Lunedì dell'Angelo" and riga["giorno_nome"] == "Lunedì"
    assert riga["tipo_giorno"] == "Domenica o festivo"
    primo = cal.iloc[0]   # 1/1/2022 è sabato e festivo: vince il festivo
    assert primo["giorno_settimana"] == 6 and primo["tipo_giorno"] == "Domenica o festivo"
    assert primo["mese_nome"] == "Gennaio" and primo["anno_mese"] == "2022-01" and primo["mese_anno"] == "Gen 2022"
    assert primo["settimana_iso"] == 52 and primo["anno_iso"] == 2021 and primo["trimestre"] == 1
    assert cal["anno_mese_num"].iloc[-1] == 202212


def test_calendario_piu_anni_e_parametri():
    f = _fact([{"dt_arrivo": "2023-12-31 22:00"}, {"dt_arrivo": "2024-01-01 01:00"}])
    cal = dims.dim_calendario(f, {"tempi": {"festivi_aggiuntivi": ["12-07"]}})
    assert len(cal) == 365 + 366
    assert cal["anno"].unique().tolist() == [2023, 2024]
    assert int(cal["in_periodo"].sum()) == 2
    sett = cal.set_index("data")
    assert bool(sett.loc[pd.Timestamp("2024-12-07"), "festivo"])
    senza = dims.dim_calendario(f, {"tempi": {"festivi_nazionali": False}})
    assert int(senza["festivo"].sum()) == 0
    assert (senza["tipo_giorno"] == "Domenica o festivo").sum() == 53 + 52   # domeniche 2023 e 2024


def test_calendario_fact_vuota():
    cal = dims.dim_calendario(contract.fact_vuota())
    assert cal.empty and "tipo_giorno" in cal.columns and str(cal["data"].dtype) == "datetime64[us]"


# --- ore e turni -----------------------------------------------------------------------------

def test_dim_ora_predefinita():
    ore = dims.dim_ora()
    assert len(ore) == 24 and ore["ora"].tolist() == list(range(24)) and str(ore["ora"].dtype) == "Int64"
    r = ore.set_index("ora")
    assert r.loc[7, "etichetta"] == "07:00-07:59"
    assert r.loc[3, "fascia_oraria"] == "00-07" and r.loc[23, "fascia_oraria"] == "21-24"
    assert r.loc[0, "turno"] == "N" and r.loc[6, "turno"] == "N" and r.loc[21, "turno"] == "N"
    assert r.loc[7, "turno"] == "M" and r.loc[14, "turno"] == "P"
    assert r.loc[22, "ore_turno"] == 10 and r.loc[8, "ore_turno"] == 7
    assert r.loc[22, "turno_etichetta"] == "Notte (21-7)"


def test_dim_ora_parametri_utente():
    par = {"tempi": {"turni": [{"codice": "G", "nome": "Giorno", "inizio": "08:00", "fine": "20:00"},
                               {"codice": "N", "nome": "Notte", "inizio": 20, "fine": 8}],
                     "fasce_orarie": [[22, 6, "notte"], [6, 22, "giorno"]]}}
    r = dims.dim_ora(par).set_index("ora")
    assert r.loc[8, "turno"] == "G" and r.loc[19, "turno"] == "G" and r.loc[20, "turno"] == "N"
    assert r.loc[3, "ore_turno"] == 12
    assert r.loc[23, "fascia_oraria"] == "notte" and r.loc[2, "fascia_oraria"] == "notte"
    assert r.loc[12, "fascia_oraria"] == "giorno"
    assert dims.durata_turno(21, 7) == 10 and dims.durata_turno(0, 24) == 24 and dims.durata_turno(8, 8) == 24


# --- fasce d'età -----------------------------------------------------------------------------

def test_fasce_eta_dai_parametri():
    fe = dims.dim_fascia_eta()
    assert fe["fascia_eta"].tolist() == ["0-14", "15-44", "45-64", "65-74", "75-84", "85+"]
    assert _lista(fe["eta_max"]) == [14, 44, 64, 74, 84, None]
    assert fe["classe_eta"].tolist() == ["Pediatrico (0-14)", "Adulto (15-64)", "Adulto (15-64)",
                                         "Anziano (65+)", "Anziano (65+)", "Anziano (65+)"]
    altre = dims.dim_fascia_eta(parametri={"eta": {"fasce": [0, 18, 65]}})
    assert altre["fascia_eta"].tolist() == ["0-17", "18-64", "65+"]


def test_fasce_eta_completate_con_la_fact():
    f = _fact([{"dt_arrivo": "2025-01-01 10:00", "fascia_eta": "0-14", "classe_eta": "Pediatrico"},
               {"dt_arrivo": "2025-01-01 11:00", "fascia_eta": "100+"}])
    fe = dims.dim_fascia_eta(f).set_index("fascia_eta")
    assert fe.loc["0-14", "classe_eta"] == "Pediatrico"        # etichetta della fact
    assert fe.loc["100+", "eta_min"] == 100 and pd.isna(fe.loc["100+", "ordine"])


# --- strutture -------------------------------------------------------------------------------

def _righe_strutture() -> list[dict]:
    righe = []
    for i in range(10):   # pediatrico: 9 su 10 sotto i 15 anni
        righe.append({"dt_arrivo": f"2025-01-{i + 1:02d} 10:00", "codice_struttura": "030102", "eta": 5 if i else 40})
    for i in range(5):    # ostetrico: problema 19 o capitolo gravidanza
        righe.append({"dt_arrivo": f"2025-02-{i + 1:02d} 10:00", "codice_struttura": "030003", "eta": 30,
                      "problema_principale": "19" if i < 3 else "23",
                      "diagnosi_capitolo": "11 Gravidanza, parto e puerperio" if i == 3 else None})
    for i in range(4):
        righe.append({"dt_arrivo": f"2025-03-{i + 1:02d} 10:00", "codice_struttura": "PS9", "eta": 50})
    return righe


def test_struttura_tipo_dedotto_e_conteggi():
    st = dims.dim_struttura(_fact(_righe_strutture())).set_index("codice_struttura")
    assert st.loc["030102", "tipo"] == "Pediatrico"
    assert st.loc["030003", "tipo"] == "Ostetrico-ginecologico"
    assert st.loc["PS9", "tipo"] == "Generale"
    assert (st["tipo_fonte"] == "dedotto dai dati").all()
    assert st.loc["030102", "accessi"] == 10 and st.loc["PS9", "nome"] == "PS9"
    assert st.loc["030003", "primo_giorno"] == pd.Timestamp("2025-02-01")
    assert st.loc["030003", "ultimo_giorno"] == pd.Timestamp("2025-02-05")
    soglia_alta = dims.dim_struttura(_fact(_righe_strutture()), parametri={"strutture.quota_pediatrici_min": 0.95})
    assert soglia_alta.set_index("codice_struttura").loc["030102", "tipo"] == "Generale"


def test_struttura_con_tabella_utente():
    rif = riferimenti.comuni()
    pavia = rif[(rif["comune"] == "Pavia") & (rif["sigla_prov"] == "PV")].iloc[0]
    utente = pd.DataFrame({
        "Codice": [30003, "PS9", "PS-NUOVO"],          # 30003: zeri iniziali persi nel foglio Excel
        "Denominazione": ["PS Alfa", "PS Beta", "PS Gamma"],
        "Comune": ["Pavia", str(int(pavia["cod_istat"])), "Comune inesistente"],
        "Tipo PS": ["ostetrico", None, "generale"],
        "Presidio": ["A", "B", "C"],
    })
    st = dims.dim_struttura(_fact(_righe_strutture()), utente).set_index("codice_struttura")
    assert st.loc["030003", "nome"] == "PS Alfa" and st.loc["030003", "tipo"] == "Ostetrico-ginecologico"
    assert st.loc["030003", "tipo_fonte"] == "tabella utente"
    assert st.loc["030003", "comune_sede"] == pavia["cod_istat"] and st.loc["PS9", "comune_sede"] == pavia["cod_istat"]
    assert st.loc["030003", "lat"] == pytest.approx(pavia["lat"]) and st.loc["030003", "comune_sede_nome"] == "Pavia"
    assert st.loc["PS9", "tipo"] == "Generale" and st.loc["PS9", "tipo_fonte"] == "dedotto dai dati"
    assert st.loc["PS-NUOVO", "accessi"] == 0 and pd.isna(st.loc["PS-NUOVO", "comune_sede"])
    assert st.loc["030102", "nome"] == "030102"
    assert "presidio" in st.columns
    with pytest.raises(ValueError):
        dims.dim_struttura(_fact(_righe_strutture()), pd.DataFrame({"nome": ["x"]}))


def test_risolvi_comuni():
    rif = riferimenti.comuni()
    milano = rif[rif["comune"] == "Milano"].iloc[0]["cod_istat"]
    out = dims.risolvi_comuni(pd.Series([milano, str(int(milano)), " MILANO ", "Milano (MI)", "xyz", None]))
    assert _lista(out) == [milano] * 4 + [None, None]
    storico = riferimenti.codici_storici().iloc[0]
    assert dims.risolvi_comuni(pd.Series([storico["cod_istat_storico"]])).iloc[0] == storico["cod_istat"]


# --- pazienti --------------------------------------------------------------------------------

def test_dim_paziente():
    righe = [
        {"dt_arrivo": "2025-01-05 10:00", "id_paziente": "A", "sesso": "M", "eta": 40},
        {"dt_arrivo": "2025-01-01 09:00", "id_paziente": "A", "sesso": "F", "eta": None},
        {"dt_arrivo": "2025-03-01 09:00", "id_paziente": "A", "sesso": None, "eta": 41},
        {"dt_arrivo": "2025-02-01 09:00", "id_paziente": "A", "sesso": "M", "eta": 40},
        {"dt_arrivo": "2025-12-31 09:00", "id_paziente": "A", "sesso": None, "eta": 41},
        {"dt_arrivo": "2025-06-01 12:00", "id_paziente": "B", "sesso": "F", "eta": 70},
        {"dt_arrivo": "2025-06-02 12:00", "id_paziente": None, "sesso": "F", "eta": 70},
    ]
    paz = dims.dim_paziente(_fact(righe)).set_index("id_paziente")
    assert len(paz) == 2
    a = paz.loc["A"]
    assert a["sesso"] == "M"                      # ultimo sesso registrato (i vuoti non contano)
    assert a["eta_primo_accesso"] == 40           # primo accesso con l'età valorizzata
    assert a["n_accessi"] == 5 and a["classe_frequenza"] == "4+" and bool(a["utente_frequente"])
    assert a["primo_accesso"] == pd.Timestamp("2025-01-01 09:00")
    assert a["ultimo_accesso"] == pd.Timestamp("2025-12-31 09:00")
    assert paz.loc["B", "classe_frequenza"] == "1" and not bool(paz.loc["B", "utente_frequente"])
    tre = dims.dim_paziente(_fact(righe), {"pazienti": {"utente_frequente_accessi_anno": 6}}).set_index("id_paziente")
    assert tre.loc["A", "classe_frequenza"] == "5"
    assert dims.dim_paziente(_fact([{"dt_arrivo": "2025-01-01 10:00"}])) is None


# --- comuni ----------------------------------------------------------------------------------

def test_dim_comune_province_dei_residenti():
    rif = riferimenti.comuni()
    pv = rif[rif["sigla_prov"] == "PV"]
    altro = rif[rif["sigla_prov"] == "MI"].iloc[0]["cod_istat"]
    f = _fact([{"dt_arrivo": "2025-01-01 10:00", "comune_residenza": pv.iloc[0]["cod_istat"]},
               {"dt_arrivo": "2025-01-01 11:00", "comune_residenza": altro},
               {"dt_arrivo": "2025-01-01 12:00", "comune_residenza": None}])
    dc = dims.dim_comune(f)
    assert dc["cod_istat"].is_unique
    assert set(pv["cod_istat"]) <= set(dc["cod_istat"])
    milano_prov = rif[rif["cod_istat"].str[:3] == altro[:3]]
    assert len(dc) == len(pv) + len(milano_prov)      # tutta la provincia di ogni residente
    assert list(dc.columns) == list(rif.columns) + ["in_provincia_analisi"]
    # province di analisi: il gruppo più piccolo che copre l'80% degli accessi (qui 1 su 2 = 50%: servono tutte e due)
    assert set(dc.loc[dc["in_provincia_analisi"], "sigla_prov"]) == {"PV", "MI"}
    mezza = dims.dim_comune(f, parametri={"territorio": {"quota_accessi_province": 0.5}})
    assert mezza["in_provincia_analisi"].sum() == len(milano_prov)     # a pari accessi vince l'ordine delle sigle
    scelte = dims.dim_comune(f, parametri={"territorio": {"province_analisi": ["Pavia"]}})
    assert set(scelte.loc[scelte["in_provincia_analisi"], "sigla_prov"]) == {"PV"}
    richieste = {"territorio": {"province_analisi": ["pv", pv.iloc[0]["cod_prov"], "xx"]}}
    assert dims.province_analisi(f, richieste) == ["PV"]
    ignoto = dims.dim_comune(_fact([{"dt_arrivo": "2025-01-01 10:00", "comune_residenza": "000999"}]))
    assert ignoto.iloc[-1]["comune"] == dims.CODICE_NON_PREVISTO and str(ignoto["pop_tot"].dtype) == "Int64"
    assert not bool(ignoto.iloc[-1]["in_provincia_analisi"])


# --- codifiche -------------------------------------------------------------------------------

def test_dim_triage_colori_con_codici_ignoti():
    f = _fact([{"dt_arrivo": "2025-01-01 10:00", "triage_ingresso": "V", "triage_ingresso_livello": 4},
               {"dt_arrivo": "2025-01-01 10:00", "triage_ingresso": "A", "triage_ingresso_livello": 2},
               {"dt_arrivo": "2025-01-01 10:00", "triage_ingresso": "Q"},
               {"dt_arrivo": "2025-01-01 10:00", "triage_ingresso": "R", "triage_ingresso_livello": 1},
               {"dt_arrivo": "2025-01-01 10:00", "triage_ingresso": "R", "triage_ingresso_livello": 1}])
    t = dims.dim_codifica(f, "triage", "triage_ingresso", "colori_4")
    assert list(t.columns[:7]) == ["codice", "etichetta", "descrizione", "livello", "gruppo", "minore", "ordine"]
    assert str(t["livello"].dtype) == "Int64" and str(t["minore"].dtype) == "boolean"
    r = t.set_index("codice")
    assert r.loc["V", "livello"] == 4 and bool(r.loc["V", "minore"])
    assert r.loc["A", "etichetta"] == "Arancione" and r.loc["A", "livello"] == 2   # da un'altra variante
    assert r.loc["Q", "etichetta"] == dims.CODICE_NON_PREVISTO and not bool(r.loc["Q", "codice_previsto"])
    assert pd.isna(r.loc["Q", "livello"]) and r.loc["Q", "ordine"] > r.loc["N", "ordine"]
    assert t["codice"].is_unique


def test_dim_triage_variante_numerica_rilevata():
    f = _fact([{"dt_arrivo": "2025-01-01 10:00", "triage_ingresso": str(c)} for c in (1, 2, 3, 4, 5, 4)])
    d = dims.costruisci_dimensioni(f)
    tri = d["dim_triage_ingresso"]
    assert tri["codice"].tolist() == ["1", "2", "3", "4", "5"] and tri["livello"].tolist() == [1, 2, 3, 4, 5]
    # una variante indicata esplicitamente ha la precedenza
    d2 = dims.costruisci_dimensioni(f, varianti={"triage": "lettere_5"})
    assert {"R", "A", "Z", "V", "B", "N", "1", "5"} <= set(d2["dim_triage_ingresso"]["codice"])


def test_dim_esito_e_altri_codici():
    f = _fact([{"dt_arrivo": "2025-01-01 10:00", "esito": "1", "problema_principale": "19", "reparto_ricovero": "26",
                "modalita_arrivo": "3", "responsabile_invio": "6"},
               {"dt_arrivo": "2025-01-01 10:00", "esito": "77", "problema_principale": "99"}])
    d = dims.costruisci_dimensioni(f)
    es = d["dim_esito"].set_index("codice")
    assert es.loc["1", "gruppo"] == "Domicilio"
    assert es.loc["77", "etichetta"] == dims.CODICE_NON_PREVISTO and es.loc["77", "gruppo"] == "Altro"
    assert "99" in set(d["dim_problema_principale"]["codice"]) and "01" in set(d["dim_problema_principale"]["codice"])
    assert d["dim_reparto"].set_index("codice").loc["26", "codice_previsto"]
    assert d["dim_modalita_arrivo"].set_index("codice").loc["3", "gruppo"] == "Autonomo"


def test_dim_cittadinanza():
    f = _fact([{"dt_arrivo": "2025-01-01 10:00", "cittadinanza": "100"},
               {"dt_arrivo": "2025-01-01 10:00", "cittadinanza": "999"}])
    c = dims.dim_cittadinanza(f).set_index("codice")
    assert c.loc["100", "area"] == "Italia" and "999" in c.index and c.index.is_unique
    assert bool(c.loc["100", "codice_previsto"]) and not bool(c.loc["999", "codice_previsto"])
    assert c.loc["999", "paese"] == dims.CODICE_NON_PREVISTO and isinstance(c.loc["999", "area"], str)


# --- diagnosi --------------------------------------------------------------------------------

def test_dim_diagnosi():
    f = _fact([{"dt_arrivo": "2025-01-01 10:00", "diagnosi_principale": "4659", "diagnosi_secondaria": "E8889"},
               {"dt_arrivo": "2025-01-01 10:00", "diagnosi_principale": "650"},
               {"dt_arrivo": "2025-01-01 10:00", "diagnosi_principale": "V700"},
               {"dt_arrivo": "2025-01-01 10:00", "diagnosi_principale": "ABC"}])
    codebook = pd.DataFrame({"codice": ["465.9", "V70.0"], "descrizione": ["Infezione vie aeree", "Controllo"]})
    dd = dims.dim_diagnosi(f, diagnosi_codebook=codebook).set_index("codice")
    assert set(dd.index) == {"4659", "E8889", "650", "V700", "ABC"}
    assert dd.loc["4659", "codice_puntato"] == "465.9" and dd.loc["E8889", "codice_puntato"] == "E888.9"
    assert dd.loc["E8889", "categoria3"] == "E888" and dd.loc["V700", "categoria3"] == "V70"
    assert dd.loc["4659", "capitolo"].startswith("08") and dd.loc["4659", "ordine_capitolo"] == 8
    assert dd.loc["4659", "descrizione"] == "Infezione vie aeree" and pd.isna(dd.loc["650", "descrizione"])
    assert not bool(dd.loc["ABC", "valido"]) and pd.isna(dd.loc["ABC", "capitolo"])
    assert bool(dd.loc["4659", "cdc_compatibile"]) is True
    assert bool(dd.loc["650", "cdc_compatibile"]) is False and isinstance(dd.loc["650", "cdc_motivo"], str)
    # codebook anche come parametro
    d = dims.costruisci_dimensioni(f, {"diagnosi_codebook": codebook})
    assert d["dim_diagnosi"].set_index("codice").loc["V700", "descrizione"] == "Controllo"


# --- insieme ---------------------------------------------------------------------------------

def _fact_completa() -> pd.DataFrame:
    rif = riferimenti.comuni()
    cod = rif[rif["sigla_prov"] == "PV"]["cod_istat"].iloc[:3].tolist()
    righe = []
    for i in range(30):
        righe.append({
            "id_accesso": str(i), "codice_struttura": "PS1" if i % 3 else "PS2", "id_paziente": f"P{i % 7}",
            "sesso": "MF"[i % 2], "eta": (i * 7) % 95, "fascia_eta": None, "cittadinanza": "100" if i % 5 else "201",
            "comune_residenza": cod[i % 3], "dt_arrivo": f"2025-0{1 + i % 6}-{1 + i % 28:02d} {i % 24:02d}:15",
            "triage_ingresso": "RGVBN"[i % 5], "triage_uscita": "VB"[i % 2], "esito": str(1 + i % 9),
            "modalita_arrivo": str(1 + i % 3), "responsabile_invio": str(1 + i % 6),
            "problema_principale": f"{1 + i % 31:02d}", "reparto_ricovero": "26" if i % 4 == 0 else None,
            "diagnosi_principale": ["4659", "7865", "V700", "8442", "650"][i % 5],
            "diagnosi_secondaria": "4019" if i % 6 == 0 else None,
        })
    return _fact(righe)


def test_costruisci_dimensioni_chiavi_e_tipi():
    f = _fact_completa()
    d = dims.costruisci_dimensioni(f)
    assert set(d) == set(contract.DIMENSIONI)
    assert list(d) == list(contract.DIMENSIONI)
    assert dims.verifica_dimensioni(f, d) == []
    for nome, (chiave, colonna) in contract.DIMENSIONI.items():
        assert d[nome][chiave].is_unique, nome
        assert str(d[nome][chiave].dtype) == str(f[colonna].dtype), nome
    # senza identificativi dei pazienti la dimensione non c'è
    senza = f.assign(id_paziente=pd.Series(pd.NA, index=f.index, dtype="string"))
    assert "dim_paziente" not in dims.costruisci_dimensioni(senza)


def test_fact_vuota():
    d = dims.costruisci_dimensioni(contract.fact_vuota())
    assert d["dim_calendario"].empty and d["dim_struttura"].empty and "dim_paziente" not in d
    assert len(d["dim_ora"]) == 24 and len(d["dim_esito"]) > 0


def test_veloce_su_molte_righe():
    n = 200_000
    rng = np.random.default_rng(1)
    arrivo = pd.Timestamp("2024-01-01") + pd.to_timedelta(rng.integers(0, 365 * 24 * 60, n), unit="min")
    f = contract.fact_vuota().reindex(range(n))
    f = f.astype(contract.DTYPE_FACT)
    f["dt_arrivo"] = arrivo.astype("datetime64[us]")
    f["data_arrivo"] = f["dt_arrivo"].dt.normalize()
    f["ora_arrivo"] = f["dt_arrivo"].dt.hour.astype("Int64")
    f["id_paziente"] = pd.array(rng.integers(0, n // 2, n).astype(str), dtype="string")
    f["codice_struttura"] = pd.array(np.array(["PS1", "PS2", "PS3"])[rng.integers(0, 3, n)], dtype="string")
    f["sesso"] = pd.array(np.array(["M", "F"])[rng.integers(0, 2, n)], dtype="string")
    f["eta"] = pd.array(rng.integers(0, 100, n), dtype="Int64")
    f["triage_ingresso"] = pd.array(np.array(list("RGVB"))[rng.integers(0, 4, n)], dtype="string")
    f["diagnosi_principale"] = pd.array(rng.integers(100, 999, n).astype(str), dtype="string")
    assert contract.verifica_fact(f) == []
    t0 = time.perf_counter()
    d = dims.costruisci_dimensioni(f)
    assert time.perf_counter() - t0 < 30
    assert int(d["dim_paziente"]["n_accessi"].sum()) == n
    assert int(d["dim_struttura"]["accessi"].sum()) == n
