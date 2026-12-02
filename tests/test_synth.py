"""Test del generatore di dati sintetici (`ptcdc.synth`) e degli script che scrivono demo e modello."""
from __future__ import annotations

import gzip
import importlib.util
import re
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ptcdc import riferimenti, schema, synth

RADICE = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def emur() -> pd.DataFrame:
    """Un anno, circa 36.500 accessi: abbastanza per controllare le proporzioni."""
    return synth.genera(n_giorni=365, inizio="2025-01-01", accessi_giorno=100, strutture=3, provincia="PV", seme=11)


@pytest.fixture(scope="module")
def alternativo() -> pd.DataFrame:
    return synth.genera(n_giorni=120, inizio="2025-07-01", accessi_giorno=120, strutture=2, provincia="BG",
                        stile="alternativo", seme=5)


@pytest.fixture(scope="module")
def tempi(emur) -> pd.DataFrame:
    """Arrivo, presa in carico, dimissione e durate in minuti."""
    arr = pd.to_datetime(emur["data"] + " " + emur["ora"], format="%Y-%m-%d %H:%M:%S")
    pc = pd.to_datetime(emur["data_prcar"] + " " + emur["ora_prcar"], format="%Y-%m-%d %H:%M:%S")
    dim = pd.to_datetime(emur["data_dim"] + " " + emur["ora_dim"], format="%Y-%m-%d %H:%M:%S")
    return pd.DataFrame({"arr": arr, "pc": pc, "dim": dim, "paz": emur["id_pz"],
                         "attesa": (pc - arr).dt.total_seconds() / 60,
                         "permanenza": (dim - arr).dt.total_seconds() / 60})


def _quota(s: pd.Series, valore) -> float:
    return float((s == valore).fillna(False).mean())


def _carica_script(nome: str):
    percorso = RADICE / "scripts" / f"{nome}.py"
    spec = importlib.util.spec_from_file_location(f"_script_{nome}", percorso)
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = modulo
    spec.loader.exec_module(modulo)
    return modulo


# --------------------------------------------------------------------------------------------------
# Struttura della tabella
# --------------------------------------------------------------------------------------------------

def test_colonne_emur(emur):
    assert tuple(emur.columns) == synth.COLONNE_EMUR
    assert len(emur.columns) == 25
    codici = [c for c in emur.columns if c not in ("anno_nascita", "Numero_prestazioni_PS",
                                                   "Valore_economico_prestazioni_PS")]
    assert all(str(emur[c].dtype) == "string" for c in codici)
    assert str(emur["anno_nascita"].dtype) == "Int64"
    assert str(emur["Numero_prestazioni_PS"].dtype) == "Int64"
    assert str(emur["Valore_economico_prestazioni_PS"].dtype) == "float64"


def test_colonne_alternativo(alternativo):
    assert tuple(alternativo.columns) == synth.COLONNE_ALTERNATIVO
    assert "cittadinanza" not in [c.lower() for c in alternativo.columns]
    assert not any("tick" in c.lower() or "tck" in c.lower() for c in alternativo.columns)


def test_codici_come_testo_con_zeri(emur):
    assert emur["probl_pr"].dropna().str.fullmatch(r"\d{2}").all()
    assert emur["tck"].str.fullmatch(r"\d{7}").all()
    assert set(emur["tck"]) <= {"0000000", "0002500"}
    assert emur["cittadinanza"].str.fullmatch(r"\d{3}").all()
    assert emur["residenza"].str.fullmatch(r"\d{6}").fillna(False).mean() > 0.99
    assert emur["residenza"].dropna().str.startswith("0").mean() > 0.9     # gli zeri iniziali restano
    assert emur["codrep"].dropna().str.fullmatch(r"\d{2}").all()
    assert emur["data"].str.fullmatch(r"\d{4}-\d{2}-\d{2}").all()
    assert emur["ora"].str.fullmatch(r"\d{2}:\d{2}:\d{2}").all()
    assert emur["diagn_pr"].dropna().str.fullmatch(r"\d{3,5}|V\d{2,4}").all()


def test_colonne_emur_riconosciute_dagli_alias():
    """Ogni colonna EMUR ha un alias esatto in schema.CAMPI (contratto tra synth e mapping)."""
    idx = schema.indice_alias()
    campi = [idx.get(schema.normalizza_nome(c)) for c in synth.COLONNE_EMUR]
    assert None not in campi
    assert len(set(campi)) == len(campi)


