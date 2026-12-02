# Applicazione web (Streamlit)

Specifica dell'interfaccia. La logica sta tutta nella libreria `ptcdc`: l'app chiama le sue funzioni e mostra i risultati.

## 1. Struttura dei file

```
streamlit_app.py            punto di ingresso: configurazione pagina, stato, navigazione, barra laterale
app_pages/                  una pagina per file (script diretti, niente funzioni che avvolgono la pagina)
app_lib/
  stato.py                  inizializzazione di st.session_state, caricamento demo, esecuzione pipeline
  filtri.py                 filtri globali (periodo, strutture) e fact filtrata
  grafici.py                costruttori di opzioni ECharts (barre, linee, heatmap, sankey, imbuto, piramide)
  mappe.py                  mappe pydeck (coropleta comuni, sedi CdC, bacini)
  formati.py                numeri e date all'italiana (75.664; 9,84 mln €; 37 min; 2 h 58 min)
  componenti.py             riga di KPI, stato vuoto con invito a caricare i dati, note di metodo
.streamlit/config.toml      tema e limiti (niente enableAgentApi qui)
```

`streamlit_app.py` aggiunge `src/` a `sys.path` se `ptcdc` non è installato (serve su Streamlit Community Cloud).

## 2. Navigazione

`st.navigation` nella barra laterale, con sezioni:

| Sezione | Pagina (file) | Contenuto |
|---|---|---|
| (in alto) | Home (`home.py`) | A cosa serve, come funziona in 4 passi, avviso privacy, pulsante "Prova con i dati dimostrativi", stato dei dati caricati |
| (in alto) | Guida alle colonne (`guida_colonne.py`) | Tabella dei campi da `schema.CAMPI` (livello, descrizione, alias, esempio), analisi abilitate da `schema.MODULI`, download del modello Excel/CSV |
| Dati | Carica (`dati_carica.py`) | Caricamento file (CSV, CSV.GZ, Excel con scelta del foglio, Parquet), anteprima di sole intestazioni e tipi (niente righe di pazienti), oppure dati dimostrativi |
| Dati | Mappatura (`dati_mappatura.py`) | Proposta automatica con fiducia e motivo, modifica con `st.data_editor` o selectbox per campo, varianti di codifica, mappatura dei valori non riconosciuti, salva/carica profilo YAML |
| Dati | Compatibilità (`dati_compatibilita.py`) | Punteggio e verdetto, stato dei campi, controlli logici con conteggi, matrice delle analisi abilitate |
| Dati | Elaborazione (`dati_elaborazione.py`) | Parametri principali, preset CdC, pseudonimizzazione, tabella dei strutture (nome, comune sede, tipo), pulsante "Elabora", log dei passi, riepilogo anomalie (flag) |
| Analisi | Panoramica (`analisi_panoramica.py`) | KPI principali, andamento giornaliero e mensile, triage, esiti |
| Analisi | Flussi (`analisi_flussi.py`) | Arrivi per ora e giorno (heatmap), sankey arrivo → esito, piramide età-sesso, cittadinanza, responsabile dell'invio |
| Analisi | Attese e permanenza (`analisi_attese.py`) | Mediana e P90 per triage e struttura, conformità alle attese massime 2019, soglie di permanenza, presenze orarie |
| Analisi | Territorio (`analisi_territorio.py`) | Mappa dei tassi per 1.000 (grezzi o standardizzati), tabella per comune, concentrazione |
| Analisi | Pazienti e diagnosi (`analisi_pazienti.py`) | Ritorni entro 72 ore, utenti frequenti (solo aggregati), capitoli e diagnosi più frequenti |
| Case della Comunità | Domanda potenziale (`cdc_domanda.py`) | Scelta del preset e dei criteri attivi, imbuto, tre classi, motivi, scenari di presa in carico, quota stimata dai dati, orari spoke/hub, confronto tra preset |
| Case della Comunità | Rete delle sedi (`cdc_rete.py`) | Territorio di analisi, candidati, parametri principali, frontiera 1..N, rete consigliata, mappa dei bacini, KPI e costi per sede |
| Case della Comunità | Confronto con una rete (`cdc_confronto.py`) | Inserimento di una rete di riferimento (nomi o codici di comuni), valutazione con le stesse regole, tabella dello scarto |
| Case della Comunità | Code e personale (`cdc_code.py`) | Tabella personale per struttura e turno (modificabile), Erlang C per turno, medici minimi, profilo orario, scenario con deviazione verso le CdC |
| Esporta | Esporta (`esporta.py`) | Zip Parquet/CSV con manifest e dizionario dati, Excel, versione "pubblicabile" con celle piccole oscurate, istruzioni Power BI |
| Informazioni | Metodo e fonti (`info_metodo.py`) | Definizioni dei KPI, regole CdC, rete, code, limiti, fonti normative e dati |
| Informazioni | Parametri (`info_parametri.py`) | Registro dei parametri (`config.registro()`), modifica dei valori principali, download/upload YAML |
| Informazioni | Privacy (`info_privacy.py`) | Cosa succede ai dati, modalità demo online vs locale, pseudonimizzazione, soglia per le celle piccole |

## 3. Stato

`st.session_state` (inizializzato in un solo punto, `app_lib/stato.py`):

| Chiave | Contenuto |
|---|---|
| `grezzo` | DataFrame letto dal file |
| `nome_file` | nome del file o "dati dimostrativi" |
| `mappatura` | `ptcdc.mapping.Mappatura` |
| `suggerimenti` | elenco dei suggerimenti della mappatura |
| `rapporto` | `ptcdc.validate.Rapporto` |
| `risultato` | `ptcdc.pipeline.Risultato` (dopo "Elabora") |
| `parametri` | dict dei parametri correnti |
| `segreto` | bytes per la pseudonimizzazione (uno per sessione) |
| `strutture` | tabella delle strutture inserita dall'utente |
| `rete` | ultimi risultati della rete (dict) |
| `filtri` | periodo e strutture selezionati |

Il cambio del file azzera mappatura, rapporto e risultato. Le pagine di analisi senza `risultato` mostrano uno stato vuoto con i pulsanti "Carica un file" e "Usa i dati dimostrativi".

## 4. Regole di interfaccia

- Tutto in italiano semplice; titoli in sentence case; icone Material (`:material/...:`).
- Grafici con `st.echarts_chart` (dati in `dataset.source` quando possibile), mappe con `st.pydeck_chart`; `alt=` su ogni grafico, mappa e tabella.
- Niente `use_container_width`; usare `width="stretch"`.
- Niente righe a livello di paziente a schermo: solo tabelle aggregate.
- I colori del triage sono fissi (rosso, arancione/giallo, azzurro, verde, bianco/grigio, nero); il resto usa la palette del tema.
- Calcoli lenti (rete, frontiera) solo dopo un pulsante, risultato salvato in `st.session_state`.
- Modalità demo online: se la variabile d'ambiente `PTCDC_DEMO=1` è attiva, la pagina Carica mostra un avviso forte e chiede di confermare che il file non contiene dati personali reali.

## 5. Verifica

- `tests/test_app.py` con `streamlit.testing.v1.AppTest`: ogni pagina si apre senza eccezioni con i dati dimostrativi caricati nello stato.
- Durante lo sviluppo: app avviata con `--server.enableAgentApi=true` (solo da riga di comando) e controllata con l'API agente.
