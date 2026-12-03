# Progettazione Territoriale CdC

**Dagli accessi di Pronto Soccorso alla progettazione delle Case della Comunità.**

Carichi la tabella degli accessi di uno o più Pronto Soccorso (un periodo qualsiasi, anche milioni di righe).
Lo strumento la controlla, la ripulisce, costruisce un modello a stella e risponde a domande concrete:

- quanti accessi, quando, da dove, con quali attese e permanenze;
- quanta parte della domanda potrebbe essere gestita da una **Casa della Comunità** (DM 77/2022);
- dove aprire le sedi, quante, hub o spoke, con quali costi e quale distanza per i cittadini;
- come si confronta la rete proposta con una rete di riferimento;
- quanti medici servono in PS, turno per turno, con e senza la deviazione verso le CdC.

Pensato per direzioni sanitarie e di distretto, uffici di programmazione, ricercatori, personale del PS e consulenti.

> *English summary.* An open toolkit that turns Emergency Department access records into a validated star schema,
> quality indicators, an estimate of the demand manageable by Italian community health centres (*Case della Comunità*),
> an optimised network of sites (exact p-median) and queue-based staffing models. Python library + Streamlit app + Power BI export.

## Cosa fa

| Passo | Cosa succede |
|---|---|
| **1. Carica** | CSV (anche compressi), Excel (scelta del foglio) o Parquet. Separatore e codifica rilevati da soli. |
| **2. Mappa** | Le colonne vengono riconosciute anche con nomi diversi: tracciato EMUR, nomi abbreviati, nomi inglesi, oppure dai valori (date, ICD-9-CM, codici ISTAT, triage). Si può correggere e salvare un profilo. |
| **3. Controlla** | Rapporto di compatibilità: punteggio, stato di ogni campo, controlli logici, analisi che si possono fare con le colonne disponibili. |
| **4. Elabora** | Date e ore, durate, età e fasce, codici normalizzati (anche codici di comuni soppressi o fusi), triage a 4 colori o a 5 livelli, pseudonimizzazione dei pazienti. Nessuna riga cancellata: le anomalie diventano segnalazioni. |
| **5. Analizza** | Indicatori, flussi, attese e permanenze, presenze ora per ora, territorio con tassi grezzi e standardizzati, ritorni entro 72 ore, utenti frequenti, diagnosi. |
| **6. Progetta** | Domanda compatibile con le CdC (regole modificabili, tre classi, motivo per ogni accesso, scenari), rete ottimale delle sedi, confronto con una rete di riferimento, modelli di coda e personale. |
| **7. Esporta** | Modello a stella in Parquet, CSV o Excel con manifest e dizionario dei dati, pronto per Power BI; versione "pubblicabile" con sole tabelle aggregate. |

## Prova subito

### Con i dati dimostrativi

I dati in [`data/sample`](data/sample) sono **sintetici**: inventati da un generatore, con distribuzioni realistiche.

```bash
git clone https://github.com/giacomo-fedeli/Progettazione-Territoriale-CdC.git
cd Progettazione-Territoriale-CdC
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[app]"
streamlit run streamlit_app.py
```

Nella pagina iniziale premi **Prova con i dati dimostrativi**.

### Con i tuoi dati

Usa lo strumento **sul tuo computer o sui server del tuo ente**: i dati restano lì, l'app non invia nulla a servizi esterni.
La guida alle colonne è nell'app (pagina *Guida alle colonne*) e nel modello [`data/templates/modello_accessi.xlsx`](data/templates/modello_accessi.xlsx).

Campi minimi: **data e ora di arrivo**. Con più colonne si attivano più analisi:

| Analisi | Colonne necessarie |
|---|---|
| Volumi e calendario | arrivo |
| Attese | arrivo, presa in carico |
| Permanenza e presenze orarie | arrivo, dimissione |
| Ritorni e utenti frequenti | identificativo paziente |
| Territorio e tassi | comune di residenza (codice ISTAT o nome) |
| Domanda CdC | triage, esito (meglio anche diagnosi ICD-9-CM e tempi) |
| Rete CdC | come sopra + comune di residenza |
| Code e personale | arrivo (meglio con il codice della struttura) |

