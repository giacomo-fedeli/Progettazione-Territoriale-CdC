"""Strumenti per la riservatezza: pseudonimi dei pazienti e oscuramento delle celle piccole.

- `nuovo_segreto()`: chiave casuale per la sessione (da non salvare insieme ai dati).
- `pseudonimizza()`: HMAC-SHA256 dell'identificativo con la chiave, primi 16 caratteri esadecimali.
- `sopprimi_celle_piccole()`: conteggi da 1 a k-1 oscurati (vuoti) o arrotondati a multipli di 5.
- `proteggi_tabella()`: come sopra, ma riconosce da solo le colonne di conteggio e quelle derivate.
- `e_aggregato_sicuro()`: controlla che una tabella non abbia identificativi né conteggi sotto soglia.

Nota: l'oscuramento è solo "primario". Non c'è soppressione secondaria: un totale pubblicato altrove
può permettere di ricalcolare una cella oscurata se è l'unica del suo gruppo.

Le funzioni non stampano e non registrano mai valori delle singole righe.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable, Iterable, Sequence

import numpy as np
import pandas as pd

METODI_SOPPRESSIONE = ("oscura", "arrotonda5")

# Colonne che identificano un singolo accesso o paziente: una tabella che le contiene non è un aggregato.
COLONNE_IDENTIFICATIVE: tuple[str, ...] = ("id_paziente", "id_accesso")
# Istanti esatti di un accesso: insieme ad altre colonne permettono di riconoscere la singola riga.
COLONNE_QUASI_IDENTIFICATIVE: tuple[str, ...] = ("dt_arrivo", "dt_presa_carico", "dt_dimissione")

LUNGHEZZA_PSEUDONIMO = 16

# Parole che, nel nome di una colonna (parti separate da "_"), indicano un numero di accessi o di persone.
PAROLE_CONTEGGIO: frozenset[str] = frozenset({
    "accessi", "pazienti", "casi", "conteggio", "frequenza", "compatibili", "classificabili", "ricoveri",
    "ritorni", "decessi", "abbandoni", "utenti", "persone", "episodi", "arrivi",
})
# Colonne numeriche che descrivono il gruppo (chiavi, coordinate, popolazione, distanze): restano sempre.
_RE_STRUTTURALI = re.compile(
    r"^(lat|lon|latitudine|longitudine|area_km2|ordine|anno|mese|trimestre|giorno|giorno_settimana"
    r"|settimana|settimana_iso|ora|ora_arrivo|eta|eta_min|eta_max|ore_turno|k|n_sedi|sedi|raggio_km"
    r"|.*_livello|livello|pop|pop_.*|popolazione.*|abitanti.*|dist.*|km.*|tempo_viaggio.*|soglia.*)$")
# Colonne intere che di solito sono calcolate sugli stessi gruppi dei conteggi (le decimali lo sono sempre).
_RE_DERIVATE_INTERE = re.compile(
    r"(quota|tasso|perc|media|mediana|p\d+|attesa|permanenza|trattamento|valore|annu|stima|domanda|costo)")


def nuovo_segreto(n_byte: int = 32) -> bytes:
    """Restituisce una chiave casuale sicura (32 byte = 256 bit)."""
    if n_byte < 16:
        raise ValueError("Il segreto deve avere almeno 16 byte.")
    return secrets.token_bytes(n_byte)


def _chiave(segreto: bytes | str) -> bytes:
    if isinstance(segreto, str):
        segreto = segreto.encode("utf-8")
    if not isinstance(segreto, (bytes, bytearray)) or len(segreto) == 0:
        raise ValueError("Serve un segreto non vuoto (bytes).")
    return bytes(segreto)


_BLOCCO_SHA256 = 64
_XOR_36 = bytes(x ^ 0x36 for x in range(256))
_XOR_5C = bytes(x ^ 0x5C for x in range(256))


def _funzione_hmac(chiave: bytes, lunghezza: int) -> Callable[[str], str]:
    """Funzione valore -> HMAC-SHA256 esadecimale troncato (RFC 2104, stessi risultati di `hmac.new`).

    Gli stati interno ed esterno si preparano una volta sola e poi si copiano: è circa tre volte più
    veloce di `hmac.new(...).copy()` su milioni di valori distinti.
    """
    if len(chiave) > _BLOCCO_SHA256:
        chiave = hashlib.sha256(chiave).digest()
    chiave = chiave.ljust(_BLOCCO_SHA256, b"\0")
    interno = hashlib.sha256(chiave.translate(_XOR_36))
    esterno = hashlib.sha256(chiave.translate(_XOR_5C))

    def uno(valore: str) -> str:
        i = interno.copy()
        i.update(valore.encode("utf-8"))
        e = esterno.copy()
        e.update(i.digest())
        return e.hexdigest()[:lunghezza]

    return uno


def pseudonimizza(valori: pd.Series, segreto: bytes, lunghezza: int = LUNGHEZZA_PSEUDONIMO) -> pd.Series:
    """Sostituisce ogni identificativo con HMAC-SHA256(segreto, valore) in esadecimale, primi `lunghezza` caratteri.

    - Stesso valore e stesso segreto danno sempre lo stesso pseudonimo; segreti diversi danno pseudonimi diversi.
    - I valori vengono letti come testo, senza spazi esterni; vuoti e mancanti restano mancanti (NA).
    - L'HMAC si calcola una sola volta per ogni valore distinto, poi si ridistribuisce sulle righe.
    Restituisce una Series di tipo "string" con lo stesso indice e lo stesso nome.
    """
    chiave = _chiave(segreto)
    if not 1 <= lunghezza <= 64:
        raise ValueError("La lunghezza dello pseudonimo deve essere tra 1 e 64 caratteri.")
    testo = pd.Series(valori, copy=False).astype("string").str.strip()
    testo = testo.mask((testo == "").fillna(False).astype(bool))
    codici, distinti = pd.factorize(testo, use_na_sentinel=True)
    uno = _funzione_hmac(chiave, lunghezza)
    pseudonimi = np.array([uno(str(v)) for v in distinti] + [None], dtype=object)
    # il codice -1 (mancante) punta all'ultimo elemento, che è None
    risultato = pseudonimi[np.where(codici < 0, len(distinti), codici)]
    return pd.Series(risultato, index=testo.index, name=getattr(valori, "name", None), dtype="string")


def celle_piccole(conteggi: pd.Series, k: int) -> pd.Series:
    """Vero dove il conteggio è tra 1 e k-1 (zero e mancanti non sono celle piccole)."""
    numeri = pd.to_numeric(pd.Series(conteggi, copy=False), errors="coerce")
    numeri = pd.Series(numeri.to_numpy(dtype="float64", na_value=np.nan), index=numeri.index)
    return ((numeri > 0) & (numeri < k)).astype(bool)


def _come_lista(colonne: str | Iterable[str] | None) -> list[str]:
    if colonne is None:
        return []
    if isinstance(colonne, str):
        return [colonne]
    return list(colonne)


def _numerica(s: pd.Series) -> pd.Series:
    """Rende numerica una colonna di conteggi, con tipo che ammette i mancanti."""
    if pd.api.types.is_bool_dtype(s.dtype):
        raise TypeError("Una colonna di conteggi non può essere booleana.")
    if pd.api.types.is_integer_dtype(s.dtype):
        return s.astype("Int64")
    if pd.api.types.is_float_dtype(s.dtype):
        return s
    return pd.to_numeric(s, errors="coerce")


def sopprimi_celle_piccole(df: pd.DataFrame, colonne_conteggio: str | Sequence[str], k: int,
                           metodo: str = "oscura", colonne_derivate: str | Sequence[str] | None = None
                           ) -> pd.DataFrame:
    """Protegge i conteggi piccoli (da 1 a k-1) di una tabella aggregata.

    - metodo "oscura": i conteggi piccoli diventano mancanti (NA).
    - metodo "arrotonda5": i conteggi piccoli vengono arrotondati al multiplo di 5 più vicino, con minimo 5
      (un conteggio non nullo non diventa mai zero); gli altri restano invariati.
    - `colonne_derivate` (quote, medie, mediane, tassi calcolati sugli stessi gruppi) vengono svuotate
      nelle righe in cui almeno un conteggio è piccolo.
    Zero e mancanti restano come sono. Con k <= 1 non cambia nulla. Restituisce una copia.
    """
    if metodo not in METODI_SOPPRESSIONE:
        raise ValueError(f"Metodo non previsto: {metodo!r}. Valori ammessi: {', '.join(METODI_SOPPRESSIONE)}.")
    conteggi = _come_lista(colonne_conteggio)
    derivate = [c for c in _come_lista(colonne_derivate) if c not in conteggi]
    mancanti = [c for c in conteggi + derivate if c not in df.columns]
    if mancanti:
        raise KeyError(f"Colonne non presenti nella tabella: {', '.join(mancanti)}")
    out = df.copy()
    k = int(k)
    if k <= 1 or out.empty:
        return out
    riga_piccola = np.zeros(len(out), dtype=bool)
    for c in conteggi:
        valori = _numerica(out[c])
        piccole = celle_piccole(valori, k).to_numpy()
        riga_piccola |= piccole
        if not piccole.any():
            out[c] = valori
            continue
        if metodo == "oscura":
            out[c] = valori.mask(piccole)
        else:
            numeri = valori.to_numpy(dtype="float64", na_value=np.nan)
            arrotondati = pd.Series(np.maximum(np.floor(numeri / 5.0 + 0.5) * 5.0, 5.0), index=valori.index)
            if pd.api.types.is_integer_dtype(valori.dtype):
                arrotondati = arrotondati.where(piccole, 0.0).astype("int64").astype("Int64")
            out[c] = valori.mask(piccole, arrotondati)
    if derivate and riga_piccola.any():
        for c in derivate:
            out[c] = out[c].mask(riga_piccola)
    return out


def colonne_conteggio(df: pd.DataFrame) -> list[str]:
    """Colonne che sembrano numeri di accessi o di persone (da proteggere quando la tabella si pubblica).

    Regola: colonna numerica (non booleana) che non descrive il gruppo (coordinate, popolazione, chiavi) e
    - si chiama esattamente come una delle `PAROLE_CONTEGGIO` (per esempio "accessi"), oppure
    - si chiama "n", oppure
    - è intera e contiene una di quelle parole (per esempio "n_accessi", "non_classificabili").
    Il personale (per esempio "n_medici") e le sedi non sono conteggi di persone assistite.
    """
    out = []
    for c in df.columns:
        nome = str(c)
        tipo = df[c].dtype
        if pd.api.types.is_bool_dtype(tipo) or not pd.api.types.is_numeric_dtype(tipo):
            continue
        minuscolo = nome.lower()
        if _RE_STRUTTURALI.match(minuscolo):
            continue
        intera = pd.api.types.is_integer_dtype(tipo)
        if minuscolo in PAROLE_CONTEGGIO or minuscolo == "n" or (
                intera and set(minuscolo.split("_")) & PAROLE_CONTEGGIO):
            out.append(nome)
    return out


def colonne_derivate(df: pd.DataFrame, conteggi: Sequence[str] | None = None) -> list[str]:
    """Colonne numeriche calcolate sugli stessi gruppi dei conteggi (quote, tassi, mediane, valori, stime).

    Sono tutte le colonne decimali e le intere con un nome tipico (quota, tasso, mediana, valore, ...),
    esclusi i conteggi e le colonne che descrivono il gruppo (coordinate, popolazione, chiavi).
    """
    conteggi = list(colonne_conteggio(df) if conteggi is None else conteggi)
    out = []
    for c in df.columns:
        nome = str(c)
        tipo = df[c].dtype
        if nome in conteggi or _RE_STRUTTURALI.match(nome.lower()):
            continue
        if pd.api.types.is_bool_dtype(tipo) or not pd.api.types.is_numeric_dtype(tipo):
            continue
        if pd.api.types.is_float_dtype(tipo) or _RE_DERIVATE_INTERE.search(nome.lower()):
            out.append(nome)
    return out


def proteggi_tabella(df: pd.DataFrame, k: int, metodo: str = "oscura",
                     colonne: str | Sequence[str] | None = None) -> pd.DataFrame:
    """Protegge una tabella aggregata qualsiasi prima di mostrarla o pubblicarla.

    Le colonne di conteggio sono `colonne` oppure, se mancano, quelle trovate da `colonne_conteggio()`;
    le colonne derivate (`colonne_derivate()`) si svuotano nelle righe con un conteggio piccolo.
    Una tabella senza colonne di conteggio resta com'è. Restituisce una copia.
    """
    conteggi = colonne_conteggio(df) if colonne is None else _come_lista(colonne)
    if not conteggi:
        return df.copy()
    return sopprimi_celle_piccole(df, conteggi, k, metodo=metodo, colonne_derivate=colonne_derivate(df, conteggi))


def ha_colonne_individuali(df: pd.DataFrame) -> bool:
    """Vero se la tabella ha identificativi o istanti esatti di singoli accessi (quindi non è un aggregato)."""
    return any(c in df.columns for c in COLONNE_IDENTIFICATIVE + COLONNE_QUASI_IDENTIFICATIVE)


def conta_celle_piccole(df: pd.DataFrame, colonne_conteggio: str | Sequence[str], k: int) -> int:
    """Numero di celle con conteggio tra 1 e k-1 nelle colonne indicate (solo il totale, nessun valore)."""
    return int(sum(int(celle_piccole(df[c], int(k)).sum()) for c in _come_lista(colonne_conteggio)))


def e_aggregato_sicuro(df: pd.DataFrame, colonna_conteggio: str, k: int, metodo: str = "oscura") -> bool:
    """Vero se la tabella si può diffondere: niente identificativi né istanti esatti di accesso, conteggi protetti.

    - metodo "oscura" (predefinito): nessun conteggio tra 1 e k-1;
    - metodo "arrotonda5": i conteggi tra 1 e k-1 sono ammessi solo se multipli di 5 (già arrotondati).
    """
    if metodo not in METODI_SOPPRESSIONE:
        raise ValueError(f"Metodo non previsto: {metodo!r}. Valori ammessi: {', '.join(METODI_SOPPRESSIONE)}.")
    if colonna_conteggio not in df.columns:
        return False
    if ha_colonne_individuali(df):
        return False
    piccole = celle_piccole(df[colonna_conteggio], int(k))
    if metodo == "arrotonda5" and bool(piccole.any()):
        numeri = pd.to_numeric(df[colonna_conteggio], errors="coerce").to_numpy(dtype="float64", na_value=np.nan)
        piccole = piccole & ~pd.Series(np.mod(numeri, 5.0) == 0, index=piccole.index)
    return not bool(piccole.any())
