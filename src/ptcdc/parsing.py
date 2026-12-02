"""Conversioni vettoriali condivise: testo, date, ore e numeri.

Le funzioni accettano colonne "sporche" come arrivano dai file degli utenti:

- date e ore come oggetti `datetime`, `date`, `time`, `pandas.Timestamp`;
- testi ISO (`2025-03-14 09:42:00`, `2025-03-14T09:42`), italiani (`14/03/2025 09:42`),
  con il nome del mese (`14 marzo 2025`, anche con il giorno della settimana davanti);
- numeri seriali di Excel (`44634.40`), `aaaammgg` (`20250314`);
- ore `HH:MM[:SS]`, frazioni di giorno di Excel, numeri `930` / `0930` solo se non ambigui;
- numeri `1.234,56`, `1234.56`, `€ 12,50`.

Tutto è vettoriale: si lavora sui valori distinti della colonna e poi si riporta il risultato
su tutte le righe, quindi le funzioni restano veloci anche con milioni di righe.
Le date-ora escono come `datetime64[us]`, le ore come `timedelta64[us]`, i numeri come `float64`.
"""
from __future__ import annotations

import datetime as _dt
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd

DT = "datetime64[us]"
TD = "timedelta64[us]"

# Tipi logici (gli stessi nomi di schema.py)
TIPO_DATA_ORA = "data_ora"
TIPO_DATA = "data"
TIPO_ORA = "ora"
TIPO_NUMERO = "numero"
TIPO_INTERO = "intero"
TIPO_CODICE = "codice"
TIPO_ID = "identificativo"
TIPI = (TIPO_DATA_ORA, TIPO_DATA, TIPO_ORA, TIPO_NUMERO, TIPO_INTERO, TIPO_CODICE, TIPO_ID)

_ORIGINE_EXCEL = np.datetime64("1899-12-30T00:00:00", "us")
_NAT = np.datetime64("NaT", "us")
_SERIALE_MAX = 2958465.0          # 31/12/9999 in Excel
_US_GIORNO = 86_400_000_000
_US_SECONDO = 1_000_000

_MESI = {
    "GEN": 1, "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAG": 5, "MAY": 5, "GIU": 6, "JUN": 6,
    "LUG": 7, "JUL": 7, "AGO": 8, "AUG": 8, "SET": 9, "SEP": 9, "OTT": 10, "OCT": 10,
    "NOV": 11, "DIC": 12, "DEC": 12,
}

# Espressioni regolari (scritte per testi già in maiuscolo e senza spazi esterni)
_RE_SOLO_NUMERO = r"^\d+(?:[.,]\d+)?$"
_RE_ISO = r"^\d{4}-\d{1,2}-\d{1,2}(?:$|[ T])"
_RE_ANNO_PRIMA = r"^(\d{4})[/.](\d{1,2})[/.](\d{1,2})"
_RE_GG_MM_AAAA = r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})($|[ T,])"
_RE_PRIMO_GIORNO = r"^(?:1[3-9]|2\d|3[01])[-/.]\d{1,2}[-/.]\d{2,4}"
_RE_SECONDO_GIORNO = r"^\d{1,2}[-/.](?:1[3-9]|2\d|3[01])[-/.]\d{2,4}"
_RE_FUSO = r"(\d)\s*(?:Z|UTC|GMT|[+-]\d{2}:?\d{2})$"
_RE_ORA_FRAZIONE_VIRGOLA = r"(:\d{2}),(\d+)$"
# Forma generale (percorso lento, solo per i testi rimasti): data con anno a 2 o 4 cifre o mese in lettere,
# ora facoltativa con ":" oppure "."
_RE_ORA_PARTE = r"(?:[ T,]+(\d{1,2})[:.](\d{2})(?:[:.](\d{2})(?:[.,](\d{1,6}))?)?\s*(AM|PM|A\.M\.|P\.M\.)?)?"
_RE_DATA_NUMERI = r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2}|\d{4})" + _RE_ORA_PARTE + r"$"
_RE_DATA_MESE = (r"^(?:[^\d\s,]+,?\s+)?(\d{1,2})\s*[-/ .]?\s*([^\d\s.,/-]{3,})\.?\s*[-/ .]?\s*(\d{2}|\d{4})"
                 + _RE_ORA_PARTE + r"$")
_RE_ORA = r"^(\d{1,2})[:.H](\d{2})(?:[:.](\d{2})(?:[.,](\d{1,6}))?)?\s*(AM|PM|A\.M\.|P\.M\.)?$"
_RE_PREFISSO_DATA = r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}[ T]+"


# --------------------------------------------------------------------------------------------
# Strumenti di base
# --------------------------------------------------------------------------------------------

def _serie(valori: Any) -> pd.Series:
    if isinstance(valori, pd.Series):
        return valori
    if isinstance(valori, pd.Index):
        return pd.Series(valori, index=pd.RangeIndex(len(valori)))
    if isinstance(valori, np.ndarray):
        return pd.Series(valori)
    return pd.Series(list(valori), dtype=object)


