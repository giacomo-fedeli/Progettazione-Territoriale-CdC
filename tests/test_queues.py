"""Test dei modelli di coda (queues.py) con valori di riferimento e piccole tabelle scritte a mano."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from ptcdc import queues
from ptcdc.contract import CDC_CLASSI, DTYPE_FACT, verifica_fact

COMP, NCL, NCOMP = CDC_CLASSI

# parametri espliciti: i test non dipendono dai valori del registro
PAR = {
    "tempi": {"turni": [{"codice": "M", "nome": "Mattina", "inizio": 7, "fine": 14},
                        {"codice": "P", "nome": "Pomeriggio", "inizio": 14, "fine": 21},
                        {"codice": "N", "nome": "Notte", "inizio": 21, "fine": 7}]},
    "code": {"tempo_visita_min": 20, "attesa_obiettivo_min": 15, "medici_massimi_ricerca": 15},
    "cdc": {"quota_base": 0.5, "orario_spoke": {"giorni": [1, 2, 3, 4, 5, 6], "inizio": 8, "fine": 20}},
}


def _fact(righe: list[dict]) -> pd.DataFrame:
    """Fact conforme al contratto; le colonne non indicate restano vuote. `cdc_classe` si aggiunge se c'è."""
    n = len(righe)
    dati = pd.DataFrame(righe)
    out = {}
    for col, dtype in DTYPE_FACT.items():
        valori = dati[col].tolist() if col in dati.columns else [None] * n
        if dtype.startswith("datetime64"):
            out[col] = pd.Series(pd.to_datetime(pd.Series(valori, dtype="object"))).astype(dtype)
        else:
            out[col] = pd.Series(valori, dtype="object").astype(dtype)
    df = pd.DataFrame(out)
    assert verifica_fact(df) == []
    if "cdc_classe" in dati.columns:
        df["cdc_classe"] = dati["cdc_classe"].astype("string")
    return df


def _arrivi(struttura: str, giorni: pd.DatetimeIndex, ora: int, per_giorno: int, classe: str | None = None) -> list[dict]:
    righe = []
    for g in giorni:
        for i in range(per_giorno):
            t = g + pd.Timedelta(hours=ora, minutes=i % 60)
            r = {"codice_struttura": struttura, "dt_arrivo": t, "data_arrivo": t.normalize(), "ora_arrivo": t.hour}
            if classe is not None:
                r["cdc_classe"] = classe
            righe.append(r)
    return righe


GIORNI = pd.date_range("2025-01-06", periods=10, freq="D")   # da lunedì 6 a mercoledì 15: due lunedì, una domenica


# ---------------------------------------------------------------------------------------------
# Formule
# ---------------------------------------------------------------------------------------------

def test_erlang_b_valore_noto():
    # B(2, 1) = (1/2) / (1 + 1 + 1/2) = 0.2
    assert queues.erlang_b(2, 1.0) == pytest.approx(0.2)
    assert queues.erlang_b(0, 1.0) == 1.0


def test_mmc_riferimento_m_m_3():
    m = queues.metriche_mmc(7, 3, 3)
    assert m["stabile"] is True
    assert m["rho"] == pytest.approx(7 / 9)
    assert m["p_attesa"] == pytest.approx(0.611, abs=5e-4)
    assert m["Wq_min"] == pytest.approx(18.34, abs=0.01)
    assert m["Lq"] == pytest.approx(2.14, abs=0.005)
    assert m["W_min"] == pytest.approx(m["Wq_min"] + 20)
    assert m["L"] == pytest.approx(7 * m["W_min"] / 60)
    assert queues.erlang_c(3, 7 / 3) == pytest.approx(m["p_attesa"])


def test_mm1_coincide_con_le_formule_chiuse():
    m = queues.metriche_mmc(2, 3, 1)
    assert m["p_attesa"] == pytest.approx(2 / 3)
    assert m["Wq_min"] == pytest.approx((2 / 3) / (3 - 2) * 60)