# --------------------------------------------------------------------------------------------------
# Determinismo e parametri
# --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("stile", synth.STILI)
def test_determinismo(stile):
    a = synth.genera(n_giorni=20, accessi_giorno=60, stile=stile, seme=123)
    b = synth.genera(n_giorni=20, accessi_giorno=60, stile=stile, seme=123)
    c = synth.genera(n_giorni=20, accessi_giorno=60, stile=stile, seme=124)
    pd.testing.assert_frame_equal(a, b)
    assert not a.equals(c)


def test_periodo_e_volume():
    df = synth.genera(n_giorni=60, inizio="2024-03-01", accessi_giorno=80, seme=2)
    date = pd.to_datetime(df["data"], format="%Y-%m-%d")
    assert date.min() >= pd.Timestamp("2024-03-01")
    assert date.max() <= pd.Timestamp("2024-04-29")
    assert 60 * 80 * 0.93 < len(df) < 60 * 80 * 1.07


def test_piu_anni_eta_coerente():
    df = synth.genera(n_giorni=800, inizio="2025-01-01", accessi_giorno=15, strutture=1, stile="alternativo",
                      seme=9)
    anni = df["ArrivalDateTime"].str[6:10]
    assert set(anni) == {"2025", "2026", "2027"}
    assert df["Age"].between(0, 110).all()


def test_volume_zero_e_un_giorno():
    vuoto = synth.genera(n_giorni=1, accessi_giorno=0.0001, seme=3)
    assert len(vuoto) == 0 and tuple(vuoto.columns) == synth.COLONNE_EMUR
    piccolo = synth.genera(n_giorni=1, accessi_giorno=30, seme=3)
    assert 10 < len(piccolo) < 60


def test_errori_parametri():
    with pytest.raises(ValueError):
        synth.genera(n_giorni=5, stile="sconosciuto")
    with pytest.raises(ValueError):
        synth.genera(n_giorni=5, triage="colori_9")
    with pytest.raises(ValueError):
        synth.genera(n_giorni=0)
    with pytest.raises(ValueError):
        synth.genera(n_giorni=5, provincia="XX")
    with pytest.raises(ValueError):
        synth.genera_strutture("PV", 0)


def test_tabella_strutture_in_ingresso():
    tab = pd.DataFrame({"codice_struttura": pd.array(["X1", "X2"], dtype="string"),
                        "comune_sede": pd.array(["018110", "018177"], dtype="string")})
    df = synth.genera(n_giorni=10, accessi_giorno=50, strutture=tab, seme=1)
    assert set(df["codice_istituto"]) == {"X1", "X2"}
    with pytest.raises(ValueError):
        synth.genera(n_giorni=5, strutture=tab.drop(columns="comune_sede"))


def test_velocita_100mila_righe():
    t = time.perf_counter()
    df = synth.genera(n_giorni=400, accessi_giorno=250, seme=1)
    assert len(df) > 95_000
    assert time.perf_counter() - t < 10


# --------------------------------------------------------------------------------------------------
# Strutture
# --------------------------------------------------------------------------------------------------

def test_genera_strutture():
    st = synth.genera_strutture("PV", 3)
    assert list(st.columns) == ["codice_struttura", "nome", "comune_sede", "tipo"]
    assert list(st["codice_struttura"]) == ["PS01", "PS02", "PS03"]
    assert list(st["nome"]) == ["PS Ospedale A", "PS Ospedale B", "PS Ospedale C"]
    com = riferimenti.comuni()
    pv = com[com["sigla_prov"] == "PV"].sort_values("pop_tot", ascending=False)
    assert list(st["comune_sede"]) == list(pv["cod_istat"].head(3))
    assert all(str(st[c].dtype) == "string" for c in st.columns)


def test_genera_strutture_molte():
    st = synth.genera_strutture("BG", 28)
    assert st["codice_struttura"].is_unique
    assert st["nome"].iloc[26] == "PS Ospedale AA"
    assert st["comune_sede"].str.startswith("016").all()


# --------------------------------------------------------------------------------------------------
# Proporzioni plausibili
# --------------------------------------------------------------------------------------------------

