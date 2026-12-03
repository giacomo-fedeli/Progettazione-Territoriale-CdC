"""Test della rete CdC (network.py): piccoli esempi con ottimo noto e una prova su geografia reale."""
from __future__ import annotations

import itertools
import math
import time

import numpy as np
import pandas as pd
import pytest

from ptcdc import network, riferimenti
from ptcdc.contract import CDC_CLASSI

COMP, NCL, NCOMP = CDC_CLASSI

# parametri espliciti per capacità, orari e costi: i test non dipendono dal registro
PAR = {
    "territorio": {"province_analisi": [], "tasso_per": 1000, "quota_accessi_province": 0.8},
    "rete": {"tasso_minimo_territorio": 50, "popolazione_minima_sede": 5000, "sedi_obbligate": [],
             "distanza_massima_km": None, "copertura_km": 10, "copertura_quota_obiettivo": 0.9,
             "fattore_strada": 1.3, "velocita_kmh": 45, "abitanti_hub": 40000, "numero_massimo_sedi": 4},
    "capacita": {"visite_ora_medico": 3, "utilizzo_massimo": 0.85, "settimane_anno": 52},
    "cdc": {"quota_base": 0.5,
            "orario_spoke": {"giorni": [1, 2, 3, 4, 5, 6], "inizio": 8, "fine": 20},
            "orario_hub": {"giorni": [1, 2, 3, 4, 5, 6, 7], "inizio": 0, "fine": 24}},
    "costi": {"preset": "base",
              "base": {"euro_ora_medico": 38.72, "costo_fte_infermiere": 44965.97, "ore_fte": 1500,
                       "amministrativi_hub": 2, "amministrativi_spoke": 1, "costo_sede_hub": 100000,
                       "costo_sede_spoke": 50000}},
}


def _linea(x: list[float], pesi: list[float] | None = None, candidati: list[int] | None = None):
    """Comuni su una retta (km = |x_i - x_j|): domanda e distanze in formato lungo."""
    cod = [f"C{i:02d}" for i in range(len(x))]
    w = pesi if pesi is not None else [1.0] * len(x)
    dom = pd.DataFrame({"cod_istat": pd.array(cod, dtype="string"), "domanda": w,
                        "popolazione": [1000] * len(x), "in_territorio": True})
    cand = range(len(x)) if candidati is None else candidati
    righe = [(cod[i], cod[j], abs(x[i] - x[j])) for i in range(len(x)) for j in cand]
    dist = pd.DataFrame(righe, columns=["origine", "destinazione", "km"]).astype({"origine": "string",
                                                                                  "destinazione": "string"})
    dist["minuti"] = dist["km"] / 45 * 60
    return dom, dist


def _comuni_prova() -> pd.DataFrame:
    """Piccola tabella di comuni inventati (due province, AA e BB)."""
    return pd.DataFrame({
        "cod_istat": pd.array(["001001", "001002", "001003", "001004", "002001", "002002"], dtype="string"),
        "comune": pd.array(["Città Alta", "Sant'Elia", "Monte", "Piano", "Monte", "Valle"], dtype="string"),
        "sigla_prov": pd.array(["AA", "AA", "AA", "AA", "BB", "BB"], dtype="string"),
        "provincia": pd.array(["Prima", "Prima", "Prima", "Prima", "Seconda", "Seconda"], dtype="string"),
        "cod_prov": pd.array(["001", "001", "001", "001", "002", "002"], dtype="string"),
        "lat": [45.00, 45.05, 45.10, 45.15, 46.00, 46.05],
        "lon": [9.00, 9.00, 9.00, 9.00, 10.00, 10.00],
        "pop_tot": pd.array([20000, 8000, 3000, 1000, 10000, 4000], dtype="Int64"),
    })


