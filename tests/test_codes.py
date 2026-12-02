"""Test dei sistemi di codifica (codes.py) con piccoli esempi scritti a mano."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from ptcdc import codes

NA = pd.NA


def _lista(s: pd.Series) -> list:
    return [None if pd.isna(x) else x for x in s.tolist()]


# --- caricamento ---------------------------------------------------------------------------

def test_sistemi_richiesti_presenti():
    attesi = {"sesso", "triage", "esito", "modalita_arrivo", "responsabile_invio", "problema_principale",
              "regime_erogazione", "reparto", "cittadinanza", "icd9_capitoli"}
    assert attesi <= set(codes.elenco_sistemi())
    assert set(codes.elenco_varianti("triage")) == {"colori_4", "numerico_5", "lettere_5"}
    assert codes.elenco_varianti("triage")[0] == "colori_4"


def test_codici_sempre_testo_e_copia_modificabile():
    cod = codes.carica_codifiche()
    for nome, spec in cod.items():
        for var in spec["varianti"].values():
            assert all(isinstance(c, str) for c in var["codici"]), nome
    cod["triage"]["varianti"].clear()
    assert codes.carica_codifiche()["triage"]["varianti"]


def test_attributi_completi():
    for sistema in codes.elenco_sistemi():
        for variante in codes.elenco_varianti(sistema):
            tab = codes.tabella_codifica(sistema, variante)
            assert list(tab.columns[:5]) == ["codice", "etichetta", "descrizione", "gruppo", "ordine"]
            assert tab["etichetta"].notna().all(), (sistema, variante)
            assert tab["gruppo"].notna().all(), (sistema, variante)
            assert tab["ordine"].notna().all(), (sistema, variante)
            assert not tab["codice"].duplicated().any()


# --- normalizzazione -----------------------------------------------------------------------

def test_normalizza_due_cifre():
    s = pd.Series([1, "1", "01", " 1.0", "1.0", None, "nd", 3.0, "001"], index=list("abcdefghi"), dtype=object)
    r = codes.normalizza_codice("problema_principale", s)
    assert str(r.dtype) == "string"
    assert list(r.index) == list("abcdefghi")
    assert _lista(r) == ["01", "01", "01", "01", "01", None, "ND", "03", "01"]
    assert _lista(codes.normalizza_codice("reparto", pd.Series([8, "26", "9.0"]))) == ["08", "26", "09"]


def test_normalizza_una_cifra_e_tre_cifre():
    assert _lista(codes.normalizza_codice("esito", pd.Series(["01", "1", 1.0, "10", "0", "00"]))) == [
        "1", "1", "1", "10", "0", "0"]
    assert _lista(codes.normalizza_codice("triage", pd.Series(["4.0", "04", " v ", "verde", "Rosso", 5]))) == [
        "4", "4", "V", "V", "R", "5"]
    assert _lista(codes.normalizza_codice("cittadinanza", pd.Series([100, "100.0", "0100", "201", None]))) == [
        "100", "100", "100", "201", None]


def test_normalizza_sesso_canonico():
    s = pd.Series(["1", "2", "9", "m", "Femmina", 1.0, None, "X", 2])
    assert _lista(codes.normalizza_codice("sesso", s)) == ["M", "F", None, "M", "F", "M", None, None, "F"]


def test_normalizza_con_mappa_valori():
    s = pd.Series(["Dimissione", "ricovero", "2", None])
    r = codes.normalizza_codice("esito", s, mappa={"Dimissione": "01", "RICOVERO": "2"})
    assert _lista(r) == ["1", "2", "2", None]


def test_valori_tutti_vuoti_e_lista():
    r = codes.normalizza_codice("esito", pd.Series([None, np.nan], dtype=object))
    assert str(r.dtype) == "string" and r.isna().all() and len(r) == 2
    assert _lista(codes.normalizza_codice("esito", ["1", "02"])) == ["1", "2"]


# --- rilevamento della variante ------------------------------------------------------------

@pytest.mark.parametrize("valori, attesa", [
    (list("RGVBN"), ("colori_4", 1.0)),
    (list("RAZVB"), ("lettere_5", 1.0)),
    (["1", "2", "3", "4", 5.0], ("numerico_5", 1.0)),
    (list("RVB"), ("colori_4", 1.0)),           # parità: vince la predefinita
    (["R", "G", "X", "X"], ("colori_4", 0.5)),
    ([None, None], (None, 0.0)),
    (["Q", "W"], (None, 0.0)),
])
def test_rileva_variante_triage(valori, attesa):
    variante, quota = codes.rileva_variante("triage", pd.Series(valori, dtype=object))
    assert variante == attesa[0]
    assert quota == pytest.approx(attesa[1])


def test_rileva_variante_sesso_ed_esito():
    assert codes.rileva_variante("sesso", pd.Series(["1", "2", "2"]))[0] == "numerico"
    assert codes.rileva_variante("sesso", pd.Series(["M", "f", "Maschio"]))[0] == "lettere"
    assert codes.rileva_variante("esito", pd.Series(["1", "2", "11", None])) == ("emur", pytest.approx(2 / 3))


# --- tabelle --------------------------------------------------------------------------------

def test_tabella_triage():
    tab = codes.tabella_codifica("triage")
    assert list(tab["codice"]) == ["R", "G", "V", "B", "N"]
    assert {"livello", "colore", "minore"} <= set(tab.columns)
    assert str(tab["livello"].dtype) == "Int64" and str(tab["minore"].dtype) == "boolean"
    assert tab.set_index("codice")["minore"].to_dict() == {"R": False, "G": False, "V": True, "B": True, "N": False}
    num = codes.tabella_codifica("triage", "numerico_5").set_index("codice")
    assert num["livello"].tolist() == [1, 2, 3, 4, 5]
    assert num.loc["3", "gruppo"] == "Urgenza differibile"
    assert set(num["gruppo"]) == {"Emergenza-urgenza", "Urgenza differibile", "Minore"}
    assert num["colore"].str.fullmatch(r"#[0-9A-F]{6}").all()


def test_tabelle_emur():
    esiti = codes.tabella_codifica("esito")
    assert set(esiti["gruppo"]) <= {"Domicilio", "Ricovero", "Trasferimento", "Decesso", "Rifiuto ricovero",
                                    "Abbandono", "Ambulatoriale", "OBI"}
    assert {str(i) for i in range(10)} <= set(esiti["codice"])
    arrivi = codes.tabella_codifica("modalita_arrivo")
    assert set(arrivi["codice"]) == {"1", "2", "3", "4", "5", "6", "7", "9"}
    assert set(arrivi["gruppo"]) == {"Mezzo di soccorso", "Autonomo", "Non rilevato"}
    assert set(codes.tabella_codifica("responsabile_invio")["codice"]) == {"0", "1", "2", "3", "4", "5", "6", "7", "9"}
    problemi = codes.tabella_codifica("problema_principale")
    assert list(problemi["codice"]) == [f"{i:02d}" for i in range(1, 32)]
    assert set(codes.tabella_codifica("regime_erogazione")["codice"]) == {"1", "2", "3", "9"}
    reparti = codes.tabella_codifica("reparto")
    assert len(reparti) == 72 and reparti["codice"].str.fullmatch(r"\d{2}").all()


def test_tabella_capitoli_e_cittadinanza():
    cap = codes.tabella_codifica("icd9_capitoli")
    assert len(cap) == 19
    assert cap["etichetta"].iloc[7] == "08 Apparato respiratorio"
    assert cap["etichetta"].str.match(r"^\d{2} ").all()
    cit = codes.tabella_codifica("cittadinanza")
    assert {"paese", "area", "continente"} <= set(cit.columns)
    assert cit["codice"].str.fullmatch(r"\d{3}").all()
    assert set(cit["area"]) <= set(codes.AREE_CITTADINANZA)


def test_errori_chiari():
    with pytest.raises(ValueError, match="Sistema"):
        codes.tabella_codifica("inesistente")
    with pytest.raises(ValueError, match="Variante"):
        codes.tabella_codifica("triage", "sette_colori")


# --- triage ---------------------------------------------------------------------------------

def test_livello_triage():
    s = pd.Series(["R", "G", "V", "B", "N", None, "Q"], index=range(10, 17))
    r = codes.livello_triage(s, "colori_4")
    assert str(r.dtype) == "Int64" and list(r.index) == list(range(10, 17))
    assert _lista(r) == [1, 2, 4, 5, 0, None, None]
    assert _lista(codes.livello_triage(pd.Series(["1", "3", "5.0", "04"]), "numerico_5")) == [1, 3, 5, 4]
    # periodo misto: lettere a 4 e a 5 livelli insieme
    assert _lista(codes.livello_triage(pd.Series(list("RGAZVB")))) == [1, 2, 2, 3, 4, 5]


def test_livello_triage_con_mappa_parametri():
    s = pd.Series(["V", "B", "R"])
    assert _lista(codes.livello_triage(s, "colori_4", mappa={"V": 3})) == [3, 5, 1]
    parametri = {"triage": {"livello_da_colore": {"V": 4, "B": 4}}}
    assert _lista(codes.livello_triage(s, "colori_4", mappa=parametri)) == [4, 4, 1]


def test_triage_minore():
    r = codes.triage_minore(pd.Series([1, 4, 5, 0, None], dtype="Int64"))
    assert str(r.dtype) == "boolean"
    assert _lista(r) == [False, True, True, False, None]


# --- codici sconosciuti e decodifica ---------------------------------------------------------

def test_codice_sconosciuto_e_decodifica():
    s = pd.Series(["1", "01", "11", None, "x"])
    r = codes.codice_sconosciuto("esito", s)
    assert str(r.dtype) == "boolean"
    assert r.tolist() == [False, False, True, False, True]
    g = codes.decodifica("esito", s, "gruppo", predefinito="Altro")
    assert _lista(g) == ["Domicilio", "Domicilio", "Altro", None, "Altro"]
    assert _lista(codes.decodifica("modalita_arrivo", pd.Series(["3", "9"]))) == ["Autonomo", "Non rilevato"]
    assert codes.codice_sconosciuto("sesso", pd.Series(["1", "M", "9", "Z"])).tolist() == [False, False, False, True]


# --- ICD-9-CM -------------------------------------------------------------------------------

def test_normalizza_icd9():
    s = pd.Series([" 465.9", "v70.0", "e888 9", 4659, None, ""], dtype=object)
    assert _lista(codes.normalizza_icd9(s)) == ["4659", "V700", "E8889", "4659", None, None]


def test_icd9_valido():
    s = pd.Series(["4659", "V700", "E8889", "46", "ABC", None, "0389", "V7", "123456", "e849.0"])
    r = codes.icd9_valido(s)
    assert str(r.dtype) == "boolean"
    assert r.tolist() == [True, True, True, False, False, False, True, False, False, True]


def test_capitolo_icd9():
    s = pd.Series(["4659", "038.9", "V700", "E8889", "800", "999", "139", "140", "04331", "46", None])
    r = codes.capitolo_icd9(s)
    assert str(r.dtype) == "string"
    assert _lista(r) == ["08 Apparato respiratorio", "01 Malattie infettive e parassitarie", "18 Codici V",
                         "19 Codici E", "17 Traumatismi e avvelenamenti", "17 Traumatismi e avvelenamenti",
                         "01 Malattie infettive e parassitarie", "02 Tumori",
                         "01 Malattie infettive e parassitarie", None, None]


def test_categoria_e_codice_puntato():
    s = pd.Series(["4659", "V700", "E8889", "465", "x"])
    assert _lista(codes.categoria_icd9(s)) == ["465", "V70", "E888", "465", None]
    assert _lista(codes.icd9_puntato(s)) == ["465.9", "V70.0", "E888.9", "465", None]


# --- cittadinanza ---------------------------------------------------------------------------

def test_area_cittadinanza():
    s = pd.Series([100, "203", "201", "436", "210", "350", "XXX", None, "315"], dtype=object)
    r = codes.area_cittadinanza(s)
    assert str(r.dtype) == "string"
    assert _lista(r) == ["Italia", "UE", "Europa extra UE", "Extra Europa", "Europa extra UE", "Extra Europa",
                         "Non decodificato", None, "UE"]


def test_tabella_cittadinanza():
    tutta = codes.tabella_cittadinanza()
    assert list(tutta.columns) == ["codice", "paese", "area", "continente"]
    assert (tutta["area"] == "UE").sum() == 26          # UE-27 senza l'Italia
    assert tutta.set_index("codice").loc["100", "area"] == "Italia"
    parte = codes.tabella_cittadinanza(pd.Series(["210", "100", 100.0, "abc", None], dtype=object))
    assert list(parte["codice"]) == ["100", "210", "ABC"]
    riga = parte.set_index("codice").loc["210"]
    assert riga["paese"] == "Non decodificato" and riga["continente"] == "Europa"


# --- velocità (vettoriale sui valori distinti) -----------------------------------------------

def test_molte_righe():
    n = 300_000
    s = pd.Series(np.tile(np.array(["V", "B", "R", None, "G", "N"], dtype=object), n // 6))
    livelli = codes.livello_triage(s, "colori_4")
    assert len(livelli) == n
    assert int(livelli.isna().sum()) == n // 6
    assert int((livelli == 4).sum()) == n // 6
