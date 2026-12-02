"""Test di privacy.py: pseudonimi HMAC e protezione delle celle piccole."""
from __future__ import annotations

import hashlib
import hmac

import pandas as pd
import pytest

from ptcdc import privacy

SEGRETO_A = b"segreto-di-prova-numero-uno-0001"
SEGRETO_B = b"segreto-di-prova-numero-due-0002"


# --- segreto -------------------------------------------------------------------------------------------------

def test_nuovo_segreto_casuale_e_lungo():
    a, b = privacy.nuovo_segreto(), privacy.nuovo_segreto()
    assert isinstance(a, bytes) and len(a) == 32
    assert a != b


def test_nuovo_segreto_troppo_corto():
    with pytest.raises(ValueError):
        privacy.nuovo_segreto(8)


# --- pseudonimizza --------------------------------------------------------------------------------------------

def test_pseudonimi_deterministici_per_segreto():
    ids = pd.Series(["P001", "P002", "P001", None, "", " P002 "], name="id_paziente", index=[10, 11, 12, 13, 14, 15])
    uno = privacy.pseudonimizza(ids, SEGRETO_A)
    due = privacy.pseudonimizza(ids, SEGRETO_A)
    pd.testing.assert_series_equal(uno, due)
    assert str(uno.dtype) == "string"
    assert uno.name == "id_paziente"
    assert list(uno.index) == [10, 11, 12, 13, 14, 15]
    # stesso valore -> stesso pseudonimo, anche con spazi esterni
    assert uno.loc[10] == uno.loc[12]
    assert uno.loc[11] == uno.loc[15]
    assert uno.loc[10] != uno.loc[11]
    # mancanti e vuoti restano mancanti
    assert uno.isna().tolist() == [False, False, False, True, True, False]


def test_pseudonimi_diversi_con_segreti_diversi():
    ids = pd.Series(["P001", "P002"], dtype="string")
    a = privacy.pseudonimizza(ids, SEGRETO_A)
    b = privacy.pseudonimizza(ids, SEGRETO_B)
    assert (a != b).all()


def test_pseudonimo_uguale_a_hmac_sha256_troncato():
    atteso = hmac.new(SEGRETO_A, b"P001", hashlib.sha256).hexdigest()[:16]
    out = privacy.pseudonimizza(pd.Series(["P001"]), SEGRETO_A)
    assert out.iloc[0] == atteso
    assert len(out.iloc[0]) == 16
    assert all(ch in "0123456789abcdef" for ch in out.iloc[0])


@pytest.mark.parametrize("segreto", [b"k", SEGRETO_A, b"x" * 64, b"chiave-lunga-" * 10, "testo-non-bytes"])
def test_pseudonimo_uguale_a_hmac_con_chiavi_di_ogni_lunghezza(segreto):
    valori = ["P001", "àèìòù-ß", "12345678901234567890"]
    chiave = segreto.encode("utf-8") if isinstance(segreto, str) else segreto
    atteso = [hmac.new(chiave, v.encode("utf-8"), hashlib.sha256).hexdigest()[:16] for v in valori]
    assert privacy.pseudonimizza(pd.Series(valori), segreto).tolist() == atteso


def test_pseudonimi_codici_con_zeri_iniziali_restano_distinti():
    out = privacy.pseudonimizza(pd.Series(["007", "7", "0007"], dtype="string"), SEGRETO_A)
    assert out.nunique() == 3


def test_pseudonimi_lunghezza_e_segreto_non_valido():
    out = privacy.pseudonimizza(pd.Series(["x"]), SEGRETO_A, lunghezza=32)
    assert len(out.iloc[0]) == 32
    with pytest.raises(ValueError):
        privacy.pseudonimizza(pd.Series(["x"]), b"")
    with pytest.raises(ValueError):
        privacy.pseudonimizza(pd.Series(["x"]), SEGRETO_A, lunghezza=0)


def test_pseudonimi_serie_vuota():
    out = privacy.pseudonimizza(pd.Series([], dtype="string"), SEGRETO_A)
    assert len(out) == 0 and str(out.dtype) == "string"


# --- sopprimi_celle_piccole -------------------------------------------------------------------------------------

def _tabella() -> pd.DataFrame:
    return pd.DataFrame({
        "gruppo": pd.Series(["a", "b", "c", "d", "e"], dtype="string"),
        "accessi": pd.Series([0, 3, 10, 12, pd.NA], dtype="Int64"),
        "quota": [0.0, 0.1, 0.4, 0.5, None],
    })


