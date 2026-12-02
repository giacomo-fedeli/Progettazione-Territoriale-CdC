"""Orchestrazione: dalla tabella grezza al Risultato completo.

Passi di `esegui()`:
1. parametri (`config.carica_parametri`);
2. mappatura delle colonne (proposta automatica se non è data);
3. rapporto di compatibilità: si ferma con un errore chiaro se la tabella non è compatibile;
4. standardizzazione nella fact del contratto (`transform.standardizza`);
5. dimensioni del modello a stella (`dims.costruisci_dimensioni`);
6. classificazione CdC con il preset scelto, se il modulo "cdc_domanda" è disponibile.

Struttura dati condivisa `Risultato` (non cambiarne i nomi).
"""
from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from .mapping import Mappatura
from .transform import Passo
from .validate import Rapporto

MODULO_CDC = "cdc_domanda"
NON_DISPONIBILE = "non disponibile"
NON_COMPATIBILE = "non compatibile"


@dataclass
class Risultato:
    fact: pd.DataFrame
    dimensioni: dict[str, pd.DataFrame]
    rapporto: Rapporto
    passi: list[Passo] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    parametri: dict = field(default_factory=dict)
    mappatura: Mappatura = field(default_factory=Mappatura)
    preset_cdc: str | None = None


class TabellaNonCompatibile(ValueError):
    """La tabella non si può elaborare (per esempio manca la data e ora di arrivo). Contiene il rapporto."""

    def __init__(self, messaggio: str, rapporto: Rapporto | None = None):
        super().__init__(messaggio)
        self.rapporto = rapporto


def _come_mappatura(mappatura: Mappatura | Mapping | str | Path) -> Mappatura:
    if isinstance(mappatura, Mappatura):
        return mappatura
    if isinstance(mappatura, Mapping):
        return Mappatura.from_dict(dict(mappatura))
    if isinstance(mappatura, (str, Path)):
        return Mappatura.carica(mappatura)
    raise TypeError("La mappatura deve essere un oggetto Mappatura, un dizionario o il percorso di un file.")


def _stato_modulo(rapporto: Rapporto, nome: str) -> str | None:
    for m in getattr(rapporto, "moduli", None) or []:
        if getattr(m, "modulo", None) == nome:
            return getattr(m, "stato", None)
    return None


def messaggio_non_compatibile(rapporto: Rapporto) -> str:
    """Frase breve che spiega perché la tabella non è compatibile (solo nomi di campi e conteggi)."""
    problemi = []
    for c in getattr(rapporto, "campi", None) or []:
        if getattr(c, "livello", None) == "obbligatorio" and getattr(c, "stato", None) in ("errore", "assente"):
            dettaglio = f"campo «{c.campo}»: {c.stato}"
            if c.colonna:
                dettaglio += f" (colonna «{c.colonna}»)"
            if c.note:
                dettaglio += " - " + "; ".join(str(n) for n in c.note[:2])
            problemi.append(dettaglio)
    testo = (f"La tabella non è compatibile (punteggio {getattr(rapporto, 'punteggio', 0)}/100): "
             "serve almeno la data e ora di arrivo leggibile.")
    if problemi:
        testo += " Problemi: " + " · ".join(problemi) + "."
    return testo + " Controllare la mappatura delle colonne e il formato delle date."


def _riassunto_cdc(fact: pd.DataFrame) -> dict:
    info = dict(fact.attrs.get("cdc") or {})
    info.pop("definizione", None)
    if "cdc_classe" in fact.columns:
        conteggi = fact["cdc_classe"].value_counts(dropna=False)
        info["classi"] = {("vuoto" if pd.isna(k) else str(k)): int(v) for k, v in conteggi.items()}
    return info


def _tabella_facoltativa(tabella: pd.DataFrame | str | Path | None) -> pd.DataFrame | None:
    """Tabella dell'utente già letta, oppure il percorso di un file da leggere con `io.leggi_tabella`."""
    if tabella is None or isinstance(tabella, pd.DataFrame):
        return tabella
    from . import io as pio

    return pio.leggi_tabella(str(tabella), nome_file=Path(tabella).name)


def _separa_codebook(parametri: Mapping | str | Path | None) -> tuple[Mapping | str | Path | None, Any]:
    """Toglie dai parametri il codebook delle diagnosi (una tabella, non un parametro del registro)."""
    if isinstance(parametri, Mapping) and "diagnosi_codebook" in parametri:
        resto = dict(parametri)
        return resto, resto.pop("diagnosi_codebook")
    return parametri, None


