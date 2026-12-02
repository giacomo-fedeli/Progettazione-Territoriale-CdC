"""Accesso ai dati di riferimento pubblici inclusi nel pacchetto.

- `comuni()`: 7.896 comuni italiani (confini ISTAT 1/1/2026) con popolazione per età e sesso
  (ISTAT POSAS, anno indicato nella colonna `anno_popolazione`), coordinate di un punto interno, superficie.
- `codici_storici()`: codici ISTAT non più in uso collegati al codice attuale (cambi di codice e fusioni).
- `geojson_regione(cod_reg)`: confini semplificati dei comuni di una regione (proprietà `cod_istat`).
- `popolazione_standard()`: popolazione standard europea 2013 nelle fasce quinquennali di `comuni()`.
- `regole_icd9_cdc()`: regole per prefisso ICD-9-CM usate dal criterio diagnostico CdC.

Fonte dei dati ISTAT: licenza CC BY 4.0. Le funzioni restituiscono copie: si possono modificare.
"""
from __future__ import annotations

import gzip
import json
from functools import lru_cache
from importlib import resources

import pandas as pd

_PKG = "ptcdc.reference"

# Popolazione standard europea 2013 (Eurostat), pesi per 100.000, raggruppata come le colonne pop_* di comuni().
ESP2013: dict[str, int] = {
    "pop_00_04": 5000, "pop_05_09": 5500, "pop_10_14": 5500, "pop_15_19": 5500, "pop_20_24": 6000,
    "pop_25_29": 6000, "pop_30_34": 6500, "pop_35_39": 7000, "pop_40_44": 7000, "pop_45_49": 7000,
    "pop_50_54": 7000, "pop_55_59": 6500, "pop_60_64": 6000, "pop_65_69": 5500, "pop_70_74": 5000,
    "pop_75_79": 4000, "pop_80_84": 2500, "pop_85_plus": 2500,
}
FASCE_POP: tuple[str, ...] = tuple(ESP2013)


def _file(nome: str):
    return resources.files(_PKG).joinpath(nome)


@lru_cache(maxsize=1)
def _comuni() -> pd.DataFrame:
    with _file("comuni.csv.gz").open("rb") as f:
        df = pd.read_csv(f, compression="gzip", dtype={"cod_istat": "string", "cod_prov": "string",
                                                       "sigla_prov": "string", "comune": "string",
                                                       "comune_alt": "string", "provincia": "string",
                                                       "regione": "string"}, keep_default_na=False,
                         na_values=[""])
    for c in [c for c in df.columns if c.startswith("pop_")]:
        df[c] = df[c].astype("Int64")
    df["cod_reg"] = df["cod_reg"].astype("Int64")
    return df


def comuni() -> pd.DataFrame:
    """Tabella dei comuni attuali (una riga per comune)."""
    return _comuni().copy()


@lru_cache(maxsize=1)
def _storici() -> pd.DataFrame:
    with _file("comuni_codici_storici.csv").open("rb") as f:
        return pd.read_csv(f, dtype="string")


def codici_storici() -> pd.DataFrame:
    """Colonne: cod_istat_storico, cod_istat (attuale), tipo ("cambio codice" o "fusione")."""
    return _storici().copy()


def regioni_disponibili() -> list[int]:
    return sorted(int(x) for x in _comuni()["cod_reg"].dropna().unique())


@lru_cache(maxsize=32)
def _geojson(cod_reg: int) -> str:
    with _file(f"geo/comuni_reg_{int(cod_reg):02d}.geojson.gz").open("rb") as f:
        return gzip.decompress(f.read()).decode("utf-8")


def geojson_regione(cod_reg: int) -> dict:
    """GeoJSON (FeatureCollection) dei comuni della regione, proprietà `cod_istat`."""
    return json.loads(_geojson(int(cod_reg)))


def popolazione_standard(nome: str = "esp2013") -> pd.Series:
    """Pesi della popolazione standard, indicizzati come le colonne pop_* di `comuni()`."""
    if nome.lower() != "esp2013":
        raise ValueError(f"Popolazione standard non disponibile: {nome}")
    return pd.Series(ESP2013, dtype="float64")


@lru_cache(maxsize=1)
def _regole() -> pd.DataFrame:
    with _file("cdc_regole_icd9.csv").open("rb") as f:
        df = pd.read_csv(f, dtype="string")
    df["compatibile"] = df["compatibile"].str.lower().map({"vero": True, "falso": False}).astype("boolean")
    return df


def regole_icd9_cdc() -> pd.DataFrame:
    """Colonne: prefisso (ICD-9-CM senza punto), compatibile (boolean), motivo."""
    return _regole().copy()
