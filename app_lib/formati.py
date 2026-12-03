"""Numeri, durate e date scritti all'italiana.

Esempi:
    numero(12345)            -> "12.345"
    numero(3.14159, 2)       -> "3,14"
    percentuale(0.35)        -> "35,0%"
    euro(1_230_000)          -> "1,23 mln €"
    euro(1234)               -> "1.234 €"
    minuti(25)               -> "25 min"
    minuti(100)              -> "1 h 40 min"
    data("2025-03-14")       -> "14/03/2025"
    periodo(d1, d2)          -> "01/01/2025 – 31/12/2025"
    mese_anno("2025-03")     -> "mar 2025"
    numero_breve(90842)      -> "90,8 mila"

Ogni funzione accetta anche valori mancanti (None, NaN, pd.NA, NaT) e restituisce `MANCANTE` ("–").
Le funzioni non usano le impostazioni locali del sistema: il risultato è sempre lo stesso.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd

MANCANTE = "–"
MESI: tuple[str, ...] = ("gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic")
MESI_LUNGHI: tuple[str, ...] = ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
                                "settembre", "ottobre", "novembre", "dicembre")
# Giorni della settimana: indice 0 = lunedì (in ptcdc `giorno_settimana` va da 1 = lunedì a 7 = domenica)
GIORNI: tuple[str, ...] = ("lun", "mar", "mer", "gio", "ven", "sab", "dom")
GIORNI_LUNGHI: tuple[str, ...] = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")


def mancante(x: Any) -> bool:
    """Vero se `x` è un valore mancante (None, NaN, pd.NA, NaT) o non è un numero finito."""
    if x is None or x is pd.NA or x is pd.NaT:
        return True
    try:
        if isinstance(x, (float, np.floating)) and not math.isfinite(float(x)):
            return True
    except (TypeError, ValueError):
        return False
    try:
        return bool(pd.isna(x))
    except (TypeError, ValueError):
        return False


def _float(x: Any) -> float | None:
    if mancante(x):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def numero(x: Any, decimali: int = 0) -> str:
    """Numero con il punto per le migliaia e la virgola per i decimali: 12345 -> "12.345"."""
    v = _float(x)
    if v is None:
        return MANCANTE
    decimali = max(0, int(decimali))
    if round(v, decimali) == 0:
        v = 0.0                                   # niente "-0"
    testo = f"{v:,.{decimali}f}"
    return testo.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def numero_auto(x: Any, decimali: int = 1) -> str:
    """Come `numero`, ma senza decimali quando il valore è intero (12 -> "12"; 12,5 -> "12,5")."""
    v = _float(x)
    if v is None:
        return MANCANTE
    return numero(v, 0 if float(v).is_integer() else decimali)


def numero_breve(x: Any, decimali: int = 1) -> str:
    """Numero abbreviato: 950 -> "950"; 90842 -> "90,8 mila"; 1250000 -> "1,3 mln"; 2e9 -> "2,0 mld"."""
    v = _float(x)
    if v is None:
        return MANCANTE
    a = abs(v)
    if a >= 1e9:
        return f"{numero(v / 1e9, decimali)} mld"
    if a >= 1e6:
        return f"{numero(v / 1e6, decimali)} mln"
    if a >= 1e4:
        return f"{numero(v / 1e3, decimali)} mila"
    return numero_auto(v, decimali)


def percentuale(x: Any, decimali: int = 1, *, gia_percento: bool = False) -> str:
    """Quota (0-1) come percentuale: 0.35 -> "35,0%". Con `gia_percento=True` il valore è già 0-100."""
    v = _float(x)
    if v is None:
        return MANCANTE
    return f"{numero(v if gia_percento else v * 100, decimali)}%"


def euro(x: Any, decimali: int | None = None) -> str:
    """Importo in euro: 1230000 -> "1,23 mln €"; 1234 -> "1.234 €"; 25.5 -> "25,50 €".

    Da un milione in su si usa "mln" (da un miliardo "mld") con due decimali. Sotto il milione i decimali
    sono 0, tranne per importi sotto 100 € non interi (2 decimali). `decimali` li impone.
    """
    v = _float(x)
    if v is None:
        return MANCANTE
    a = abs(v)
    if a >= 1e9:
        return f"{numero(v / 1e9, 2 if decimali is None else decimali)} mld €"
    if a >= 1e6:
        return f"{numero(v / 1e6, 2 if decimali is None else decimali)} mln €"
    if decimali is None:
        decimali = 2 if (a < 100 and not float(v).is_integer()) else 0
    return f"{numero(v, decimali)} €"


def minuti(x: Any) -> str:
    """Durata in minuti: 25 -> "25 min"; 100 -> "1 h 40 min"; 120 -> "2 h"."""
    v = _float(x)
    if v is None:
        return MANCANTE
    segno = "-" if v < 0 else ""
    m = int(round(abs(v)))
    if m < 60:
        return f"{segno}{m} min"
    ore, resto = divmod(m, 60)
    testo = f"{segno}{numero(ore)} h"
    return f"{testo} {resto} min" if resto else testo


def ore(x: Any, decimali: int = 1) -> str:
    """Durata in ore: 4 -> "4 h"; 2.5 -> "2,5 h"."""
    v = _float(x)
    return MANCANTE if v is None else f"{numero_auto(v, decimali)} h"


def _timestamp(x: Any) -> pd.Timestamp | None:
    if mancante(x):
        return None
    try:
        t = pd.Timestamp(x)
    except (TypeError, ValueError):
        return None
    return None if t is pd.NaT or pd.isna(t) else t


def data(x: Any) -> str:
    """Data come gg/mm/aaaa: "2025-03-14" -> "14/03/2025". Accetta date, datetime, Timestamp e testo ISO."""
    t = _timestamp(x)
    return MANCANTE if t is None else f"{t.day:02d}/{t.month:02d}/{t.year:04d}"


def data_ora(x: Any) -> str:
    """Data e ora come gg/mm/aaaa hh:mm."""
    t = _timestamp(x)
    return MANCANTE if t is None else f"{data(t)} {t.hour:02d}:{t.minute:02d}"


def periodo(inizio: Any, fine: Any = None) -> str:
    """Periodo: (d1, d2) -> "01/01/2025 – 31/12/2025". Accetta anche una tupla come primo argomento."""
    if fine is None and isinstance(inizio, (tuple, list)) and len(inizio) == 2:
        inizio, fine = inizio
    a, b = data(inizio), data(fine)
    if a == MANCANTE and b == MANCANTE:
        return MANCANTE
    return a if a == b else f"{a} – {b}"


def mese_anno(x: Any, lungo: bool = False) -> str:
    """Mese e anno: "2025-03" (o una data) -> "mar 2025"; con `lungo=True` -> "marzo 2025"."""
    if isinstance(x, str) and len(x) >= 7 and x[4] in "-/":
        try:
            anno, mese = int(x[:4]), int(x[5:7])
        except ValueError:
            return MANCANTE
    else:
        t = _timestamp(x)
        if t is None:
            return MANCANTE
        anno, mese = t.year, t.month
    if not 1 <= mese <= 12:
        return MANCANTE
    return f"{(MESI_LUNGHI if lungo else MESI)[mese - 1]} {anno}"


def giorno_settimana(n: Any, lungo: bool = False) -> str:
    """Nome del giorno da 1 (lunedì) a 7 (domenica): 1 -> "lun"."""
    v = _float(n)
    if v is None or not 1 <= int(v) <= 7:
        return MANCANTE
    return (GIORNI_LUNGHI if lungo else GIORNI)[int(v) - 1]


def elenco(voci: Iterable[Any], congiunzione: str = "e") -> str:
    """Elenco leggibile: ["a", "b", "c"] -> "a, b e c"."""
    v = [str(x) for x in voci]
    if not v:
        return ""
    if len(v) == 1:
        return v[0]
    return f"{', '.join(v[:-1])} {congiunzione} {v[-1]}"


# Formati con un nome, usati da grafici e tabelle
FORMATI: dict[str, Callable[[Any], str]] = {
    "numero": numero_auto,
    "intero": numero,
    "decimale": lambda x: numero(x, 1),
    "decimale2": lambda x: numero(x, 2),
    "percentuale": percentuale,
    "euro": euro,
    "minuti": minuti,
    "ore": ore,
    "data": data,
    "testo": lambda x: MANCANTE if mancante(x) else str(x),
}


def formattatore(formato: str | Callable[[Any], str] | None) -> Callable[[Any], str]:
    """Funzione di formattazione da un nome di `FORMATI`, da una funzione o da None (= "numero")."""
    if formato is None:
        return numero_auto
    if callable(formato):
        return formato
    try:
        return FORMATI[formato]
    except KeyError:
        raise ValueError(f"Formato sconosciuto: {formato!r}. Disponibili: {', '.join(FORMATI)}") from None


def tabella(df: pd.DataFrame, formati: Mapping[str, str | Callable[[Any], str]],
            rinomina: Mapping[str, str] | None = None) -> pd.DataFrame:
    """Copia di `df` con le colonne indicate trasformate in testo all'italiana (per tabelle da mostrare).

    `formati`: colonna -> nome di formato (vedi `FORMATI`) o funzione. `rinomina`: nuovi nomi delle colonne.
    Usare `st.column_config.TextColumn(alignment="right")` per allineare i numeri a destra.
    """
    out = df.copy()
    for col, f in formati.items():
        if col in out.columns:
            fn = formattatore(f)
            out[col] = pd.array([fn(v) for v in out[col].tolist()], dtype="string")
    if rinomina:
        out = out.rename(columns=dict(rinomina))
    return out


def oggi() -> date:
    """Data di oggi (utile per i nomi dei file esportati)."""
    return datetime.now().date()