_RIGHE_PROVA_UNICI = 20_000      # righe iniziali usate per capire se una colonna ha quasi solo valori distinti


def _per_unici(s: pd.Series) -> tuple[np.ndarray, pd.Series]:
    """Codici di riga e valori distinti (Series object, indice 0..k-1). Il codice -1 indica un vuoto.

    Se le prime righe sono quasi tutte diverse (per esempio date-ora con i secondi) il raggruppamento
    non conviene: si restituiscono tutte le righe, ognuna con il proprio codice.
    """
    n = len(s)
    if n > 2 * _RIGHE_PROVA_UNICI:
        prova = s.iloc[:_RIGHE_PROVA_UNICI]
        if prova.nunique(dropna=False) > 0.5 * len(prova):
            return np.arange(n), pd.Series(s.to_numpy(dtype=object), dtype=object)
    codici, unici = pd.factorize(s, use_na_sentinel=True)
    return codici, pd.Series(np.asarray(unici, dtype=object), dtype=object)


def _riporta(risultato: pd.Series, codici: np.ndarray, s: pd.Series, dtype: str) -> pd.Series:
    """Riporta su tutte le righe il risultato calcolato sui valori distinti (codice -1 = vuoto)."""
    if len(risultato) == 0:
        return pd.Series(pd.NA, index=s.index, name=s.name, dtype=dtype)
    arr = risultato.astype(dtype).array.take(codici, allow_fill=True)
    return pd.Series(arr, index=s.index, name=s.name)


def _testo_valore(x: Any) -> Any:
    """Un valore qualsiasi come testo; i numeri interi salvati come decimali perdono il '.0'."""
    if x is None or x is pd.NA or x is pd.NaT:
        return pd.NA
    if isinstance(x, str):
        return x
    if isinstance(x, (bool, np.bool_)):
        return str(x)
    if isinstance(x, (int, np.integer)):
        return str(int(x))
    if isinstance(x, (float, np.floating)):
        if np.isnan(x):
            return pd.NA
        return str(int(x)) if float(x).is_integer() else repr(float(x))
    if isinstance(x, Decimal):
        if x.is_nan():
            return pd.NA
        return str(int(x)) if x == x.to_integral_value() else str(x)
    return str(x)


def _testo_unici(u: pd.Series) -> pd.Series:
    """Valori come testo pulito ("string"): spazi esterni tolti, vuoti come NA."""
    if isinstance(u.dtype, pd.StringDtype):
        s = u
    elif pd.api.types.infer_dtype(u, skipna=True) in ("string", "empty"):
        s = u.astype("string")
    else:
        s = pd.Series(pd.array([_testo_valore(x) for x in u.tolist()], dtype="string"), index=u.index)
    s = s.str.strip()
    return s.mask((s == "").fillna(False).to_numpy(dtype=bool))


def a_testo(valori: Any) -> pd.Series:
    """Colonna come testo pulito ("string"): spazi esterni tolti, vuoti come NA, 12.0 -> "12".

    I codici restano testo: gli zeri iniziali presenti nel file non si perdono.
    """
    s = _serie(valori)
    if isinstance(s.dtype, pd.StringDtype):
        t = s.str.strip()
        return t.mask((t == "").fillna(False).to_numpy(dtype=bool))
    if pd.api.types.is_integer_dtype(s.dtype) or pd.api.types.is_bool_dtype(s.dtype):
        return s.astype("string")
    codici, unici = _per_unici(s)
    return _riporta(_testo_unici(unici), codici, s, "string")


def vuoti(valori: Any) -> np.ndarray:
    """Vero dove il valore manca o è un testo vuoto."""
    s = _serie(valori)
    if isinstance(s.dtype, pd.StringDtype):
        t = s.str.strip()
        return (s.isna() | (t == "")).fillna(True).to_numpy(dtype=bool)
    if s.dtype != object:
        return s.isna().to_numpy(dtype=bool)
    codici, unici = _per_unici(s)
    if len(unici) == 0:
        return np.ones(len(s), dtype=bool)
    vuoto_u = _testo_unici(unici).isna().to_numpy(dtype=bool)
    return np.where(codici < 0, True, vuoto_u[np.clip(codici, 0, None)])


def _num(valori: Any) -> pd.Series:
    """Valori -> Series float64 (NaN se non numerico), indice 0..n-1."""
    v = pd.to_numeric(pd.Series(valori).reset_index(drop=True), errors="coerce")
    return pd.Series(v.to_numpy(dtype="float64", na_value=np.nan))


def _tipo_elemento(x: Any) -> str:
    if x is None or x is pd.NA or x is pd.NaT:
        return "vuoto"
    if isinstance(x, str):
        return "testo"
    if isinstance(x, (bool, np.bool_)):
        return "altro"
    if isinstance(x, (_dt.datetime, np.datetime64, pd.Timestamp)):
        return "data_ora"
    if isinstance(x, _dt.date):
        return "data"
    if isinstance(x, _dt.time):
        return "ora"
    if isinstance(x, (_dt.timedelta, np.timedelta64, pd.Timedelta)):
        return "durata"
    if isinstance(x, (int, float, np.integer, np.floating, Decimal)):
        return "numero"
    return "altro"


