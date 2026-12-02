"""Test degli indicatori (kpi.py) con piccole tabelle scritte a mano."""
from __future__ import annotations

import math
from importlib import resources

import numpy as np
import pandas as pd
import pytest
import yaml

from ptcdc import contract, kpi
from ptcdc.riferimenti import FASCE_POP

PAR = {
    "tempi": {"soglie_permanenza_ore": [4, 6, 8, 24]},
    "pazienti": {"ritorno_entro_ore": 72, "utente_frequente_accessi_anno": 4},
    "triage": {"attesa_massima_min": {1: 0, 2: 15, 3: 60, 4: 120, 5: 240},
               "quota_obiettivo_entro_attesa": {1: 0.99, 2: 0.85, 3: 0.80, 4: 0.75, 5: 0.75}},
    "territorio": {"popolazione_standard": "esp2013", "tasso_per": 1000},
}


def fact(righe: list[dict]) -> pd.DataFrame:
    """Fact del contratto con le righe date; tempi, data, ora e durate ricavati se non indicati."""
    n = len(righe)
    dati = {}
    for c in contract.FACT_ACCESSI:
        valori = [r.get(c.nome) for r in righe]
        if c.dtype == "datetime64[us]":
            dati[c.nome] = pd.Series(pd.to_datetime(pd.Series(valori, dtype="object"))).astype("datetime64[us]")
        else:
            dati[c.nome] = pd.Series(valori, dtype=c.dtype)
    f = pd.DataFrame(dati, index=range(n))
    dati_dati = {k for r in righe for k in r}
    if "data_arrivo" not in dati_dati:
        f["data_arrivo"] = f["dt_arrivo"].dt.floor("D")
    if "ora_arrivo" not in dati_dati:
        f["ora_arrivo"] = f["dt_arrivo"].dt.hour.astype("Int64")
    minuti = pd.Timedelta(minutes=1)
    if "attesa_min" not in dati_dati:
        f["attesa_min"] = ((f["dt_presa_carico"] - f["dt_arrivo"]) / minuti).astype("float64")
    if "permanenza_min" not in dati_dati:
        f["permanenza_min"] = ((f["dt_dimissione"] - f["dt_arrivo"]) / minuti).astype("float64")
    for m in ("ingresso", "uscita"):
        if f"triage_{m}_minore" not in dati_dati:
            liv = f[f"triage_{m}_livello"]
            f[f"triage_{m}_minore"] = liv.isin([4, 5]).astype("boolean").mask(liv.isna())
    assert contract.verifica_fact(f) == []
    return f