def test_oscura_conteggi_piccoli_e_quote_della_riga():
    df = _tabella()
    out = privacy.sopprimi_celle_piccole(df, "accessi", k=10, colonne_derivate=["quota"])
    assert out["accessi"].tolist()[0] == 0
    assert pd.isna(out["accessi"].iloc[1])
    assert out["accessi"].iloc[2] == 10 and out["accessi"].iloc[3] == 12
    assert pd.isna(out["accessi"].iloc[4])
    assert pd.isna(out["quota"].iloc[1])
    assert out["quota"].iloc[2] == pytest.approx(0.4)
    assert str(out["accessi"].dtype) == "Int64"
    # la tabella originale non cambia
    assert df["accessi"].iloc[1] == 3


def test_arrotonda5_solo_conteggi_piccoli_e_mai_zero():
    df = pd.DataFrame({"accessi": pd.Series([0, 1, 3, 7, 8, 9, 12, 23], dtype="Int64")})
    out = privacy.sopprimi_celle_piccole(df, "accessi", k=10, metodo="arrotonda5")
    assert out["accessi"].tolist() == [0, 5, 5, 5, 10, 10, 12, 23]


def test_piu_colonne_di_conteggio_con_interi_numpy():
    df = pd.DataFrame({"maschi": [2, 20], "femmine": [15, 4], "tasso": [1.5, 2.5]})
    out = privacy.sopprimi_celle_piccole(df, ["maschi", "femmine"], k=5, colonne_derivate="tasso")
    assert pd.isna(out["maschi"].iloc[0]) and out["maschi"].iloc[1] == 20
    assert out["femmine"].iloc[0] == 15 and pd.isna(out["femmine"].iloc[1])
    assert out["tasso"].isna().all()


def test_k_uno_non_cambia_nulla():
    df = _tabella()
    out = privacy.sopprimi_celle_piccole(df, "accessi", k=1)
    pd.testing.assert_frame_equal(out, df)


def test_errori_metodo_e_colonna():
    with pytest.raises(ValueError):
        privacy.sopprimi_celle_piccole(_tabella(), "accessi", 10, metodo="altro")
    with pytest.raises(KeyError):
        privacy.sopprimi_celle_piccole(_tabella(), "manca", 10)


def test_conta_celle_piccole():
    assert privacy.conta_celle_piccole(_tabella(), "accessi", 10) == 1
    assert privacy.conta_celle_piccole(_tabella(), "accessi", 13) == 3


# --- e_aggregato_sicuro -----------------------------------------------------------------------------------------

def test_aggregato_sicuro():
    df = _tabella()
    assert not privacy.e_aggregato_sicuro(df, "accessi", 10)
    protetta = privacy.sopprimi_celle_piccole(df, "accessi", 10)
    assert privacy.e_aggregato_sicuro(protetta, "accessi", 10)
    assert not privacy.e_aggregato_sicuro(protetta, "colonna_assente", 10)


def test_aggregato_sicuro_dopo_arrotondamento():
    df = pd.DataFrame({"accessi": pd.Series([0, 3, 8, 12], dtype="Int64")})
    arrotondata = privacy.sopprimi_celle_piccole(df, "accessi", 10, metodo="arrotonda5")
    assert not privacy.e_aggregato_sicuro(arrotondata, "accessi", 10)            # 5 resta sotto soglia
    assert privacy.e_aggregato_sicuro(arrotondata, "accessi", 10, metodo="arrotonda5")
    assert not privacy.e_aggregato_sicuro(df, "accessi", 10, metodo="arrotonda5")  # 3 e 8 non arrotondati
    with pytest.raises(ValueError):
        privacy.e_aggregato_sicuro(df, "accessi", 10, metodo="altro")


def test_soppressione_su_colonna_decimale_e_testo_numerico():
    df = pd.DataFrame({"accessi": [2.0, 30.0, float("nan")], "n": pd.Series(["4", "40", None], dtype="string")})
    out = privacy.sopprimi_celle_piccole(df, ["accessi", "n"], 10)
    assert pd.isna(out["accessi"].iloc[0]) and out["accessi"].iloc[1] == 30.0 and pd.isna(out["accessi"].iloc[2])
    assert pd.isna(out["n"].iloc[0]) and out["n"].iloc[1] == 40


def test_tabella_con_identificativi_non_e_aggregato():
    df = pd.DataFrame({"id_paziente": pd.Series(["x"], dtype="string"), "accessi": [50]})
    assert not privacy.e_aggregato_sicuro(df, "accessi", 10)
    df = pd.DataFrame({"dt_arrivo": pd.to_datetime(["2025-01-01 10:00"]), "accessi": [50]})
    assert not privacy.e_aggregato_sicuro(df, "accessi", 10)
