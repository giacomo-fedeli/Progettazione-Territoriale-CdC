"""Test di lettura, mappatura, parsing, trasformazione e rapporto di compatibilità."""
from __future__ import annotations

import datetime as dt
import gzip
import io as pyio

import numpy as np
import pandas as pd
import pytest

from ptcdc import contract, io, mapping, parsing, synth, transform, validate
from ptcdc.mapping import Mappatura

COLONNE_EMUR = [
    "codice_istituto", "id_pz", "sesso", "anno_nascita", "cittadinanza", "residenza", "data", "ora", "mod_arr",
    "resp_inv", "probl_pr", "triage_ingresso", "data_prcar", "ora_prcar", "esito_tratt", "data_dim", "ora_dim",
    "triage_uscita", "codrep", "reg_erog", "tck", "diagn_pr", "diagn_sec", "Numero_prestazioni_PS",
    "Valore_economico_prestazioni_PS",
]


@pytest.fixture(scope="module")
def emur() -> pd.DataFrame:
    return synth.genera(n_giorni=20, accessi_giorno=60, strutture=2, stile="emur", seme=7)


@pytest.fixture(scope="module")
def alternativo() -> pd.DataFrame:
    return synth.genera(n_giorni=20, accessi_giorno=60, strutture=2, stile="alternativo", seme=7)


# --- lettura -------------------------------------------------------------------------------------

def test_leggi_csv_punto_e_virgola_conserva_zeri():
    testo = "residenza;diagn_pr;valore\n012133;0059;12,5\n001001;V700;3\n"
    df = io.leggi_tabella(testo.encode("cp1252"), nome_file="prova.csv")
    assert list(df.columns) == ["residenza", "diagn_pr", "valore"]
    assert df["residenza"].tolist() == ["012133", "001001"]
    assert df["diagn_pr"].tolist() == ["0059", "V700"]


def test_leggi_csv_gz_e_parquet(tmp_path, emur):
    piccolo = emur.head(50)
    gz = tmp_path / "a.csv.gz"
    with gzip.open(gz, "wt", encoding="utf-8", newline="") as f:
        piccolo.to_csv(f, index=False)
    df = io.leggi_tabella(gz)
    assert df.shape == piccolo.shape
    assert df["residenza"].str.len().eq(6).all()
    pq = tmp_path / "a.parquet"
    piccolo.astype("string").to_parquet(pq)
    assert io.leggi_tabella(pq).shape == piccolo.shape


def test_leggi_excel_con_fogli(tmp_path, emur):
    p = tmp_path / "a.xlsx"
    with pd.ExcelWriter(p) as w:
        pd.DataFrame({"x": [1]}).to_excel(w, sheet_name="note", index=False)
        emur.head(30).to_excel(w, sheet_name="accessi", index=False)
    assert io.fogli_excel(p) == ["note", "accessi"]
    df = io.leggi_tabella(p, foglio="accessi")
    assert len(df) == 30
    assert str(df["residenza"].iloc[0]).startswith("0") or len(str(df["residenza"].iloc[0])) == 6


def test_leggi_file_like_con_nome(emur):
    buf = pyio.BytesIO(emur.head(10).to_csv(index=False).encode("utf-8"))
    buf.name = "upload.csv"
    assert len(io.leggi_tabella(buf)) == 10


# --- mappatura -----------------------------------------------------------------------------------

def test_mappatura_intestazioni_emur():
    df = pd.DataFrame({c: ["1"] for c in COLONNE_EMUR})
    m, _ = mapping.proponi_mappatura(df)
    attesi = {
        "codice_struttura": "codice_istituto", "id_paziente": "id_pz", "comune_residenza": "residenza",
        "data_arrivo": "data", "ora_arrivo": "ora", "data_presa_carico": "data_prcar", "ora_presa_carico": "ora_prcar",
        "data_dimissione": "data_dim", "ora_dimissione": "ora_dim", "esito": "esito_tratt", "ticket": "tck",
        "reparto_ricovero": "codrep", "diagnosi_principale": "diagn_pr", "diagnosi_secondaria": "diagn_sec",
        "n_prestazioni": "Numero_prestazioni_PS", "valore_prestazioni": "Valore_economico_prestazioni_PS",
    }
    for campo, colonna in attesi.items():
        assert m.colonne.get(campo) == colonna, campo
    assert len(set(m.colonne.values())) == len(m.colonne)


def test_mappatura_stile_alternativo(alternativo):
    m, sugg = mapping.proponi_mappatura(alternativo)
    assert m.colonne["dt_arrivo"] == "ArrivalDateTime"
    assert m.colonne["dt_presa_carico"] == "SeenAt"
    assert m.colonne["dt_dimissione"] == "DischargedAt"
    assert m.colonne["diagnosi_principale"] == "ICD9"
    assert m.varianti.get("triage_ingresso") == "numerico_5"
    assert mapping.campi_da_confermare(sugg) == []


def test_mappatura_dai_valori_con_intestazioni_anonime(emur):
    df = emur[["data", "ora", "triage_ingresso", "diagn_pr"]].head(500).copy()
    df.columns = ["colonna1", "colonna2", "colonna3", "colonna4"]
    m, _ = mapping.proponi_mappatura(df)
    assert m.colonne.get("data_arrivo") == "colonna1"
    assert m.colonne.get("triage_ingresso") == "colonna3"
    assert m.colonne.get("diagnosi_principale") == "colonna4"