def test_triage(emur):
    t = emur["triage_ingresso"]
    assert 0.010 < _quota(t, "R") < 0.022
    assert 0.17 < _quota(t, "G") < 0.24
    assert 0.69 < _quota(t, "V") < 0.77
    assert 0.035 < _quota(t, "B") < 0.07
    assert 0.0005 < t.isna().mean() < 0.004
    assert (t.isna() == emur["triage_uscita"].isna()).all()
    # in uscita il triage è per lo più uguale o di un livello più basso
    ordine = {"R": 1, "G": 2, "V": 3, "B": 4}
    k = t.isin(list(ordine)) & emur["triage_uscita"].isin(list(ordine))
    salto = emur["triage_uscita"][k].map(ordine).astype(int) - t[k].map(ordine).astype(int)
    assert salto.isin([0, 1]).mean() > 0.95


def test_esiti(emur):
    e = emur["esito_tratt"]
    assert 0.78 < _quota(e, "1") < 0.85
    assert 0.115 < _quota(e, "2") < 0.16
    assert 0.010 < _quota(e, "3") < 0.022
    assert 0.014 < _quota(e, "7") < 0.027
    assert 0.002 < _quota(e, "5") < 0.007
    assert _quota(e, "4") + _quota(e, "9") < 0.006
    ric = emur["triage_ingresso"][e == "2"]
    assert ric.isin(["R", "G"]).mean() > 0.5            # i ricoverati sono soprattutto rossi e gialli
    assert (emur["codrep"].notna() == (e == "2")).all()  # reparto solo per i ricoverati
    assert (emur["triage_ingresso"][e == "9"] == "N").all()


def test_eta_sesso_cittadinanza(emur, tempi):
    eta = tempi["arr"].dt.year - emur["anno_nascita"].astype("float64")
    assert 41 <= eta.median() <= 49
    assert 0.09 < (eta < 15).mean() < 0.15
    assert 0.21 < (eta >= 65).mean() < 0.29
    assert eta.between(0, 110).all()
    assert 0.47 < _quota(emur["sesso"], "2") < 0.55
    assert 0.88 < _quota(emur["cittadinanza"], "100") < 0.94
    estere = emur["cittadinanza"][emur["cittadinanza"] != "100"]
    assert estere.nunique() >= 10


def test_residenza(emur):
    r = emur["residenza"]
    assert 0.92 < r.str.startswith("018").fillna(False).mean() < 0.975   # provincia delle strutture
    assert 0.004 < r.str.startswith("999").fillna(False).mean() < 0.02   # residenti all'estero
    com = set(riferimenti.comuni()["cod_istat"])
    italiani = r.dropna()[~r.dropna().str.startswith("999")]
    assert italiani.isin(com).mean() > 0.995
    altre = italiani[~italiani.str.startswith("018") & italiani.isin(com)]
    assert 0.02 < len(altre) / len(r) < 0.06


def test_residenza_vicina_alla_struttura(emur):
    """I residenti nel comune sede vanno soprattutto alla struttura di quel comune."""
    st = synth.genera_strutture("PV", 3)
    for cod, sede in zip(st["codice_struttura"], st["comune_sede"], strict=True):
        quota = (emur.loc[emur["residenza"] == sede, "codice_istituto"] == cod).mean()
        assert quota > 0.6


def test_profilo_orario_e_settimanale(tempi):
    ore = tempi["arr"].dt.hour.value_counts().sort_index()
    assert ore.idxmax() in (9, 10, 11)
    assert ore.idxmin() in (3, 4, 5)
    giorni = tempi["arr"].dt.normalize().value_counts()
    medie = giorni.groupby(giorni.index.day_of_week).mean()
    assert medie.idxmax() == 0                          # il lunedì è il giorno più affollato
    mesi = tempi["arr"].dt.month.value_counts()
    assert mesi[1] / 31 > mesi[7] / 31                  # picco invernale lieve