def test_erlang_c_stabile_con_molti_serventi():
    p = queues.erlang_c(300, 280.0)
    assert 0 < p < 1 and math.isfinite(p)
    assert queues.erlang_c(3, 3.0) == 1.0          # a >= c: coda instabile
    assert queues.erlang_c(3, 0.0) == 0.0


def test_mmc_instabile():
    m = queues.metriche_mmc(10, 3, 3)
    assert m["stabile"] is False
    assert m["rho"] >= 1 and math.isnan(m["Wq_min"])


def test_medici_minimi():
    assert queues.medici_minimi(7, 3, 15) == 4      # con 3 medici l'attesa media è 18,3 min
    assert queues.medici_minimi(7, 3, 20) == 3
    assert queues.medici_minimi(0, 3, 15) == 1
    assert queues.medici_minimi(50, 3, 15, c_max=5) is None


def test_priorita_cobham_e_conservazione():
    t = queues.attese_per_priorita([2, 5], 3, 3)
    assert t["wq_min"].tolist() == pytest.approx([5.24, 23.58], abs=0.01)
    assert t.attrs["wq_fcfs_min"] == pytest.approx(18.34, abs=0.01)
    # conservazione di Kleinrock: con lo stesso mu la media pesata per lambda è uguale a FCFS
    media = float((t["lambda_h"] * t["wq_min"]).sum() / t["lambda_h"].sum())
    assert media == pytest.approx(t.attrs["wq_fcfs_min"], rel=1e-9)
    d = queues.attese_per_priorita({"urgenti": 2, "altri": 5}, 3, 3)
    assert d["classe"].tolist() == ["urgenti", "altri"]


def test_priorita_classe_instabile():
    t = queues.attese_per_priorita([5, 6], 3, 3)    # sigma_2 = 11/9 > 1
    assert bool(t["stabile"].iloc[0]) and not bool(t["stabile"].iloc[1])
    assert math.isnan(t["wq_min"].iloc[1])


# ---------------------------------------------------------------------------------------------
# Tabelle per turno e per ora
# ---------------------------------------------------------------------------------------------

def _fact_turni() -> pd.DataFrame:
    righe = (_arrivi("012345", GIORNI, 10, 7, COMP)            # mattina: 70 arrivi, compatibili
             + _arrivi("012345", GIORNI, 23, 3, NCOMP)         # notte prima di mezzanotte
             + _arrivi("012345", GIORNI, 3, 2, COMP)           # notte dopo mezzanotte (fuori orario spoke)
             + _arrivi("PS2", GIORNI, 9, 28, NCOMP))           # 280 arrivi in mattina: coda instabile con 1 medico
    return _fact(righe)


def test_tabella_turni_lambda_e_stati():
    f = _fact_turni()
    personale = pd.DataFrame({"codice_struttura": ["12345", "12345", "12345", "PS2"],   # zero iniziale perso
                              "turno": ["M", "P", "N", "M"], "medici": [1, 1, 1, 1]})
    t = queues.tabella_turni(f, personale, PAR)
    assert len(t) == 6 and set(t["codice_struttura"]) == {"012345", "PS2"}
    r = t.set_index(["codice_struttura", "turno"])
    assert r.loc[("012345", "M"), "lambda_h"] == pytest.approx(70 / (10 * 7))
    assert r.loc[("012345", "N"), "ore_turno"] == 10                       # turno 21-7
    assert r.loc[("012345", "N"), "lambda_h"] == pytest.approx(50 / (10 * 10))
    assert r.loc[("012345", "P"), "accessi"] == 0
    assert r.loc[("012345", "M"), "wq_min"] == pytest.approx(10.0)          # M/M/1: rho/(mu-lam) = (1/3)/2 h
    assert r.loc[("012345", "M"), "stato"] == "Ok"
    assert r.loc[("PS2", "M"), "lambda_h"] == pytest.approx(4.0)
    assert r.loc[("PS2", "M"), "stato"] == "Instabile"
    assert r.loc[("PS2", "M"), "medici_minimi"] == queues.medici_minimi(4.0, 3, 15) == 3
    assert r.loc[("PS2", "M"), "medici_mancanti"] == 2
    assert r.loc[("PS2", "P"), "stato"] == queues.STATO_SENZA_PERSONALE        # turno senza personale indicato
    assert str(t["codice_struttura"].dtype) == "string"


