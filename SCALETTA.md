# Scaletta del progetto

Questo è il file principale di lavoro. Dice cosa stiamo costruendo, in che ordine e a che punto siamo.
Ogni voce ha una casella: `[x]` fatto, `[ ]` da fare, `[~]` in corso.

## 1. Obiettivo

Uno strumento aperto che parte dagli **accessi di Pronto Soccorso** e aiuta a progettare l'assistenza sul territorio, in particolare le **Case della Comunità** (DM 77/2022).

L'utente carica una tabella degli accessi (una riga per accesso). Lo strumento:

1. controlla se la tabella è compatibile e spiega cosa manca;
2. riconosce le colonne anche con nomi diversi e propone la mappatura;
3. pulisce e converte i dati in automatico (date, codici, durate, età, comuni);
4. costruisce le dimensioni (calendario, ore e turni, fasce d'età, triage, esiti, diagnosi, comuni con popolazione e coordinate, cittadinanza, strutture, pazienti);
5. calcola indicatori, domanda potenziale per le CdC, rete ottimale delle sedi, modelli di coda e personale;
6. esporta un modello a stella pronto per Power BI o per altri strumenti.

Deve funzionare con periodi diversi (sei mesi, un anno, più anni), con molti più accessi, con più strutture e con schemi simili ma non identici.

Utenti tipo: direzioni sanitarie e di distretto, uffici di programmazione, ricercatori, personale del PS, consulenti.

## 2. Principi

- **Privacy prima di tutto.** Online girano solo dati sintetici. I dati reali si elaborano in locale o nel browser. Gli identificativi dei pazienti vengono pseudonimizzati. Nelle esportazioni "pubblicabili" le celle piccole vengono oscurate.
- **Nessuna riga cancellata.** Le anomalie diventano colonne `flag_*`. I totali restano sempre completi.
- **I codici restano testo.** Gli zeri iniziali contano (ISTAT, ICD-9-CM, codici struttura). Questo era l'errore principale del vecchio modello.
- **Niente numeri fissi nel codice.** Periodo, festivi, turni, soglie, costi e regole CdC vengono dai dati o dal registro dei parametri (`src/ptcdc/config/parametri.yaml`). Ogni parametro ha valore, unità, fonte e stato (fonte / ipotesi / non disponibile).
- **Regole leggibili.** La compatibilità CdC è un motore di regole in YAML con più preset. Ogni accesso riceve classe e motivo.
- **Numeri tracciabili.** Ogni risultato si può ricalcolare. Ci sono test automatici con valori attesi.
- **Nessun riferimento a enti, loghi o persone** nel prodotto e nel repository.
- **Prima pronto e usabile, poi approfondito.** Si sviluppa in orizzontale: tutte le parti in versione semplice, poi si migliorano.

## 3. Architettura in breve

```
src/ptcdc/          libreria Python pura (nessun import di Streamlit), usabile anche da riga di comando
  schema.py         campi canonici in ingresso, alias, livelli (obbligatorio / consigliato / facoltativo)
  contract.py       colonne della tabella fatti standardizzata (il "contratto" tra i moduli)
  io.py             lettura CSV / Excel / Parquet, con rilevamento di separatore e codifica
  mapping.py        proposta automatica della mappatura colonne e valori, profili salvabili
  validate.py       rapporto di compatibilità e matrice delle analisi abilitate
  codes.py          sistemi di codifica (triage a colori e 2019, esiti EMUR, arrivi, invii, ...)
  transform.py      pulizia e conversioni, flag delle anomalie, pseudonimizzazione
  dims.py           dimensioni del modello a stella
  kpi.py            indicatori (volumi, attese, permanenza, ritorni, frequent user, territorio, presenze orarie)
  cdc.py            motore di regole CdC, imbuto, scenari
  network.py        rete CdC: p-median esatto, copertura, frontiera, costi, confronto con una rete di riferimento
  queues.py         Erlang C, personale minimo, priorità
  synth.py          generatore di dati sintetici realistici
  export.py         modello a stella in Parquet/CSV/Excel + manifest + dizionario dati
  pipeline.py       orchestrazione dei passi
  reference/        dati di riferimento pubblici (comuni ISTAT, confini, codifiche, regole ICD-9)
streamlit_app.py    applicazione web (pagine in app_pages/)
  config/         parametri predefiniti e preset delle regole CdC (YAML)
powerbi/            modello Power BI (PBIP) che legge la cartella esportata
docs/               guide per utenti e per chi sviluppa
tests/              test automatici
scripts/            strumenti (dati di riferimento, dati dimostrativi)
```

Il contratto tecnico dettagliato (colonne, tipi, interfacce) è in [`docs/sviluppo/architettura.md`](docs/sviluppo/architettura.md).

## 4. Fasi

### Fase 0 · Pulizia (fatto il 28/11/2026)

- [x] Lettura completa del lavoro precedente, di progetti paralleli sullo stesso tema e delle buone pratiche (7 analisi, conservate fuori dal repository).
- [x] Cancellato il materiale non più utile (versioni intermedie, vecchi modelli Power BI, presentazioni, loghi); resta solo un archivio privato.
- [x] Dati reali spostati fuori dal repository, in una cartella privata usata solo per i test di confronto.
- [x] Nuovo repository con storia pulita, senza dati reali né riferimenti a enti o persone.
- [x] Dati di riferimento ISTAT per tutta Italia: 7.896 comuni, popolazione per età (2022), coordinate, confini semplificati, 819 codici storici (fusioni e cambi di codice dal 2014) collegati ai codici attuali, elenco completo degli Stati esteri.

### Fase 1 · Versione 0.1 "pronta e usabile"

Libreria:
- [x] Schema canonico dei campi con alias (nomi EMUR, nomi del vecchio progetto, nomi inglesi).
- [x] Lettura file (CSV con separatore e codifica automatici, Excel con scelta del foglio, Parquet).
- [x] Mappatura automatica delle colonne con punteggio di fiducia e analisi dei valori.
- [x] Rapporto di compatibilità: stato di ogni campo, qualità, controlli logici, analisi abilitate.
- [x] Sistemi di codifica con riconoscimento automatico (triage a colori o a 5 livelli, esiti, arrivi, invii, problema principale, cittadinanza, reparti).
- [x] Trasformazione: date e ore (anche numeri seriali Excel), durate, età e fasce, codici normalizzati, comuni (anche codici storici e nomi), flag delle anomalie.
- [x] Dimensioni: calendario con festivi calcolati per qualsiasi anno, ore e turni, fasce d'età, triage, esiti, arrivi, diagnosi con capitolo ICD-9-CM, comuni, cittadinanza, strutture, pazienti.
- [x] Indicatori principali e presenze orarie in PS.
- [x] Motore di regole CdC con preset (regole del progetto originale corrette, variante con problema principale, variante minima senza diagnosi), tre classi, motivo, imbuto, scenari di presa in carico.
- [x] Esportazione del modello a stella (Parquet, CSV, Excel) con manifest e dizionario dati.
- [x] Generatore di dati sintetici e due dataset dimostrativi (stile EMUR e stile "diverso" per provare la mappatura).

Applicazione (19 pagine):
- [x] Home con spiegazione, avviso privacy e pulsante "prova con dati dimostrativi".
- [x] Guida alle colonne con modello Excel scaricabile.
- [x] Percorso dati: carica → mappa → compatibilità → elabora (profili di mappatura salvabili).
- [x] Pagine di analisi: panoramica, flussi, attese e permanenza, territorio (mappa, tassi grezzi e standardizzati), pazienti e diagnosi.
- [x] Pagine CdC: domanda potenziale (regole modificabili, imbuto, motivi, scenari, orari, confronto tra preset), rete delle sedi, confronto con una rete di riferimento, code e personale.
- [x] Pagina esportazione (zip Parquet/CSV, Excel, versione pubblicabile) e pagine Metodo, Parametri, Privacy.
- [x] Filtri globali di periodo e struttura; nessuna tabella con righe di singoli accessi.

Qualità:
- [x] Test automatici della libreria e dell'app (419, verdi; l'app è provata con AppTest su tutte le pagine).
- [x] Confronto con i numeri di controllo di un dataset reale (vedi §7): tutti coincidono, anche rete e code.
- [x] README del repository e guida alle colonne generata dallo schema.
- [ ] Prova visiva nel browser da parte dell'utente.