def test_tempi(emur, tempi):
    att = tempi["attesa"]
    assert (att.dropna() >= 0).all()
    assert (tempi["permanenza"].dropna() >= tempi["attesa"].reindex(tempi.index).fillna(0)[
        tempi["permanenza"].notna()]).all()
    mediane = att.groupby(emur["triage_ingresso"]).median()
    assert 3 < mediane["R"] < 10
    assert 14 < mediane["G"] < 28
    assert 35 < mediane["V"] < 58
    assert 50 < mediane["B"] < 85
    assert mediane["R"] < mediane["G"] < mediane["V"] < mediane["B"]
    perm = tempi["permanenza"].dropna()
    assert 150 < perm.median() < 220
    assert perm.quantile(0.9) > 3 * perm.median()        # coda lunga a destra
    assert 0.02 < (perm > 24 * 60).mean() < 0.09
    assert (perm > 72 * 60).sum() > 0


def test_nessun_accesso_sovrapposto(tempi):
    t = tempi.dropna(subset=["dim"]).sort_values(["paz", "arr"])
    fine_prec = t.groupby("paz")["dim"].shift()
    assert not (t["arr"] < fine_prec).any()


def test_pazienti_ritorni_frequenti(tempi, emur):
    per_paz = emur["id_pz"].value_counts()
    assert 1.2 < len(emur) / len(per_paz) < 1.45
    assert (per_paz >= 4).sum() > 0                       # qualche utente frequente
    t = tempi.sort_values(["paz", "arr"])
    intervallo = (t["arr"] - t.groupby("paz")["arr"].shift()).dt.total_seconds() / 3600
    assert 0.004 < (intervallo < 72).mean() < 0.03        # ritorni entro 72 ore
    sessi = emur.groupby("id_pz")["sesso"].nunique()
    assert 1 <= (sessi > 1).sum() <= 20                   # pochi pazienti con due sessi


def test_mancanti_e_anomalie(emur):
    manca_dim = emur["data_dim"].isna()
    assert 0.012 < manca_dim.mean() < 0.03
    assert (emur["esito_tratt"][manca_dim] == "7").mean() > 0.9
    assert (manca_dim == emur["ora_dim"].isna()).all()
    assert 0.01 < emur["diagn_pr"].isna().mean() < 0.035
    assert 0.05 < emur["diagn_sec"].notna().mean() < 0.09
    r = emur["residenza"].dropna()
    assert r.str.fullmatch(r"\d{4}").sum() > 0            # codici a 4 cifre
    assert (~r.str.fullmatch(r"\d{4,6}")).sum() > 0       # codici non validi


def test_prestazioni_valore_ticket(emur):
    n = emur["Numero_prestazioni_PS"].astype("float64")
    v = emur["Valore_economico_prestazioni_PS"]
    assert 9 < n.mean() < 13
    assert (n >= 1).all()
    assert 110 < v.mean() < 150
    assert (v > 0).all()
    gravi = emur["triage_ingresso"].isin(["R", "G"]) | (emur["esito_tratt"] == "2")
    assert v[gravi].mean() > 1.5 * v[~gravi].mean()
    con_ticket = emur["tck"] == "0002500"
    assert 0.005 < con_ticket.mean() < 0.06
    assert (emur["triage_uscita"][con_ticket] == "B").all()
    assert (emur["reg_erog"][con_ticket] == "2").all()
    assert set(emur["reg_erog"]) <= {"1", "2", "3", "9"}


def test_diagnosi_varie(emur):
    dx = emur["diagn_pr"].dropna()
    assert dx.nunique() > 120
    assert dx.value_counts(normalize=True).iloc[0] < 0.05
    capitoli = dx.str[0].where(dx.str[0] == "V", dx.str[:1])
    assert capitoli.nunique() >= 9
    for codice in ("4659", "78650", "78900", "8449", "V700", "0799"):
        assert codice in set(dx)


def test_codici_nelle_codifiche_note(emur):
    """Tutti i codici generati sono nelle codifiche del pacchetto (se codes.py è disponibile)."""
    codes = pytest.importorskip("ptcdc.codes")
    coppie = [("sesso", "sesso"), ("mod_arr", "modalita_arrivo"), ("resp_inv", "responsabile_invio"),
              ("probl_pr", "problema_principale"), ("triage_ingresso", "triage"), ("esito_tratt", "esito"),
              ("codrep", "reparto"), ("reg_erog", "regime_erogazione"), ("cittadinanza", "cittadinanza")]
    for colonna, sistema in coppie:
        try:
            ignoti = codes.codice_sconosciuto(sistema, emur[colonna])
        except Exception as e:  # modulo di un altro gruppo ancora in sviluppo
            pytest.skip(f"codes.codice_sconosciuto non disponibile: {e}")
        assert int(ignoti.fillna(False).sum()) == 0, colonna