def _fact_comuni(conteggi: dict[str | None, tuple[int, int]], giorni: int = 73) -> pd.DataFrame:
    """Fact minima: per comune (accessi, compatibili), distribuiti sui giorni del periodo."""
    righe = []
    inizio = pd.Timestamp("2025-01-01")
    for cod, (n, c) in conteggi.items():
        for i in range(n):
            t = inizio + pd.Timedelta(days=i % giorni, hours=8 + i % 10)
            righe.append({"comune_residenza": cod, "dt_arrivo": t, "classe": COMP if i < c else NCOMP})
    righe.append({"comune_residenza": None, "dt_arrivo": inizio + pd.Timedelta(days=giorni - 1, hours=12),
                  "classe": NCL})
    f = pd.DataFrame(righe)
    out = pd.DataFrame({
        "comune_residenza": pd.array(f["comune_residenza"].tolist(), dtype="string"),
        "dt_arrivo": pd.to_datetime(f["dt_arrivo"]).astype("datetime64[us]"),
        "cdc_classe": pd.array(f["classe"].tolist(), dtype="string"),
        "valore_prestazioni_eur": 50.0,
    })
    out["data_arrivo"] = out["dt_arrivo"].dt.normalize()
    out["ora_arrivo"] = out["dt_arrivo"].dt.hour.astype("Int64")
    return out


# ---------------------------------------------------------------------------------------------
# Distanze
# ---------------------------------------------------------------------------------------------

def test_haversine_un_grado_di_latitudine():
    km = network._haversine([45.0], [9.0], [46.0], [9.0])[0, 0]
    assert km == pytest.approx(111.19, abs=0.05)


def test_matrice_distanze_stima_e_matrice_utente():
    com = _comuni_prova()
    o, d = com.iloc[:4], com.iloc[[0, 4]]
    m = network.matrice_distanze(o, d, PAR)
    assert len(m) == 8 and set(m["fonte"]) == {"stima"}
    r = m.set_index(["origine", "destinazione"])
    linea = network._haversine([45.0], [9.0], [45.05], [9.0])[0, 0]
    assert r.loc[("001002", "001001"), "km"] == pytest.approx(linea * 1.3)
    assert r.loc[("001002", "001001"), "minuti"] == pytest.approx(linea * 1.3 / 45 * 60)
    assert r.loc[("001001", "001001"), "km"] == 0
    utente = pd.DataFrame({"origine": ["1002", "1003"], "destinazione": ["1001", "1001"],   # zeri persi
                           "km": [7.0, np.nan], "minuti": [np.nan, 30.0]})
    m2 = network.matrice_distanze(o, d, PAR, matrice_utente=utente).set_index(["origine", "destinazione"])
    assert m2.loc[("001002", "001001"), "km"] == 7.0
    assert m2.loc[("001002", "001001"), "minuti"] == pytest.approx(7.0 / 45 * 60)
    assert m2.loc[("001003", "001001"), "minuti"] == 30.0
    assert m2.loc[("001003", "001001"), "fonte"] == "utente"
    assert m2.loc[("001004", "001001"), "fonte"] == "stima"
    assert str(m2.reset_index()["origine"].dtype) == "string"


def test_matrice_distanze_distanza_max_e_blocchi():
    com = _comuni_prova()
    piena = network.matrice_distanze(com, com, PAR)
    vicine = network.matrice_distanze(com, com, PAR, distanza_max=20, blocco=7)
    assert len(piena) == 36
    assert (vicine["km"] <= 20).all() and len(vicine) == int((piena["km"] <= 20).sum())


# ---------------------------------------------------------------------------------------------
# p-median, copertura, frontiera
# ---------------------------------------------------------------------------------------------

def test_p_median_esempio_con_ottimo_noto():
    dom, dist = _linea([0, 1, 2, 10, 11, 12])
    sol = network.p_median(dom, dist, 2)
    assert sol["stato"] == network.STATO_OTTIMO
    assert sol["sedi"] == ["C01", "C04"]
    assert sol["obiettivo"] == pytest.approx(4.0)
    ass = sol["assegnazione"].set_index("comune")
    assert ass.loc["C00", "sede"] == "C01" and ass.loc["C05", "sede"] == "C04"
    assert {"comune", "sede", "km"} <= set(sol["assegnazione"].columns)
    assert sol["secondi"] >= 0


