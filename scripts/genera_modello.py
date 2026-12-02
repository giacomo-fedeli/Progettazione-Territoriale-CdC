"""Genera il modello di tabella degli accessi da scaricare (``data/templates/``).

Uso (dalla cartella del repository):

    python scripts/genera_modello.py

File prodotti:
- ``modello_accessi.xlsx``: foglio "accessi" con i nomi canonici dei campi (`ptcdc.schema.CAMPI`) e 3 righe
  di esempio inventate; foglio "guida" con nome, etichetta, livello, gruppo, descrizione, alias principali, esempio;
- ``modello_accessi.csv``: intestazioni e righe di esempio (UTF-8, separatore virgola).

Le colonne vengono da `schema.py`: se lo schema cambia, basta rigenerare i file.
"""
from __future__ import annotations

import argparse
import re
import zipfile
from datetime import date, datetime, time
from pathlib import Path

import pandas as pd

from ptcdc import riferimenti, schema

RADICE = Path(__file__).resolve().parents[1]
CARTELLA = RADICE / "data" / "templates"
N_ALIAS = 6           # alias mostrati nella guida
PROVINCIA_ESEMPIO = "PV"

# Tre accessi inventati: verde dimesso a domicilio, giallo ricoverato, bianco con ticket.
# I comuni di residenza vengono dai tre comuni più popolosi della provincia di esempio.
_ESEMPI: tuple[dict[str, str], ...] = (
    {"id_accesso": "A0000001", "codice_struttura": "PS01", "id_paziente": "P0000001", "sesso": "2",
     "anno_nascita": "1978", "data_nascita": "1978-02-10", "eta": "47", "cittadinanza": "100",
     "dt_arrivo": "2025-03-14 09:42", "dt_presa_carico": "2025-03-14 10:19", "dt_dimissione": "2025-03-14 12:40",
     "modalita_arrivo": "3", "responsabile_invio": "6", "problema_principale": "10", "triage_ingresso": "V",
     "triage_uscita": "V", "esito": "1", "reparto_ricovero": "", "regime_erogazione": "1", "ticket": "0",
     "diagnosi_principale": "84500", "diagnosi_secondaria": "", "n_prestazioni": "6",
     "valore_prestazioni": "84.50"},
    {"id_accesso": "A0000002", "codice_struttura": "PS02", "id_paziente": "P0000002", "sesso": "1",
     "anno_nascita": "1949", "data_nascita": "1949-01-22", "eta": "76", "cittadinanza": "100",
     "dt_arrivo": "2025-06-03 18:05", "dt_presa_carico": "2025-06-03 18:21", "dt_dimissione": "2025-06-04 01:37",
     "modalita_arrivo": "1", "responsabile_invio": "5", "problema_principale": "05", "triage_ingresso": "G",
     "triage_uscita": "G", "esito": "2", "reparto_ricovero": "08", "regime_erogazione": "1", "ticket": "0",
     "diagnosi_principale": "78650", "diagnosi_secondaria": "4019", "n_prestazioni": "24",
     "valore_prestazioni": "312.80"},
    {"id_accesso": "A0000003", "codice_struttura": "PS01", "id_paziente": "P0000003", "sesso": "2",
     "anno_nascita": "2001", "data_nascita": "2001-03-02", "eta": "24", "cittadinanza": "235",
     "dt_arrivo": "2025-11-20 15:30", "dt_presa_carico": "2025-11-20 16:48", "dt_dimissione": "2025-11-20 17:25",
     "modalita_arrivo": "3", "responsabile_invio": "6", "problema_principale": "23", "triage_ingresso": "B",
     "triage_uscita": "B", "esito": "1", "reparto_ricovero": "", "regime_erogazione": "2", "ticket": "25",
     "diagnosi_principale": "V700", "diagnosi_secondaria": "", "n_prestazioni": "2",
     "valore_prestazioni": "31.20"},
)
# Campi data e ora separati: si riempiono dalle colonne data e ora uniche.
_DA_DATA_ORA = {"arrivo": "dt_arrivo", "presa_carico": "dt_presa_carico", "dimissione": "dt_dimissione"}


def righe_esempio() -> pd.DataFrame:
    """Le righe di esempio con tutte le colonne di `schema.CAMPI` (testo, vuoto = non compilato)."""
    com = riferimenti.comuni()
    com = com[com["sigla_prov"] == PROVINCIA_ESEMPIO].sort_values("pop_tot", ascending=False)
    comuni = com["cod_istat"].head(len(_ESEMPI)).tolist()
    righe = []
    for es, comune in zip(_ESEMPI, comuni, strict=True):
        r = dict(es, comune_residenza=comune)
        for gruppo, campo_dt in _DA_DATA_ORA.items():
            _, campo_data, campo_ora = schema.GRUPPI_TEMPO[gruppo]
            r[campo_data], r[campo_ora] = r[campo_dt].split(" ")
        righe.append(r)
    nomi = [c.nome for c in schema.CAMPI]
    df = pd.DataFrame(righe).reindex(columns=nomi).astype("string")
    return df.mask(df == "")