def _per_tipo(u: pd.Series, gestori: dict[str, Callable[[pd.Series], np.ndarray]], vuoto: Any) -> np.ndarray:
    """Divide i valori distinti per tipo Python e applica a ogni gruppo il suo gestore."""
    tipi = np.array([_tipo_elemento(x) for x in u.tolist()], dtype=object)
    out = np.full(len(u), vuoto)
    for tipo, f in gestori.items():
        m = tipi == tipo
        if m.any():
            out[m] = f(u[m].reset_index(drop=True))
    return out


# --------------------------------------------------------------------------------------------
# Date e date-ora
# --------------------------------------------------------------------------------------------

def _us(x: pd.Series | pd.DatetimeIndex | np.ndarray) -> np.ndarray:
    """Date-ora come array numpy datetime64[us] senza fuso orario."""
    s = pd.Series(x) if not isinstance(x, pd.Series) else x
    if isinstance(s.dtype, pd.DatetimeTZDtype):
        s = s.dt.tz_localize(None)
    if not pd.api.types.is_datetime64_dtype(s.dtype):
        s = pd.to_datetime(s, errors="coerce")
        if isinstance(s.dtype, pd.DatetimeTZDtype):
            s = s.dt.tz_localize(None)
    return s.astype(DT).to_numpy(copy=True)


def _da_numeri(x: np.ndarray) -> np.ndarray:
    """Numeri -> datetime64[us]: seriali di Excel, aaaammgg[hhmm[ss]], secondi o millisecondi Unix."""
    x = np.asarray(x, dtype="float64")
    out = np.full(len(x), _NAT, dtype="datetime64[us]")
    finito = np.isfinite(x)
    intero = finito & (np.floor(x) == x)
    # seriale di Excel (l'1/3/1900 è il seriale 61; prima c'è l'errore storico del 29/2/1900)
    seriale = finito & (x >= 1) & (x <= _SERIALE_MAX)
    if seriale.any():
        us = np.round(x[seriale] * _US_GIORNO / 1000.0) * 1000.0       # arrotondato al millisecondo
        out[seriale] = _ORIGINE_EXCEL + us.astype("int64").astype("timedelta64[us]")
    # aaaammgg, aaaammgghhmm, aaaammgghhmmss
    for cifre, formato in ((8, "%Y%m%d"), (12, "%Y%m%d%H%M"), (14, "%Y%m%d%H%M%S")):
        m = intero & (x >= 1.9 * 10 ** (cifre - 1)) & (x < 2.2 * 10 ** (cifre - 1))
        if m.any():
            testo = pd.Series(x[m].astype("int64")).astype("string")
            out[m] = _us(pd.to_datetime(testo, format=formato, errors="coerce"))
    # secondi e millisecondi Unix (1979-2286)
    for minimo, massimo, unita in ((3e8, 1e10, "s"), (3e11, 1e13, "ms")):
        m = finito & (x >= minimo) & (x < massimo)
        if m.any():
            out[m] = _us(pd.to_datetime(x[m], unit=unita, errors="coerce"))
    return out


def _secolo(anno2: pd.Series) -> pd.Series:
    """Anno a due cifre -> quattro cifre: fino all'anno corrente è 20xx, dopo è 19xx."""
    perno = _dt.date.today().year % 100
    a = _num(anno2)
    return a.where(a > 99, np.where(a <= perno, 2000 + a, 1900 + a))


def _componi(anno, mese, giorno, ora=None, minuto=None, secondo=None, frazione=None, ampm=None) -> np.ndarray:
    """Componenti numeriche (Series) -> datetime64[us] (NaT se la data non esiste)."""
    def num(v, pred=0.0):
        if v is None:
            return pd.Series(np.full(len(anno), pred))
        return _num(v)

    a, me, g = num(anno, np.nan), num(mese, np.nan), num(giorno, np.nan)
    h, mi, se = num(ora).fillna(0), num(minuto).fillna(0), num(secondo).fillna(0)
    if ampm is not None:
        ap = pd.Series(ampm).reset_index(drop=True).astype("string").str.replace(".", "", regex=False)
        pm = (ap == "PM").fillna(False).to_numpy(dtype=bool)
        am = (ap == "AM").fillna(False).to_numpy(dtype=bool)
        h = pd.Series(np.where(pm & (h < 12), h + 12, np.where(am & (h == 12), 0, h)))
    valido = a.notna() & me.notna() & g.notna() & (h <= 23) & (mi <= 59) & (se <= 59)
    tab = pd.DataFrame({"year": a.where(valido, 1970), "month": me.where(valido, 1), "day": g.where(valido, 1),
                        "hour": h.where(valido, 0), "minute": mi.where(valido, 0),
                        "second": se.where(valido, 0)}).astype("float64")
    out = _us(pd.to_datetime(tab, errors="coerce"))
    out[~valido.to_numpy(dtype=bool)] = _NAT
    if frazione is not None:
        f = pd.Series(frazione).reset_index(drop=True).astype("string")
        us = _num(f.str.pad(6, side="right", fillchar="0").str[:6]).fillna(0)
        out = out + us.to_numpy(dtype="int64").astype("timedelta64[us]")
    return out


