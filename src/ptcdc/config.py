"""Registro dei parametri (`config/parametri.yaml`).

Un parametro si scrive come valore semplice oppure come
`{valore: ..., min: ..., max: ..., unita: ..., stato: ..., fonte: ..., nota: ...}`.

- `carica_parametri()` restituisce solo i valori (dizionario annidato), con le sovrascritture dell'utente.
- `registro()` restituisce anche i metadati, una riga per parametro.
- `valore(parametri, "rete.fattore_strada")` legge un valore con il percorso puntato.
- `salva_parametri()` scrive i parametri in YAML.
"""
from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

_PKG = "ptcdc"
FILE_PARAMETRI = ("config", "parametri.yaml")
CHIAVE_VALORE = "valore"
METADATI: tuple[str, ...] = ("min", "max", "unita", "stato", "fonte", "nota")
COLONNE_REGISTRO: tuple[str, ...] = ("percorso", CHIAVE_VALORE, *METADATI)
_ESCLUSI_REGISTRO = frozenset({"versione"})


def file_predefinito():
    """Percorso (risorsa del pacchetto) del file dei parametri predefiniti."""
    risorsa = resources.files(_PKG)
    for parte in FILE_PARAMETRI:
        risorsa = risorsa.joinpath(parte)
    return risorsa


@lru_cache(maxsize=1)
def _predefiniti() -> dict:
    with file_predefinito().open("rb") as f:
        dati = yaml.safe_load(f) or {}
    if not isinstance(dati, dict):
        raise ValueError("Il file dei parametri predefiniti non contiene un dizionario")
    return dati


def _e_parametro(nodo: Any) -> bool:
    return isinstance(nodo, Mapping) and CHIAVE_VALORE in nodo


def _espandi_punti(d: Mapping) -> dict:
    """{"rete.fattore_strada": 1.5} -> {"rete": {"fattore_strada": 1.5}} (a ogni livello)."""
    out: dict = {}
    for k, v in d.items():
        v = _espandi_punti(v) if isinstance(v, Mapping) else v
        parti = str(k).split(".") if isinstance(k, str) and "." in k else [k]
        nodo = out
        for p in parti[:-1]:
            if not isinstance(nodo.get(p), dict):
                nodo[p] = {}
            nodo = nodo[p]
        ultimo = parti[-1]
        if isinstance(v, dict) and isinstance(nodo.get(ultimo), dict):
            nodo[ultimo] = _unisci(nodo[ultimo], v)
        else:
            nodo[ultimo] = v
    return out


def _leggi_testo_o_file(sorgente: str | Path) -> Any:
    if isinstance(sorgente, Path):
        return yaml.safe_load(sorgente.read_text(encoding="utf-8"))
    testo = sorgente
    if "\n" not in testo and len(testo) < 1024:
        try:
            percorso = Path(testo)
            esiste = percorso.is_file()
        except (OSError, ValueError):
            esiste = False
        if esiste:
            return yaml.safe_load(percorso.read_text(encoding="utf-8"))
        if testo.lower().endswith((".yaml", ".yml", ".json")):
            raise FileNotFoundError(f"File dei parametri non trovato: {testo}")
    return yaml.safe_load(testo)


def _leggi(sovrascritture: Mapping | str | Path | None) -> dict:
    if sovrascritture is None:
        return {}
    if isinstance(sovrascritture, Mapping):
        dati: Any = copy.deepcopy(dict(sovrascritture))
    elif isinstance(sovrascritture, (str, Path)):
        dati = _leggi_testo_o_file(sovrascritture)
    else:
        raise TypeError("Le sovrascritture devono essere un dizionario, un testo YAML o un percorso di file")
    if dati is None:
        return {}
    if not isinstance(dati, Mapping):
        raise ValueError("Le sovrascritture dei parametri devono essere un dizionario (chiave: valore)")
    return _espandi_punti(dati)


def _unisci(base: Any, nuovo: Any) -> Any:
    """Unione profonda: i dizionari si uniscono, liste e valori semplici si sostituiscono.

    Se nella base c'è `{valore: ..., metadati}` e arriva un valore semplice, si cambia solo il valore
    e i metadati restano.
    """
    if _e_parametro(base):
        risultato = dict(base)
        solo_metadati = isinstance(nuovo, Mapping) and nuovo and {str(k) for k in nuovo} <= set(METADATI)
        if _e_parametro(nuovo) or solo_metadati:
            risultato.update(copy.deepcopy(dict(nuovo)))
        elif isinstance(nuovo, Mapping) and isinstance(base[CHIAVE_VALORE], Mapping):
            risultato[CHIAVE_VALORE] = _unisci(base[CHIAVE_VALORE], nuovo)
        else:
            risultato[CHIAVE_VALORE] = copy.deepcopy(nuovo)
        return risultato
    if isinstance(base, Mapping) and isinstance(nuovo, Mapping) and not _e_parametro(nuovo):
        risultato = dict(base)
        for k, v in nuovo.items():
            chiave = _chiave_esistente(risultato, k)
            risultato[chiave] = _unisci(risultato[chiave], v) if chiave in risultato else copy.deepcopy(v)
        return risultato
    return copy.deepcopy(nuovo)