def test_p_median_sede_obbligata_e_euristica():
    dom, dist = _linea([0, 1, 2, 10, 11, 12])
    sol = network.p_median(dom, dist, 2, obbligate=["C00"])
    assert sol["sedi"] == ["C00", "C04"] and sol["obiettivo"] == pytest.approx(5.0)
    eur = network.p_median(dom, dist, 2, metodo="euristica")
    assert eur["stato"] == network.STATO_EURISTICA and eur["obiettivo"] == pytest.approx(4.0)


def test_p_median_uguale_alla_ricerca_esaustiva():
    rng = np.random.default_rng(7)
    n, m, k = 12, 8, 3
    xy = rng.uniform(0, 30, size=(n, 2))
    w = rng.integers(0, 50, n).astype(float)
    cod = [f"{i + 1:06d}" for i in range(n)]
    cand = list(range(m))
    dmat = np.hypot(*(xy[:, None, :] - xy[None, cand, :]).transpose(2, 0, 1))
    dist = pd.DataFrame({"origine": np.repeat(cod, m), "destinazione": np.tile([cod[j] for j in cand], n),
                         "km": dmat.ravel()})
    dom = pd.DataFrame({"cod_istat": cod, "domanda": w})
    migliore = min(float(np.sum(w * dmat[:, list(s)].min(axis=1))) for s in itertools.combinations(range(m), k))
    sol = network.p_median(dom, dist, k)
    assert sol["obiettivo"] == pytest.approx(migliore, rel=1e-6)
    assert network.p_median(dom, dist, k, metodo="euristica")["obiettivo"] <= migliore * 1.05


def test_p_median_non_risolvibile():
    dom, dist = _linea([0, 1, 2, 10, 11, 12], candidati=[1, 4])
    sol = network.p_median(dom, dist, 1, distanza_max=5)
    assert sol["stato"] == network.STATO_NON_RISOLVIBILE and not sol["risolto"]
    assert "comuni" in sol["messaggio"] or "rete" in sol["messaggio"]
    assert sol["sedi"] == [] and math.isnan(sol["obiettivo"])
    assert network.p_median(dom, dist, 3)["stato"] == network.STATO_NON_RISOLVIBILE      # k > candidati
    assert network.p_median(dom, dist, 1, obbligate=["C00"])["stato"] == network.STATO_NON_RISOLVIBILE
    # ogni comune ha un candidato entro 9 km, ma il MILP dimostra che 1 sede non basta
    dom2, dist2 = _linea([0, 1, 2, 10, 11, 12])
    sol2 = network.p_median(dom2, dist2, 1, distanza_max=9)
    assert sol2["stato"] == network.STATO_NON_RISOLVIBILE and sol2["metodo"] == "milp"
    assert network.p_median(dom2, dist2, 1, distanza_max=10)["sedi"] in (["C02"], ["C03"])
    assert network.p_median(dom2, dist2, 2, distanza_max=9)["stato"] == network.STATO_OTTIMO


def test_p_median_modello_grande_usa_euristica():
    dom, dist = _linea([0, 1, 2, 10, 11, 12])
    sol = network.p_median(dom, dist, 2, max_variabili=10)
    assert sol["metodo"] == "euristica" and "troppo grande" in sol["messaggio"]
    assert sol["obiettivo"] == pytest.approx(4.0)


def test_copertura_massima():
    dom, dist = _linea([0, 1, 2, 10, 11, 12], pesi=[1, 1, 1, 2, 2, 2])
    sol = network.copertura_massima(dom, dist, 1, raggio=1)
    assert sol["stato"] == network.STATO_OTTIMO and sol["sedi"] == ["C04"]
    assert sol["quota_coperta"] == pytest.approx(6 / 9)
    assert network.copertura_massima(dom, dist, 2, raggio=1)["quota_coperta"] == pytest.approx(1.0)