def _iso(t: pd.Series) -> np.ndarray:
    """Testi in forma ISO (aaaa-mm-gg[ hh:mm[:ss[.ffffff]]]) -> datetime64[us]."""
    if t.empty:
        return np.array([], dtype="datetime64[us]")
    t = t.str.replace(_RE_ORA_FRAZIONE_VIRGOLA, r"\1.\2", regex=True)
    try:
        r = pd.to_datetime(t, format="ISO8601", errors="coerce")
    except (ValueError, TypeError):          # fusi orari diversi: si tiene l'ora scritta
        r = pd.to_datetime(t.str.replace(_RE_FUSO, r"\1", regex=True), format="ISO8601", errors="coerce")
    return _us(r)


def _data_lenta(t: pd.Series, giorno_prima: bool) -> np.ndarray:
    """Forme meno comuni: anno a due cifre, mese in lettere, ora con il punto, AM/PM."""
    out = np.full(len(t), _NAT, dtype="datetime64[us]")
    if t.empty:
        return out
    t = t.reset_index(drop=True)
    e = t.str.extract(_RE_DATA_NUMERI)
    m = e[0].notna().to_numpy(dtype=bool)
    if m.any():
        g, me = (e[0], e[1]) if giorno_prima else (e[1], e[0])
        out[m] = _componi(_secolo(e[2])[m], me[m], g[m], e[3][m], e[4][m], e[5][m], e[6][m], e[7][m])
    resto = ~m
    if resto.any():
        e = t[resto].str.extract(_RE_DATA_MESE)
        mese = e[1].str[:3].map(_MESI)
        ok = e[0].notna() & mese.notna()
        if ok.any():
            idx = np.flatnonzero(resto)[ok.to_numpy(dtype=bool)]
            e, mese = e[ok], mese[ok]
            out[idx] = _componi(_secolo(e[2]), mese, e[0], e[3], e[4], e[5], e[6], e[7])
    return out


def _rileva_giorno_prima(t: pd.Series) -> bool:
    """Ordine giorno/mese dei testi gg/mm/aaaa: vero (giorno prima) salvo prove del contrario."""
    primo = t.str.match(_RE_PRIMO_GIORNO).fillna(False).any()
    secondo = t.str.match(_RE_SECONDO_GIORNO).fillna(False).any()
    return not (secondo and not primo)


def _da_testo(u: pd.Series, giorno_prima: bool | None) -> np.ndarray:
    """Testi distinti -> datetime64[us]."""
    t = _testo_unici(u).str.upper().reset_index(drop=True)
    out = np.full(len(t), _NAT, dtype="datetime64[us]")
    presente = t.notna().to_numpy(dtype=bool)
    if not presente.any():
        return out
    numero = t.str.match(_RE_SOLO_NUMERO).fillna(False).to_numpy(dtype=bool)
    if numero.any():
        out[numero] = _da_numeri(pd.to_numeric(t[numero].str.replace(",", ".", regex=False), errors="coerce")
                                 .to_numpy(dtype="float64", na_value=np.nan))
    testo = presente & ~numero
    if not testo.any():
        return out
    if giorno_prima is None:
        giorno_prima = _rileva_giorno_prima(t[testo])
    sost = r"\3-\2-\1\4" if giorno_prima else r"\3-\1-\2\4"
    norm = t.str.replace(_RE_ANNO_PRIMA, r"\1-\2-\3", regex=True).str.replace(_RE_GG_MM_AAAA, sost, regex=True)
    iso = testo & norm.str.contains(_RE_ISO, regex=True).fillna(False).to_numpy(dtype=bool)
    if iso.any():
        out[iso] = _iso(norm[iso])
    resto = testo & np.isnat(out)
    if resto.any():
        out[resto] = _data_lenta(t[resto], giorno_prima)
    return out


def _datetime_unici(u: pd.Series, giorno_prima: bool | None) -> np.ndarray:
    tipo = pd.api.types.infer_dtype(u, skipna=True)
    if tipo == "empty":
        return np.full(len(u), _NAT, dtype="datetime64[us]")
    if tipo == "string":
        return _da_testo(u, giorno_prima)
    if tipo in ("integer", "floating", "mixed-integer-float", "decimal"):
        return _da_numeri(pd.to_numeric(u, errors="coerce").to_numpy(dtype="float64", na_value=np.nan))
    gestori: dict[str, Callable[[pd.Series], np.ndarray]] = {
        "testo": lambda v: _da_testo(v, giorno_prima),
        "numero": lambda v: _da_numeri(pd.to_numeric(v, errors="coerce").to_numpy(dtype="float64",
                                                                                   na_value=np.nan)),
        "data_ora": _da_oggetti_data,
        "data": _da_oggetti_data,
    }
    return _per_tipo(u, gestori, _NAT).astype("datetime64[us]")


