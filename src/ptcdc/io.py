"""Lettura dei file degli accessi: CSV / TXT / TSV (anche compressi .gz), Excel e Parquet.

- `leggi_tabella(sorgente, nome_file=None, foglio=None)`: la tabella come DataFrame grezzo.
- `fogli_excel(sorgente)`: i nomi dei fogli di un file Excel.

`sorgente` può essere un percorso, dei bytes oppure un oggetto file (per esempio l'`UploadedFile`
di Streamlit, con `.name` e `.getvalue()`). Il formato si capisce dall'estensione del nome; se il nome
manca si guarda l'inizio del contenuto.

Regole:
- CSV: codifica `utf-8-sig`, poi `cp1252`, poi `latin-1`; separatore rilevato tra `;` `,` tab `|`;
  tutte le colonne restano testo (dtype "string"), le celle vuote diventano NA;
- Excel: i valori arrivano come oggetti Python (testi, numeri, `datetime`, `time`): i codici salvati
  come testo conservano gli zeri iniziali; le colonne fatte solo di testo diventano "string";
- Parquet: con `pyarrow`, i tipi del file restano;
- intestazioni ripulite dagli spazi esterni (il resto del nome resta com'è), righe del tutto vuote
  e colonne senza nome e senza valori tolte.

Il file viene letto una volta sola: per i CSV la codifica si controlla in memoria, a blocchi.
"""
from __future__ import annotations

import codecs
import csv
import gzip
import importlib.util
import io as _io
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

FORMATI: dict[str, str] = {
    ".csv": "csv", ".txt": "csv", ".tsv": "csv", ".tab": "csv",
    ".xlsx": "excel", ".xlsm": "excel", ".xls": "xls",
    ".parquet": "parquet", ".pq": "parquet",
}
CODIFICHE: tuple[str, ...] = ("utf-8-sig", "cp1252", "latin-1")
SEPARATORI: tuple[str, ...] = (";", ",", "\t", "|")

_BYTE_CAMPIONE = 256 * 1024        # parte iniziale usata per riconoscere il separatore
_RIGHE_CAMPIONE = 200
_BLOCCO_CODIFICA = 16 * 1024 * 1024
_RE_SENZA_NOME = re.compile(r"^Unnamed: \d+(?:_level_\d+)?$")

_MSG_XLS = ("Il formato .xls (Excel 97-2003) richiede il pacchetto facoltativo «xlrd», che non è installato. "
            "Salva il file come .xlsx oppure .csv e caricalo di nuovo.")


class ErroreLettura(ValueError):
    """Il file non si può leggere (formato non supportato, foglio assente, CSV irregolare, ...)."""


# --------------------------------------------------------------------------------------------
# Sorgente: percorso, bytes o oggetto file
# --------------------------------------------------------------------------------------------

def _nome_sorgente(sorgente: Any, nome_file: str | None) -> str:
    if nome_file:
        return str(nome_file)
    if isinstance(sorgente, (str, Path)):
        return str(sorgente)
    nome = getattr(sorgente, "name", None)
    return str(nome) if isinstance(nome, (str, Path)) else ""


def _contenuto(sorgente: Any) -> Path | bytes:
    """Percorso del file oppure il suo contenuto in bytes (letto una volta sola)."""
    if isinstance(sorgente, (str, Path)):
        p = Path(sorgente)
        if not p.is_file():
            raise FileNotFoundError(f"File non trovato: {p}")
        return p
    if isinstance(sorgente, (bytes, bytearray, memoryview)):
        return bytes(sorgente)
    if hasattr(sorgente, "getvalue"):             # UploadedFile di Streamlit, BytesIO, StringIO
        dati = sorgente.getvalue()
    elif hasattr(sorgente, "read"):
        if hasattr(sorgente, "seek"):
            try:
                sorgente.seek(0)
            except (OSError, ValueError):
                pass
        dati = sorgente.read()
    else:
        raise TypeError("Sorgente non valida: serve un percorso, dei bytes oppure un file aperto.")
    if isinstance(dati, str):
        return dati.encode("utf-8")
    return bytes(dati)


def _testa(contenuto: Path | bytes, n: int = 8) -> bytes:
    if isinstance(contenuto, Path):
        with contenuto.open("rb") as f:
            return f.read(n)
    return contenuto[:n]


def _bytes(contenuto: Path | bytes) -> bytes:
    return contenuto.read_bytes() if isinstance(contenuto, Path) else contenuto


