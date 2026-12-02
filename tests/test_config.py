"""Test del registro dei parametri (config.py)."""
from __future__ import annotations

import pandas as pd
import pytest

from ptcdc import config


def test_valori_ridotti():
    p = config.carica_parametri()
    assert p["rete"]["fattore_strada"] == pytest.approx(1.3)
    assert p["generale"]["k_min_celle"] == 10
    assert p["triage"]["livello_da_colore"]["V"] == 4
    assert p["triage"]["attesa_massima_min"][2] == 15
    assert isinstance(p["costi"]["base"]["euro_ora_medico"], float)


def test_cache_non_modificata():
    p = config.carica_parametri()
    p["rete"]["fattore_strada"] = 99
    p["tempi"]["turni"].clear()
    q = config.carica_parametri()
    assert q["rete"]["fattore_strada"] == pytest.approx(1.3)
    assert len(q["tempi"]["turni"]) == 3


def test_sovrascrittura_dizionario():
    p = config.carica_parametri({"rete": {"fattore_strada": 1.5}, "nuovo": {"x": 1}})
    assert p["rete"]["fattore_strada"] == 1.5
    assert p["rete"]["velocita_kmh"] == 45            # gli altri valori restano
    assert p["nuovo"] == {"x": 1}


def test_sovrascrittura_chiavi_puntate_e_liste():
    p = config.carica_parametri({"rete.fattore_strada": 1.4, "eta.fasce": [0, 18, 65],
                                 "triage.attesa_massima_min.2": 20})
    assert p["rete"]["fattore_strada"] == 1.4
    assert p["eta"]["fasce"] == [0, 18, 65]
    assert p["triage"]["attesa_massima_min"][2] == 20
    assert p["triage"]["attesa_massima_min"][3] == 60


def test_sovrascrittura_testo_yaml_e_file(tmp_path):
    p = config.carica_parametri("rete:\n  fattore_strada: 1.6\n")
    assert p["rete"]["fattore_strada"] == 1.6
    f = tmp_path / "miei.yaml"
    f.write_text("code:\n  tempo_visita_min: {valore: 25, stato: fonte}\n", encoding="utf-8")
    for sorgente in (f, str(f)):
        q = config.carica_parametri(sorgente)
        assert q["code"]["tempo_visita_min"] == 25
    r = config.registro(f).set_index("percorso")
    assert r.loc["code.tempo_visita_min", "valore"] == 25
    assert r.loc["code.tempo_visita_min", "stato"] == "fonte"
    assert r.loc["code.tempo_visita_min", "min"] == 5      # i metadati non indicati restano


def test_sovrascritture_non_valide(tmp_path):
    with pytest.raises(ValueError):
        config.carica_parametri("- uno\n- due\n")
    with pytest.raises(FileNotFoundError):
        config.carica_parametri(str(tmp_path / "manca.yaml"))
    with pytest.raises(TypeError):
        config.carica_parametri(42)  # type: ignore[arg-type]
    assert config.carica_parametri("") == config.carica_parametri()


def test_registro():
    r = config.registro()
    assert list(r.columns) == ["percorso", "valore", "min", "max", "unita", "stato", "fonte", "nota"]
    assert r["percorso"].is_unique
    assert "versione" not in set(r["percorso"])
    riga = r.set_index("percorso").loc["rete.fattore_strada"]
    assert riga["valore"] == pytest.approx(1.3)
    assert riga["stato"] == "ipotesi"
    k = r.set_index("percorso").loc["generale.k_min_celle"]
    assert (k["min"], k["max"], k["unita"]) == (0, 50, "accessi")
    assert str(r["min"].dtype) == "float64" and str(r["stato"].dtype) == "string"


def test_registro_con_sovrascrittura_tiene_i_metadati():
    r = config.registro({"rete": {"fattore_strada": 1.5}}).set_index("percorso")
    assert r.loc["rete.fattore_strada", "valore"] == 1.5
    assert r.loc["rete.fattore_strada", "stato"] == "ipotesi"
    r2 = config.registro({"rete.fattore_strada": {"stato": "fonte"}}).set_index("percorso")
    assert r2.loc["rete.fattore_strada", "valore"] == pytest.approx(1.3)
    assert r2.loc["rete.fattore_strada", "stato"] == "fonte"


def test_valore():
    p = config.carica_parametri()
    assert config.valore(p, "rete.fattore_strada") == pytest.approx(1.3)
    assert config.valore(p, "triage.attesa_massima_min.4") == 120
    assert config.valore(p, "tempi.turni.0.codice") == "M"
    assert config.valore(p, "rete.manca", predefinito=7) == 7
    assert config.valore(None, "rete.fattore_strada", 1.0) == 1.0
    grezzi = {"rete": {"fattore_strada": {"valore": 1.2, "stato": "ipotesi"}}}
    assert config.valore(grezzi, "rete.fattore_strada") == 1.2


def test_salva_e_ricarica(tmp_path):
    p = config.carica_parametri({"rete.fattore_strada": 1.45, "extra": (1, 2)})
    for nome in ("p.yaml", "sotto/p.json"):
        percorso = config.salva_parametri(p, tmp_path / nome)
        assert percorso.exists()
        q = config.carica_parametri(percorso)
        assert q["rete"]["fattore_strada"] == 1.45
        assert q["extra"] == [1, 2]
        assert q["cdc"]["orario_spoke"] == p["cdc"]["orario_spoke"]


def test_registro_e_dataframe():
    assert isinstance(config.registro(), pd.DataFrame)
