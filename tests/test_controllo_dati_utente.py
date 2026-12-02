"""Test di confronto con un dataset reale dell'utente (facoltativo, solo in locale).

Si attiva con la variabile d'ambiente PTCDC_CONTROLLO, che punta a un file YAML fuori dal repository:

    file: C:/percorso/accessi.xlsx      # file da elaborare
    foglio: null                         # facoltativo
    tolleranza: 0.0                      # tolleranza relativa per i valori numerici
    attesi:                              # valori attesi (nomi delle chiavi qui sotto)
      accessi: 12345
      pazienti: 9876
      ...

Chiavi supportate: accessi, pazienti, senza_dimissione, bianchi_uscita, valore_totale,
attesa_mediana, attesa_p90, permanenza_mediana, permanenza_p90, cdc_compatibili,
cdc_non_classificabili, cdc_non_compatibili.
I dati reali non entrano mai nel repository: qui c'è solo il codice del confronto.
"""
from __future__ import annotations

import math
import os
from pathlib import Path

import pytest

CONTROLLO = os.environ.get("PTCDC_CONTROLLO")
pytestmark = pytest.mark.skipif(not CONTROLLO, reason="PTCDC_CONTROLLO non impostata: nessun dataset di controllo")


@pytest.fixture(scope="module")
def controllo():
    import yaml

    return yaml.safe_load(Path(CONTROLLO).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def risultato(controllo):
    from ptcdc import io, pipeline

    grezzo = io.leggi_tabella(controllo["file"], foglio=controllo.get("foglio"))
    # Senza pseudonimizzazione per poter contare i pazienti come nel file originale.
    return pipeline.esegui(grezzo, parametri={"generale": {"pseudonimizza_pazienti": False}},
                           preset_cdc=controllo.get("preset", "originale"))


def _osservati(ris) -> dict:
    import numpy as np

    f = ris.fact
    oss = {
        "accessi": len(f),
        "pazienti": int(f["id_paziente"].nunique()),
        "senza_dimissione": int(f["flag_senza_dimissione"].fillna(False).sum()),
        "bianchi_uscita": int((f["triage_uscita_livello"] == 5).fillna(False).sum()),
        "valore_totale": float(f["valore_prestazioni_eur"].sum()),
        "attesa_mediana": float(np.nanpercentile(f["attesa_min"], 50)),
        "attesa_p90": float(np.nanpercentile(f["attesa_min"], 90)),
        "permanenza_mediana": float(np.nanpercentile(f["permanenza_min"], 50)),
        "permanenza_p90": float(np.nanpercentile(f["permanenza_min"], 90)),
    }
    if "cdc_classe" in f.columns:
        vc = f["cdc_classe"].value_counts()
        oss["cdc_compatibili"] = int(vc.get("Compatibile", 0))
        oss["cdc_non_classificabili"] = int(vc.get("Non classificabile", 0))
        oss["cdc_non_compatibili"] = int(vc.get("Non compatibile", 0))
    return oss


def test_valori_attesi(controllo, risultato):
    oss = _osservati(risultato)
    tol = float(controllo.get("tolleranza", 0.0))
    errori = []
    for chiave, atteso in (controllo.get("attesi") or {}).items():
        if chiave not in oss:
            errori.append(f"{chiave}: non calcolato")
            continue
        valore = oss[chiave]
        if isinstance(atteso, float) or tol:
            ok = math.isclose(valore, float(atteso), rel_tol=tol, abs_tol=0.5 if not tol else 0.0)
        else:
            ok = valore == atteso
        if not ok:
            errori.append(f"{chiave}: atteso {atteso}, ottenuto {valore}")
    assert not errori, "\n".join(errori)