def _formato(nome: str, testa: bytes) -> tuple[str, bool]:
    """(formato, compresso con gzip) dal nome del file e, se serve, dai primi bytes."""
    n = nome.lower().strip()
    compresso = n.endswith(".gz")
    if compresso:
        n = n[:-3]
    estensione = Path(n).suffix
    if estensione in FORMATI:
        return FORMATI[estensione], compresso or testa.startswith(b"\x1f\x8b")
    if testa.startswith(b"\x1f\x8b"):
        return "csv", True
    if testa.startswith(b"PK\x03\x04"):
        return "excel", False
    if testa.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls", False
    if testa.startswith(b"PAR1"):
        return "parquet", False
    return "csv", compresso


# --------------------------------------------------------------------------------------------
# Pulizia comune
# --------------------------------------------------------------------------------------------

def _nomi_puliti(nomi: Sequence[Any]) -> list[str]:
    """Intestazioni senza spazi esterni; senza nome -> "colonna_<n>"; doppioni -> "nome.1", "nome.2"."""
    out: list[str] = []
    usati: set[str] = set()
    for i, x in enumerate(nomi):
        t = "" if x is None or (isinstance(x, float) and np.isnan(x)) else str(x).strip()
        if _RE_SENZA_NOME.match(t):
            t = ""
        nome = t or f"colonna_{i + 1}"
        if nome in usati:
            k = 1
            while f"{nome}.{k}" in usati:
                k += 1
            nome = f"{nome}.{k}"
        usati.add(nome)
        out.append(nome)
    return out


def _vuoti_oggetto(s: pd.Series) -> pd.Series:
    """Colonna object: testi vuoti o di soli spazi -> None; colonna di soli testi -> "string"."""
    codici, unici = pd.factorize(s, use_na_sentinel=True)
    if len(unici) == 0:
        return pd.Series([None] * len(s), index=s.index, name=s.name, dtype=object)
    vuoto = np.fromiter((isinstance(x, str) and not x.strip() for x in unici), dtype=bool, count=len(unici))
    if vuoto.any():
        m = np.where(codici >= 0, vuoto[np.clip(codici, 0, None)], False)
        s = s.where(~m, None)
    if pd.api.types.infer_dtype(s, skipna=True) == "string":
        return s.astype("string")
    return s


def _pulisci(df: pd.DataFrame, senza_nome: Sequence[bool]) -> pd.DataFrame:
    """Toglie le colonne senza nome e senza valori e le righe del tutto vuote."""
    tenere = [i for i in range(df.shape[1]) if not (senza_nome[i] and df.iloc[:, i].isna().all())]
    if len(tenere) < df.shape[1]:
        df = df.iloc[:, tenere]
    if df.shape[1] and len(df):
        primo_vuoto = df.iloc[:, 0].isna().to_numpy(dtype=bool)
        if primo_vuoto.any():
            idx = np.flatnonzero(primo_vuoto)
            tutte = df.iloc[idx].isna().all(axis=1).to_numpy(dtype=bool)
            if tutte.any():
                df = df.drop(index=df.index[idx[tutte]])
    return df.reset_index(drop=True)


# --------------------------------------------------------------------------------------------
# CSV
# --------------------------------------------------------------------------------------------

def _decodificabile(dati: bytes, codifica: str) -> bool:
    """Vero se tutti i bytes si decodificano con la codifica indicata (controllo a blocchi)."""
    dec = codecs.getincrementaldecoder(codifica)()
    vista = memoryview(dati)
    try:
        for i in range(0, len(dati), _BLOCCO_CODIFICA):
            dec.decode(vista[i:i + _BLOCCO_CODIFICA], final=False)
        dec.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def rileva_codifica(dati: bytes) -> str:
    """Codifica del testo: UTF-16 se c'è il BOM, altrimenti la prima valida tra `CODIFICHE`."""
    if dati.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    for codifica in CODIFICHE[:-1]:
        if _decodificabile(dati, codifica):
            return codifica
    return CODIFICHE[-1]


def _punteggio(righe: list[str], sep: str) -> tuple[bool, float, int]:
    """(più di un campo, quota di righe con il numero di campi più frequente, quel numero)."""
    try:
        n_campi = [len(r) for r in csv.reader(righe, delimiter=sep)]
    except csv.Error:
        return False, 0.0, 0
    if not n_campi:
        return False, 0.0, 0
    moda, freq = Counter(n_campi).most_common(1)[0]
    return moda > 1, freq / len(n_campi), moda


def rileva_separatore(testo: str) -> str:
    """Separatore tra `SEPARATORI` (`csv.Sniffer` sulle prime righe, verificato contando i campi)."""
    righe = [r for r in testo.splitlines() if r.strip()][:_RIGHE_CAMPIONE]
    if not righe:
        return ","
    punteggi = {sep: _punteggio(righe, sep) for sep in SEPARATORI}
    migliore = max(SEPARATORI, key=lambda s: punteggi[s])        # a parità vince l'ordine di SEPARATORI
    try:
        fiutato = csv.Sniffer().sniff("\n".join(righe[:50]), delimiters="".join(SEPARATORI)).delimiter
    except csv.Error:
        fiutato = None
    if fiutato in punteggi and punteggi[fiutato][0] and punteggi[fiutato][1] >= punteggi[migliore][1] - 1e-9:
        return fiutato
    return migliore if punteggi[migliore][0] else ","


