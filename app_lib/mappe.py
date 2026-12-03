"""Mappe con `st.pydeck_chart`, senza chiavi di servizi esterni (mappa di base del tema di Streamlit).

    from app_lib import mappe

    tassi = ...  # DataFrame con cod_istat (6 cifre, testo) e una colonna di valori
    strato = mappe.coropleta_comuni(tassi, valore="tasso", etichetta="Accessi per 1.000 abitanti")
    sedi = mappe.punti_sedi(dim_struttura, nome="nome")
    mappe.mappa([strato, sedi], vista=mappe.vista_comuni(tassi["cod_istat"]),
                alt="Tassi di accesso per comune: più alti nel capoluogo")
    st.caption(mappe.legenda(tassi["tasso"], formato="decimale"))

Tooltip: tutti gli strati usano le stesse due proprietà, `titolo` e `dettaglio` (vedi `TOOLTIP`). Chi
aggiunge uno strato proprio deve fornire queste due colonne (o proprietà GeoJSON).
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st

from app_lib import formati, grafici
from ptcdc import riferimenti

TOOLTIP: dict[str, Any] = {"html": "<b>{titolo}</b><br/>{dettaglio}"}
GRIGIO_SENZA_DATI: list[int] = [148, 163, 184, 50]
VISTA_ITALIA = pdk.ViewState(latitude=42.2, longitude=12.5, zoom=4.8, pitch=0)


# --------------------------------------------------------------------------------------------
# Dati di riferimento (condivisi tra gli utenti: sono pubblici)
# --------------------------------------------------------------------------------------------

@st.cache_data(show_spinner=False, max_entries=25)
def geojson_regione(cod_reg: int) -> dict:
    """Confini semplificati dei comuni di una regione (proprietà `cod_istat`), in cache."""
    return riferimenti.geojson_regione(int(cod_reg))


@st.cache_data(show_spinner=False, max_entries=1)
def comuni() -> pd.DataFrame:
    """Tabella dei comuni (cod_istat, comune, provincia, cod_reg, regione, lat, lon, popolazione, ...)."""
    return riferimenti.comuni()


def _codice(v: Any) -> str | None:
    """Codice ISTAT a 6 cifre (con gli zeri iniziali) oppure None."""
    if formati.mancante(v):
        return None
    t = str(v).strip()
    return t.zfill(6) if t.isdigit() and len(t) <= 6 else None


def _codici(valori: Iterable[Any]) -> list[str]:
    return [c for c in (_codice(v) for v in valori) if c is not None]


def regioni_dei_comuni(codici: Iterable[Any]) -> list[int]:
    """Codici delle regioni che contengono i comuni indicati (codici ISTAT a 6 cifre)."""
    tab = comuni()
    sel = tab[tab["cod_istat"].isin(_codici(codici))]
    return sorted(int(r) for r in sel["cod_reg"].dropna().unique())


# --------------------------------------------------------------------------------------------
# Colori
# --------------------------------------------------------------------------------------------

def _rgb(colore: str, alfa: int = 210) -> list[int]:
    h = colore.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return [int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alfa]


def classi(valori: Sequence[Any] | pd.Series, scala: str = "quantili", n: int = 7) -> list[float]:
    """Limiti delle classi di colore (n+1 valori crescenti) per `scala` "quantili" o "lineare"."""
    v = pd.to_numeric(pd.Series(list(valori)), errors="coerce").to_numpy(dtype="float64")
    v = v[np.isfinite(v)]
    if v.size == 0:
        return [0.0, 1.0]
    if scala == "lineare":
        limiti = np.linspace(v.min(), v.max(), n + 1)
    elif scala == "quantili":
        limiti = np.quantile(v, np.linspace(0, 1, n + 1))
    else:
        raise ValueError("scala deve essere 'quantili' o 'lineare'")
    limiti = np.unique(limiti)
    if limiti.size == 1:
        limiti = np.array([limiti[0], limiti[0] + 1.0])
    return [float(x) for x in limiti]


def _colori_classi(n_classi: int) -> list[str]:
    tavolozza = grafici.palette("sequenziale")
    if n_classi <= 1:
        return [tavolozza[-1]]
    # si salta il colore più chiaro (quasi bianco) per restare visibili sulla mappa di base
    pos = np.linspace(1, len(tavolozza) - 1, n_classi)
    return [tavolozza[int(round(p))] for p in pos]


def colore_valore(v: Any, limiti: Sequence[float], alfa: int = 210,
                  colori: Sequence[str] | None = None) -> list[int]:
    """Colore RGBA del valore secondo i limiti delle classi (grigio trasparente se manca).

    `colori`: un colore per classe (predefinito: palette sequenziale del tema).
    """
    if formati.mancante(v):
        return list(GRIGIO_SENZA_DATI)
    colori = list(colori) if colori else _colori_classi(len(limiti) - 1)
    i = int(np.searchsorted(np.asarray(limiti[1:-1]), float(v), side="right"))
    return _rgb(colori[min(i, len(colori) - 1)], alfa)


def legenda(valori: Sequence[Any] | pd.Series, scala: str = "quantili", formato: grafici.Formato = None,
            n: int = 7) -> str:
    """Frase che spiega i colori della coropleta, da mettere in `st.caption` sotto la mappa."""
    fmt = formati.formattatore(formato)
    limiti = classi(valori, scala, n)
    tipo = "quantili (classi con lo stesso numero di comuni)" if scala == "quantili" else "intervalli uguali"
    intervalli = " · ".join(f"{fmt(a)}–{fmt(b)}" for a, b in zip(limiti[:-1], limiti[1:], strict=True))
    return (f"Colore più chiaro = valore più basso, più scuro = valore più alto ({tipo}): {intervalli}. "
            "In grigio i comuni senza dati.")


# --------------------------------------------------------------------------------------------
# Strati
# --------------------------------------------------------------------------------------------

def coropleta_comuni(df: pd.DataFrame, valore: str = "valore", regioni: Sequence[int] | None = None,
                     etichetta: str = "Valore", scala: str = "quantili", formato: grafici.Formato = None,
                     codice: str = "cod_istat", solo_con_valore: bool = False, n_classi: int = 7,
                     id: str = "coropleta", opacita: int = 200) -> pdk.Layer:
    """Strato GeoJSON dei comuni colorati secondo `valore` (palette sequenziale del tema).

    - `df`: una riga per comune, colonna `codice` (ISTAT a 6 cifre, testo) e colonna `valore`;
    - `regioni`: codici delle regioni da disegnare (predefinito: quelle dei comuni di `df`);
    - `etichetta`: nome del valore nel tooltip; `formato`: formato del numero (vedi `formati.FORMATI`);
    - `scala`: "quantili" o "lineare" (vedi `classi` e `legenda`);
    - `solo_con_valore`: disegna solo i comuni presenti in `df` (altrimenti tutti, in grigio quelli senza dati).
    """
    fmt = formati.formattatore(formato)
    valori: dict[str, float] = {}
    for c, v in zip(df[codice].tolist(), pd.to_numeric(df[valore], errors="coerce").tolist(), strict=True):
        cod = _codice(c)
        if cod is not None and not formati.mancante(v):
            valori[cod] = float(v)
    limiti = classi(list(valori.values()), scala, n_classi)
    colori = _colori_classi(len(limiti) - 1)
    regioni = list(regioni) if regioni else regioni_dei_comuni(valori)
    nomi = comuni().set_index("cod_istat")["comune"]
    features = []
    for reg in regioni:
        for feat in geojson_regione(int(reg)).get("features", []):
            c = str(feat.get("properties", {}).get("cod_istat", ""))
            v = valori.get(c)
            if solo_con_valore and v is None:
                continue
            nome = str(nomi.get(c, c))
            testo = fmt(v) if v is not None else "nessun dato"
            features.append({
                "type": "Feature", "geometry": feat["geometry"],
                "properties": {"cod_istat": c, "titolo": nome, "dettaglio": f"{etichetta}: {testo}",
                               "colore": colore_valore(v, limiti, opacita, colori)},
            })
    return pdk.Layer(
        "GeoJsonLayer", data={"type": "FeatureCollection", "features": features}, id=id, pickable=True,
        stroked=True, filled=True, get_fill_color="properties.colore", get_line_color=[255, 255, 255, 140],
        line_width_min_pixels=0.5, auto_highlight=True,
    )


def punti_sedi(df: pd.DataFrame, lat: str = "lat", lon: str = "lon", nome: str = "nome",
               dettaglio: str | None = None, colore: str | Sequence[int] | None = None, raggio_m: float = 1500,
               id: str = "sedi") -> pdk.Layer:
    """Strato di punti (es. sedi delle strutture o delle CdC) con nome e dettaglio nel tooltip.

    `dettaglio`: colonna con il testo della seconda riga del tooltip (es. "Hub · 12.345 abitanti").
    `colore`: "#RRGGBB" o [r, g, b, a]; predefinito il primo colore della palette del tema.
    """
    ok = df[lat].notna() & df[lon].notna()
    dati = pd.DataFrame({
        "lat": pd.to_numeric(df.loc[ok, lat], errors="coerce").astype("float64"),
        "lon": pd.to_numeric(df.loc[ok, lon], errors="coerce").astype("float64"),
        "titolo": df.loc[ok, nome].astype(str),
        "dettaglio": df.loc[ok, dettaglio].astype(str) if dettaglio else "",
    }).dropna(subset=["lat", "lon"])
    if colore is None:
        rgba = _rgb(grafici.palette("categorica")[0], 230)
    elif isinstance(colore, str):
        rgba = _rgb(colore, 230)
    else:
        rgba = list(colore)
    return pdk.Layer(
        "ScatterplotLayer", data=dati, id=id, pickable=True, get_position="[lon, lat]", get_fill_color=rgba,
        get_line_color=[255, 255, 255, 255], stroked=True, line_width_min_pixels=1.5,
        get_radius=raggio_m, radius_min_pixels=5, radius_max_pixels=18,
    )


# --------------------------------------------------------------------------------------------
# Vista e disegno
# --------------------------------------------------------------------------------------------

def vista(lat: Sequence[float], lon: Sequence[float], pitch: float = 0) -> pdk.ViewState:
    """Vista che inquadra i punti indicati (centro e zoom calcolati dall'ingombro)."""
    la = np.asarray(pd.to_numeric(pd.Series(list(lat)), errors="coerce"), dtype="float64")
    lo = np.asarray(pd.to_numeric(pd.Series(list(lon)), errors="coerce"), dtype="float64")
    ok = np.isfinite(la) & np.isfinite(lo)
    if not ok.any():
        return VISTA_ITALIA
    la, lo = la[ok], lo[ok]
    ampiezza = max(float(lo.max() - lo.min()), float(la.max() - la.min()) * 1.6, 0.05)
    zoom = float(np.clip(math.log2(360.0 / ampiezza) - 1.3, 4.5, 12))
    return pdk.ViewState(latitude=float((la.min() + la.max()) / 2), longitude=float((lo.min() + lo.max()) / 2),
                         zoom=zoom, pitch=pitch)


def vista_comuni(codici: Iterable[Any]) -> pdk.ViewState:
    """Vista che inquadra i comuni indicati (codici ISTAT), usando le loro coordinate."""
    tab = comuni()
    sel = tab[tab["cod_istat"].isin(_codici(codici))]
    return vista(sel["lat"].tolist(), sel["lon"].tolist())


def mappa(layers: Sequence[pdk.Layer], vista: pdk.ViewState | None = None, *, alt: str, height: int = 520,
          key: str | None = None) -> None:
    """Disegna gli strati con la mappa di base del tema (nessun token esterno). `alt` è obbligatorio."""
    if not alt or not str(alt).strip():
        raise ValueError("Ogni mappa ha bisogno di una descrizione `alt`.")
    deck = pdk.Deck(layers=list(layers), initial_view_state=vista or VISTA_ITALIA, map_style=None,
                    tooltip=TOOLTIP)
    st.pydeck_chart(deck, alt=str(alt), height=height, key=key)
