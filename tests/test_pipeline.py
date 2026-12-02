"""Test della pipeline (pipeline.esegui) e della riga di comando (cli.main).

I passi degli altri moduli vengono sostituiti con versioni finte (monkeypatch) per provare
l'orchestrazione da sola; i test di integrazione con i moduli veri si saltano se un modulo
non è ancora disponibile.
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from ptcdc import cli, contract, mapping, pipeline, transform, validate
from ptcdc.mapping import Mappatura, Suggerimento
from ptcdc.transform import Passo
from ptcdc.validate import EsitoCampo, EsitoModulo, Rapporto


def _fact(n: int = 12) -> pd.DataFrame:
    righe = []
    for i in range(n):
        righe.append({
            "id_accesso": str(i), "codice_struttura": "PS1", "id_paziente": f"P{i % 4}", "sesso": "MF"[i % 2],
            "eta": 20 + i, "dt_arrivo": f"2025-03-{1 + i:02d} {8 + i % 10:02d}:00",
            "dt_presa_carico": f"2025-03-{1 + i:02d} {8 + i % 10:02d}:20",
            "dt_dimissione": f"2025-03-{1 + i:02d} {9 + i % 10:02d}:00",
            "trattamento_min": 40.0, "triage_ingresso": "VBGV"[i % 4], "triage_uscita": "VBGV"[i % 4],
            "esito": "1" if i % 3 else "2", "diagnosi_principale": "4659" if i % 2 else "8442",
        })
    df = pd.DataFrame(righe).reindex(columns=list(contract.COLONNE_FACT))
    for c, tipo in contract.DTYPE_FACT.items():
        df[c] = pd.to_datetime(df[c]).astype(tipo) if tipo.startswith("datetime") else df[c].astype(tipo)
    df["data_arrivo"] = df["dt_arrivo"].dt.normalize()
    df["ora_arrivo"] = df["dt_arrivo"].dt.hour.astype("Int64")
    livelli = {"R": 1, "G": 2, "V": 4, "B": 5}
    for lato in ("ingresso", "uscita"):
        df[f"triage_{lato}_livello"] = df[f"triage_{lato}"].map(livelli).astype("Int64")
        df[f"triage_{lato}_minore"] = df[f"triage_{lato}_livello"].isin([4, 5]).astype("boolean")
    assert contract.verifica_fact(df) == []
    return df


def _rapporto(verdetto: str = "compatibile", stato_cdc: str = "attivo") -> Rapporto:
    campi = [EsitoCampo("arrivo", "data_ora" if verdetto != "non compatibile" else None, "obbligatorio",
                        "ok" if verdetto != "non compatibile" else "assente", 1.0, 0.0, [])]
    moduli = [EsitoModulo("volumi", "Volumi e calendario", "attivo", ""),
              EsitoModulo("cdc_domanda", "Domanda potenziale CdC", stato_cdc, "")]
    return Rapporto(righe=12, colonne=3, campi=campi, moduli=moduli,
                    controlli=[{"controllo": "duplicati", "esito": "ok", "conteggio": 0, "dettaglio": ""}],
                    punteggio=90 if verdetto != "non compatibile" else 0, verdetto=verdetto,
                    periodo=(pd.Timestamp("2025-03-01"), pd.Timestamp("2025-03-12")))


@pytest.fixture
def finti(monkeypatch):
    """Sostituisce mappatura, compatibilità e standardizzazione con versioni finte e conta le chiamate."""
    chiamate: dict[str, int] = {"proponi": 0, "rapporto": 0, "standardizza": 0}
    stato = {"verdetto": "compatibile", "stato_cdc": "attivo", "segreto": None}

    def proponi(df, campione=5000):
        chiamate["proponi"] += 1
        m = Mappatura(colonne={"arrivo": "data_ora", "triage_ingresso": "tri"}, varianti={"triage": "colori_4"})
        return m, [Suggerimento("arrivo", "data_ora", 1.0, "alias esatto"),
                   Suggerimento("triage_ingresso", "tri", 0.5, "nome simile")]

    def rapporto(df, m):
        chiamate["rapporto"] += 1
        return _rapporto(stato["verdetto"], stato["stato_cdc"])

    def standardizza(df, m, parametri=None, segreto=None):
        chiamate["standardizza"] += 1
        stato["segreto"] = segreto
        f = _fact()
        meta = {"periodo": (pd.Timestamp("2025-03-01"), pd.Timestamp("2025-03-12")), "giorni": 12,
                "anni": [2025], "varianti": {"triage_ingresso": "colori_4"}, "strutture": ["PS1"]}
        return f, [Passo("date", "Date e ore convertite", 12)], meta

    monkeypatch.setattr(mapping, "proponi_mappatura", proponi)
    monkeypatch.setattr(validate, "rapporto_compatibilita", rapporto)
    monkeypatch.setattr(transform, "standardizza", standardizza)
    return chiamate, stato


GREZZO = pd.DataFrame({"data_ora": ["01/03/2025 08:00"] * 12, "tri": ["V"] * 12})


# --- pipeline con passi finti ----------------------------------------------------------------

def test_esegui_tutti_i_passi(finti):
    chiamate, _ = finti
    ris = pipeline.esegui(GREZZO)
    assert chiamate == {"proponi": 1, "rapporto": 1, "standardizza": 1}
    assert isinstance(ris, pipeline.Risultato)
    assert set(ris.dimensioni) == set(contract.DIMENSIONI)
    assert ris.preset_cdc == "originale" and "cdc_classe" in ris.fact.columns
    assert set(ris.fact["cdc_classe"].dropna()) <= set(contract.CDC_CLASSI)
    durate = ris.meta["durata_secondi"]
    for passo in ("parametri", "mappatura", "compatibilita", "standardizzazione", "dimensioni", "cdc", "totale"):
        assert passo in durate and durate[passo] >= 0
    assert ris.meta["giorni"] == 12 and ris.meta["strutture"] == ["PS1"]     # meta di transform conservati
    assert ris.meta["mappatura_automatica"] is True
    assert ris.meta["campi_da_confermare"] == ["triage_ingresso"]
    assert ris.meta["moduli"]["cdc_domanda"] == "attivo"
    assert sum(ris.meta["cdc"]["classi"].values()) == len(ris.fact)
    assert ris.meta["dimensioni"]["dim_ora"] == 24
    assert [p.nome for p in ris.passi] == ["date", "dimensioni", "cdc"]
    assert ris.parametri["generale"]["k_min_celle"] == 10
    json.dumps(ris.meta, default=str)   # il meta deve poter finire nel manifest


def test_non_compatibile_si_ferma(finti):
    chiamate, stato = finti
    stato["verdetto"] = "non compatibile"
    with pytest.raises(ValueError, match="non è compatibile") as info:
        pipeline.esegui(GREZZO)
    assert isinstance(info.value, pipeline.TabellaNonCompatibile)
    assert info.value.rapporto.verdetto == "non compatibile"
    assert "arrivo" in str(info.value)
    assert chiamate["standardizza"] == 0


def test_cdc_saltata(finti):
    _, stato = finti
    stato["stato_cdc"] = "non disponibile"
    ris = pipeline.esegui(GREZZO)
    assert ris.preset_cdc is None and "cdc_classe" not in ris.fact.columns
    assert "saltato" in ris.meta["cdc"] and "cdc" not in ris.meta["durata_secondi"]
    stato["stato_cdc"] = "attivo"
    ris = pipeline.esegui(GREZZO, preset_cdc=None)
    assert ris.preset_cdc is None and "cdc_classe" not in ris.fact.columns and "cdc" not in ris.meta


def test_mappatura_data_e_parametri(finti, tmp_path):
    chiamate, stato = finti
    ris = pipeline.esegui(GREZZO, mappatura={"colonne": {"arrivo": "data_ora"}},
                          parametri={"pazienti.utente_frequente_accessi_anno": 2}, preset_cdc="minimo",
                          segreto=b"chiave-di-prova")
    assert chiamate["proponi"] == 0 and ris.mappatura.colonne == {"arrivo": "data_ora"}
    assert ris.meta["mappatura_automatica"] is False and ris.preset_cdc == "minimo"
    assert ris.parametri["pazienti"]["utente_frequente_accessi_anno"] == 2
    assert stato["segreto"] == b"chiave-di-prova" and ris.meta["pseudonimizzato"] is True
    assert "chiave-di-prova" not in json.dumps(ris.meta, default=str)
    file_m = tmp_path / "m.yaml"
    Mappatura(colonne={"arrivo": "data_ora"}).salva(file_m)
    assert pipeline.esegui(GREZZO, mappatura=str(file_m)).mappatura.colonne == {"arrivo": "data_ora"}


def test_strutture_utente_passate_alle_dimensioni(finti):
    utente = pd.DataFrame({"codice_struttura": ["PS1"], "nome": ["PS Alfa"], "tipo": ["Generale"]})
    ris = pipeline.esegui(GREZZO, strutture=utente)
    st = ris.dimensioni["dim_struttura"].set_index("codice_struttura")
    assert st.loc["PS1", "nome"] == "PS Alfa" and st.loc["PS1", "tipo_fonte"] == "tabella utente"


def test_codebook_diagnosi_nei_parametri(finti):
    codebook = pd.DataFrame({"codice": ["465.9"], "descrizione": ["Infezione vie aeree"]})
    ris = pipeline.esegui(GREZZO, parametri={"diagnosi_codebook": codebook, "eta": {"fasce": [0, 18, 65]}})
    dd = ris.dimensioni["dim_diagnosi"].set_index("codice")
    assert dd.loc["4659", "descrizione"] == "Infezione vie aeree" and pd.isna(dd.loc["8442", "descrizione"])
    assert "diagnosi_codebook" not in ris.parametri and ris.parametri["eta"]["fasce"] == [0, 18, 65]
    json.dumps(ris.meta, default=str)


def test_messaggio_non_compatibile_solo_aggregati():
    testo = pipeline.messaggio_non_compatibile(_rapporto("non compatibile"))
    assert "punteggio 0/100" in testo and "arrivo" in testo


# --- riga di comando con passi finti ---------------------------------------------------------

@pytest.fixture
def lettura_finta(monkeypatch):
    monkeypatch.setattr(cli, "_leggi", lambda percorso, foglio=None: GREZZO.copy())


def test_cli_senza_comando_mostra_aiuto(capsys):
    assert cli.main([]) == cli.ESITO_ERRORE
    assert "uso:" in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0


def test_cli_valida(finti, lettura_finta, capsys):
    _, stato = finti
    assert cli.main(["valida", "accessi.csv"]) == cli.ESITO_OK
    out = capsys.readouterr().out
    assert "Verdetto: compatibile (punteggio 90/100)" in out and "Righe: 12" in out
    assert "Analisi abilitate" in out and "Controlli" in out
    stato["verdetto"] = "non compatibile"
    assert cli.main(["valida", "accessi.csv"]) == cli.ESITO_NON_COMPATIBILE


def test_cli_elabora(finti, lettura_finta, tmp_path, capsys):
    pytest.importorskip("ptcdc.export")
    out = tmp_path / "modello"
    codice = cli.main(["elabora", "accessi.csv", "--out", str(out), "--formati", "parquet,csv"])
    assert codice == cli.ESITO_OK
    testo = capsys.readouterr().out
    assert "Accessi elaborati: 12" in testo and "Classificazione CdC" in testo
    assert (out / "manifest.json").is_file() and (out / "fact_accessi.parquet").is_file()
    assert (out / "dim_calendario.csv").is_file()
    finti[1]["verdetto"] = "non compatibile"
    assert cli.main(["elabora", "accessi.csv", "--out", str(tmp_path / "altro")]) == cli.ESITO_NON_COMPATIBILE


def test_cli_elabora_pubblicabile_senza_cdc(finti, lettura_finta, tmp_path):
    pytest.importorskip("ptcdc.export")
    out = tmp_path / "pubblico"
    assert cli.main(["elabora", "x.csv", "--out", str(out), "--pubblicabile", "--preset", "nessuno"]) == cli.ESITO_OK
    assert not (out / "fact_accessi.parquet").exists() and not (out / "dim_paziente.parquet").exists()


def test_cli_elabora_con_strutture_e_diagnosi(finti, monkeypatch, tmp_path, capsys):
    pytest.importorskip("ptcdc.export")
    tabelle = {
        "strutture.csv": pd.DataFrame({"codice_struttura": ["PS1"], "nome": ["PS Alfa"]}),
        "diagnosi.csv": pd.DataFrame({"codice": ["465.9"], "descrizione": ["Infezione vie aeree"]}),
    }
    monkeypatch.setattr(cli, "_leggi", lambda percorso, foglio=None: tabelle.get(percorso, GREZZO).copy())
    out = tmp_path / "modello"
    codice = cli.main(["elabora", "accessi.csv", "--out", str(out), "--formati", "csv", "--preset", "nessuno",
                       "--strutture", "strutture.csv", "--diagnosi", "diagnosi.csv"])
    assert codice == cli.ESITO_OK and "Classificazione CdC" not in capsys.readouterr().out
    st = pd.read_csv(out / "dim_struttura.csv", dtype=str)
    assert st.loc[0, "nome"] == "PS Alfa"
    dd = pd.read_csv(out / "dim_diagnosi.csv", dtype=str).set_index("codice")
    assert dd.loc["4659", "descrizione"] == "Infezione vie aeree"


def test_cli_mappatura(finti, lettura_finta, tmp_path, capsys):
    out = tmp_path / "m.yaml"
    assert cli.main(["mappatura", "x.csv", "--out", str(out)]) == cli.ESITO_OK
    assert Mappatura.carica(out).colonne["triage_ingresso"] == "tri"
    assert "da confermare" in capsys.readouterr().out


def test_cli_errori_chiari(tmp_path, capsys):
    assert cli.main(["valida", str(tmp_path / "manca.csv")]) == cli.ESITO_ERRORE
    assert "Errore" in capsys.readouterr().err
    with pytest.raises(SystemExit) as e:
        cli.main(["elabora", "x.csv"])            # manca --out
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "mancano gli argomenti obbligatori" in err and "--out" in err and "uso:" in err


# --- comando sintetico (generatore vero) -----------------------------------------------------

@pytest.mark.parametrize("nome, stile", [("acc.csv", "emur"), ("acc.parquet", "alternativo"),
                                         ("acc.csv", "alternativo")])
def test_cli_sintetico(tmp_path, nome, stile, capsys):
    out = tmp_path / nome
    argomenti = ["sintetico", "--out", str(out), "--giorni", "3", "--accessi-giorno", "8", "--strutture", "2",
                 "--stile", stile, "--seme", "7"]
    assert cli.main(argomenti) == cli.ESITO_OK
    assert out.is_file() and "Dati sintetici scritti" in capsys.readouterr().out
    if out.suffix == ".parquet":
        df = pd.read_parquet(out)
    else:
        df = pd.read_csv(out, sep=";" if stile == "alternativo" else ",", dtype=str, encoding="utf-8-sig")
    assert len(df) > 0


# --- integrazione con i moduli veri (si salta se non sono ancora pronti) ----------------------

def _esegui_o_salta(df, **kw):
    try:
        return pipeline.esegui(df, **kw)
    except NotImplementedError as e:
        pytest.skip(f"modulo non ancora disponibile: {e}")


@pytest.mark.parametrize("stile", ["emur", "alternativo"])
def test_integrazione_dati_sintetici(stile):
    synth = pytest.importorskip("ptcdc.synth")
    from ptcdc import dims

    grezzo = synth.genera(n_giorni=20, accessi_giorno=15, strutture=2, stile=stile, seme=3)
    ris = _esegui_o_salta(grezzo, segreto=b"prova", parametri={"generale": {"pseudonimizza_pazienti": True}})
    assert contract.verifica_fact(ris.fact) == []
    assert len(ris.fact) == len(grezzo)
    assert dims.verifica_dimensioni(ris.fact, ris.dimensioni) == []
    assert ris.dimensioni["dim_calendario"]["in_periodo"].sum() == 20
    assert ris.preset_cdc == "originale" and ris.fact["cdc_classe"].notna().all()
