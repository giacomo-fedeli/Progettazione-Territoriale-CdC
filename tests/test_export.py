"""Test di export.py su un piccolo risultato scritto a mano (dati inventati)."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from types import SimpleNamespace

import numpy as np
import openpyxl
import pandas as pd
import pytest

from ptcdc import contract, export, privacy
from ptcdc.mapping import Mappatura

K = 10


def _fact() -> pd.DataFrame:
    """22 accessi: 12 della struttura "001" il 3/2, 7 della "002" il 3/2, 3 della "001" il 4/2."""
    n = 22
    df = pd.DataFrame({c.nome: pd.Series([pd.NA] * n if c.dtype not in ("float64", "datetime64[us]")
                                         else [None] * n, dtype=c.dtype) for c in contract.FACT_ACCESSI})
    struttura = ["001"] * 12 + ["002"] * 7 + ["001"] * 3
    giorno = ["2025-02-03"] * 19 + ["2025-02-04"] * 3
    ore = [8] * 12 + [9] * 7 + [23] * 3
    df["id_accesso"] = pd.Series([f"A{i:03d}" for i in range(n)], dtype="string")
    df["id_paziente"] = privacy.pseudonimizza(pd.Series([f"P{i % 15:03d}" for i in range(n)]), b"x" * 32)
    df["codice_struttura"] = pd.Series(struttura, dtype="string")
    df["sesso"] = pd.Series(["F", "M"] * 11, dtype="string")
    df["eta"] = pd.Series([30 + i for i in range(n)], dtype="Int64")
    df["fascia_eta"] = pd.Series(["15-44"] * 15 + ["45-64"] * 7, dtype="string")
    df["comune_residenza"] = pd.Series(["001001"] * 15 + ["001002"] * 4 + [pd.NA] * 3, dtype="string")
    df["residenza_tipo"] = pd.Series(["Italia"] * 19 + ["Estero"] * 3, dtype="string")
    df["dt_arrivo"] = pd.to_datetime(pd.Series([f"{g} {h:02d}:15" for g, h in zip(giorno, ore, strict=True)]))
    df["dt_arrivo"] = df["dt_arrivo"].astype("datetime64[us]")
    df["data_arrivo"] = df["dt_arrivo"].dt.normalize().astype("datetime64[us]")
    df["ora_arrivo"] = pd.Series(ore, dtype="Int64")
    df["attesa_min"] = np.arange(n, dtype="float64") * 2.5
    df["permanenza_min"] = np.arange(n, dtype="float64") * 10 + 0.5
    df["triage_ingresso"] = pd.Series(["V"] * n, dtype="string")
    df["triage_ingresso_livello"] = pd.Series([4] * n, dtype="Int64")
    df["triage_ingresso_minore"] = pd.Series([True] * n, dtype="boolean")
    df["esito"] = pd.Series(["1"] * n, dtype="string")
    df["esito_gruppo"] = pd.Series(["Domicilio"] * n, dtype="string")
    df["diagnosi_principale"] = pd.Series(["0389"] * 10 + ["V700"] * 12, dtype="string")
    df["flag_duplicato"] = pd.Series([False] * n, dtype="boolean")
    df["cdc_classe"] = pd.Series(["Compatibile"] * 11 + ["Non compatibile"] * 11, dtype="string")
    df["cdc_motivo"] = pd.Series([pd.NA] * 11 + ["Triage"] * 11, dtype="string")
    assert contract.verifica_fact(df) == []
    return df


def _risultato(**sovrascritture) -> SimpleNamespace:
    fact = _fact()
    dimensioni = {
        "dim_calendario": pd.DataFrame({
            "data": pd.to_datetime(["2025-02-03", "2025-02-04"]).astype("datetime64[us]"),
            "anno": pd.Series([2025, 2025], dtype="Int64"),
            "anno_mese": pd.Series(["2025-02", "2025-02"], dtype="string"),
            "festivo": pd.Series([False, False], dtype="boolean"),
        }),
        "dim_struttura": pd.DataFrame({
            "codice_struttura": pd.Series(["001", "002"], dtype="string"),
            "nome": pd.Series(["PS 1", "PS 2"], dtype="string"),
            "accessi": pd.Series([15, 7], dtype="Int64"),
        }),
        "dim_paziente": pd.DataFrame({
            "id_paziente": fact["id_paziente"].drop_duplicates().reset_index(drop=True),
            "n_accessi": pd.Series([1] * fact["id_paziente"].nunique(), dtype="Int64"),
        }),
        "dim_comune": pd.DataFrame({
            "cod_istat": pd.Series(["001001", "001002"], dtype="string"),
            "comune": pd.Series(["Comune A", "Comune B"], dtype="string"),
            "pop_tot": pd.Series([5000, 300], dtype="Int64"),
            "pop_00_04": pd.Series([200, 10], dtype="Int64"),
        }),
        "dim_triage_ingresso": pd.DataFrame({
            "codice": pd.Series(["V", "B"], dtype="string"),
            "etichetta": pd.Series(["Verde", "Bianco"], dtype="string"),
            "livello": pd.Series([4, 5], dtype="Int64"),
        }),
    }
    meta = {
        "periodo": (pd.Timestamp("2025-02-03"), pd.Timestamp("2025-02-04")),
        "giorni": 2,
        "varianti": {"triage": "colori_4"},
        "strutture": ["001", "002"],
        "segreto": b"non-deve-uscire",
        "tabelle_extra": {
            "rete_sedi": pd.DataFrame({"cod_istat": pd.Series(["001001", "001002"], dtype="string"),
                                       "accessi": pd.Series([40, 4], dtype="Int64"),
                                       "quota": [0.9, 0.1]}),
            "assegnazione_accessi": pd.DataFrame({"id_accesso": fact["id_accesso"], "sede": "001001"}),
        },
    }
    parametri = {"generale": {"k_min_celle": K}, "triage": {"attesa_massima_min": {1: 0, 2: 15}}}
    mappatura = Mappatura(colonne={"arrivo": "data_arrivo", "struttura": "codice_istituto"},
                          varianti={"triage": "colori_4"})
    valori = dict(fact=fact, dimensioni=dimensioni, meta=meta, parametri=parametri, mappatura=mappatura,
                  preset_cdc="originale")
    valori.update(sovrascritture)
    return SimpleNamespace(**valori)


def _sha(dati: bytes) -> str:
    return hashlib.sha256(dati).hexdigest()


# --- cartella Parquet -------------------------------------------------------------------------------------------

def test_cartella_parquet_conserva_tipi_e_zeri(tmp_path):
    ris = _risultato()
    manifest = export.esporta_cartella(ris, tmp_path)
    letta = pd.read_parquet(tmp_path / "fact_accessi.parquet")
    assert contract.verifica_fact(letta) == []
    assert letta["comune_residenza"].iloc[0] == "001001"
    assert letta["codice_struttura"].iloc[0] == "001"
    assert letta["diagnosi_principale"].iloc[0] == "0389"
    assert str(letta["cdc_classe"].dtype) == "string"
    assert str(letta["eta"].dtype) == "Int64"
    assert str(letta["flag_duplicato"].dtype) == "boolean"
    assert str(letta["dt_arrivo"].dtype) == "datetime64[us]"
    pd.testing.assert_frame_equal(letta, ris.fact)
    comuni = pd.read_parquet(tmp_path / "dim_comune.parquet")
    assert comuni["cod_istat"].tolist() == ["001001", "001002"]
    assert str(comuni["cod_istat"].dtype) == "string"
    # tabelle in più e classi CdC
    assert (tmp_path / "rete_sedi.parquet").exists()
    assert (tmp_path / "dim_cdc_classe.parquet").exists()
    # manifest su disco = manifest restituito
    su_disco = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert su_disco == manifest
    assert manifest["schema_version"] == "1"
    assert manifest["pubblicabile"] is False
    assert manifest["tabelle"]["fact_accessi"]["righe"] == 22
    assert manifest["periodo"] == ["2025-02-03T00:00:00", "2025-02-04T00:00:00"]
    assert manifest["preset_cdc"] == "originale"
    assert manifest["varianti"] == {"triage": "colori_4"}
    assert manifest["mappatura"]["colonne"]["struttura"] == "codice_istituto"
    assert manifest["parametri"]["triage"]["attesa_massima_min"] == {"1": 0, "2": 15}
    assert "segreto" not in manifest["meta"]
    assert "non-deve-uscire" not in json.dumps(manifest)
    assert manifest["tabelle_extra"] == ["assegnazione_accessi", "rete_sedi"]
    assert "created_at" in manifest and manifest["ptcdc_version"]
    # impronte dei file
    for nome, info in manifest["file"].items():
        assert _sha((tmp_path / nome).read_bytes()) == info["sha256"], nome
    assert {"dizionario_dati.csv", "LEGGIMI.txt"} <= set(manifest["file"])
    leggimi = (tmp_path / "LEGGIMI.txt").read_text(encoding="utf-8")
    assert "CartellaDati" in leggimi and "Parquet.Document" in leggimi
    assert "fact_accessi[comune_residenza]  ->  dim_comune[cod_istat]" in leggimi


def test_cartella_csv_standard_e_italiano(tmp_path):
    ris = _risultato()
    export.esporta_cartella(ris, tmp_path / "std", formati=("csv",))
    grezzo = (tmp_path / "std" / "fact_accessi.csv").read_bytes()
    assert not grezzo.startswith(b"\xef\xbb\xbf")
    assert grezzo.splitlines()[0].decode("utf-8").startswith("id_accesso,codice_struttura,")
    letto = pd.read_csv(tmp_path / "std" / "fact_accessi.csv", dtype=str, keep_default_na=False)
    assert letto["comune_residenza"].iloc[0] == "001001"
    assert letto["permanenza_min"].iloc[1] == "10.5"
    assert letto["data_arrivo"].iloc[0] == "2025-02-03"
    assert not (tmp_path / "std" / "fact_accessi.parquet").exists()

    export.esporta_cartella(ris, tmp_path / "ita", formati="csv", csv_italiano=True)
    grezzo = (tmp_path / "ita" / "fact_accessi.csv").read_bytes()
    assert grezzo.startswith(b"\xef\xbb\xbf")
    letto = pd.read_csv(tmp_path / "ita" / "fact_accessi.csv", sep=";", dtype=str, keep_default_na=False,
                        encoding="utf-8-sig")
    assert letto["permanenza_min"].iloc[1] == "10,5"
    assert letto["codice_struttura"].iloc[0] == "001"
    diz = pd.read_csv(tmp_path / "ita" / "dizionario_dati.csv", sep=";", encoding="utf-8-sig")
    assert list(diz.columns) == ["tabella", "colonna", "tipo", "descrizione"]


def test_attrs_della_fact_non_finiscono_nel_parquet(tmp_path):
    import pyarrow.parquet as pq

    fact = _fact()
    fact.attrs["cdc"] = {"preset": "originale", "tabella": pd.DataFrame({"x": [1]})}   # non JSON
    export.esporta_cartella(_risultato(fact=fact), tmp_path)
    metadati = pq.read_schema(tmp_path / "fact_accessi.parquet").metadata or {}
    assert b"PANDAS_ATTRS" not in metadati
    assert "cdc" in fact.attrs                                 # la fact originale non cambia


def test_formato_non_previsto(tmp_path):
    with pytest.raises(ValueError):
        export.esporta_cartella(_risultato(), tmp_path, formati=("json",))


# --- zip --------------------------------------------------------------------------------------------------------

def test_zip_contiene_manifest_e_tutte_le_tabelle():
    ris = _risultato()
    dati = export.esporta_zip(ris)
    zf = zipfile.ZipFile(io.BytesIO(dati))
    nomi = set(zf.namelist())
    assert {"manifest.json", "dizionario_dati.csv", "LEGGIMI.txt"} <= nomi
    tabelle = ["fact_accessi", *ris.dimensioni, "dim_cdc_classe", "rete_sedi", "assegnazione_accessi"]
    for t in tabelle:
        assert f"{t}.parquet" in nomi and f"{t}.csv" in nomi, t
    manifest = json.loads(zf.read("manifest.json"))
    assert set(manifest["tabelle"]) == set(tabelle)
    for nome, info in manifest["file"].items():
        assert _sha(zf.read(nome)) == info["sha256"], nome
    letta = pd.read_parquet(io.BytesIO(zf.read("fact_accessi.parquet")))
    assert contract.verifica_fact(letta) == []


def test_zip_con_excel():
    zf = zipfile.ZipFile(io.BytesIO(export.esporta_zip(_risultato(), formati=("parquet", "xlsx"))))
    assert "tabelle.xlsx" in zf.namelist()
    wb = openpyxl.load_workbook(io.BytesIO(zf.read("tabelle.xlsx")), read_only=True)
    assert "fact_accessi" in wb.sheetnames


# --- Excel ------------------------------------------------------------------------------------------------------

def test_excel_si_apre_con_openpyxl():
    ris = _risultato()
    wb = openpyxl.load_workbook(io.BytesIO(export.esporta_excel(ris)))
    assert wb.sheetnames[:2] == ["LEGGIMI", "dizionario_dati"]
    for t in ("fact_accessi", "dim_calendario", "dim_comune", "dim_paziente", "rete_sedi"):
        assert t in wb.sheetnames
    ws = wb["fact_accessi"]
    intestazione = [c.value for c in ws[1]]
    assert intestazione == list(ris.fact.columns)
    riga = {intestazione[i]: c.value for i, c in enumerate(ws[2])}
    assert riga["comune_residenza"] == "001001"
    assert riga["codice_struttura"] == "001"
    assert riga["eta"] == 30
    assert riga["triage_ingresso_minore"] is True
    assert riga["dt_arrivo"].year == 2025
    assert riga["triage_uscita"] is None
    assert ws.max_row == 23


def test_excel_tabella_troppo_grande_diventa_nota(monkeypatch):
    monkeypatch.setattr(export, "RIGHE_MAX_EXCEL", 5)
    wb = openpyxl.load_workbook(io.BytesIO(export.esporta_excel(_risultato())))
    ws = wb["fact_accessi"]
    assert ws.max_row <= 3
    assert "limite di Excel" in ws["A2"].value
    assert wb["dim_calendario"].max_row == 3


def test_excel_testo_con_uguale_resta_testo():
    fact = _fact()
    fact["cdc_motivo"] = pd.Series(["=1+1"] * len(fact), dtype="string")
    wb = openpyxl.load_workbook(io.BytesIO(export.esporta_excel(_risultato(fact=fact))))
    ws = wb["fact_accessi"]
    col = [c.value for c in ws[1]].index("cdc_motivo")
    cella = ws.cell(row=2, column=col + 1)
    assert cella.value == "=1+1" and cella.data_type == "s"


# --- pubblicabile -----------------------------------------------------------------------------------------------

def test_pubblicabile_senza_tabelle_personali(tmp_path):
    ris = _risultato()
    manifest = export.esporta_cartella(ris, tmp_path, formati=("parquet", "csv"), pubblicabile=True)
    nomi = {p.name for p in tmp_path.iterdir()}
    for vietata in ("fact_accessi", "dim_paziente", "assegnazione_accessi"):
        assert not any(n.startswith(vietata + ".") for n in nomi), vietata
        assert vietata not in manifest["tabelle"]
    escluse = {e["tabella"] for e in manifest["protezione"]["escluse"]}
    assert escluse == {"fact_accessi", "dim_paziente", "assegnazione_accessi"}
    assert manifest["pubblicabile"] is True
    assert manifest["protezione"]["k_min_celle"] == K
    for t in ("agg_accessi_giorno", "agg_accessi_mese", "agg_residenza", "agg_ora_settimana", "agg_cdc_mese",
              "agg_cdc_motivi", "dim_calendario", "dim_comune", "rete_sedi"):
        assert t in manifest["tabelle"], t
    for nome in manifest["tabelle"]:
        df = pd.read_parquet(tmp_path / f"{nome}.parquet")
        assert not privacy.ha_colonne_individuali(df), nome
        if "accessi" in df.columns:
            assert privacy.e_aggregato_sicuro(df, "accessi", K), nome
    # dimensioni e tabelle in più: conteggi piccoli protetti, popolazione intatta
    strutture = pd.read_parquet(tmp_path / "dim_struttura.parquet")
    assert strutture["accessi"].iloc[0] == 15 and pd.isna(strutture["accessi"].iloc[1])
    rete = pd.read_parquet(tmp_path / "rete_sedi.parquet")
    assert pd.isna(rete["accessi"].iloc[1]) and pd.isna(rete["quota"].iloc[1])
    comuni = pd.read_parquet(tmp_path / "dim_comune.parquet")
    assert comuni["pop_00_04"].tolist() == [200, 10]
    assert "RISERVATEZZA" in (tmp_path / "LEGGIMI.txt").read_text(encoding="utf-8")


def test_pubblicabile_rifiuta_cartella_con_dati_personali(tmp_path):
    export.esporta_cartella(_risultato(), tmp_path)
    with pytest.raises(FileExistsError):
        export.esporta_cartella(_risultato(), tmp_path, pubblicabile=True)


def test_pubblicabile_zip_ed_excel():
    zf = zipfile.ZipFile(io.BytesIO(export.esporta_zip(_risultato(), pubblicabile=True)))
    assert not any(n.startswith(("fact_accessi.", "dim_paziente.")) for n in zf.namelist())
    assert "agg_accessi_giorno.parquet" in zf.namelist()
    wb = openpyxl.load_workbook(io.BytesIO(export.esporta_excel(_risultato(), pubblicabile=True)))
    assert "fact_accessi" not in wb.sheetnames and "dim_paziente" not in wb.sheetnames
    assert "agg_residenza" in wb.sheetnames


def test_tabelle_pubblicabili_conteggi_e_soppressione():
    tab = export.tabelle_pubblicabili(_risultato())
    giorno = tab["agg_accessi_giorno"]
    assert list(giorno.columns) == ["data_arrivo", "codice_struttura", "triage_ingresso_livello", "esito_gruppo",
                                    "accessi"]
    assert str(giorno["data_arrivo"].dtype) == "datetime64[us]"
    assert giorno["accessi"].tolist()[0] == 12           # 3/2, struttura 001
    assert giorno["accessi"].isna().sum() == 2           # 7 e 3 accessi: oscurati
    mese = tab["agg_accessi_mese"]
    assert mese["anno_mese"].tolist() == ["2025-02", "2025-02"]
    assert mese["accessi"].tolist()[0] == 15
    assert mese["attesa_mediana_min"].iloc[0] == pytest.approx(np.median(np.r_[0:12, 19:22] * 2.5))
    assert pd.isna(mese["attesa_mediana_min"].iloc[1])
    residenza = tab["agg_residenza"]
    # il gruppo senza comune (estero) resta nella tabella
    assert residenza["comune_residenza"].isna().sum() == 2       # estero: F e M
    ora = tab["agg_ora_settimana"]
    assert ora["giorno_settimana"].dropna().astype(int).tolist() == [1, 2, 1]   # lunedì, martedì
    cdc = tab["agg_cdc_mese"]
    assert cdc["accessi"].fillna(0).sum() <= 22
    assert set(tab["agg_cdc_motivi"]["cdc_classe"]) == {"Compatibile", "Non compatibile"}


def test_tabelle_pubblicabili_arrotonda5_e_k_dai_parametri():
    tab = export.tabelle_pubblicabili(_risultato(), metodo="arrotonda5")
    assert tab["agg_accessi_giorno"]["accessi"].tolist() == [12, 5, 5]
    ris = _risultato(parametri={"generale": {"k_min_celle": {"valore": 3}}})
    tab = export.tabelle_pubblicabili(ris)
    assert tab["agg_accessi_giorno"]["accessi"].tolist() == [12, 7, 3]  # ordine: 3-2/001, 3-2/002, 4-2/001
    with pytest.raises(ValueError):
        export.tabelle_pubblicabili(ris, metodo="altro")


def test_tabelle_pubblicabili_senza_cdc_e_fact_vuota():
    fact = _fact().drop(columns=["cdc_classe", "cdc_motivo"])
    tab = export.tabelle_pubblicabili(_risultato(fact=fact))
    assert "agg_cdc_mese" not in tab and "agg_cdc_motivi" not in tab
    vuota = export.tabelle_pubblicabili(_risultato(fact=contract.fact_vuota()))
    assert len(vuota["agg_accessi_giorno"]) == 0
    assert "accessi" in vuota["agg_accessi_giorno"].columns


# --- dizionario dati --------------------------------------------------------------------------------------------

def test_dizionario_dati():
    ris = _risultato()
    diz = export.dizionario_dati(ris)
    assert list(diz.columns) == ["tabella", "colonna", "tipo", "descrizione"]
    assert diz["descrizione"].str.len().min() > 0
    fact = diz[diz["tabella"] == "fact_accessi"].set_index("colonna")
    for c in contract.FACT_ACCESSI:
        assert fact.loc[c.nome, "descrizione"] == c.descrizione
        assert fact.loc[c.nome, "tipo"] == c.dtype
    assert "Compatibile" in fact.loc["cdc_classe", "descrizione"]
    comuni = diz[diz["tabella"] == "dim_comune"].set_index("colonna")
    assert "fact_accessi.comune_residenza" in comuni.loc["cod_istat", "descrizione"]
    assert "0 a 4 anni" in comuni.loc["pop_00_04", "descrizione"]
    assert set(diz["tabella"]) == {"fact_accessi", *ris.dimensioni, "dim_cdc_classe", "rete_sedi",
                                   "assegnazione_accessi"}


def test_tabelle_in_piu_con_nome_doppio():
    ris = _risultato()
    ris.meta["tabelle_extra"] = {"dim_comune": pd.DataFrame({"a": [1]})}
    with pytest.raises(ValueError):
        export.tabelle_esportabili(ris)