def _campione_testo(dati: bytes, codifica: str) -> str:
    pezzo = dati[:_BYTE_CAMPIONE]
    testo = pezzo.decode(codifica, errors="ignore")
    if len(dati) > _BYTE_CAMPIONE and "\n" in testo:
        testo = testo[:testo.rfind("\n")]          # l'ultima riga potrebbe essere tagliata
    return testo


def _leggi_csv(dati: bytes) -> pd.DataFrame:
    if not dati.strip():
        return pd.DataFrame()
    codifica = rileva_codifica(dati)
    sep = rileva_separatore(_campione_testo(dati, codifica))
    try:
        df = pd.read_csv(_io.BytesIO(dati), sep=sep, dtype="string", keep_default_na=False, na_values=[""],
                         encoding=codifica, skipinitialspace=True, skip_blank_lines=True, engine="c")
    except pd.errors.EmptyDataError:
        return pd.DataFrame()
    except pd.errors.ParserError as e:
        raise ErroreLettura(f"Il file di testo non ha una struttura regolare (separatore «{sep}»): {e}. "
                            "Controlla il separatore e le virgolette.") from e
    senza_nome = [not str(c).strip() or bool(_RE_SENZA_NOME.match(str(c).strip())) for c in df.columns]
    df.columns = _nomi_puliti(list(df.columns))
    return _pulisci(df, senza_nome)


# --------------------------------------------------------------------------------------------
# Excel
# --------------------------------------------------------------------------------------------

def _vuota(x: Any) -> bool:
    return x is None or (isinstance(x, str) and not x.strip())


def _da_righe(righe: Sequence[Sequence[Any]]) -> pd.DataFrame:
    """Righe di celle (la prima non vuota è l'intestazione) -> DataFrame pulito."""
    inizio = next((i for i, r in enumerate(righe) if any(not _vuota(x) for x in r)), None)
    if inizio is None:
        return pd.DataFrame()
    intestazione = list(righe[inizio])
    dati = righe[inizio + 1:]
    larghezza = max([len(intestazione), *(len(r) for r in dati)])
    intestazione += [None] * (larghezza - len(intestazione))
    if dati:
        df = pd.DataFrame(list(dati), dtype=object)
        if df.shape[1] < larghezza:
            df = df.reindex(columns=range(larghezza))
    else:
        df = pd.DataFrame(columns=range(larghezza), dtype=object)
    senza_nome = [_vuota(x) for x in intestazione]
    nomi = _nomi_puliti(intestazione)
    df = pd.DataFrame({n: _vuoti_oggetto(df.iloc[:, i]) for i, n in enumerate(nomi)}, index=df.index)
    return _pulisci(df, senza_nome)


def _apri_excel(contenuto: Path | bytes):
    import openpyxl

    fonte = contenuto if isinstance(contenuto, Path) else _io.BytesIO(contenuto)
    try:
        return openpyxl.load_workbook(fonte, read_only=True, data_only=True, keep_links=False)
    except Exception as e:  # file danneggiato o non Excel
        raise ErroreLettura(f"Il file Excel non si può aprire: {e}") from e


def _scegli_foglio(nomi: Sequence[str], foglio: str | int | None) -> str:
    if not nomi:
        raise ErroreLettura("Il file Excel non contiene fogli.")
    if foglio is None:
        return nomi[0]
    if isinstance(foglio, (int, np.integer)) and not isinstance(foglio, bool):
        if 0 <= int(foglio) < len(nomi):
            return nomi[int(foglio)]
        raise ErroreLettura(f"Il file ha {len(nomi)} fogli: il foglio numero {int(foglio)} non esiste "
                            "(si conta da 0).")
    testo = str(foglio)
    if testo in nomi:
        return testo
    per_nome = {n.strip().casefold(): n for n in nomi}
    if testo.strip().casefold() in per_nome:
        return per_nome[testo.strip().casefold()]
    raise ErroreLettura(f"Foglio «{testo}» non trovato. Fogli disponibili: {', '.join(nomi)}.")


def _leggi_excel(contenuto: Path | bytes, foglio: str | int | None) -> pd.DataFrame:
    wb = _apri_excel(contenuto)
    try:
        ws = wb[_scegli_foglio(wb.sheetnames, foglio)]
        if hasattr(ws, "reset_dimensions"):
            ws.reset_dimensions()                    # alcune applicazioni scrivono dimensioni sbagliate
        righe = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    return _da_righe(righe)


