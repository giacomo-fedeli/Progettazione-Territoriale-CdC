"""Genera i dati dimostrativi sintetici in ``data/sample/``.

Uso (dalla cartella del repository):

    python scripts/genera_demo.py
    python scripts/genera_demo.py --cartella altra/cartella

Tutti i dati sono inventati dal generatore `ptcdc.synth` (licenza CC0): nessuna riga viene da dati reali.
Con gli stessi semi il risultato è sempre lo stesso.
"""
from __future__ import annotations

import argparse
import re
import zipfile
from datetime import date, datetime, time
from pathlib import Path

import pandas as pd

from ptcdc import synth

RADICE = Path(__file__).resolve().parents[1]
CARTELLA = RADICE / "data" / "sample"

# Parametri dei due dataset dimostrativi
DEMO_EMUR = {"n_giorni": 365, "inizio": "2025-01-01", "accessi_giorno": 250, "strutture": 3,
             "provincia": "PV", "stile": "emur", "seme": 42}
DEMO_ALTERNATIVO = {"n_giorni": 184, "inizio": "2025-07-01", "accessi_giorno": 180, "strutture": 2,
                    "provincia": "BG", "stile": "alternativo", "seme": 7}
RIGHE_PICCOLO = 5000

# Colonne del file Excel ridotto scritte come date e ore vere di Excel (come nei file di origine tipici).
_DATE_EMUR = ("data", "data_prcar", "data_dim")
_ORE_EMUR = ("ora", "ora_prcar", "ora_dim")


def _per_excel(df: pd.DataFrame) -> pd.DataFrame:
    """Date come date di Excel, codici come testo (le ore si sistemano dopo, cella per cella)."""
    out = df.copy().astype(object).where(df.notna(), None)
    for c in _DATE_EMUR:
        out[c] = [None if v is None else date.fromisoformat(v) for v in out[c]]
    return out


def scrivi_excel(df: pd.DataFrame, percorso: Path, foglio: str = "accessi") -> None:
    """Scrive il foglio con openpyxl: codici come celle di testo, date e ore con formato leggibile."""
    from openpyxl.utils import get_column_letter

    tabella = _per_excel(df)
    with pd.ExcelWriter(percorso, engine="openpyxl", date_format="YYYY-MM-DD") as w:
        tabella.to_excel(w, sheet_name=foglio, index=False)
        ws = w.sheets[foglio]
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for j, col in enumerate(df.columns, start=1):
            lettera = get_column_letter(j)
            ws.column_dimensions[lettera].width = max(10, min(32, len(col) + 2))
            if col in _ORE_EMUR:
                formato = "hh:mm:ss"
            elif col in _DATE_EMUR:
                formato = "yyyy-mm-dd"
            elif str(df[col].dtype) == "string":
                formato = "@"     # codici: celle di testo
            else:
                formato = None
            for cella in ws[lettera][1:]:
                if cella.value == "":
                    cella.value = None                                  # vuoto vero, non testo vuoto
                elif col in _ORE_EMUR and isinstance(cella.value, str):
                    cella.value = time.fromisoformat(cella.value)   # pandas scrive le ore come testo
                if formato:
                    cella.number_format = formato
        w.book.properties.creator = "ptcdc.synth"
        w.book.properties.created = w.book.properties.modified = datetime(2025, 1, 1)
    xlsx_stabile(percorso)


_DATA_ZIP = (2025, 1, 1, 0, 0, 0)
_MODIFICATO = re.compile(rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)")


def xlsx_stabile(percorso: Path) -> None:
    """Riscrive il file Excel con date fisse (nello zip e nelle proprietà).

    openpyxl scrive l'ora del salvataggio: senza questo passo ogni rigenerazione cambierebbe i byte
    del file anche con gli stessi dati.
    """
    tmp = percorso.with_name(percorso.name + ".tmp")
    with zipfile.ZipFile(percorso) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dati = src.read(info)
            if info.filename == "docProps/core.xml":
                dati = _MODIFICATO.sub(rb"\g<1>2025-01-01T00:00:00Z\g<2>", dati)
            nuovo = zipfile.ZipInfo(info.filename, date_time=_DATA_ZIP)
            nuovo.compress_type = zipfile.ZIP_DEFLATED
            nuovo.create_system = 0
            nuovo.external_attr = info.external_attr
            dst.writestr(nuovo, dati)
    tmp.replace(percorso)


def _it(x: float, decimali: int = 0) -> str:
    """Numero in formato italiano: 90.842 oppure 2,9."""
    testo = f"{x:,.{decimali}f}"
    return testo.replace(",", "_").replace(".", ",").replace("_", ".")


def _periodo(date: pd.Series) -> str:
    d = pd.to_datetime(date, format="%Y-%m-%d")
    return f"{d.min():%d/%m/%Y} - {d.max():%d/%m/%Y}"