def test_tabella_turni_scenario_cdc():
    t = queues.tabella_turni(_fact_turni(), None, PAR)
    r = t.set_index(["codice_struttura", "turno"])
    # compatibili in orario spoke: 7 al giorno alle 10, tranne la domenica -> 63; quota 0,5
    assert r.loc[("012345", "M"), "accessi_compatibili_orario_spoke"] == 63
    assert r.loc[("012345", "M"), "accessi_deviati"] == pytest.approx(31.5)
    assert r.loc[("012345", "M"), "lambda_cdc"] == pytest.approx((70 - 31.5) / 70)
    assert r.loc[("012345", "N"), "accessi_deviati"] == 0                  # alle 3 la CdC spoke è chiusa
    assert r.loc[("PS2", "M"), "lambda_cdc"] == pytest.approx(4.0)
    assert set(t["stato"]) == {queues.STATO_SENZA_PERSONALE}
    senza = queues.riepilogo_turni(t)
    assert senza["medici_in_organico"] is None and senza["medici_mancanti"] is None   # non 0: organico non indicato
    assert senza["medici_minimi"] > 0
    riep = queues.riepilogo_turni(queues.tabella_turni(_fact_turni(), pd.DataFrame(
        {"codice_struttura": ["PS2"], "medici": [1]}), PAR))
    assert riep["celle"] == 6 and riep["instabili"] == 1


def test_tabella_turni_senza_classe_cdc_e_medici_extra():
    f = _fact_turni().drop(columns="cdc_classe")
    personale = pd.DataFrame({"codice_struttura": ["PS2"], "turno": ["Mattina"], "medici": [1]})
    t = queues.tabella_turni(f, personale, PAR, medici_extra=2)
    assert "lambda_cdc" not in t.columns
    r = t.set_index(["codice_struttura", "turno"])
    assert r.loc[("PS2", "M"), "medici"] == 3 and r.loc[("PS2", "M"), "stato"] == "Ok"


def test_profilo_orario_per_giorno_e_ora():
    p = queues.profilo_orario(_fact_turni(), PAR)
    assert len(p) == 2 * 7 * 24
    lun10 = p[(p["codice_struttura"] == "012345") & (p["giorno_settimana"] == 1) & (p["ora"] == 10)].iloc[0]
    assert lun10["occorrenze"] == 2 and lun10["accessi"] == 14
    assert lun10["lambda_h"] == pytest.approx(7.0)
    assert lun10["medici_necessari"] == queues.medici_minimi(7.0, 3, 15)
    assert lun10["turno"] == "M"
    notte = p[(p["ora"] == 3)]["turno"].unique().tolist()
    assert notte == ["N"]
    dom10 = p[(p["codice_struttura"] == "012345") & (p["giorno_settimana"] == 7) & (p["ora"] == 10)].iloc[0]
    assert dom10["accessi_deviati"] == 0                       # la domenica la spoke è chiusa
    assert lun10["accessi_deviati"] == pytest.approx(7.0)      # 0,5 x 14
    tutte = queues.profilo_orario(_fact_turni(), PAR, per_struttura=False)
    assert len(tutte) == 168 and int(tutte["accessi"].sum()) == len(_fact_turni())


def test_tabella_turni_vettoriale_su_molte_righe():
    rng = np.random.default_rng(0)
    n = 200_000
    t0 = pd.Timestamp("2025-01-01")
    dt = t0 + pd.to_timedelta(rng.integers(0, 365 * 24 * 60, n), unit="min")
    f = pd.DataFrame({"codice_struttura": pd.array(rng.choice(["001", "002", "003"], n), dtype="string"),
                      "dt_arrivo": dt.astype("datetime64[us]")})
    f["data_arrivo"] = f["dt_arrivo"].dt.normalize()
    f["ora_arrivo"] = f["dt_arrivo"].dt.hour.astype("Int64")
    t = queues.tabella_turni(f, None, PAR)
    assert int(t["accessi"].sum()) == n
    assert t["giorni"].iloc[0] == 365