def _da_oggetti_data(v: pd.Series) -> np.ndarray:
    """Oggetti datetime / date / Timestamp (anche con fusi orari diversi) -> datetime64[us]."""
    try:
        return _us(pd.to_datetime(v, errors="coerce"))
    except (ValueError, TypeError):
        senza_fuso = [x.replace(tzinfo=None) if getattr(x, "tzinfo", None) is not None else x for x in v.tolist()]
        return _us(pd.to_datetime(pd.Series(senza_fuso, dtype=object), errors="coerce"))


def parse_datetime(serie: Any, giorno_prima: bool | None = None) -> pd.Series:
    """Colonna di date-ora -> `datetime64[us]` (NaT se non leggibile).

    Accetta oggetti data/ora, Timestamp, testi ISO e italiani, mese in lettere, seriali di Excel,
    numeri aaaammgg. `giorno_prima`: True per gg/mm/aaaa, False per mm/gg/aaaa, None = rileva
    (in caso di dubbio vince il giorno prima). I fusi orari vengono tolti tenendo l'ora scritta.
    """
    s = _serie(serie)
    if isinstance(s.dtype, pd.DatetimeTZDtype):
        return s.dt.tz_localize(None).astype(DT)
    if pd.api.types.is_datetime64_dtype(s.dtype):
        return s.astype(DT)
    if pd.api.types.is_bool_dtype(s.dtype) or pd.api.types.is_timedelta64_dtype(s.dtype):
        return pd.Series(np.full(len(s), _NAT, dtype="datetime64[us]"), index=s.index,
                         name=s.name)
    if pd.api.types.is_numeric_dtype(s.dtype):
        return pd.Series(_da_numeri(s.to_numpy(dtype="float64", na_value=np.nan)), index=s.index, name=s.name)
    if s.dtype == object and pd.api.types.infer_dtype(s, skipna=True) in ("datetime", "datetime64", "date"):
        try:
            return pd.Series(_us(pd.to_datetime(s, errors="coerce")), index=s.index, name=s.name)
        except (ValueError, TypeError):
            pass
    codici, unici = _per_unici(s)
    valori = _datetime_unici(unici, giorno_prima) if len(unici) else np.array([], dtype="datetime64[us]")
    arr = np.full(len(s), _NAT, dtype="datetime64[us]")
    if len(unici):
        arr = np.where(codici < 0, _NAT, valori[np.clip(codici, 0, None)])
    return pd.Series(arr.astype("datetime64[us]"), index=s.index, name=s.name)


def parse_data(serie: Any, giorno_prima: bool | None = None) -> pd.Series:
    """Colonna di date -> `datetime64[us]` a mezzanotte (l'eventuale ora viene tolta)."""
    return parse_datetime(serie, giorno_prima).dt.normalize()


def rileva_giorno_prima(serie: Any) -> bool | None:
    """Per testi come 03/04/2025: True se il giorno viene prima, False se prima viene il mese.

    None se la colonna non ha date scritte in questa forma.
    """
    t = a_testo(serie).dropna()
    t = t[t.str.match(r"^\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}").fillna(False).to_numpy(dtype=bool)]
    if t.empty:
        return None
    return _rileva_giorno_prima(pd.Series(pd.unique(t.to_numpy(dtype=object)), dtype="string"))


# --------------------------------------------------------------------------------------------
# Ore
# --------------------------------------------------------------------------------------------

def _ora_da_numeri(x: np.ndarray) -> np.ndarray:
    """Numeri -> microsecondi dalla mezzanotte (float, NaN se non valido).

    - 0 <= x < 1: frazione di giorno (Excel);
    - x >= 1000 con decimali: data-ora di Excel, si tiene l'ora;
    - interi: ore 0-23 se tutti i valori hanno al massimo due cifre, altrimenti HHMM o HHMMSS.
    """
    x = np.asarray(x, dtype="float64")
    out = np.full(len(x), np.nan)
    finito = np.isfinite(x) & (x >= 0)
    frazione = finito & (x < 1)
    out[frazione] = np.round(x[frazione] * _US_GIORNO / 1000.0) * 1000.0
    seriale = finito & (x >= 1000) & (np.floor(x) != x)
    out[seriale] = np.round((x[seriale] % 1) * _US_GIORNO / 1000.0) * 1000.0
    intero = finito & (x >= 1) & (np.floor(x) == x)
    if intero.any():
        v = x[intero]
        if v.max() <= 99:
            ore = np.where(v <= 23, v * 3600 * _US_SECONDO, np.nan)
            out[intero] = ore
        else:
            hhmm = v <= 2359
            hh, mm = np.floor(v / 100), v % 100
            ss_h, ss_m, ss_s = np.floor(v / 10000), np.floor(v / 100) % 100, v % 100
            valore = np.where(hhmm & (hh <= 23) & (mm <= 59), (hh * 3600 + mm * 60) * _US_SECONDO, np.nan)
            lungo = (v >= 10000) & (v <= 235959) & (ss_m <= 59) & (ss_s <= 59)
            valore = np.where(lungo, (ss_h * 3600 + ss_m * 60 + ss_s) * _US_SECONDO, valore)
            out[intero] = valore
    return out