def parametri_yaml() -> dict:
    """Parametri letti dal file YAML così come sono (con i valori scritti come {valore: ...})."""
    testo = resources.files("ptcdc").joinpath("config", "parametri.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(testo)


# --------------------------------------------------------------------------------------------
# Tabelle vuote o con colonne facoltative vuote: niente errori
# --------------------------------------------------------------------------------------------

def _tutte(f: pd.DataFrame, dim_comune: pd.DataFrame) -> dict:
    return {
        "panoramica": kpi.panoramica(f, PAR),
        "serie_giornaliera": kpi.serie_giornaliera(f),
        "serie_mensile": kpi.serie_mensile(f),
        "matrice_ora_giorno": kpi.matrice_ora_giorno(f),
        "per_triage": kpi.per_triage(f),
        "per_triage_uscita": kpi.per_triage(f, momento="uscita"),
        "per_struttura": kpi.per_struttura(f),
        "per_esito": kpi.per_esito(f),
        "flussi": kpi.flussi(f),
        "piramide": kpi.piramide(f),
        "presenze_orarie": kpi.presenze_orarie(f),
        "presenze_medie": kpi.presenze_medie(f, per_struttura=True),
        "conformita_triage": kpi.conformita_triage(f, PAR),
        "ritorni": kpi.ritorni(f),
        "utenti_frequenti": kpi.utenti_frequenti(f),
        "territorio": kpi.territorio(f, dim_comune, PAR),
        "concentrazione": kpi.concentrazione(f),
        "diagnosi_frequenti": kpi.diagnosi_frequenti(f),
    }


def dim_comuni_prova() -> pd.DataFrame:
    righe = []
    for cod, nome, pop in [("001001", "Comune A", {"pop_20_24": 500, "pop_70_74": 500}),
                           ("001002", "Comune B", {"pop_20_24": 300, "pop_30_34": 200}),
                           ("002001", "Comune D", {"pop_40_44": 1000})]:
        riga = {"cod_istat": cod, "comune": nome, "cod_prov": cod[:3], "sigla_prov": "P" + cod[2],
                "provincia": "Provincia " + cod[2], "cod_reg": 1, "regione": "Regione 1", "lat": 45.0, "lon": 9.0}
        for f in FASCE_POP:
            riga[f] = pop.get(f, 0)
        riga["pop_tot"] = sum(pop.values())
        righe.append(riga)
    d = pd.DataFrame(righe)
    for c in ("cod_istat", "comune", "cod_prov", "sigla_prov", "provincia", "regione"):
        d[c] = d[c].astype("string")
    for c in ["pop_tot", "cod_reg", *FASCE_POP]:
        d[c] = d[c].astype("Int64")
    return d


def test_fact_vuota_non_da_errori():
    ris = _tutte(contract.fact_vuota(), dim_comuni_prova())
    p = ris["panoramica"]
    assert p["accessi"] == 0 and p["giorni"] == 0
    assert math.isnan(p["attesa_mediana"]) and math.isnan(p["accessi_giorno"])
    assert p["periodo"] == (None, None)
    for nome in ("serie_giornaliera", "serie_mensile", "matrice_ora_giorno", "per_triage", "per_struttura",
                 "per_esito", "flussi", "piramide", "presenze_orarie", "presenze_medie", "diagnosi_frequenti"):
        assert ris[nome].empty, nome
    assert ris["ritorni"]["accessi_valutati"] == 0 and math.isnan(ris["ritorni"]["quota"])
    assert math.isnan(ris["utenti_frequenti"]["pazienti"])
    assert len(ris["conformita_triage"]) == 5
    assert ris["conformita_triage"]["quota_entro"].isna().all()
    # i comuni di riferimento restano, con zero accessi
    assert len(ris["territorio"]) == 3 and (ris["territorio"]["accessi"] == 0).all()


def test_solo_arrivo_colonne_facoltative_vuote():
    f = fact([{"dt_arrivo": "2025-03-01 10:00"}, {"dt_arrivo": "2025-03-03 22:15"}])
    ris = _tutte(f, dim_comuni_prova())
    p = ris["panoramica"]
    assert p["accessi"] == 2 and p["giorni"] == 3
    assert p["accessi_giorno"] == pytest.approx(2 / 3)
    for chiave in ("pazienti", "accessi_per_paziente", "quota_ricoveri", "attesa_mediana", "permanenza_p90",
                   "quota_permanenza_oltre_4h", "quota_codici_minori_ingresso", "quota_arrivi_autonomi",
                   "valore_totale", "accessi_senza_dimissione", "ritorni_72h_quota", "utenti_frequenti"):
        assert math.isnan(p[chiave]), chiave
    assert ris["serie_giornaliera"]["accessi"].tolist() == [1, 0, 1]
    assert ris["matrice_ora_giorno"]["accessi"].sum() == 2
    assert ris["presenze_orarie"].empty
    assert ris["piramide"].empty and ris["diagnosi_frequenti"].empty
    assert ris["per_triage"]["accessi"].tolist() == [2]          # una riga con triage vuoto
    assert ris["flussi"].iloc[0].tolist() == ["Non rilevato", "Non rilevato", 2]


# --------------------------------------------------------------------------------------------
# Panoramica
# --------------------------------------------------------------------------------------------

def _fact_panoramica() -> pd.DataFrame:
    base = pd.Timestamp("2025-01-01 08:00")
    attese = [10, 20, 30, 40, 50]
    permanenze = [60, 200, 300, 500, None]
    esiti = ["Domicilio", "Ricovero", "Trasferimento", "Abbandono", "Decesso"]
    arrivi = ["Autonomo", "Autonomo", "Mezzo di soccorso", "Non rilevato", None]
    righe = []
    for i in range(5):
        arr = base + pd.Timedelta(days=2 * i)
        righe.append({
            "id_accesso": f"A{i}", "codice_struttura": "000101", "id_paziente": "P1" if i < 2 else f"P{i}",
            "dt_arrivo": arr, "dt_presa_carico": arr + pd.Timedelta(minutes=attese[i]),
            "dt_dimissione": None if permanenze[i] is None else arr + pd.Timedelta(minutes=permanenze[i]),
            "esito_gruppo": esiti[i], "modalita_arrivo_gruppo": arrivi[i],
            "triage_ingresso_livello": [4, 5, 2, 1, None][i], "triage_uscita_livello": [5, 5, 4, 2, 1][i],
            "valore_prestazioni_eur": [100.0, 50.0, None, 25.0, 25.0][i],
            "flag_senza_dimissione": permanenze[i] is None,
        })
    return fact(righe)


def test_panoramica_valori():
    p = kpi.panoramica(_fact_panoramica(), PAR)
    assert p["accessi"] == 5 and p["pazienti"] == 4
    assert p["giorni"] == 9 and p["accessi_giorno"] == pytest.approx(5 / 9)
    assert p["accessi_per_paziente"] == pytest.approx(5 / 4)
    for chiave in ("quota_ricoveri", "quota_trasferimenti", "quota_abbandoni", "quota_decessi"):
        assert p[chiave] == pytest.approx(0.2)
    # mediana e P90 con interpolazione lineare (PERCENTILE.INC)
    assert p["attesa_mediana"] == 30 and p["attesa_p90"] == pytest.approx(46)
    assert p["permanenza_mediana"] == pytest.approx(250)
    assert p["permanenza_p90"] == pytest.approx(500 - 0.3 * 200)
    assert p["quota_permanenza_oltre_4h"] == pytest.approx(2 / 4)
    assert p["quota_permanenza_oltre_6h"] == pytest.approx(1 / 4)
    assert p["quota_permanenza_oltre_8h"] == pytest.approx(1 / 4)
    assert p["quota_permanenza_oltre_24h"] == 0
    assert p["quota_codici_minori_ingresso"] == pytest.approx(2 / 4)
    assert p["quota_codici_minori_uscita"] == pytest.approx(3 / 5)
    assert p["quota_arrivi_autonomi"] == pytest.approx(2 / 3)     # "Non rilevato" e vuoto esclusi
    assert p["valore_totale"] == pytest.approx(200) and p["valore_medio"] == pytest.approx(50)
    assert p["accessi_senza_dimissione"] == 1
    assert p["ritorni_72h_quota"] == pytest.approx(1 / 5) and p["ritorni_quota"] == p["ritorni_72h_quota"]
    assert p["periodo"] == (pd.Timestamp("2025-01-01").date(), pd.Timestamp("2025-01-09").date())
    assert p["soglia_utenti_frequenti"] == 2 and p["utenti_frequenti"] == 1
    assert p["quota_accessi_utenti_frequenti"] == pytest.approx(2 / 5)


def test_panoramica_con_parametri_del_registro():
    """I valori scritti come {valore: ...} nel YAML vengono letti correttamente."""
    p = kpi.panoramica(_fact_panoramica(), parametri_yaml())
    assert "quota_permanenza_oltre_6h" in p and p["ritorni_ore"] == 72


def test_panoramica_parametri_predefiniti():
    pytest.importorskip("ptcdc.config")
    p = kpi.panoramica(_fact_panoramica())
    assert p["accessi"] == 5


def test_soglie_permanenza_dai_parametri():
    par = {"tempi": {"soglie_permanenza_ore": [1.5, 3]}}
    p = kpi.panoramica(_fact_panoramica(), par)
    assert "quota_permanenza_oltre_1.5h" in p and "quota_permanenza_oltre_3h" in p
    assert "quota_permanenza_oltre_4h" not in p
    assert p["quota_permanenza_oltre_3h"] == pytest.approx(3 / 4)
    # i parametri non indicati vengono dal registro predefinito
    assert p["ritorni_ore"] == 72 and "ritorni_72h_quota" in p


def test_parametro_mancante_ovunque():
    with pytest.raises(KeyError):
        kpi._par({}, "sezione.inesistente")
    assert kpi._par({}, "sezione.inesistente", 3) == 3
    assert kpi._par({"tempi": {"soglie_permanenza_ore": {"valore": [2]}}}, "tempi.soglie_permanenza_ore") == [2]


def test_indice_non_contiguo_stessi_risultati():
    f = _fact_panoramica()
    g = f.copy()
    g.index = [10, 3, 7, 100, 55]
    assert kpi.panoramica(g, PAR) == kpi.panoramica(f, PAR)
    pd.testing.assert_frame_equal(kpi.per_struttura(g), kpi.per_struttura(f))
    t = _fact_territorio()
    u = t.copy()
    u.index = u.index * 3 + 1
    pd.testing.assert_frame_equal(kpi.territorio(u, dim_comuni_prova(), PAR),
                                  kpi.territorio(t, dim_comuni_prova(), PAR))


# --------------------------------------------------------------------------------------------
# Ritorni e utenti frequenti
# --------------------------------------------------------------------------------------------

def _fact_ritorni() -> pd.DataFrame:
    righe = [
        # A: ritorno dopo 47 ore dalla dimissione; il terzo accesso è troppo lontano
        {"id_paziente": "A", "dt_arrivo": "2025-01-01 10:00", "dt_dimissione": "2025-01-01 12:00"},
        {"id_paziente": "A", "dt_arrivo": "2025-01-03 11:00", "dt_dimissione": "2025-01-03 13:00",
         "esito_gruppo": "Domicilio"},
        {"id_paziente": "A", "dt_arrivo": "2025-01-10 09:00", "dt_dimissione": "2025-01-10 10:00"},
        # B: senza dimissione, si misura dall'arrivo: 72 ore esatte (incluso), poi ricovero
        {"id_paziente": "B", "dt_arrivo": "2025-01-01 08:00"},
        {"id_paziente": "B", "dt_arrivo": "2025-01-04 08:00", "esito_gruppo": "Ricovero"},
        # C: secondo accesso iniziato prima della fine del primo (sovrapposto, non è un ritorno)
        {"id_paziente": "C", "dt_arrivo": "2025-01-05 10:00", "dt_dimissione": "2025-01-05 20:00"},
        {"id_paziente": "C", "dt_arrivo": "2025-01-05 12:00", "dt_dimissione": "2025-01-05 13:00"},
        # D: stesso istante di arrivo (duplicato): non è un ritorno
        {"id_paziente": "D", "dt_arrivo": "2025-01-06 10:00"},
        {"id_paziente": "D", "dt_arrivo": "2025-01-06 10:00"},
        # E: oltre 72 ore (72 ore e 1 minuto)
        {"id_paziente": "E", "dt_arrivo": "2025-01-01 00:00", "dt_dimissione": "2025-01-01 01:00"},
        {"id_paziente": "E", "dt_arrivo": "2025-01-04 01:01"},
        # senza paziente: non valutato
        {"dt_arrivo": "2025-01-02 10:00"},
    ]
    return fact(righe)


def test_ritorni():
    r = kpi.ritorni(_fact_ritorni(), ore=72)
    assert r["accessi_valutati"] == 11
    assert r["accessi_con_ritorno"] == 2
    assert r["quota"] == pytest.approx(2 / 11)
    assert r["pazienti_con_ritorno"] == 2
    assert r["ritorni_con_ricovero"] == 1 and r["quota_ritorni_con_ricovero"] == pytest.approx(0.5)
    assert r["ritorni_alto_rischio"] == 1 and r["quota_ritorni_alto_rischio"] == pytest.approx(0.5)
    assert r["accessi_sovrapposti"] == 1
    # con 24 ore resta nessun ritorno
    assert kpi.ritorni(_fact_ritorni(), ore=24)["accessi_con_ritorno"] == 0


def test_ritorni_non_dipende_dall_ordine_delle_righe():
    f = _fact_ritorni()
    mescolata = f.sample(frac=1.0, random_state=3).reset_index(drop=True)
    assert kpi.ritorni(mescolata) == kpi.ritorni(f)


@pytest.mark.parametrize(("soglia", "giorni", "attesa"),
                         [(4, 365, 4), (4, 366, 4), (4, 181, 2), (4, 730, 8), (4, 30, 2), (6, 182, 3)])
def test_soglia_frequenti(soglia, giorni, attesa):
    assert kpi.soglia_frequenti(soglia, giorni) == attesa


def test_utenti_frequenti():
    righe = [{"id_paziente": "X", "dt_arrivo": f"2025-0{m}-10 10:00"} for m in (1, 3, 5, 7)]
    righe += [{"id_paziente": "Y", "dt_arrivo": "2025-02-10 10:00"},
              {"id_paziente": "Y", "dt_arrivo": "2025-04-10 10:00"},
              {"id_paziente": "Z", "dt_arrivo": "2025-12-31 10:00"},
              {"id_paziente": None, "dt_arrivo": "2025-01-01 10:00"}]
    u = kpi.utenti_frequenti(fact(righe), soglia_anno=4)
    assert u["giorni"] == 365 and u["soglia_periodo"] == 4
    assert u["pazienti"] == 1 and u["pazienti_totali"] == 3
    assert u["accessi"] == 4 and u["quota_accessi"] == pytest.approx(4 / 7)
    # sei mesi di dati: soglia riportata 2; senza riportarla resta 4
    meta = kpi.utenti_frequenti(fact([r for r in righe if r["dt_arrivo"] < "2025-07"]), soglia_anno=4)
    assert meta["soglia_periodo"] == 2 and meta["pazienti"] == 2 and meta["pazienti_soglia_anno"] == 0
    assert meta["quota_accessi_soglia_anno"] == 0


# --------------------------------------------------------------------------------------------
# Presenze orarie
# --------------------------------------------------------------------------------------------

def test_presenze_orarie_piccolo():
    f = fact([
        {"dt_arrivo": "2025-01-01 00:30", "dt_dimissione": "2025-01-01 02:00", "codice_struttura": "S1"},
        {"dt_arrivo": "2025-01-01 01:00", "dt_dimissione": "2025-01-01 01:30", "codice_struttura": "S2"},
        {"dt_arrivo": "2025-01-01 03:00", "dt_dimissione": "2025-01-01 02:00"},   # durata negativa: esclusa
        {"dt_arrivo": "2025-01-01 04:00"},                                          # senza dimissione: esclusa
    ])
    p = kpi.presenze_orarie(f)
    assert len(p) == 24 and p["istante"].iloc[0] == pd.Timestamp("2025-01-01 00:00")
    assert str(p["istante"].dtype) == "datetime64[us]"
    assert p["presenti"].iloc[:4].tolist() == [0, 2, 0, 0]
    durante = kpi.presenze_orarie(f, modo="ora")
    assert durante["presenti"].iloc[:4].tolist() == [1, 2, 0, 0]
    ps = kpi.presenze_orarie(f, per_struttura=True)
    assert set(ps["codice_struttura"]) == {"S1", "S2"} and len(ps) == 48
    assert ps.loc[ps["codice_struttura"] == "S1", "presenti"].iloc[:3].tolist() == [0, 1, 0]
    coda = kpi.presenze_orarie(f, fine="presa_carico")
    assert coda.empty            # nessuna presa in carico registrata


def test_presenze_orarie_come_conteggio_diretto():
    rng = np.random.default_rng(7)
    n = 300
    inizio = pd.Timestamp("2025-02-01")
    arr = inizio + pd.to_timedelta(rng.uniform(0, 5 * 24 * 60, n), unit="min")
    dur = pd.to_timedelta(rng.exponential(300, n), unit="min")
    righe = [{"dt_arrivo": a.floor("min"), "dt_dimissione": (a + d).floor("min")} for a, d in zip(arr, dur, strict=True)]
    f = fact(righe)
    p = kpi.presenze_orarie(f)
    a = f["dt_arrivo"].to_numpy()
    u = f["dt_dimissione"].to_numpy()
    for t, presenti in zip(p["istante"].to_numpy(), p["presenti"], strict=True):
        assert presenti == int(((a <= t) & (t < u)).sum())
    q = kpi.presenze_orarie(f, modo="ora")
    for t, presenti in zip(q["istante"].to_numpy(), q["presenti"], strict=True):
        fine_ora = t + np.timedelta64(1, "h")
        assert presenti == int(((a < fine_ora) & (u > t)).sum())


def test_presenze_medie():
    # 14 giorni: ogni giorno della settimana compare 2 volte; un paziente presente alle 10:00 del 1° lunedì
    f = fact([{"dt_arrivo": "2025-01-06 09:30", "dt_dimissione": "2025-01-06 10:30"},
              {"dt_arrivo": "2025-01-19 23:00", "dt_dimissione": "2025-01-19 23:30"}])
    m = kpi.presenze_medie(f)
    assert len(m) == 7 * 24 and (m["giorni"] == 2).all()
    lun10 = m[(m["giorno_settimana"] == 1) & (m["ora"] == 10)].iloc[0]
    assert lun10["presenti_medi"] == pytest.approx(0.5) and lun10["presenti_p90"] == pytest.approx(0.9)
    assert m["presenti_medi"].sum() == pytest.approx(1.0)      # anche la domenica alle 23:00


# --------------------------------------------------------------------------------------------
# Conformità ai tempi di triage
# --------------------------------------------------------------------------------------------

def test_conformita_triage():
    righe = [{"dt_arrivo": "2025-01-01 10:00", "triage_ingresso_livello": 1, "attesa_min": a} for a in (0, 0.5, 3)]
    righe += [{"dt_arrivo": "2025-01-01 10:00", "triage_ingresso_livello": 2, "attesa_min": a} for a in (10, 15, 20)]
    righe += [{"dt_arrivo": "2025-01-01 10:00", "triage_ingresso_livello": 4, "attesa_min": a} for a in (30, None)]
    righe += [{"dt_arrivo": "2025-01-01 10:00", "triage_ingresso_livello": 0, "attesa_min": 1}]
    par = {"triage": {"attesa_massima_min": {"1": 0, "2": 15, "3": 60, "4": 120, "5": 240},
                      "quota_obiettivo_entro_attesa": {"1": 0.99, "2": 0.6, "3": 0.8, "4": 0.75, "5": 0.75}}}
    c = kpi.conformita_triage(fact(righe), par).set_index("livello")
    assert c.index.tolist() == [1, 2, 3, 4, 5]
    assert c.loc[1, "entro"] == 2 and c.loc[1, "quota_entro"] == pytest.approx(2 / 3)   # immediato: < 1 minuto
    assert c.loc[2, "entro"] == 2 and c.loc[2, "quota_entro"] == pytest.approx(2 / 3)   # 15 minuti compreso
    assert bool(c.loc[2, "raggiunto"]) and not bool(c.loc[1, "raggiunto"])
    assert c.loc[2, "scarto"] == pytest.approx(2 / 3 - 0.6)
    assert c.loc[4, "accessi"] == 2 and c.loc[4, "accessi_valutati"] == 1 and c.loc[4, "quota_entro"] == 1
    assert math.isnan(c.loc[3, "quota_entro"]) and pd.isna(c.loc[3, "raggiunto"])
    # tolleranza diversa per il livello immediato
    c2 = kpi.conformita_triage(fact(righe), par, tolleranza_immediato_min=5).set_index("livello")
    assert c2.loc[1, "entro"] == 3
    # oppure dai parametri
    par["triage"]["tolleranza_immediato_min"] = 0.5
    c3 = kpi.conformita_triage(fact(righe), par).set_index("livello")
    assert c3.loc[1, "entro"] == 1


# --------------------------------------------------------------------------------------------
# Territorio
# --------------------------------------------------------------------------------------------

def _fact_territorio(giorni: int = 365, senza_eta: int = 0) -> pd.DataFrame:
    righe = [{"dt_arrivo": "2025-01-01 10:00", "comune_residenza": "001001", "residenza_tipo": "Italia", "eta": 22}
             for _ in range(5)]
    righe += [{"dt_arrivo": "2025-01-01 11:00", "comune_residenza": "001001", "residenza_tipo": "Italia", "eta": 72}
              for _ in range(10)]
    righe += [{"dt_arrivo": "2025-01-02 11:00", "comune_residenza": "001001", "residenza_tipo": "Italia", "eta": None}
              for _ in range(senza_eta)]
    righe += [{"dt_arrivo": "2025-01-01 12:00", "comune_residenza": "003001", "residenza_tipo": "Italia", "eta": 50},
              {"dt_arrivo": "2025-01-01 12:00", "comune_residenza": None, "residenza_tipo": "Estero", "eta": 30},
              {"dt_arrivo": "2025-01-01 12:00", "comune_residenza": None, "residenza_tipo": "Mancante"}]
    fine = pd.Timestamp("2025-01-01 09:00") + pd.Timedelta(days=giorni - 1)
    righe.append({"dt_arrivo": fine, "comune_residenza": None, "residenza_tipo": "Mancante"})
    return fact(righe)


def test_territorio_tassi():
    from scipy.stats import chi2

    t = kpi.territorio(_fact_territorio(), dim_comuni_prova(), PAR).set_index("cod_istat")
    assert t.index.tolist()[0] == "001001" and set(t.index) == {"001001", "001002", "002001", "003001"}
    a = t.loc["001001"]
    assert a["accessi"] == 15 and a["pop_tot"] == 1000 and a["anni_persona"] == pytest.approx(1000)
    assert a["tasso_grezzo"] == pytest.approx(15)
    assert a["tasso_grezzo_inf"] == pytest.approx(chi2.ppf(0.025, 30) / 2)
    assert a["tasso_grezzo_sup"] == pytest.approx(chi2.ppf(0.975, 32) / 2)
    w20, w70 = 6000, 5000
    dsr = (w20 * 5 / 500 + w70 * 10 / 500) / (w20 + w70) * 1000
    var = (w20 ** 2 * 5 / 500 ** 2 + w70 ** 2 * 10 / 500 ** 2) / (w20 + w70) ** 2 * 1000 ** 2
    d_inf, d_sup = chi2.ppf(0.025, 30) / 2, chi2.ppf(0.975, 32) / 2
    assert a["tasso_std"] == pytest.approx(dsr)
    assert a["tasso_std_inf"] == pytest.approx(dsr + math.sqrt(var / 15) * (d_inf - 15))
    assert a["tasso_std_sup"] == pytest.approx(dsr + math.sqrt(var / 15) * (d_sup - 15))
    b = t.loc["001002"]                      # comune di riferimento senza accessi
    assert b["accessi"] == 0 and b["tasso_grezzo"] == 0 and b["tasso_grezzo_inf"] == 0
    assert b["tasso_grezzo_sup"] == pytest.approx(chi2.ppf(0.975, 2) / 2 / 500 * 1000)
    assert b["tasso_std"] == 0 and math.isnan(b["tasso_std_sup"])
    c = t.loc["003001"]                      # comune con accessi ma fuori dalla dimensione
    assert not bool(c["in_riferimento"]) and c["accessi"] == 1 and math.isnan(c["tasso_grezzo"])
    assert t["accessi"].sum() == 16          # esteri e mancanti esclusi
    assert t.loc["001001", "quota_accessi"] == pytest.approx(15 / 16)


def test_territorio_periodo_ed_eta_mancante():
    t = kpi.territorio(_fact_territorio(giorni=73, senza_eta=3), dim_comuni_prova(), PAR).set_index("cod_istat")
    a = t.loc["001001"]
    assert a["accessi"] == 18 and a["accessi_eta_nota"] == 15
    assert a["anni_persona"] == pytest.approx(1000 * 73 / 365)
    assert a["tasso_grezzo"] == pytest.approx(18 / 200 * 1000)
    dsr = (6000 * 6 / 100 + 5000 * 12 / 100) / 11000 * 1000      # accessi ripartiti 6 e 12, anni-persona 100
    assert a["tasso_std"] == pytest.approx(dsr)


def test_territorio_per_provincia_e_senza_dim():
    t = kpi.territorio(_fact_territorio(), dim_comuni_prova(), PAR, per="provincia").set_index("cod_prov")
    assert t.loc["001", "comuni"] == 2 and t.loc["001", "pop_tot"] == 1500
    assert t.loc["001", "tasso_grezzo"] == pytest.approx(15 / 1500 * 1000)
    assert t.loc["002", "accessi"] == 0
    r = kpi.territorio(_fact_territorio(), dim_comuni_prova(), PAR, per="regione")
    assert r["accessi"].sum() == 16
    # senza dimensione: comuni di riferimento delle province dei residenti (codici non reali qui)
    s = kpi.territorio(_fact_territorio(), None, PAR)
    assert s["accessi"].sum() == 16 and s["cod_istat"].str.len().eq(6).all()


def test_concentrazione():
    righe = [{"dt_arrivo": "2025-01-01", "comune_residenza": c, "residenza_tipo": "Italia"}
             for c, k in [("001001", 5), ("001002", 3), ("001003", 1), ("001004", 1)] for _ in range(k)]
    righe.append({"dt_arrivo": "2025-01-01", "residenza_tipo": "Estero"})
    c = kpi.concentrazione(fact(righe), n=2)
    assert c["comuni_con_accessi"] == 4 and c["accessi_residenti"] == 10
    assert c["accessi_primi_n"] == 8 and c["quota_primi_n"] == pytest.approx(0.8)
    assert c["quota_primi_n_su_totale"] == pytest.approx(8 / 11)
    assert c["comuni_primi_n"] == ["001001", "001002"]


# --------------------------------------------------------------------------------------------
# Serie e matrici
# --------------------------------------------------------------------------------------------

def test_serie_giornaliera():
    righe = [{"dt_arrivo": f"2025-01-{g:02d} 10:00"} for g in range(1, 11) if g != 4 for _ in range(g)]
    s = kpi.serie_giornaliera(fact(righe))
    assert len(s) == 10 and s.loc[3, "accessi"] == 0
    assert s["media_mobile_7"].iloc[:6].isna().all()
    assert s["media_mobile_7"].iloc[6] == pytest.approx((1 + 2 + 3 + 0 + 5 + 6 + 7) / 7)
    assert s.loc[0, "giorno_settimana"] == 3        # 1/1/2025 era mercoledì


def test_serie_mensile_piu_anni():
    righe = [{"dt_arrivo": "2024-11-15 10:00", "id_paziente": "A", "attesa_min": 10},
             {"dt_arrivo": "2024-11-20 10:00", "id_paziente": "A", "attesa_min": 30},
             {"dt_arrivo": "2025-01-02 10:00", "id_paziente": "B", "attesa_min": 5}]
    s = kpi.serie_mensile(fact(righe))
    assert s["anno_mese"].tolist() == ["2024-11", "2024-12", "2025-01"]
    assert str(s["anno_mese"].dtype) == "string"
    assert s["giorni"].tolist() == [16, 31, 2]
    assert s["accessi"].tolist() == [2, 0, 1] and s["pazienti"].tolist() == [1, 0, 1]
    assert s.loc[0, "attesa_mediana"] == 20 and math.isnan(s.loc[1, "attesa_mediana"])
    assert s.loc[2, "accessi_giorno"] == pytest.approx(0.5)


def test_matrice_ora_giorno():
    # 2 settimane intere dal lunedì 6/1/2025; 3 arrivi il lunedì alle 10, 1 la domenica alle 23
    righe = [{"dt_arrivo": "2025-01-06 10:05"}, {"dt_arrivo": "2025-01-06 10:55"},
             {"dt_arrivo": "2025-01-13 10:20"}, {"dt_arrivo": "2025-01-19 23:59"}]
    m = kpi.matrice_ora_giorno(fact(righe))
    assert len(m) == 168 and (m["giorni"] == 2).all()
    lun10 = m[(m["giorno_settimana"] == 1) & (m["ora"] == 10)].iloc[0]
    assert lun10["accessi"] == 3 and lun10["accessi_medi"] == pytest.approx(1.5)
    assert m[(m["giorno_settimana"] == 7) & (m["ora"] == 23)]["accessi_medi"].iloc[0] == pytest.approx(0.5)
    assert m["accessi"].sum() == 4


# --------------------------------------------------------------------------------------------
# Tabelle per gruppo
# --------------------------------------------------------------------------------------------

def test_per_triage():
    righe = [{"dt_arrivo": "2025-01-01 10:00", "triage_ingresso": c, "triage_ingresso_livello": liv,
              "attesa_min": a, "esito_gruppo": e}
             for c, liv, a, e in [("V", 4, 40, "Domicilio"), ("V", 4, 60, "Ricovero"), ("R", 1, 2, "Ricovero"),
                                  ("N", 0, 5, "Decesso"), (None, None, 10, None), ("B", 5, 90, "Domicilio")]]
    t = kpi.per_triage(fact(righe))
    assert t["codice"].tolist()[:4] == ["R", "V", "B", "N"] and pd.isna(t["codice"].iloc[4])
    assert t["accessi"].sum() == 6 and t["quota"].sum() == pytest.approx(1)
    v = t[t["codice"] == "V"].iloc[0]
    assert v["attesa_mediana"] == 50 and v["attesa_p90"] == pytest.approx(58) and v["quota_ricoveri"] == 0.5


def test_per_struttura_codici_testo():
    righe = [{"dt_arrivo": "2025-01-01 10:00", "codice_struttura": s, "id_paziente": p, "esito_gruppo": e,
              "triage_ingresso_livello": liv, "attesa_min": a}
             for s, p, e, liv, a in [("000101", "A", "Ricovero", 4, 10), ("000101", "A", "Abbandono", 2, 30),
                                     ("000101", "B", "Domicilio", 5, 20), ("00010201", "C", "Domicilio", 4, 5)]]
    t = kpi.per_struttura(fact(righe))
    assert t["codice_struttura"].tolist() == ["000101", "00010201"]
    prima = t.iloc[0]
    assert prima["accessi"] == 3 and prima["pazienti"] == 2 and prima["quota"] == pytest.approx(0.75)
    assert prima["quota_minori_ingresso"] == pytest.approx(2 / 3)
    assert prima["quota_ricoveri"] == pytest.approx(1 / 3) and prima["quota_abbandoni"] == pytest.approx(1 / 3)
    assert prima["attesa_mediana"] == 20


def test_per_esito_e_flussi():
    righe = [{"dt_arrivo": "2025-01-01 10:00", "esito": e, "esito_gruppo": g, "modalita_arrivo_gruppo": m}
             for e, g, m in [("1", "Domicilio", "Autonomo"), ("1", "Domicilio", "Autonomo"),
                             ("2", "Ricovero", "Mezzo di soccorso"), (None, None, None)]]
    f = fact(righe)
    e = kpi.per_esito(f)
    assert e.iloc[0][["esito", "esito_gruppo", "accessi"]].tolist() == ["1", "Domicilio", 2]
    assert e["accessi"].sum() == 4
    fl = kpi.flussi(f)
    assert fl.iloc[0].tolist() == ["Autonomo", "Domicilio", 2]
    assert ("Non rilevato", "Non rilevato") in set(zip(fl["sorgente"], fl["destinazione"], strict=True))
    fl2 = kpi.flussi(f, da="esito", a="esito_gruppo")
    assert fl2["accessi"].sum() == 4
    with pytest.raises(ValueError):
        kpi.flussi(f, da="colonna_inesistente")


def test_piramide():
    righe = [{"dt_arrivo": "2025-01-01 10:00", "fascia_eta": fa, "sesso": s}
             for fa, s in [("85+", "F"), ("15-44", "M"), ("0-14", "F"), ("15-44", "M"), ("15-44", None)]]
    p = kpi.piramide(fact(righe))
    assert p["fascia_eta"].tolist() == ["0-14", "0-14", "15-44", "15-44", "85+", "85+"]
    assert p["sesso"].tolist() == ["M", "F"] * 3
    assert p["accessi"].tolist() == [0, 1, 2, 0, 0, 1]


def test_diagnosi_frequenti():
    righe = [{"dt_arrivo": "2025-01-01 10:00", "diagnosi_principale": d, "diagnosi_capitolo": c}
             for d, c in [("4659", "08 Apparato respiratorio"), ("4659", "08 Apparato respiratorio"),
                          ("V700", "18 Codici V"), ("04331", None), (None, None), (None, None), (None, None)]]
    f = fact(righe)
    d = kpi.diagnosi_frequenti(f, n=2)
    assert d["diagnosi_principale"].tolist() == ["4659", "04331"]
    assert d["accessi"].tolist() == [2, 1] and d["quota"].iloc[0] == pytest.approx(2 / 7)
    assert pd.isna(d["diagnosi_capitolo"].iloc[1])
    cap = kpi.diagnosi_frequenti(f, per="capitolo")
    assert cap["diagnosi_capitolo"].tolist() == ["08 Apparato respiratorio", "18 Codici V"]


def test_periodo_e_fattore_annuo():
    f = fact([{"dt_arrivo": "2024-01-01 00:10"}, {"dt_arrivo": "2024-12-31 23:50"}])
    assert kpi.giorni_periodo(f) == 366
    assert kpi.fattore_annuo(f) == pytest.approx(365 / 366)
    assert math.isnan(kpi.fattore_annuo(contract.fact_vuota()))