# --------------------------------------------------------------------------------------------------
# Stile alternativo e varianti di triage
# --------------------------------------------------------------------------------------------------

def test_alternativo_formati(alternativo):
    a = alternativo
    assert set(a["Gender"].dropna()) <= {"M", "F"}
    assert set(a["Triage"].dropna()) <= {"1", "2", "3", "4", "5"}
    assert a["Triage"].isin(["4"]).mean() > 0.5
    fmt = "%d/%m/%Y %H:%M"
    arr = pd.to_datetime(a["ArrivalDateTime"], format=fmt)
    visto = pd.to_datetime(a["SeenAt"], format=fmt)
    uscita = pd.to_datetime(a["DischargedAt"], format=fmt)
    assert (visto.dropna() >= arr[visto.notna()]).all()
    assert (uscita.dropna() >= arr[uscita.notna()]).all()
    icd = a["ICD9"].dropna()
    assert icd.str.fullmatch(r"\d{3}(\.\d{1,2})?|V\d{2}(\.\d{1,2})?").all()
    assert icd.str.contains(".", regex=False).mean() > 0.8
    assert a["Age"].between(0, 110).all()
    assert str(a["Charges"].dtype) == "float64"


def test_alternativo_comuni_per_nome(alternativo):
    m = alternativo["Municipality"].dropna()
    per_nome = ~m.str.fullmatch(r"\d+")
    assert 0.06 < per_nome.mean() < 0.14
    nomi = set(riferimenti.comuni()["comune"].str.casefold())
    assert m[per_nome].str.casefold().isin(nomi).all()
    assert m[~per_nome].str.fullmatch(r"\d{6}").mean() > 0.99


@pytest.mark.parametrize(("variante", "ammessi"), [("colori_4", {"R", "G", "V", "B", "N"}),
                                                   ("numerico_5", {"1", "2", "3", "4", "5"}),
                                                   ("lettere_5", {"R", "A", "Z", "V", "B", "N"})])
def test_varianti_triage(variante, ammessi):
    df = synth.genera(n_giorni=30, accessi_giorno=100, triage=variante, seme=4)
    valori = set(df["triage_ingresso"].dropna())
    assert valori <= ammessi
    assert len(valori) >= 4


def test_triage_predefinito_per_stile():
    emur = synth.genera(n_giorni=5, accessi_giorno=50, seme=1)
    alt = synth.genera(n_giorni=5, accessi_giorno=50, stile="alternativo", seme=1)
    assert set(emur["triage_ingresso"].dropna()) <= {"R", "G", "V", "B", "N"}
    assert set(alt["Triage"].dropna()) <= {"1", "2", "3", "4", "5"}


# --------------------------------------------------------------------------------------------------
# Niente identificativi reali
# --------------------------------------------------------------------------------------------------

_CODICE_FISCALE = re.compile(r"[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]")


def test_nessun_identificativo_reale(emur, alternativo):
    assert emur["id_pz"].str.fullmatch(r"PZ\d{7,}").all()
    assert alternativo["PatientID"].str.fullmatch(r"PT\d{7,}").all()
    assert emur["codice_istituto"].str.fullmatch(r"PS\d{2,}").all()
    assert alternativo["Facility"].str.fullmatch(r"PS\d{2,}").all()
    for s in (emur["id_pz"], alternativo["PatientID"]):
        assert not s.str.contains(_CODICE_FISCALE).any()
    nomi = synth.genera_strutture("PV", 5)["nome"]
    assert nomi.str.fullmatch(r"PS Ospedale [A-Z]+").all()


def test_nessuna_riga_ripetuta(emur):
    chiave = emur[["codice_istituto", "id_pz", "data", "ora"]]
    assert not chiave.duplicated().any()


# --------------------------------------------------------------------------------------------------
# Script: dati dimostrativi e modello delle colonne
# --------------------------------------------------------------------------------------------------