def _ora_da_testo(u: pd.Series) -> np.ndarray:
    t = _testo_unici(u).str.upper().reset_index(drop=True)
    out = np.full(len(t), np.nan)
    if not t.notna().any():
        return out
    cifre = t.str.match(r"^\d{1,6}$").fillna(False).to_numpy(dtype=bool)
    if cifre.any():
        c = t[cifre]
        num = pd.to_numeric(c, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)
        lunghe = (c.str.len() >= 3).fillna(False).to_numpy(dtype=bool)
        if lunghe.any():                       # "0930", "930", "093000": HHMM o HHMMSS
            sei = (c.str.len() >= 5).fillna(False).to_numpy(dtype=bool)
            hh = np.where(sei, np.floor(num / 10000), np.floor(num / 100))
            mm = np.where(sei, np.floor(num / 100) % 100, num % 100)
            ss = np.where(sei, num % 100, 0)
            ok = (hh <= 23) & (mm <= 59) & (ss <= 59)
            out[cifre] = np.where(ok, (hh * 3600 + mm * 60 + ss) * _US_SECONDO, np.nan)
        else:                                   # solo una o due cifre: ore intere
            out[cifre] = np.where(num <= 23, num * 3600 * _US_SECONDO, np.nan)
    resto = t.notna().to_numpy(dtype=bool) & ~cifre
    if resto.any():
        r = t[resto]
        # numeri decimali: frazione di giorno (< 1) o data-ora di Excel (>= 1000); "9.42" resta un'ora HH.MM
        decimale = r.str.match(r"^\d*[.,]\d+$").fillna(False).to_numpy(dtype=bool)
        if decimale.any():
            num = pd.to_numeric(r.str.replace(",", ".", regex=False).where(decimale), errors="coerce")
            num = num.to_numpy(dtype="float64", na_value=np.nan)
            decimale = decimale & ((num < 1) | (num >= 1000))
        if decimale.any():
            idx = np.flatnonzero(resto)[decimale]
            out[idx] = _ora_da_numeri(num[decimale])
        r = r.str.replace(_RE_PREFISSO_DATA, "", regex=True).str.replace(_RE_FUSO, r"\1", regex=True)
        e = r.str.extract(_RE_ORA)
        ok = e[0].notna().to_numpy(dtype=bool) & ~decimale
        if ok.any():
            h = _num(e[0])
            mi = _num(e[1])
            se = _num(e[2]).fillna(0)
            fr = _num(e[3].astype("string").str.pad(6, side="right", fillchar="0").str[:6]).fillna(0)
            ap = e[4].astype("string").str.replace(".", "", regex=False)
            pm = (ap == "PM").fillna(False).to_numpy(dtype=bool)
            am = (ap == "AM").fillna(False).to_numpy(dtype=bool)
            h = pd.Series(np.where(pm & (h < 12), h + 12, np.where(am & (h == 12), 0, h)))
            mezzanotte_24 = (h == 24) & (mi == 0) & (se == 0) & (fr == 0)
            valido = ((h <= 23) | mezzanotte_24) & (mi <= 59) & (se <= 59)
            us = ((h * 3600 + mi * 60 + se) * _US_SECONDO + fr).where(valido)
            idx = np.flatnonzero(resto)[ok]
            out[idx] = us.to_numpy(dtype="float64", na_value=np.nan)[ok]
    return out


def _ora_da_oggetti(v: pd.Series) -> np.ndarray:
    def us(x: Any) -> float:
        if isinstance(x, _dt.time):
            return float(((x.hour * 60 + x.minute) * 60 + x.second) * _US_SECONDO + x.microsecond)
        if isinstance(x, (_dt.datetime, pd.Timestamp)):
            return float(((x.hour * 60 + x.minute) * 60 + x.second) * _US_SECONDO + x.microsecond)
        if isinstance(x, np.datetime64):
            ts = pd.Timestamp(x)
            return float(((ts.hour * 60 + ts.minute) * 60 + ts.second) * _US_SECONDO + ts.microsecond)
        if isinstance(x, (_dt.timedelta, np.timedelta64, pd.Timedelta)):
            d = pd.Timedelta(x)
            v = d.total_seconds() * _US_SECONDO
            return float(v) if 0 <= v <= _US_GIORNO else np.nan
        return np.nan

    return np.array([us(x) for x in v.tolist()], dtype="float64")


def _ora_unici(u: pd.Series) -> np.ndarray:
    tipo = pd.api.types.infer_dtype(u, skipna=True)
    if tipo == "string":
        return _ora_da_testo(u)
    if tipo in ("integer", "floating", "mixed-integer-float", "decimal"):
        return _ora_da_numeri(pd.to_numeric(u, errors="coerce").to_numpy(dtype="float64", na_value=np.nan))
    numeri = lambda v: _ora_da_numeri(pd.to_numeric(v, errors="coerce")  # noqa: E731
                                      .to_numpy(dtype="float64", na_value=np.nan))
    gestori: dict[str, Callable[[pd.Series], np.ndarray]] = {
        "testo": _ora_da_testo, "numero": numeri, "ora": _ora_da_oggetti, "data_ora": _ora_da_oggetti,
        "durata": _ora_da_oggetti,
    }
    return _per_tipo(u, gestori, np.nan).astype("float64")