def _chiave_esistente(d: Mapping, chiave: Any) -> Any:
    """La chiave come è scritta nel dizionario (anche "2" per 2 e viceversa)."""
    if chiave in d:
        return chiave
    testo = str(chiave)
    for k in d:
        if str(k) == testo:
            return k
    return chiave


def _riduci(nodo: Any) -> Any:
    if _e_parametro(nodo):
        return _riduci(nodo[CHIAVE_VALORE])
    if isinstance(nodo, Mapping):
        return {k: _riduci(v) for k, v in nodo.items()}
    if isinstance(nodo, list):
        return [_riduci(x) for x in nodo]
    return nodo


def _completi(sovrascritture: Mapping | str | Path | None) -> dict:
    base = copy.deepcopy(_predefiniti())
    over = _leggi(sovrascritture)
    return _unisci(base, over) if over else base


def carica_parametri(sovrascritture: Mapping | str | Path | None = None) -> dict:
    """Parametri predefiniti uniti alle sovrascritture (dizionario, testo YAML o percorso di file).

    Le sovrascritture possono usare chiavi puntate ("rete.fattore_strada": 1.5).
    Restituisce solo i valori: ogni `{valore: ...}` diventa il suo valore.
    """
    return _riduci(_completi(sovrascritture))


def _righe_registro(nodo: Any, percorso: list[str], righe: list[dict]) -> None:
    if _e_parametro(nodo):
        riga = {"percorso": ".".join(percorso), CHIAVE_VALORE: _riduci(nodo[CHIAVE_VALORE])}
        for m in METADATI:
            riga[m] = nodo.get(m)
        righe.append(riga)
        return
    if isinstance(nodo, Mapping) and nodo:
        for k, v in nodo.items():
            if not percorso and str(k) in _ESCLUSI_REGISTRO:
                continue
            _righe_registro(v, [*percorso, str(k)], righe)
        return
    righe.append({"percorso": ".".join(percorso), CHIAVE_VALORE: _riduci(nodo), **dict.fromkeys(METADATI)})


def registro(sovrascritture: Mapping | str | Path | None = None) -> pd.DataFrame:
    """Una riga per parametro: percorso, valore, min, max, unita, stato, fonte, nota."""
    righe: list[dict] = []
    _righe_registro(_completi(sovrascritture), [], righe)
    df = pd.DataFrame(righe, columns=list(COLONNE_REGISTRO))
    df[CHIAVE_VALORE] = df[CHIAVE_VALORE].astype(object)
    for c in ("min", "max"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    for c in ("percorso", "unita", "stato", "fonte", "nota"):
        df[c] = df[c].astype(object).where(df[c].notna(), None).astype("string")
    return df


def valore(parametri: Mapping | None, percorso: str, predefinito: Any = None) -> Any:
    """Valore al percorso puntato (es. "rete.fattore_strada"); `predefinito` se manca.

    Accetta sia i parametri già ridotti sia quelli con i metadati (`{valore: ...}`).
    """
    nodo: Any = parametri if parametri is not None else {}
    for parte in percorso.split("."):
        if _e_parametro(nodo):
            nodo = nodo[CHIAVE_VALORE]
        if isinstance(nodo, Mapping):
            chiave = _chiave_esistente(nodo, parte)
            if chiave not in nodo:
                try:
                    chiave = int(parte)
                except ValueError:
                    return predefinito
                if chiave not in nodo:
                    return predefinito
            nodo = nodo[chiave]
        elif isinstance(nodo, list):
            try:
                nodo = nodo[int(parte)]
            except (ValueError, IndexError):
                return predefinito
        else:
            return predefinito
    nodo = _riduci(nodo)
    return predefinito if nodo is None else nodo


def _semplice(x: Any) -> Any:
    """Valori pronti per YAML: tuple come liste, numeri numpy come numeri Python."""
    if isinstance(x, Mapping):
        return {(_semplice(k) if not isinstance(k, str) else k): _semplice(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [_semplice(v) for v in x]
    if isinstance(x, np.generic):
        return x.item()
    if isinstance(x, Path):
        return str(x)
    if x is pd.NA:
        return None
    return x


def salva_parametri(parametri: Mapping, path: str | Path) -> Path:
    """Scrive i parametri in YAML (o JSON se il file finisce con .json). Restituisce il percorso."""
    p = Path(path)
    if p.parent and not p.parent.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
    dati = _semplice(parametri)
    if p.suffix.lower() == ".json":
        p.write_text(json.dumps(dati, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        p.write_text(yaml.safe_dump(dati, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return p
