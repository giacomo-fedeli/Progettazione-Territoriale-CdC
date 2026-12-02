"""Genera docs/guida-colonne.md dallo schema dei campi (src/ptcdc/schema.py).

Uso: python scripts/genera_guida_colonne.py
La guida resta così sempre allineata a ciò che la libreria riconosce davvero.
"""
from __future__ import annotations

from pathlib import Path

from ptcdc import schema

RADICE = Path(__file__).resolve().parents[1]
GRUPPI = {"identificazione": "Identificazione", "paziente": "Paziente", "tempi": "Tempi", "accesso": "Accesso",
          "clinica": "Clinica", "economia": "Economia"}
REQ = {"arrivo": "data e ora di arrivo", "presa_carico": "presa in carico", "dimissione": "dimissione",
       "eta": "età (o anno o data di nascita)"}


def _requisito(alternative: tuple[str, ...]) -> str:
    nomi = [REQ.get(a, schema.CAMPI_PER_NOME[a].etichetta.lower() if a in schema.CAMPI_PER_NOME else a)
            for a in alternative]
    return " oppure ".join(nomi)


def genera() -> str:
    righe = [
        "# Guida alle colonne",
        "",
        "Il file deve avere **una riga per ogni accesso** in Pronto Soccorso. I nomi delle colonne possono essere",
        "diversi da quelli indicati: lo strumento li riconosce dagli alias e, se serve, dai valori.",
        "Data e ora possono stare nella stessa colonna oppure in due colonne separate.",
        "I codici (ISTAT, ICD-9-CM, struttura, esito, triage) vanno lasciati come testo: gli zeri iniziali contano.",
        "",
        "Livelli: **obbligatorio** (senza non si può elaborare), **consigliato** (attiva le analisi principali),",
        "**facoltativo** (arricchisce i risultati).",
        "",
        "Modello da compilare: [`data/templates/modello_accessi.xlsx`](../data/templates/modello_accessi.xlsx).",
        "",
        "_File generato da `scripts/genera_guida_colonne.py`: non modificarlo a mano._",
        "",
    ]
    for gruppo, titolo in GRUPPI.items():
        campi = [c for c in schema.CAMPI if c.gruppo == gruppo]
        if not campi:
            continue
        righe += [f"## {titolo}", "", "| Campo | Livello | Descrizione | Esempio | Alcuni nomi riconosciuti |",
                  "|---|---|---|---|---|"]
        for c in campi:
            alias = ", ".join(f"`{a}`" for a in c.alias[:6])
            righe.append(f"| **{c.etichetta}** (`{c.nome}`) | {c.livello} | {c.descrizione} | `{c.esempio}` | {alias} |")
        righe.append("")
    righe += ["## Analisi e colonne necessarie", "", "| Analisi | Serve | Consigliato |", "|---|---|---|"]
    for m in schema.MODULI:
        serve = "; ".join(_requisito(r) for r in m.requisiti)
        cons = "; ".join(_requisito(r) for r in m.consigliati) or "-"
        righe.append(f"| **{m.etichetta}**: {m.descrizione} | {serve} | {cons} |")
    righe.append("")
    return "\n".join(righe)


if __name__ == "__main__":
    out = RADICE / "docs" / "guida-colonne.md"
    out.write_text(genera(), encoding="utf-8")
    print(f"scritto {out}")