def test_frontiera_k_consigliato():
    dom, dist = _linea([0, 1, 2, 10, 11, 12])
    par = {"rete": {"copertura_km": 1, "copertura_quota_obiettivo": 0.9, "distanza_massima_km": None,
                    "numero_massimo_sedi": 4, "sedi_obbligate": []}}
    fr = network.frontiera(dom, dist, parametri=par, valuta=False)
    assert fr["k"].tolist() == [1, 2, 3, 4]
    assert {"km_medio", "p90_km", "quota_entro_copertura", "km_max", "obiettivo"} <= set(fr.columns)
    assert fr.attrs["k_consigliato"] == 2 and fr.loc[fr["consigliato"], "k"].tolist() == [2]
    assert fr["obiettivo"].is_monotonic_decreasing
    assert fr.loc[fr["k"] == 2, "km_medio"].iloc[0] == pytest.approx(4 / 6)


def test_k_minimo_e_frontiera_estesa():
    dom, dist = _linea([0, 1, 2, 10, 11, 12, 20, 21, 22])
    assert network.k_minimo(dom, dist, 2) == 3          # una sede al centro di ogni gruppo
    assert network.k_minimo(dom, dist, 0.5) == 9         # ogni comune deve avere la sua sede
    assert network.k_minimo(dom, dist, None) == 1
    par = {"rete": {"copertura_km": 1, "copertura_quota_obiettivo": 0.9, "distanza_massima_km": 2,
                    "numero_massimo_sedi": 2, "sedi_obbligate": []}}
    fr = network.frontiera(dom, dist, parametri=par, valuta=False)
    assert fr.attrs["k_esteso"] and fr.attrs["k_minimo"] == 3
    assert fr["k"].tolist() == [3, 4, 5, 6, 7, 8]
    assert (fr["stato"] == network.STATO_OTTIMO).all()
    assert fr.attrs["k_consigliato"] == 3


def test_frontiera_senza_soluzioni_ha_tutte_le_colonne():
    dom, dist = _linea([0, 1, 2, 10, 11, 12], candidati=[0, 1])
    par = dict(PAR, rete=dict(PAR["rete"], distanza_massima_km=5, numero_massimo_sedi=2))
    fr = network.frontiera(dom, dist, parametri=par)
    assert fr["k"].tolist() == [1, 2] and not fr.attrs["k_esteso"] and fr.attrs["k_minimo"] is None
    assert {"n_hub", "gestite", "costo_annuo", "costo_per_visita", "messaggio"} <= set(fr.columns)
    assert fr["messaggio"].str.contains("entro 5 km").all()
    assert fr.attrs["k_consigliato"] is None


def test_candidati_aree_isolate():
    com = _comuni_prova().iloc[:4]                      # quattro comuni in fila, ~7,2 km stradali l'uno dall'altro
    dom = pd.DataFrame({"cod_istat": com["cod_istat"], "popolazione": [20000, 8000, 3000, 1000],
                        "in_territorio": True})
    par = {"rete": {"popolazione_minima_sede": 5000, "distanza_massima_km": 10, "fattore_strada": 1.3,
                    "sedi_obbligate": []}}
    c = network.candidati(dom, com, par)
    assert c["cod_istat"].tolist() == ["001001", "001002", "001003"]
    assert c.set_index("cod_istat").loc["001003", "motivo"] == "area isolata"   # il più popoloso vicino a 001004
    senza = network.candidati(dom, com, {"rete": dict(par["rete"], copri_aree_isolate=False)})
    assert senza["cod_istat"].tolist() == ["001001", "001002"]
    nessun_limite = network.candidati(dom, com, {"rete": dict(par["rete"], distanza_massima_km=None)})
    assert nessun_limite["cod_istat"].tolist() == ["001001", "001002"]


# ---------------------------------------------------------------------------------------------
# Valutazione e confronto
# ---------------------------------------------------------------------------------------------

def _due_comuni(pop=(30000, 20000), w=(1000.0, 500.0)):
    dom = pd.DataFrame({"cod_istat": pd.array(["000001", "000002"], dtype="string"), "domanda": list(w),
                        "compatibili_annui": list(w), "popolazione": list(pop), "in_territorio": True})
    dom.attrs["accessi_annui_totali"] = 15000.0
    dist = pd.DataFrame({"origine": ["000001", "000002"], "destinazione": ["000001", "000001"],
                         "km": [0.0, 12.0], "minuti": [0.0, 16.0]})
    return dom, dist