def _xlrd_presente() -> bool:
    return importlib.util.find_spec("xlrd") is not None


def _leggi_xls(contenuto: Path | bytes, foglio: str | int | None) -> pd.DataFrame:
    if not _xlrd_presente():
        raise ErroreLettura(_MSG_XLS)
    fonte = contenuto if isinstance(contenuto, Path) else _io.BytesIO(contenuto)
    with pd.ExcelFile(fonte, engine="xlrd") as xl:
        nome = _scegli_foglio([str(n) for n in xl.sheet_names], foglio)
        grezzo = xl.parse(nome, header=None, dtype=object, keep_default_na=False, na_values=[""])
    righe = [tuple(None if (isinstance(x, float) and np.isnan(x)) else x for x in r)
             for r in grezzo.itertuples(index=False, name=None)]
    return _da_righe(righe)


# --------------------------------------------------------------------------------------------
# Parquet
# --------------------------------------------------------------------------------------------

def _leggi_parquet(contenuto: Path | bytes) -> pd.DataFrame:
    fonte = contenuto if isinstance(contenuto, Path) else _io.BytesIO(contenuto)
    try:
        df = pd.read_parquet(fonte, engine="pyarrow")
    except Exception as e:  # file danneggiato o non Parquet
        raise ErroreLettura(f"Il file Parquet non si può leggere: {e}") from e
    df = df.reset_index(drop=True)
    senza_nome = [not str(c).strip() or bool(_RE_SENZA_NOME.match(str(c).strip())) for c in df.columns]
    colonne: dict[str, pd.Series] = {}
    for nome, i in zip(_nomi_puliti(list(df.columns)), range(df.shape[1]), strict=True):
        s = df.iloc[:, i]
        if isinstance(s.dtype, pd.StringDtype):
            s = s.astype("string")
            s = s.mask((s.str.strip() == "").fillna(False))
        elif s.dtype == object:
            s = _vuoti_oggetto(s)
        colonne[nome] = s
    return _pulisci(pd.DataFrame(colonne, index=df.index), senza_nome)


# --------------------------------------------------------------------------------------------
# Funzioni pubbliche
# --------------------------------------------------------------------------------------------

def _prepara(sorgente: Any, nome_file: str | None) -> tuple[str, Path | bytes]:
    """(formato, contenuto) con l'eventuale compressione gzip già tolta."""
    nome = _nome_sorgente(sorgente, nome_file)
    contenuto = _contenuto(sorgente)
    formato, compresso = _formato(nome, _testa(contenuto))
    if compresso:
        try:
            contenuto = gzip.decompress(_bytes(contenuto))
        except (OSError, EOFError) as e:
            raise ErroreLettura(f"Il file compresso non si può aprire: {e}") from e
        interno = nome[:-3] if nome.lower().endswith(".gz") else ""
        formato, _ = _formato(interno, _testa(contenuto))
    return formato, contenuto


def leggi_tabella(sorgente: Any, nome_file: str | None = None, foglio: str | int | None = None) -> pd.DataFrame:
    """Legge la tabella degli accessi da un file CSV/TXT/TSV (anche .gz), Excel o Parquet.

    - `sorgente`: percorso, bytes oppure oggetto file (con `.name` e `.getvalue()` o `.read()`);
    - `nome_file`: nome del file, serve a capire il formato quando `sorgente` sono bytes;
    - `foglio`: per Excel, nome del foglio oppure numero (da 0); None = primo foglio.

    I CSV restano tutti testo ("string", celle vuote = NA). Excel e Parquet mantengono i valori del
    file (numeri, date, ore); le colonne fatte solo di testo diventano "string".
    """
    formato, contenuto = _prepara(sorgente, nome_file)
    if formato == "excel":
        return _leggi_excel(contenuto, foglio)
    if formato == "xls":
        return _leggi_xls(contenuto, foglio)
    if formato == "parquet":
        return _leggi_parquet(contenuto)
    return _leggi_csv(_bytes(contenuto))


def fogli_excel(sorgente: Any, nome_file: str | None = None) -> list[str]:
    """Nomi dei fogli di un file Excel (.xlsx, .xlsm; .xls solo con xlrd). Lista vuota per CSV e Parquet."""
    formato, contenuto = _prepara(sorgente, nome_file)
    if formato == "excel":
        wb = _apri_excel(contenuto)
        try:
            return list(wb.sheetnames)
        finally:
            wb.close()
    if formato == "xls":
        if not _xlrd_presente():
            raise ErroreLettura(_MSG_XLS)
        fonte = contenuto if isinstance(contenuto, Path) else _io.BytesIO(contenuto)
        with pd.ExcelFile(fonte, engine="xlrd") as xl:
            return [str(n) for n in xl.sheet_names]
    return []