### Fase 2 · Versione 0.2 "approfondimenti"

Le voci segnate sono pronte nella libreria e hanno la loro pagina nell'app.

- [x] Rete CdC: p-median esatto, copertura massima, scelta automatica del numero di sedi, frontiera 1..N, hub e spoke secondo DM 77, capacità, personale e costi con preset (basso / base / alto).
- [x] Rete robusta per territori ampi: candidati in più nelle aree isolate e numero minimo di sedi per stare entro la distanza massima (la frontiera parte da lì).
- [x] Confronto con una rete di riferimento caricata dall'utente (stessi criteri, scarto = proposta − riferimento).
- [x] Equità: distanza media e P90, quota entro X km o minuti, indice di Gini, comuni peggio serviti.
- [x] Matrice dei tempi di viaggio caricabile (per esempio le matrici ISTAT), con ripiego sulla distanza in linea d'aria per un fattore strada.
- [x] Modelli di coda per struttura e turno o per ora: Erlang C, medici minimi, scenario con deviazione verso le CdC, classi di priorità.
- [x] Tassi standardizzati per età (popolazione standard europea 2013) con intervalli di confidenza.
- [~] Griglia di sensibilità tra preset di regole CdC (confronto tra due preset fatto).
- [x] Registro dei parametri modificabile dall'app (con scarico e caricamento YAML).
- [ ] Modello Power BI (PBIP) che legge la cartella esportata, con misure principali e alcune pagine.
- [~] Documentazione di metodo (indicatori, domanda CdC, rete, code, limiti): pagina Metodo nell'app fatta; manca la versione in `docs/`.