### Da riga di comando

```bash
ptcdc valida accessi.xlsx                 # rapporto di compatibilità
ptcdc elabora accessi.xlsx --out risultati --formati parquet,csv
ptcdc sintetico --out prova.csv --giorni 365 --provincia BG
ptcdc mappatura accessi.csv --out mappatura.yaml
```

### Come libreria Python

```python
from ptcdc import io, pipeline, kpi, cdc

grezzo = io.leggi_tabella("accessi.xlsx")
ris = pipeline.esegui(grezzo, preset_cdc="originale")   # mappatura automatica
print(ris.rapporto.verdetto, ris.rapporto.punteggio)
print(kpi.panoramica(ris.fact))
print(cdc.riepilogo_classi(ris.fact))
```

## Privacy

- La **demo online usa solo dati sintetici**. Non caricare dati reali su servizi pubblici.
- In locale i dati restano in memoria; nulla viene salvato o inviato.
- Gli identificativi dei pazienti vengono **pseudonimizzati** (HMAC-SHA256 con una chiave di sessione).
- L'app mostra solo **dati aggregati**, mai righe di singoli pazienti.
- Le esportazioni "pubblicabili" contengono solo aggregati, con le celle sotto soglia oscurate.
- Lo strumento serve alla **programmazione a livello di popolazione**: non dà indicazioni su singoli pazienti.

## Metodo in breve

- **Tempi**: mediana e 90° percentile, mai la media. Attesa = arrivo → presa in carico; permanenza = arrivo → dimissione.
- **Triage**: accetta i codici a colori e i 5 livelli delle linee di indirizzo nazionali del 2019; la corrispondenza tra i due sistemi è un parametro modificabile.
- **Territorio**: tassi annui per 1.000 residenti (popolazione ISTAT) e tassi standardizzati per età con la popolazione standard europea 2013.
- **Domanda CdC**: ogni criterio (triage, diagnosi, esito, durata, ...) dà vero / falso / non valutabile; l'accesso è *compatibile*, *non compatibile* o *non classificabile*. Le regole sono preset YAML modificabili.
- **Rete**: p-median esatto (programmazione lineare intera con HiGHS), scelta del numero di sedi sulla copertura entro X km, hub se il bacino supera 40.000 abitanti (DM 77/2022), capacità, personale e costi con ipotesi esplicite. Nei territori ampi lo strumento aggiunge un candidato nelle aree isolate e calcola il numero minimo di sedi per restare entro la distanza massima.
- **Code**: modello M/M/c (Erlang C) per struttura e turno, medici minimi per un'attesa obiettivo.

Il registro dei parametri ([`src/ptcdc/config/parametri.yaml`](src/ptcdc/config/parametri.yaml)) indica per ogni valore unità, fonte e se è un'ipotesi.

## Struttura del progetto

```
src/ptcdc/        libreria Python (lettura, mappatura, trasformazione, indicatori, CdC, rete, code, esportazione)
streamlit_app.py  applicazione web (pagine in app_pages/, funzioni comuni in app_lib/)
data/sample/      dati sintetici dimostrativi (CC0)
data/templates/   modello delle colonne
docs/             documentazione
tests/            test automatici
scripts/          dati di riferimento ISTAT e dati dimostrativi
SCALETTA.md       piano di lavoro e stato di avanzamento
```

## Fonti dei dati di riferimento

- ISTAT: confini dei comuni al 1/1/2026, popolazione residente per età (POSAS), traslazione dei codici dei comuni, elenco degli Stati esteri. Licenza CC BY 4.0.
- Codifiche del flusso nazionale di emergenza-urgenza (EMUR) e linee di indirizzo nazionali sul triage (2019).
- Popolazione standard europea 2013 (Eurostat).

## Stato

Versione **0.1 in sviluppo**. Il piano completo, con ciò che è fatto e ciò che manca, è in [`SCALETTA.md`](SCALETTA.md).

## Licenza

Da definire.