def test_valuta_rete_hub_costo_formula():
    dom, dist = _due_comuni()
    v = network.valuta_rete(["000001"], dom, dist, PAR)
    s = v["sedi"].iloc[0]
    assert s["tipo"] == "Hub" and s["abitanti"] == 50000 and s["comuni"] == 2
    assert s["domanda_in_orario"] == pytest.approx(1500)
    assert s["presa_in_carico"] == pytest.approx(750)
    assert s["medici_presenti"] == 1
    assert s["ore_apertura"] == pytest.approx(8736)
    assert s["capacita"] == pytest.approx(22276.8)
    assert s["costo_totale"] == pytest.approx(790071.67, abs=0.01)
    assert s["costo_medici"] == pytest.approx(338257.92, abs=0.01)
    k = v["kpi"]
    assert k["gestite"] == pytest.approx(750)
    assert k["costo_per_visita"] == pytest.approx(790071.67 / 750, abs=1e-4)
    assert k["riduzione_ps"] == pytest.approx(750 / 15000)
    assert k["km_medio"] == pytest.approx(500 * 12 / 1500)
    assert k["quota_entro_copertura"] == pytest.approx(1000 / 1500)
    assert k["ammissibile"] is False and k["motivi_non_ammissibile"]
    assert v["peggiori"]["comune"].iloc[0] == "000002"
    assert v["assegnazione"]["fascia_km"].tolist() == ["0-5 km", "oltre 10 km"]   # fasce: metà e copertura


def test_valuta_rete_spoke_orari_e_profilo():
    dom, dist = _due_comuni(pop=(10000, 5000))
    v = network.valuta_rete(["000001"], dom, dist, PAR)
    s = v["sedi"].iloc[0]
    assert s["tipo"] == "Spoke" and s["ore_apertura"] == pytest.approx(3744)
    assert s["domanda_in_orario"] == pytest.approx(1500 * 72 / 168)      # profilo uniforme: 72 ore su 168
    assert s["costo_totale"] == pytest.approx(352168.71, abs=0.01)
    # tutta la domanda la domenica alle 10: la spoke è chiusa
    prof = pd.DataFrame({"giorno_settimana": [7], "ora": [10], "accessi": [1]})
    v2 = network.valuta_rete(["000001"], dom, dist, PAR, prof)
    assert v2["kpi"]["domanda_in_orario"] == 0 and v2["kpi"]["gestite"] == 0
    # tipo imposto dall'utente
    v3 = network.valuta_rete(pd.DataFrame({"cod_istat": ["000001"], "tipo": ["hub"]}), dom, dist, PAR)
    assert v3["sedi"]["tipo"].iloc[0] == "Hub"


def test_valuta_rete_medici_dal_picco():
    dom, dist = _due_comuni(w=(100000.0, 0.0))
    s = network.valuta_rete(["000001"], dom, dist, PAR)["sedi"].iloc[0]
    picco = 100000 / 168 * 0.5 / (365 / 7)
    assert s["picco_visite_ora"] == pytest.approx(picco)
    assert s["medici_presenti"] == math.ceil(picco / (3 * 0.85))


def test_valuta_rete_stima_le_coppie_mancanti():
    com = _comuni_prova().iloc[:4]
    dom = com.rename(columns={"pop_tot": "popolazione"}).assign(domanda=100.0, in_territorio=True)
    stimate = network.matrice_distanze(com, com.iloc[[0]], PAR)
    v = network.valuta_rete(["001001", "001004"], dom, stimate, PAR)
    assert v["kpi"]["comuni_non_assegnati"] == 0 and not v["note"]      # tutto stimato: niente da segnalare
    assert v["assegnazione"].set_index("comune").loc["001004", "sede"] == "001004"
    utente = stimate.drop(columns="fonte")                                # matrice data dall'utente, incompleta
    assert network.valuta_rete(["001001", "001004"], dom, utente, PAR)["note"]


def test_gini_e_quantile():
    assert network._gini(np.array([5.0, 5.0, 5.0]), np.ones(3)) == 0.0
    assert network._gini(np.array([0.0, 10.0]), np.ones(2)) == pytest.approx(0.5)
    assert network._quantile_pesato(np.array([1.0, 2.0, 3.0]), np.array([1.0, 1.0, 8.0]), 0.9) == 3.0