def parse_ora(serie: Any) -> pd.Series:
    """Colonna di ore -> `timedelta64[us]` dalla mezzanotte (NaT se non leggibile).

    Accetta "HH:MM[:SS]" (anche "HH.MM" e AM/PM), oggetti `time`, frazioni di giorno di Excel,
    date-ora (si tiene l'ora), interi 0-23 (ore) oppure HHMM / HHMMSS quando non sono ambigui.
    "24:00" vale come fine giornata.
    """
    s = _serie(serie)
    if isinstance(s.dtype, pd.DatetimeTZDtype):
        s = s.dt.tz_localize(None)
    if pd.api.types.is_datetime64_dtype(s.dtype):
        return (s - s.dt.normalize()).astype(TD)
    if pd.api.types.is_timedelta64_dtype(s.dtype):
        t = s.astype(TD)
        return t.where((t >= pd.Timedelta(0)) & (t <= pd.Timedelta(days=1)))
    if pd.api.types.is_bool_dtype(s.dtype):
        valori = np.full(len(s), np.nan)
    elif pd.api.types.is_numeric_dtype(s.dtype):
        valori = _ora_da_numeri(s.to_numpy(dtype="float64", na_value=np.nan))
    else:
        codici, unici = _per_unici(s)
        if len(unici) == 0:
            valori = np.full(len(s), np.nan)
        else:
            vu = _ora_unici(unici)
            valori = np.where(codici < 0, np.nan, vu[np.clip(codici, 0, None)])
    td = pd.to_timedelta(pd.Series(valori, index=s.index), unit="us").astype(TD)
    td.name = s.name
    return td


def combina_data_ora(data: Any, ora: Any, giorno_prima: bool | None = None) -> pd.Series:
    """Data (anche con un'ora, che viene ignorata) + ora -> `datetime64[us]`. NaT se manca una delle due."""
    d = parse_data(data, giorno_prima)
    t = parse_ora(ora)
    valori = d.to_numpy(dtype="datetime64[us]") + t.to_numpy(dtype="timedelta64[us]")
    return pd.Series(valori, index=d.index, name=d.name).astype(DT)


# --------------------------------------------------------------------------------------------
# Numeri
# --------------------------------------------------------------------------------------------

_RE_SIMBOLI = r"(?:€|EURO?|\$|£|USD|CHF)"
_RE_SPAZI = "[\\s\u00a0\u202f'\u2019]"   # spazi, spazi unificatori, apostrofi


def _decimale_per_valore(t: pd.Series) -> np.ndarray:
    """Separatore decimale di ogni testo (già pulito): "," "." "" (nessuno) oppure "?" (ambiguo).

    - con virgola e punto, il decimale è l'ultimo dei due ("1.234,56", "1,234.56");
    - un separatore ripetuto è delle migliaia ("1.234.567");
    - un solo separatore seguito da un numero di cifre diverso da 3 è decimale ("12,5", "1234.56");
    - "1,234" e "1.234" sono ambigui.
    """
    n_v = t.str.count(",").fillna(0).to_numpy(dtype="int64")
    n_p = t.str.count(r"\.").fillna(0).to_numpy(dtype="int64")
    lung = t.str.len().fillna(0).to_numpy(dtype="int64")
    pos_v = t.str.rfind(",").fillna(-1).to_numpy(dtype="int64")
    pos_p = t.str.rfind(".").fillna(-1).to_numpy(dtype="int64")
    out = np.full(len(t), "", dtype=object)
    entrambi = (n_v > 0) & (n_p > 0)
    out[entrambi] = np.where(pos_v[entrambi] > pos_p[entrambi], ",", ".")
    for n_sep, pos, car in ((n_v, pos_v, ","), (n_p, pos_p, ".")):
        solo = (n_sep > 0) & ~entrambi
        uno = solo & (n_sep == 1)
        out[uno] = np.where(lung[uno] - pos[uno] - 1 == 3, "?", car)
    return out