def test_script_genera_demo(tmp_path, monkeypatch):
    demo = _carica_script("genera_demo")
    monkeypatch.setattr(demo, "DEMO_EMUR", {**demo.DEMO_EMUR, "n_giorni": 4})
    monkeypatch.setattr(demo, "DEMO_ALTERNATIVO", {**demo.DEMO_ALTERNATIVO, "n_giorni": 3})
    monkeypatch.setattr(demo, "RIGHE_PICCOLO", 50)
    percorsi = demo.main(tmp_path)
    assert all(p.exists() for p in percorsi.values())
    e = pd.read_csv(percorsi["emur"], dtype=str, keep_default_na=False, na_values=[""])
    assert list(e.columns) == list(synth.COLONNE_EMUR)
    assert e["tck"].str.fullmatch(r"\d{7}").all()
    a = pd.read_csv(percorsi["alternativo"], sep=";", decimal=",", dtype=str)
    assert list(a.columns) == list(synth.COLONNE_ALTERNATIVO)
    assert a["Charges"].str.contains(",").any()
    x = pd.read_excel(percorsi["piccolo"], dtype=object)
    assert len(x) == 50
    assert x["residenza"].dropna().map(type).eq(str).all()
    assert x["probl_pr"].dropna().str.fullmatch(r"\d{2}").all()
    s = pd.read_csv(percorsi["strutture"], dtype=str)
    assert list(s.columns) == ["codice_struttura", "nome", "comune_sede", "tipo"]
    testo = percorsi["leggimi"].read_text(encoding="utf-8")
    assert "CC0" in testo and "sintetici" in testo
    for chiave in ("alternativo", "strutture", "leggimi"):          # fine riga "\n" su ogni sistema
        assert b"\r" not in percorsi[chiave].read_bytes(), chiave
    assert b"\r" not in gzip.decompress(percorsi["emur"].read_bytes())
    # rigenerando si ottengono gli stessi byte (anche per il file Excel)
    di_nuovo = demo.main(tmp_path / "bis")
    for k, p in percorsi.items():
        assert p.read_bytes() == di_nuovo[k].read_bytes(), k


def test_script_genera_modello(tmp_path):
    modello = _carica_script("genera_modello")
    nomi = [c.nome for c in schema.CAMPI]
    esempi = modello.righe_esempio()
    assert list(esempi.columns) == nomi
    assert len(esempi) == 3
    assert esempi["comune_residenza"].str.fullmatch(r"\d{6}").all()
    assert (esempi["data_arrivo"] + " " + esempi["ora_arrivo"] == esempi["dt_arrivo"]).all()
    guida = modello.guida(esempi)
    assert list(guida.columns) == ["nome", "etichetta", "livello", "gruppo", "descrizione",
                                   "alias principali", "esempio"]
    assert list(guida["nome"]) == nomi
    assert guida["esempio"].notna().all()
    percorsi = modello.main(tmp_path)
    fogli = pd.read_excel(percorsi["xlsx"], sheet_name=None, dtype=object)
    assert list(fogli) == ["accessi", "guida"]
    assert list(fogli["accessi"].columns) == nomi
    assert fogli["accessi"]["problema_principale"].tolist() == ["10", "05", "23"]   # testo con zero
    csv = pd.read_csv(percorsi["csv"], dtype=str)
    assert list(csv.columns) == nomi and len(csv) == 3
    di_nuovo = modello.main(tmp_path / "bis")
    assert percorsi["xlsx"].read_bytes() == di_nuovo["xlsx"].read_bytes()
    with zipfile.ZipFile(percorsi["xlsx"]) as z:     # niente ora di salvataggio dentro il file
        assert {i.date_time for i in z.infolist()} == {(2025, 1, 1, 0, 0, 0)}
        assert b"<dcterms:modified" in z.read("docProps/core.xml")
        assert b"2025-01-01T00:00:00Z</dcterms:modified>" in z.read("docProps/core.xml")


def test_dati_dimostrativi_nel_repository():
    """Se i file dimostrativi ci sono, hanno le colonne attese e non sono troppo grandi."""
    cartella = RADICE / "data" / "sample"
    file = sorted(cartella.glob("accessi_demo_*"))
    if not file:
        pytest.skip("dati dimostrativi non ancora generati")
    assert sum(p.stat().st_size for p in cartella.iterdir()) < 20e6
    e = pd.read_csv(cartella / "accessi_demo_emur.csv.gz", dtype=str, nrows=5)
    assert list(e.columns) == list(synth.COLONNE_EMUR)
    assert np.all(e["codice_istituto"].str.startswith("PS"))