def test_mappatura_salva_e_carica(tmp_path):
    m = Mappatura(colonne={"dt_arrivo": "Arrivo"}, varianti={"triage_ingresso": "colori_4"}, opzioni={"decimale": ","})
    for nome in ("m.yaml", "m.json"):
        m.salva(tmp_path / nome)
        assert Mappatura.carica(tmp_path / nome) == m


# --- parsing -------------------------------------------------------------------------------------

def test_parse_datetime_formati_misti():
    s = pd.Series(["2025-03-14 09:42:10", "14/03/2025 09:42", None, "testo"], dtype=object)
    out = parsing.parse_datetime(s, giorno_prima=True)
    assert str(out.dtype) == "datetime64[us]"
    assert out.iloc[0] == pd.Timestamp("2025-03-14 09:42:10")
    assert out.iloc[1] == pd.Timestamp("2025-03-14 09:42")
    assert out.iloc[2:].isna().all()


def test_parse_seriale_excel_e_ore():
    data = pd.Series([45730.0, dt.datetime(2025, 3, 14)], dtype=object)
    ora = pd.Series(["09:42", dt.time(10, 5)], dtype=object)
    out = parsing.combina_data_ora(data, ora)
    assert out.iloc[0] == pd.Timestamp("2025-03-14 09:42")
    assert out.iloc[1] == pd.Timestamp("2025-03-14 10:05")


def test_parse_numero_virgola():
    out = parsing.parse_numero(pd.Series(["1.234,56", "12,5", "€ 3", None], dtype=object), decimale=",")
    assert out.iloc[0] == pytest.approx(1234.56)
    assert out.iloc[1] == pytest.approx(12.5)
    assert out.iloc[2] == pytest.approx(3.0)
    assert np.isnan(out.iloc[3])


# --- trasformazione ------------------------------------------------------------------------------

def test_standardizza_rispetta_contratto(emur):
    m, _ = mapping.proponi_mappatura(emur)
    fact, passi, meta = transform.standardizza(emur, m, {"generale": {"pseudonimizza_pazienti": False}})
    assert contract.verifica_fact(fact) == []
    assert len(fact) == len(emur)
    assert fact["comune_residenza"].dropna().str.len().eq(6).all()
    assert set(fact["triage_ingresso_livello"].dropna().unique()) <= {0, 1, 2, 3, 4, 5}
    assert fact["attesa_min"].dropna().ge(0).all()
    assert meta["giorni"] == 20
    assert passi and all(isinstance(p, transform.Passo) for p in passi)


def test_standardizza_pseudonimizza(emur):
    m, _ = mapping.proponi_mappatura(emur)
    par = {"generale": {"pseudonimizza_pazienti": True}}
    a, _, _ = transform.standardizza(emur.head(100), m, par, segreto=b"uno")
    b, _, _ = transform.standardizza(emur.head(100), m, par, segreto=b"due")
    assert not a["id_paziente"].isin(emur["id_pz"]).any()
    assert (a["id_paziente"] != b["id_paziente"]).all()


def test_standardizza_codici_storici_e_nomi():
    df = pd.DataFrame({
        "data": ["2025-01-02"] * 4, "ora": ["10:00"] * 4,
        "residenza": ["012028", "Pavia", "999215", "18110"],
    })
    m = Mappatura(colonne={"data_arrivo": "data", "ora_arrivo": "ora", "comune_residenza": "residenza"})
    fact, _, _ = transform.standardizza(df, m)
    assert fact["residenza_tipo"].tolist() == ["Italia", "Italia", "Estero", "Italia"]
    assert fact["comune_residenza"].iloc[1] == "018110"
    assert fact["comune_residenza"].iloc[3] == "018110"
    assert fact["comune_residenza"].iloc[0] != "012028"   # codice storico tradotto nel codice attuale


def test_nessuna_riga_persa_con_anomalie():
    df = pd.DataFrame({
        "arrivo": ["2025-01-02 10:00", "2025-01-02 11:00", "2025-01-02 12:00"],
        "dimissione": ["2025-01-02 09:00", None, "2025-01-05 13:00"],
    })
    m = Mappatura(colonne={"dt_arrivo": "arrivo", "dt_dimissione": "dimissione"})
    fact, _, _ = transform.standardizza(df, m)
    assert len(fact) == 3
    assert fact["flag_ordine_tempi"].tolist() == [True, False, False]
    assert fact["flag_senza_dimissione"].tolist() == [False, True, False]
    assert bool(fact["flag_permanenza_lunga"].iloc[2])


# --- compatibilità -------------------------------------------------------------------------------

def test_rapporto_completo(emur):
    m, _ = mapping.proponi_mappatura(emur)
    r = validate.rapporto_compatibilita(emur, m)
    assert r.verdetto == "compatibile"
    assert r.punteggio >= 90
    assert {x.modulo for x in r.moduli if x.stato == "attivo"} >= {"volumi", "attese", "cdc_domanda", "territorio"}
    assert not r.tabella_controlli().empty


def test_rapporto_senza_arrivo_non_compatibile():
    df = pd.DataFrame({"triage": ["V", "B"], "esito": ["1", "2"]})
    m = Mappatura(colonne={"triage_ingresso": "triage", "esito": "esito"})
    r = validate.rapporto_compatibilita(df, m)
    assert r.verdetto == "non compatibile"
    assert any(x.stato == "non disponibile" for x in r.moduli)


def test_rapporto_solo_aggregati(emur):
    m, _ = mapping.proponi_mappatura(emur)
    r = validate.rapporto_compatibilita(emur, m)
    testo = repr(r)
    for pid in emur["id_pz"].head(200):
        assert str(pid) not in testo