def esegui(df_grezzo: pd.DataFrame, mappatura: Mappatura | Mapping | str | Path | None = None,
           parametri: Mapping | str | Path | None = None, preset_cdc: str | None = "originale",
           segreto: bytes | None = None, strutture: pd.DataFrame | str | Path | None = None) -> Risultato:
    """Esegue tutti i passi e restituisce il Risultato (fact, dimensioni, rapporto, passi, meta).

    - `mappatura`: oggetto, dizionario o file YAML/JSON; se manca viene proposta in automatico;
    - `parametri`: sovrascritture del registro (dizionario, testo YAML o file); la chiave facoltativa
      `diagnosi_codebook` (tabella codice, descrizione) dà le descrizioni di dim_diagnosi;
    - `preset_cdc`: nome (o definizione) del preset CdC; None = nessuna classificazione;
    - `segreto`: chiave per pseudonimizzare gli identificativi dei pazienti (non finisce nei risultati);
    - `strutture`: tabella facoltativa delle strutture (codice_struttura, nome, comune_sede, tipo),
      già letta oppure come percorso di file.

    Solleva `TabellaNonCompatibile` (un ValueError) se il rapporto dice "non compatibile".
    `meta["durata_secondi"]` contiene la durata di ogni passo.
    """
    from . import cdc, config, dims, mapping, transform, validate

    durate: dict[str, float] = {}
    inizio_totale = time.perf_counter()

    def misura(nome: str, t0: float) -> None:
        durate[nome] = round(time.perf_counter() - t0, 4)

    t0 = time.perf_counter()
    parametri, codebook = _separa_codebook(parametri)
    codebook = _tabella_facoltativa(codebook)
    strutture = _tabella_facoltativa(strutture)
    par = config.carica_parametri(parametri)
    misura("parametri", t0)

    t0 = time.perf_counter()
    automatica = mappatura is None
    suggerimenti: list = []
    if automatica:
        mappatura, suggerimenti = mapping.proponi_mappatura(df_grezzo)
    else:
        mappatura = _come_mappatura(mappatura)
    misura("mappatura", t0)

    t0 = time.perf_counter()
    rapporto = validate.rapporto_compatibilita(df_grezzo, mappatura)
    misura("compatibilita", t0)
    if rapporto.verdetto == NON_COMPATIBILE:
        raise TabellaNonCompatibile(messaggio_non_compatibile(rapporto), rapporto)

    t0 = time.perf_counter()
    fact, passi, meta_transform = transform.standardizza(df_grezzo, mappatura, par, segreto)
    passi = list(passi)
    misura("standardizzazione", t0)

    t0 = time.perf_counter()
    meta_transform = dict(meta_transform or {})
    varianti = {**(mappatura.varianti or {}), **(meta_transform.get("varianti") or {})}
    dimensioni = dims.costruisci_dimensioni(fact, par, strutture, varianti=varianti, preset_cdc=preset_cdc,
                                            diagnosi_codebook=codebook)
    misura("dimensioni", t0)
    passi.append(Passo("dimensioni", f"Costruite {len(dimensioni)} dimensioni del modello a stella", 0))

    stato_cdc = _stato_modulo(rapporto, MODULO_CDC)
    preset_usato: str | None = None
    meta_cdc: dict = {}
    if preset_cdc is not None and stato_cdc != NON_DISPONIBILE:
        t0 = time.perf_counter()
        fact = cdc.classifica(fact, preset_cdc, par)
        misura("cdc", t0)
        meta_cdc = _riassunto_cdc(fact)
        preset_usato = str(meta_cdc.get("preset") or preset_cdc)
        passi.append(Passo("cdc", f"Classificazione CdC con il preset «{preset_usato}»", int(len(fact))))
    elif preset_cdc is not None:
        meta_cdc = {"saltato": "Il modulo della domanda CdC non è disponibile con questa tabella."}

    durate["totale"] = round(time.perf_counter() - inizio_totale, 4)
    meta: dict[str, Any] = dict(meta_transform)
    meta.update({
        "righe": int(len(fact)),
        "mappatura_automatica": automatica,
        "campi_da_confermare": sorted({s.campo for s in suggerimenti
                                       if getattr(s, "colonna", None) and getattr(s, "fiducia", 1.0) < 0.6}),
        "moduli": {m.modulo: m.stato for m in (rapporto.moduli or [])},
        "pseudonimizzato": bool(segreto) and bool(config.valore(par, "generale.pseudonimizza_pazienti", False)),
        "dimensioni": {n: int(len(d)) for n, d in dimensioni.items()},
        "preset_cdc": preset_usato,
        "durata_secondi": durate,
    })
    if meta_cdc:
        meta["cdc"] = meta_cdc
    return Risultato(fact=fact, dimensioni=dimensioni, rapporto=rapporto, passi=passi, meta=meta,
                     parametri=par, mappatura=mappatura, preset_cdc=preset_usato)