def test_confronta_reti():
    a = {"kpi": {"n_sedi": 6, "km_medio": 5.0, "gestite": 100.0, "costo_annuo": 10.0}}
    b = {"n_sedi": 10, "km_medio": 4.0, "gestite": 100.0, "costo_annuo": 15.0}
    c = network.confronta_reti(a, b).set_index("indicatore")
    assert list(c.columns[:5]) == ["descrizione", "proposta", "riferimento", "scarto", "meglio_se"]
    assert c.loc["km_medio", "scarto"] == pytest.approx(1.0) and c.loc["km_medio", "migliore"] == "riferimento"
    assert c.loc["costo_annuo", "migliore"] == "proposta" and c.loc["costo_annuo", "meglio_se"] == "basso"
    assert c.loc["gestite", "migliore"] == "pari"


# ---------------------------------------------------------------------------------------------
# Domanda, candidati, comuni
# ---------------------------------------------------------------------------------------------

def test_domanda_per_comune():
    com = _comuni_prova()
    f = _fact_comuni({"001001": (400, 100), "001002": (150, 30), "001003": (2, 1), "002001": (60, 10),
                      "123456": (5, 1)})
    d = network.domanda_per_comune(f, com, PAR)
    assert d.attrs["giorni"] == 73 and d.attrs["fattore_annuo"] == pytest.approx(5.0)
    assert d.attrs["province_analisi"] == ["AA"]                       # 552 di 617 accessi riconosciuti
    assert d.attrs["accessi_senza_comune"] == 1
    r = d.set_index("cod_istat")
    assert r.loc["001001", "accessi_annui"] == pytest.approx(2000)
    assert r.loc["001001", "compatibili_annui"] == pytest.approx(500)
    assert r.loc["001001", "tasso_annuo"] == pytest.approx(2000 / 20000 * 1000)
    assert bool(r.loc["001001", "in_territorio"]) and bool(r.loc["001002", "in_territorio"])
    assert not bool(r.loc["001003", "in_territorio"])                 # tasso 3,3 per 1000 sotto soglia
    assert r.loc["001004", "accessi"] == 0                              # comune della provincia senza accessi
    assert r.loc["001003", "gruppo"] == network.GRUPPO_SOTTO_SOGLIA
    assert r.loc["002001", "gruppo"] == network.GRUPPO_ALTRA_PROVINCIA
    assert r.loc["123456", "gruppo"] == network.GRUPPO_NON_RICONOSCIUTO
    assert "002002" not in r.index                                     # altra provincia senza accessi
    assert r.loc["001001", "domanda"] == r.loc["001001", "compatibili_annui"]
    assert str(d["cod_istat"].dtype) == "string" and str(d["popolazione"].dtype) == "Int64"
    d2 = network.domanda_per_comune(f, com, {"territorio": {"province_analisi": ["Seconda"]}})
    assert d2.attrs["province_analisi"] == ["BB"] and d2.attrs["province_da_parametri"]
    senza = network.domanda_per_comune(f.drop(columns="cdc_classe"), com, PAR)
    assert senza.set_index("cod_istat").loc["001001", "domanda"] == pytest.approx(2000)


def test_candidati_e_obbligate():
    com = _comuni_prova()
    f = _fact_comuni({"001001": (400, 100), "001002": (150, 30), "001003": (2, 1), "002001": (60, 10)})
    d = network.domanda_per_comune(f, com, PAR)
    c = network.candidati(d, com, PAR)
    assert c["cod_istat"].tolist() == ["001001", "001002"]
    c2 = network.candidati(d, com, {"rete": {"sedi_obbligate": ["Valle"]}})
    assert "002002" in c2["cod_istat"].tolist()
    assert bool(c2.set_index("cod_istat").loc["002002", "obbligata"])


def test_risolvi_comuni():
    com = _comuni_prova()
    trovati, non = network.risolvi_comuni(["citta alta", "Sant Elia", "1001", "Monte", "Monte (BB)",
                                           "Citta Alts", "Nessuno", None, ""], com)
    assert trovati == ["001001", "001002", "002001"]
    assert any(x.startswith("Monte (omonimi") for x in non) and "Nessuno" in non
    assert network.risolvi_comuni("Valle", com) == (["002002"], [])