def guida(esempi: pd.DataFrame) -> pd.DataFrame:
    """Una riga per campo: nome, etichetta, livello, gruppo, descrizione, alias principali, esempio."""
    righe = []
    for c in schema.CAMPI:
        alias = [a for a in c.alias if a != c.nome][:N_ALIAS]
        valori = esempi[c.nome].dropna() if c.nome in esempi else pd.Series(dtype="string")
        righe.append({
            "nome": c.nome, "etichetta": c.etichetta, "livello": c.livello, "gruppo": c.gruppo,
            "descrizione": c.descrizione, "alias principali": ", ".join(alias),
            "esempio": valori.iloc[0] if len(valori) else c.esempio,
        })
    return pd.DataFrame(righe).astype("string")


def _valore_excel(campo: schema.Campo, v):
    """Valore della cella: date e ore vere di Excel, numeri come numeri, codici come testo."""
    if v is None or pd.isna(v):
        return None
    if campo.tipo == schema.DATETIME:
        return datetime.strptime(v, "%Y-%m-%d %H:%M")
    if campo.tipo == schema.DATE:
        return date.fromisoformat(v)
    if campo.tipo == schema.TIME:
        return time.fromisoformat(v)
    if campo.tipo == schema.INT:
        return int(v)
    if campo.tipo == schema.FLOAT:
        return float(v)
    return str(v)


_FORMATI = {schema.DATETIME: "yyyy-mm-dd hh:mm", schema.DATE: "yyyy-mm-dd", schema.TIME: "hh:mm",
            schema.CODE: "@", schema.ID: "@"}
_COLORI = {schema.OBBLIGATORIO: "F4CCCC", schema.CONSIGLIATO: "FFF2CC", schema.FACOLTATIVO: "E7E6E6"}
_RIGHE_FORMATTATE = 1000   # righe vuote già impostate come testo per i codici


def scrivi_xlsx(esempi: pd.DataFrame, tab_guida: pd.DataFrame, percorso: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "accessi"
    for j, campo in enumerate(schema.CAMPI, start=1):
        cella = ws.cell(row=1, column=j, value=campo.nome)
        cella.font = Font(bold=True)
        cella.fill = PatternFill("solid", fgColor=_COLORI.get(campo.livello, "FFFFFF"))
        formato = _FORMATI.get(campo.tipo)
        for i, v in enumerate(esempi[campo.nome].tolist(), start=2):
            c = ws.cell(row=i, column=j, value=_valore_excel(campo, v))
            if formato:
                c.number_format = formato
        if formato == "@":   # le righe vuote restano testo: gli zeri iniziali dei codici non si perdono
            for i in range(len(esempi) + 2, _RIGHE_FORMATTATE + 2):
                ws.cell(row=i, column=j).number_format = "@"
        ws.column_dimensions[get_column_letter(j)].width = max(12, min(30, len(campo.nome) + 3))
    ws.freeze_panes = "A2"

    wg = wb.create_sheet("guida")
    larghezze = {"nome": 22, "etichetta": 32, "livello": 13, "gruppo": 15, "descrizione": 70,
                 "alias principali": 55, "esempio": 18}
    for j, col in enumerate(tab_guida.columns, start=1):
        c = wg.cell(row=1, column=j, value=col)
        c.font = Font(bold=True)
        wg.column_dimensions[get_column_letter(j)].width = larghezze.get(col, 15)
    for i, riga in enumerate(tab_guida.itertuples(index=False), start=2):
        for j, v in enumerate(riga, start=1):
            c = wg.cell(row=i, column=j, value=None if pd.isna(v) else str(v))
            c.number_format = "@"
            c.alignment = Alignment(wrap_text=True, vertical="top")
        wg.cell(row=i, column=3).fill = PatternFill("solid", fgColor=_COLORI.get(tab_guida.iloc[i - 2]["livello"],
                                                                                "FFFFFF"))
    wg.freeze_panes = "B2"
    wb.properties.creator = "ptcdc"
    wb.properties.created = wb.properties.modified = datetime(2025, 1, 1)
    wb.save(percorso)
    xlsx_stabile(percorso)


_DATA_ZIP = (2025, 1, 1, 0, 0, 0)
_MODIFICATO = re.compile(rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)")


def xlsx_stabile(percorso: Path) -> None:
    """Riscrive il file Excel con date fisse (nello zip e nelle proprietà): stessi dati, stessi byte."""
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


def main(cartella: Path = CARTELLA) -> dict[str, Path]:
    cartella.mkdir(parents=True, exist_ok=True)
    esempi = righe_esempio()
    tab_guida = guida(esempi)
    percorsi = {"xlsx": cartella / "modello_accessi.xlsx", "csv": cartella / "modello_accessi.csv"}
    scrivi_xlsx(esempi, tab_guida, percorsi["xlsx"])
    esempi.to_csv(percorsi["csv"], index=False, encoding="utf-8", lineterminator="\n")
    print(f"Modello con {len(schema.CAMPI)} colonne e {len(esempi)} righe di esempio in {cartella}")
    return percorsi


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Genera il modello di tabella degli accessi.")
    ap.add_argument("--cartella", type=Path, default=CARTELLA, help="cartella di destinazione")
    main(ap.parse_args().cartella)