def _numero_da_testo(u: pd.Series, decimale: str | None) -> np.ndarray:
    t = _testo_unici(u).str.upper().reset_index(drop=True)
    t = t.str.replace(_RE_SIMBOLI, "", regex=True).str.replace(_RE_SPAZI, "", regex=True)
    t = t.str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    if decimale in (",", "."):
        sep = np.full(len(t), decimale, dtype=object)
    else:
        sep = _decimale_per_valore(t)
        ambiguo = sep == "?"
        if ambiguo.any():
            chiari = sep[(sep == ",") | (sep == ".")]
            voti_v, voti_p = int((chiari == ",").sum()), int((chiari == ".").sum())
            # senza prove "1,234" e "1.234" sono decimali; con prove vince il separatore prevalente
            predefinito = "," if voti_v > voti_p else "." if voti_p > voti_v else None
            if predefinito is None:
                car_amb = np.where(t.str.contains(",", regex=False).fillna(False).to_numpy(dtype=bool), ",", ".")
                sep[ambiguo] = car_amb[ambiguo]
            else:
                sep[ambiguo] = predefinito
    con_virgola = t.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
    con_punto = t.str.replace(",", "", regex=False)
    senza = t.str.replace(r"[.,]", "", regex=True)
    norm = np.where(sep == ",", con_virgola.to_numpy(dtype=object),
                    np.where(sep == ".", con_punto.to_numpy(dtype=object), senza.to_numpy(dtype=object)))
    norm = pd.Series(pd.array(norm, dtype="string"))
    norm = norm.where(norm.str.match(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:E[+-]?\d+)?$").fillna(False))
    return pd.to_numeric(norm, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)


def _numero_unici(u: pd.Series, decimale: str | None) -> np.ndarray:
    tipo = pd.api.types.infer_dtype(u, skipna=True)
    if tipo == "string":
        return _numero_da_testo(u, decimale)
    if tipo in ("integer", "floating", "mixed-integer-float", "decimal"):
        return pd.to_numeric(u, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)
    gestori: dict[str, Callable[[pd.Series], np.ndarray]] = {
        "testo": lambda v: _numero_da_testo(v, decimale),
        "numero": lambda v: pd.to_numeric(v, errors="coerce").to_numpy(dtype="float64", na_value=np.nan),
    }
    return _per_tipo(u, gestori, np.nan).astype("float64")


def parse_numero(serie: Any, decimale: str | None = None) -> pd.Series:
    """Colonna di numeri -> `float64` (NaN se non leggibile).

    Accetta "1.234,56", "1234.56", "1,234.56", "€ 12,50", "(12,50)" (negativo).
    `decimale`: "," oppure "."; None = rileva dalla colonna (in caso di dubbio il separatore è decimale).
    """
    s = _serie(serie)
    if pd.api.types.is_bool_dtype(s.dtype):
        return pd.Series(s.to_numpy(dtype="float64", na_value=np.nan), index=s.index, name=s.name)
    if pd.api.types.is_numeric_dtype(s.dtype):
        return pd.Series(s.to_numpy(dtype="float64", na_value=np.nan), index=s.index, name=s.name)
    if pd.api.types.is_datetime64_any_dtype(s.dtype) or pd.api.types.is_timedelta64_dtype(s.dtype):
        return pd.Series(np.full(len(s), np.nan), index=s.index, name=s.name)
    codici, unici = _per_unici(s)
    if len(unici) == 0:
        return pd.Series(np.full(len(s), np.nan), index=s.index, name=s.name)
    vu = _numero_unici(unici, decimale)
    valori = np.where(codici < 0, np.nan, vu[np.clip(codici, 0, None)])
    return pd.Series(valori.astype("float64"), index=s.index, name=s.name)


def parse_intero(serie: Any, decimale: str | None = None) -> pd.Series:
    """Colonna di interi -> "Int64" (vuoto se non leggibile o con decimali)."""
    x = parse_numero(serie, decimale)
    intero = np.isfinite(x.to_numpy()) & (np.floor(x.to_numpy()) == x.to_numpy())
    return pd.Series(pd.array(np.where(intero, x, np.nan), dtype="Float64"), index=x.index,
                     name=x.name).astype("Int64")


# --------------------------------------------------------------------------------------------
# Quote di valori convertibili (per il rapporto di compatibilità)
# --------------------------------------------------------------------------------------------

def conta_convertibili(serie: Any, tipo: str, giorno_prima: bool | None = None,
                       decimale: str | None = None) -> tuple[int, int]:
    """(valori convertibili, valori non vuoti) secondo il tipo logico del campo (vedi `TIPI`)."""
    s = _serie(serie)
    pieni = ~vuoti(s)
    n_pieni = int(pieni.sum())
    if n_pieni == 0:
        return 0, 0
    if tipo == TIPO_DATA_ORA:
        ok = parse_datetime(s, giorno_prima).notna().to_numpy(dtype=bool)
    elif tipo == TIPO_DATA:
        ok = parse_data(s, giorno_prima).notna().to_numpy(dtype=bool)
    elif tipo == TIPO_ORA:
        ok = parse_ora(s).notna().to_numpy(dtype=bool)
    elif tipo == TIPO_NUMERO:
        ok = parse_numero(s, decimale).notna().to_numpy(dtype=bool)
    elif tipo == TIPO_INTERO:
        ok = parse_intero(s, decimale).notna().to_numpy(dtype=bool)
    elif tipo in (TIPO_CODICE, TIPO_ID):
        ok = pieni
    else:
        raise ValueError(f"Tipo sconosciuto: {tipo!r}. Ammessi: {', '.join(TIPI)}")
    return int((ok & pieni).sum()), n_pieni


def quota_convertibile(serie: Any, tipo: str, giorno_prima: bool | None = None,
                       decimale: str | None = None) -> float | None:
    """Quota (0-1) dei valori non vuoti convertibili nel tipo indicato; None se la colonna è vuota."""
    ok, pieni = conta_convertibili(serie, tipo, giorno_prima, decimale)
    return None if pieni == 0 else ok / pieni