def test_risolvi_comuni_codice_storico():
    st = riferimenti.codici_storici()
    attuali = set(riferimenti.comuni()["cod_istat"])
    riga = st[st["cod_istat"].isin(attuali) & ~st["cod_istat_storico"].isin(attuali)].iloc[0]
    trovati, non = network.risolvi_comuni([riga["cod_istat_storico"]])
    assert trovati == [riga["cod_istat"]] and non == []


def test_profilo_domanda():
    f = _fact_comuni({"001001": (10, 10), "001002": (4, 2)})
    p = network.profilo_domanda(f)
    assert len(p) == 168 and p["quota"].sum() == pytest.approx(1.0) and p["accessi"].sum() == 12
    pc = network.profilo_domanda(f, per_comune=True)
    assert pc.groupby("cod_istat")["quota"].sum().tolist() == pytest.approx([1.0, 1.0])


# ---------------------------------------------------------------------------------------------
# Prova su geografia reale con domanda sintetica
# ---------------------------------------------------------------------------------------------

def test_prova_su_una_provincia_reale():
    t0 = time.perf_counter()
    com = riferimenti.comuni()
    n_com = com.groupby("sigla_prov").size()
    grandi = com[com["pop_tot"] >= 5000].groupby("sigla_prov").size()
    scelte = grandi[n_com.reindex(grandi.index).between(50, 160)]
    sigla = scelte.sort_values(ascending=False, kind="stable").index[0]
    sub = com[com["sigla_prov"] == sigla]
    # domanda sintetica: 1 accesso ogni 50 abitanti in 30 giorni, un terzo compatibili
    n = (sub["pop_tot"].astype(float) // 50).astype(int).to_numpy()
    cod = np.repeat(sub["cod_istat"].to_numpy(dtype=object), n)
    rng = np.random.default_rng(3)
    dt = pd.Timestamp("2025-03-01") + pd.to_timedelta(rng.integers(0, 30 * 24 * 60, len(cod)), unit="min")
    f = pd.DataFrame({"comune_residenza": pd.array(cod, dtype="string"),
                      "dt_arrivo": pd.Series(dt).astype("datetime64[us]"),
                      "cdc_classe": pd.array(rng.choice([COMP, NCOMP, COMP, NCOMP, NCL], len(cod)), dtype="string")})
    f["data_arrivo"] = f["dt_arrivo"].dt.normalize()
    f["ora_arrivo"] = f["dt_arrivo"].dt.hour.astype("Int64")

    par = {"rete": {"distanza_massima_km": None, "sedi_obbligate": []}}
    dom = network.domanda_per_comune(f, parametri=par)
    assert dom.attrs["province_analisi"] == [sigla]
    terr = dom[dom["in_territorio"]]
    assert len(terr) == len(sub)
    cand = network.candidati(dom, parametri=par)
    assert len(cand) == int(grandi[sigla])
    dist = network.matrice_distanze(terr, cand, par)
    assert len(dist) == len(terr) * len(cand)
    fr = network.frontiera(dom, dist, k_max=6, parametri=par, obbligate=[],
                           profilo_orario=network.profilo_domanda(f, per_comune=True))
    assert (fr["stato"] == network.STATO_OTTIMO).all()
    assert fr["km_medio"].is_monotonic_decreasing
    v = network.valuta_rete(fr["sedi"].iloc[-1].split(", "), dom, dist, par)
    k = v["kpi"]
    assert k["n_sedi"] == 6 and k["comuni_non_assegnati"] == 0 and k["comuni"] == len(sub)
    assert k["abitanti"] == pytest.approx(float(sub["pop_tot"].sum()))
    assert k["costo_annuo"] > 0 and 0 < k["gestite"] <= k["presa_in_carico"] + 1e-9
    assert 0 <= k["gini_km"] < 1 and len(v["peggiori"]) == 10
    assert time.perf_counter() - t0 < 15