def _leggimi(emur: pd.DataFrame, alt: pd.DataFrame, strutture: pd.DataFrame, file_mb: dict[str, float]) -> str:
    periodo_alt = pd.to_datetime(alt["ArrivalDateTime"], format="%d/%m/%Y %H:%M")
    righe_str = "\n".join(f"| `{r.codice_struttura}` | {r.nome} | `{r.comune_sede}` | {r.tipo} |"
                          for r in strutture.itertuples())
    return f"""# Dati dimostrativi

Questi file servono a provare lo strumento senza dati reali.

**Sono dati sintetici.** Li ha creati il generatore `ptcdc.synth` con distribuzioni plausibili
(ore, giorni, stagione, triage, età, esiti, tempi, diagnosi, valore delle prestazioni).
Nessuna riga viene da dati reali. Pazienti, codici delle strutture e nomi delle strutture sono inventati.
I comuni sono veri (codici ISTAT pubblici) perché servono per le mappe e per i tassi.

Licenza: **CC0 1.0** (pubblico dominio). Si possono usare, modificare e ridistribuire liberamente.

## File

| File | Contenuto | Righe | MB |
|---|---|---:|---:|
| `accessi_demo_emur.csv.gz` | Tracciato EMUR (25 colonne), periodo {_periodo(emur["data"])}, {emur["codice_istituto"].nunique()} strutture, provincia {DEMO_EMUR["provincia"]}. CSV UTF-8 compresso, separatore virgola. | {_it(len(emur))} | {_it(file_mb["emur"], 1)} |
| `accessi_demo_emur_piccolo.xlsx` | Le prime {_it(RIGHE_PICCOLO)} righe dello stesso file in Excel. Codici come celle di testo, date e ore come celle di Excel. | {_it(min(RIGHE_PICCOLO, len(emur)))} | {_it(file_mb["piccolo"], 1)} |
| `accessi_demo_alternativo.csv` | Schema diverso per provare la mappatura automatica: intestazioni in inglese, data e ora in una colonna (`gg/mm/aaaa hh:mm`), triage 1-5, diagnosi con il punto, comune a volte scritto per nome, niente cittadinanza e ticket. Periodo {periodo_alt.min():%d/%m/%Y} - {periodo_alt.max():%d/%m/%Y}, {alt["Facility"].nunique()} strutture, provincia {DEMO_ALTERNATIVO["provincia"]}. Separatore punto e virgola, virgola decimale. | {_it(len(alt))} | {_it(file_mb["alternativo"], 1)} |
| `strutture_demo.csv` | Strutture del file EMUR: codice, nome inventato, comune sede (codice ISTAT), tipo. | {len(strutture)} | {_it(file_mb["strutture"], 2)} |

Strutture del file EMUR:

| Codice | Nome | Comune sede | Tipo |
|---|---|---|---|
{righe_str}

## Anomalie inserite di proposito

Per mostrare i controlli di qualità il generatore inserisce poche anomalie (quote basse):
dimissione mancante (soprattutto esito 7, abbandono durante gli accertamenti), triage mancante,
diagnosi principale mancante, codici di residenza a 4 o 5 cifre o non validi, pochi pazienti con due sessi
diversi, permanenze oltre 72 ore, regime con ticket ma ticket zero.

## Come rigenerarli

```
python scripts/genera_demo.py
```

Semi usati: {DEMO_EMUR["seme"]} (EMUR) e {DEMO_ALTERNATIVO["seme"]} (alternativo).
Con gli stessi semi e la stessa versione del pacchetto i dati sono identici.
"""


def main(cartella: Path = CARTELLA) -> dict[str, Path]:
    cartella.mkdir(parents=True, exist_ok=True)
    percorsi = {
        "emur": cartella / "accessi_demo_emur.csv.gz",
        "piccolo": cartella / "accessi_demo_emur_piccolo.xlsx",
        "alternativo": cartella / "accessi_demo_alternativo.csv",
        "strutture": cartella / "strutture_demo.csv",
        "leggimi": cartella / "LEGGIMI.md",
    }

    strutture = synth.genera_strutture(DEMO_EMUR["provincia"], DEMO_EMUR["strutture"])
    emur = synth.genera(**{**DEMO_EMUR, "strutture": strutture})
    # fine riga "\n" su ogni sistema: stessi byte su Windows, Linux e macOS
    emur.to_csv(percorsi["emur"], index=False, encoding="utf-8", lineterminator="\n",
                compression={"method": "gzip", "compresslevel": 9, "mtime": 0})
    scrivi_excel(emur.head(RIGHE_PICCOLO), percorsi["piccolo"])
    strutture.to_csv(percorsi["strutture"], index=False, encoding="utf-8", lineterminator="\n")

    alt = synth.genera(**DEMO_ALTERNATIVO)
    alt.to_csv(percorsi["alternativo"], index=False, sep=";", decimal=",", encoding="utf-8", lineterminator="\n")

    mb = {k: p.stat().st_size / 1e6 for k, p in percorsi.items() if p.exists()}
    percorsi["leggimi"].write_text(_leggimi(emur, alt, strutture, mb), encoding="utf-8", newline="\n")

    totale = sum(p.stat().st_size for p in percorsi.values()) / 1e6
    print(f"EMUR: {_it(len(emur))} righe; alternativo: {_it(len(alt))} righe; totale {_it(totale, 1)} MB in {cartella}")
    return percorsi


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Genera i dati dimostrativi sintetici.")
    ap.add_argument("--cartella", type=Path, default=CARTELLA, help="cartella di destinazione")
    main(ap.parse_args().cartella)