### Fase 3 · Versione 0.3 "pubblicazione"

- [ ] Integrazione continua su GitHub (controllo stile e test a ogni modifica).
- [ ] Immagine Docker per l'uso in locale o nei server dell'ente.
- [ ] Demo pubblica su Streamlit Community Cloud con soli dati sintetici.
- [ ] Versione che gira nel browser (stlite) su GitHub Pages: i dati non lasciano il computer dell'utente.
- [ ] Interfaccia anche in inglese.
- [ ] CHANGELOG, versione 0.3.0, istruzioni di installazione.

### Fase 4 · Idee per dopo

- [ ] Previsione degli accessi (stagionalità, modelli ETS) e scenari futuri.
- [ ] Modulo facoltativo con l'algoritmo NYU (file scaricato dall'utente).
- [ ] Supporto ICD-10 e codifiche regionali (per esempio CEDIS).
- [ ] Rapporto PDF automatico ("atlante").
- [ ] Simulazione a eventi discreti del PS.
- [ ] Indici di area interna e fragilità per l'equità territoriale.
- [ ] `publiccode.yml` per il catalogo Developers Italia, DOI Zenodo, file di citazione.

## 5. Decisioni prese

| Decisione | Perché |
|---|---|
| Streamlit + libreria Python, Power BI come modello aggiuntivo | Streamlit permette caricamento, controlli e calcoli (ottimizzazione, code) che Power BI non fa da solo; Power BI resta utile a chi lo usa già. |
| Grafici con `st.echarts_chart`, mappe con `st.pydeck_chart` | Indicazioni ufficiali di Streamlit 1.67 per cruscotti operativi; nessuna dipendenza in più. |
| Ottimizzazione con `scipy.optimize.milp` (HiGHS) | Esatto, già incluso in SciPy, funziona anche nel browser. |
| Formato di scambio Parquet + manifest | Tipi conservati, file piccoli, Power BI lo legge in locale. |
| Codici sempre come testo | Evita la perdita degli zeri iniziali. |
| Regole CdC in YAML con preset | Ogni ente può adattarle senza toccare il codice. |
| Dati sintetici generati da noi (niente SDV) | SDV ha una licenza non aperta; un generatore parametrico è più sicuro e trasparente. |
| Demo online solo con dati sintetici | Streamlit Community Cloud ospita le app negli USA: i dati sanitari reali non devono andarci. |
| Il criterio "durata ≤ 2 ore" resta ma si può spegnere | Gli altri gruppi non lo usano; la durata dipende anche dall'affollamento del PS. |

## 6. Decisioni che spettano a te

- [ ] **Licenza.** Proposta: EUPL-1.2 (la licenza preferita dalla Pubblica Amministrazione italiana ed europea), documentazione CC BY 4.0, dati sintetici CC0. Alternativa: nessuna licenza per ora (tutti i diritti riservati).
- [ ] **Repository pubblico.** Serve per la demo gratuita e per GitHub Pages. La nuova storia non contiene dati reali.
- [ ] **Account Streamlit Community Cloud.** Il collegamento al repository si fa una volta dal tuo account.
- [ ] **Nome del prodotto** (per ora "Progettazione Territoriale CdC").

## 7. Numeri di controllo

Il test `tests/test_controllo_dati_utente.py` elabora un dataset reale e confronta i risultati con valori attesi scritti in un file YAML privato (variabile d'ambiente `PTCDC_CONTROLLO`). Né i dati né i valori attesi entrano nel repository.

Sul dataset reale usato per lo sviluppo coincidono tutti i controlli: numero di accessi e di pazienti, valore economico, accessi senza dimissione, codici bianchi in uscita, mediana e P90 di attesa e permanenza. Con le regole CdC originali e i codici trattati come testo, i compatibili risultano 32 in più rispetto al vecchio modello, che perdeva gli zeri iniziali dei codici ICD-9-CM.
