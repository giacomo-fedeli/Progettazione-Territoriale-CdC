# Dati dimostrativi

Questi file servono a provare lo strumento senza dati reali.

**Sono dati sintetici.** Li ha creati il generatore `ptcdc.synth` con distribuzioni plausibili
(ore, giorni, stagione, triage, età, esiti, tempi, diagnosi, valore delle prestazioni).
Nessuna riga viene da dati reali. Pazienti, codici delle strutture e nomi delle strutture sono inventati.
I comuni sono veri (codici ISTAT pubblici) perché servono per le mappe e per i tassi.

Licenza: **CC0 1.0** (pubblico dominio). Si possono usare, modificare e ridistribuire liberamente.

## File

| File | Contenuto | Righe | MB |
|---|---|---:|---:|
| `accessi_demo_emur.csv.gz` | Tracciato EMUR (25 colonne), periodo 01/01/2025 - 31/12/2025, 3 strutture, provincia PV. CSV UTF-8 compresso, separatore virgola. | 90.842 | 2,9 |
| `accessi_demo_emur_piccolo.xlsx` | Le prime 5.000 righe dello stesso file in Excel. Codici come celle di testo, date e ore come celle di Excel. | 5.000 | 0,6 |
| `accessi_demo_alternativo.csv` | Schema diverso per provare la mappatura automatica: intestazioni in inglese, data e ora in una colonna (`gg/mm/aaaa hh:mm`), triage 1-5, diagnosi con il punto, comune a volte scritto per nome, niente cittadinanza e ticket. Periodo 01/07/2025 - 31/12/2025, 2 strutture, provincia BG. Separatore punto e virgola, virgola decimale. | 33.200 | 3,2 |
| `strutture_demo.csv` | Strutture del file EMUR: codice, nome inventato, comune sede (codice ISTAT), tipo. | 3 | 0,00 |

Strutture del file EMUR:

| Codice | Nome | Comune sede | Tipo |
|---|---|---|---|
| `PS01` | PS Ospedale A | `018110` | generale |
| `PS02` | PS Ospedale B | `018177` | generale |
| `PS03` | PS Ospedale C | `018182` | generale |

## Anomalie inserite di proposito

Per mostrare i controlli di qualità il generatore inserisce poche anomalie (quote basse):
dimissione mancante (soprattutto esito 7, abbandono durante gli accertamenti), triage mancante,
diagnosi principale mancante, codici di residenza a 4 o 5 cifre o non validi, pochi pazienti con due sessi
diversi, permanenze oltre 72 ore, regime con ticket ma ticket zero.

## Come rigenerarli

```
python scripts/genera_demo.py
```

Semi usati: 42 (EMUR) e 7 (alternativo).
Con gli stessi semi e la stessa versione del pacchetto i dati sono identici.
