# Architettura e contratti tra i moduli

Documento per chi sviluppa. Descrive come sono fatti i dati in ogni passo e cosa espone ogni modulo.
Il testo per gli utenti è altrove (`docs/`).

## 1. Regole generali

- Python **3.11 o successivo**. Dipendenze della libreria (`src/ptcdc`) limitate a: `pandas>=2.2`, `numpy`, `scipy`, `pyarrow`, `pyyaml`, `openpyxl`. Devono funzionare anche nel browser (Pyodide/stlite): **niente** rapidfuzz, pandera, plotly, geopandas nella libreria. Per la somiglianza tra stringhe si usa `difflib`.
- La libreria **non importa Streamlit**. L'app (`streamlit_app.py`, `app_pages/`, `app_lib/`) importa la libreria.
- Nomi di dominio in italiano (colonne, parametri, funzioni pubbliche), commenti e docstring in italiano semplice.
- I codici sono sempre **stringhe** (`dtype="string"`). Mai convertire in numero codici ISTAT, ICD-9-CM, strutture, esiti, triage.
- Le date-ora nella fact sono `datetime64[us]` senza fuso orario.
- Nessuna riga viene cancellata: le anomalie diventano colonne `flag_*`.
- Nessun numero fisso legato a un dataset: periodo, numero di giorni, anno, festivi, province, strutture vengono dai dati; soglie e costi dal registro dei parametri.
- Niente nomi di enti, ospedali, persone o loghi nel codice, nei test, nei dati dimostrativi e nella documentazione.
- Privacy: le funzioni di rapporto e i messaggi restituiscono solo conteggi aggregati, mai righe di pazienti.

## 2. Flusso dei dati

```
file utente ──io.leggi_tabella──▶ DataFrame grezzo (tutte colonne testo/oggetto)
   │
   ├─ mapping.proponi_mappatura ─▶ Mappatura (campo canonico → colonna sorgente, fiducia, motivo)
   │                                 + mappature dei valori per i campi codificati
   ├─ validate.rapporto_compatibilita ─▶ Rapporto (stato campi, qualità, controlli, moduli abilitati, punteggio)
   │
   └─ transform.standardizza ─▶ fact_accessi (contratto in contract.py) + log dei passi
          │
          ├─ dims.costruisci_dimensioni ─▶ dict[str, DataFrame] (dimensioni in contract.DIMENSIONI)
          ├─ cdc.classifica ─▶ fact + colonne cdc_*
          ├─ kpi.* ─▶ tabelle aggregate per l'app
          ├─ network.* / queues.* ─▶ risultati di rete e di coda
          └─ export.* ─▶ cartella Parquet/CSV + manifest.json + dizionario dati, zip, Excel
pipeline.esegui() incatena i passi e restituisce un oggetto Risultato.
```

## 3. Contratti

- **Campi in ingresso**: `src/ptcdc/schema.py` (`CAMPI`, `MODULI`, `GRUPPI_TEMPO`, `GRUPPO_ETA`, `normalizza_nome`, `indice_alias`).
- **Fact standardizzata e dimensioni**: `src/ptcdc/contract.py` (`FACT_ACCESSI`, `COLONNE_FACT`, `DTYPE_FACT`, `DIMENSIONI`, `CDC_CLASSI`, `fact_vuota()`, `verifica_fact()`).
- **Parametri**: `src/ptcdc/config/parametri.yaml`, letti da `config.py`.
- **Codifiche**: `src/ptcdc/reference/codelists.yaml`, lette da `codes.py`.

### 3.1 Codifiche (`reference/codelists.yaml`)

Ogni sistema ha un nome e una o più varianti riconoscibili dal dominio dei valori:

```yaml
triage:
  varianti:
    colori_4:          # vecchio sistema a colori + nero
      descrizione: "Codici colore R/G/V/B (+ N deceduto)"
      codici:
        R: {etichetta: "Rosso", descrizione: "Emergenza", livello: 1}
        G: {etichetta: "Giallo", descrizione: "Urgenza", livello: 2}
        V: {etichetta: "Verde", descrizione: "Urgenza minore", livello: 4}
        B: {etichetta: "Bianco", descrizione: "Non urgenza", livello: 5}
        N: {etichetta: "Nero", descrizione: "Deceduto", livello: 0}
    numerico_5: ...    # linee guida 2019: 1..5
    lettere_5: ...     # R/A/Z/V/B (Rosso, Arancione, Azzurro, Verde, Bianco)
esito:
  varianti:
    emur: {codici: {"1": {etichetta: "Dimissione a domicilio", gruppo: "Domicilio"}, ...}}
...
```

Sistemi richiesti: `sesso`, `triage`, `esito`, `modalita_arrivo`, `responsabile_invio`, `problema_principale`, `regime_erogazione`, `reparto` (discipline ministeriali), `cittadinanza` (codici ISTAT degli Stati, con area e continente; può stare in un CSV a parte `reference/cittadinanza.csv`), `icd9_capitoli` (intervalli dei 19 capitoli + V + E).

`codes.py` espone:

```python
def carica_codifiche() -> dict                                  # cache
def rileva_variante(sistema: str, valori: pd.Series) -> tuple[str | None, float]   # variante, quota di valori riconosciuti
def normalizza_codice(sistema: str, valori: pd.Series) -> pd.Series                 # strip, maiuscole, ".0" tolto, zfill dove serve
def tabella_codifica(sistema: str, variante: str | None = None) -> pd.DataFrame     # codice, etichetta, gruppo, livello, ordine
def capitolo_icd9(codici: pd.Series) -> pd.Series                                   # "08 Apparato respiratorio" ...
def icd9_valido(codici: pd.Series) -> pd.Series                                     # regex ^(\d{3,5}|V\d{2,4}|E\d{3,4})$
```

### 3.2 Parametri (`config.py`)

```python
def carica_parametri(sovrascritture: dict | str | Path | None = None) -> dict   # valori "puri" (dict annidato)
def registro(sovrascritture=None) -> pd.DataFrame        # percorso, valore, min, max, unita, stato, fonte, nota
# I preset CdC li carica cdc.py: cdc.carica_preset(nome), cdc.elenco_preset()
```

I valori scritti come `{valore: ...}` vengono ridotti al solo valore in `carica_parametri()`.

### 3.3 Lettura (`io.py`)

```python
def leggi_tabella(sorgente, nome_file: str | None = None, foglio: str | int | None = None) -> pd.DataFrame
def fogli_excel(sorgente) -> list[str]
```

- `sorgente`: percorso, bytes o file-like (come l'`UploadedFile` di Streamlit).
- CSV/TXT: codifica `utf-8-sig`, poi `cp1252`, poi `latin-1`; separatore rilevato (`;`, `,`, tab, `|`); tutte le colonne lette come testo (`dtype=str`, `keep_default_na=False`, vuoti → NA).
- Excel (`.xlsx`, `.xlsm`, `.xls` se disponibile): `dtype=object` per non perdere gli zeri dei codici salvati come testo; i numeri arrivano come numeri e le date come `datetime`.
- Parquet: `pyarrow`.
- Le intestazioni vengono pulite (spazi esterni); i nomi originali restano.

### 3.4 Mappatura (`mapping.py`)

```python
@dataclass
class Suggerimento:
    campo: str                  # nome canonico
    colonna: str | None         # colonna sorgente
    fiducia: float              # 0..1
    motivo: str                 # "alias esatto", "nome simile", "valori compatibili", ...

@dataclass
class Mappatura:
    colonne: dict[str, str]                 # campo canonico -> colonna sorgente
    valori: dict[str, dict[str, str]]       # campo -> {valore sorgente -> codice canonico} (facoltativo)
    varianti: dict[str, str]                # campo -> variante di codifica scelta (es. triage: colori_4)
    opzioni: dict                           # es. {"formato_data": "dayfirst", "ticket_in_centesimi": True}
    def to_dict(self) -> dict; @classmethod def from_dict(cls, d) -> "Mappatura"
    def salva(self, path); @classmethod def carica(cls, path) -> "Mappatura"   # YAML o JSON

def proponi_mappatura(df: pd.DataFrame, campione: int = 5000) -> tuple[Mappatura, list[Suggerimento]]
```

Strategia: (1) alias esatto dopo `schema.normalizza_nome`; (2) somiglianza `difflib` ≥ 0,85 con alias; (3) analisi dei valori su un campione (date analizzabili, ore, formato ICD-9, codici ISTAT a 6 cifre, domini di triage/esito/sesso). Ogni colonna sorgente va al massimo a un campo. Fiducia sotto 0,6: proposta ma da confermare.

### 3.5 Compatibilità (`validate.py`)

```python
@dataclass
class EsitoCampo:
    campo: str; colonna: str | None; livello: str
    stato: str                 # "ok", "attenzione", "errore", "assente"
    quota_valida: float | None # quota di valori convertibili / riconosciuti
    quota_vuoti: float | None
    note: list[str]            # frasi brevi, solo conteggi aggregati

@dataclass
class EsitoModulo:
    modulo: str; etichetta: str
    stato: str                 # "attivo", "parziale", "non disponibile"
    motivo: str

@dataclass
class Rapporto:
    righe: int; colonne: int
    campi: list[EsitoCampo]
    moduli: list[EsitoModulo]
    controlli: list[dict]      # {"controllo", "esito", "conteggio", "dettaglio"}
    punteggio: int             # 0-100
    verdetto: str              # "compatibile", "compatibile con limiti", "non compatibile"
    periodo: tuple | None      # (prima data, ultima data) se l'arrivo è leggibile

def rapporto_compatibilita(df: pd.DataFrame, mappatura: Mappatura) -> Rapporto
```

Non compatibile solo se manca o non è leggibile l'arrivo. Controlli minimi: ordine dei tempi, durate oltre le soglie, duplicati, ricovero senza reparto e viceversa, esito 9 con triage diverso da N, sesso incoerente per paziente, età fuori intervallo, codici sconosciuti per ogni sistema, comuni non riconosciuti.

### 3.6 Trasformazione (`transform.py`)

```python
@dataclass
class Passo:
    nome: str; descrizione: str; righe_interessate: int

def standardizza(df: pd.DataFrame, mappatura: Mappatura, parametri: dict | None = None,
                 segreto: bytes | None = None) -> tuple[pd.DataFrame, list[Passo], dict]
```

- Restituisce `(fact, passi, meta)`. `fact` rispetta **sempre** `contract.verifica_fact()`.
- `meta`: `{"periodo": (min, max), "giorni": n, "anni": [...], "varianti": {...}, "regioni": [...], "province": [...], "strutture": [...]}`.
- Date: colonne uniche o coppie data+ora; numeri seriali Excel; stringhe ISO e italiane (`gg/mm/aaaa`); ore come `HH:MM[:SS]`, frazioni di giorno o `time`.
- Età: dall'età, dalla data di nascita o da `anno(arrivo) − anno_nascita`.
- Comuni: zfill a 6 per codici numerici di 4-5 cifre; codici storici tradotti con `reference/comuni_codici_storici.csv`; nomi riconosciuti con il nome normalizzato; `999xxx` = estero.
- Pseudonimizzazione: se `parametri["generale"]["pseudonimizza_pazienti"]` e `segreto` sono presenti, `id_paziente = HMAC-SHA256(segreto, id)[:16]`.

### 3.7 Dimensioni (`dims.py`)

```python
def festivi_italiani(anni: Iterable[int], aggiuntivi: list[str] = ()) -> set[date]
def costruisci_dimensioni(fact: pd.DataFrame, parametri: dict | None = None,
                          strutture: pd.DataFrame | None = None) -> dict[str, pd.DataFrame]
```

Dimensioni (nomi e chiavi in `contract.DIMENSIONI`):

| Dimensione | Colonne principali |
|---|---|
| dim_calendario | data, anno, trimestre, mese, mese_nome, anno_mese, settimana_iso, giorno, giorno_settimana (1 lun..7 dom), giorno_nome, festivo, tipo_giorno, in_periodo |
| dim_ora | ora, etichetta, fascia_oraria, turno, turno_nome, ore_turno |
| dim_fascia_eta | fascia_eta, ordine, eta_min, eta_max, classe_eta |
| dim_struttura | codice_struttura, nome, tipo, comune_sede, lat, lon, accessi, primo_giorno, ultimo_giorno |
| dim_paziente | id_paziente, sesso, eta_primo_accesso, n_accessi, classe_frequenza, primo_accesso, ultimo_accesso |
| dim_comune | cod_istat, comune, cod_prov, sigla_prov, provincia, cod_reg, regione, lat, lon, area_km2, pop_tot, pop_m, pop_f, pop_00_04 … pop_85_plus |
| dim_cittadinanza | codice, paese, area, continente |
| dim_triage_ingresso / dim_triage_uscita | codice, etichetta, descrizione, livello, gruppo, minore, ordine |
| dim_esito, dim_modalita_arrivo, dim_responsabile_invio, dim_problema_principale, dim_reparto | codice, etichetta, gruppo, ordine |
| dim_diagnosi | codice, codice_puntato, categoria3, capitolo, descrizione, cdc_compatibile, cdc_motivo |

`dim_comune` contiene tutti i comuni delle province presenti tra i residenti (anche con zero accessi), più gli altri comuni presenti.

### 3.8 Indicatori (`kpi.py`)

Tutte le funzioni ricevono la fact già filtrata e restituiscono DataFrame ordinati o dizionari con numeri semplici.

```python
def panoramica(fact, parametri=None) -> dict
def serie_giornaliera(fact) -> DataFrame            # data, accessi, media_mobile_7
def serie_mensile(fact) -> DataFrame                # anno_mese, accessi, pazienti, attesa_mediana, permanenza_mediana
def matrice_ora_giorno(fact) -> DataFrame           # giorno_settimana, ora, accessi_medi
def per_triage(fact) -> DataFrame                   # livello/codice, accessi, quota, attesa_mediana, attesa_p90, permanenza_mediana
def per_struttura(fact) -> DataFrame
def per_esito(fact) -> DataFrame
def flussi(fact, da="modalita_arrivo_gruppo", a="esito_gruppo") -> DataFrame   # sorgente, destinazione, accessi
def piramide(fact) -> DataFrame                     # fascia_eta, sesso, accessi
def presenze_orarie(fact) -> DataFrame              # istante orario, presenti (metodo eventi +1/-1)
def presenze_medie(fact) -> DataFrame               # giorno_settimana, ora, presenti_medi, presenti_p90
def conformita_triage(fact, parametri=None) -> DataFrame   # livello, attesa_massima, quota_entro, obiettivo
def ritorni(fact, ore=72) -> dict                  # accessi seguiti da un ritorno, quota, ritorni con ricovero
def utenti_frequenti(fact, soglia_anno=4) -> dict  # pazienti, quota accessi (soglia riportata al periodo)
def territorio(fact, dim_comune, parametri=None) -> DataFrame   # per comune: accessi, pop, tasso grezzo annuo, tasso std, IC
def diagnosi_frequenti(fact, n=20) -> DataFrame
```

### 3.9 Domanda CdC (`cdc.py`)

Preset in `config/cdc/<nome>.yaml`:

```yaml
nome: originale
etichetta: "Regole del progetto originale (sei criteri)"
descrizione: "..."
criteri:
  - id: triage_ingresso
    etichetta: "Triage in ingresso verde o bianco"
    campo: triage_ingresso_livello
    tipo: in_insieme          # in_insieme | non_in_insieme | massimo | minimo | regole_icd9 | orario
    valori: [4, 5]
    se_mancante: non_classificabile   # non_classificabile | vero | falso | ignora
    attivo: true
```

```python
def classifica(fact, preset: str | dict = "originale", parametri=None) -> pd.DataFrame   # fact + cdc_*
def imbuto(fact_classificata, preset) -> DataFrame         # passo, criterio, rimasti
def riepilogo_classi(fact_classificata) -> DataFrame       # classe, accessi, quota, valore
def motivi(fact_classificata) -> DataFrame
def scenari(fact_classificata, parametri=None) -> DataFrame   # scenario, quota, accessi presi in carico
def quota_da_dati(fact_classificata, parametri=None) -> dict  # stima della quota di presa in carico
def per_orario_cdc(fact_classificata, parametri=None) -> DataFrame  # compatibili in orario spoke / solo hub
def confronta_preset(fact, presets: list[str]) -> DataFrame  # tabella incrociata tra preset
```

Logica: per ogni criterio attivo un valore vero/falso/vuoto. Classe "Non compatibile" se almeno un criterio è falso; altrimenti "Non classificabile" se almeno uno è vuoto; altrimenti "Compatibile". Il motivo è l'etichetta del primo criterio falso (o del primo vuoto). I criteri che usano un campo assente da tutta la tabella vengono saltati e annotati.

Regole ICD-9: `reference/cdc_regole_icd9.csv` (prefisso, compatibile, motivo), prefisso più lungo; codice senza regola = valore `predefinito` del criterio.

### 3.10 Rete CdC (`network.py`) e code (`queues.py`)

```python
# network
def domanda_per_comune(fact_classificata, dim_comune, parametri=None) -> DataFrame
def matrice_distanze(comuni: DataFrame, candidati: DataFrame, parametri=None, matrice_utente=None) -> DataFrame
def p_median(domanda, distanze, k, obbligate=(), distanza_max=None) -> dict
def copertura_massima(domanda, distanze, k, raggio) -> dict
def frontiera(domanda, distanze, k_max, parametri=None) -> DataFrame
def valuta_rete(sedi, domanda, distanze, parametri=None) -> dict   # KPI, hub/spoke, capacità, costi
def confronta_reti(proposta: dict, riferimento: dict) -> DataFrame # scarto = proposta - riferimento

# queues
def erlang_c(c: int, a: float) -> float
def metriche_mmc(lam: float, mu: float, c: int) -> dict             # rho, P(attesa), Wq, Lq, W, L
def medici_minimi(lam, mu, attesa_obiettivo_min, c_max=15) -> int | None
def tabella_turni(fact, personale: DataFrame | None, parametri=None) -> DataFrame
```

Test di riferimento: M/M/3 con λ = 7/h e μ = 3/h → P(attesa) ≈ 0,611 e Wq ≈ 18 minuti.

### 3.11 Esportazione (`export.py`)

```python
def esporta_cartella(risultato, cartella, formati=("parquet",), pubblicabile=False) -> dict   # manifest
def esporta_zip(risultato, formati=("parquet", "csv"), pubblicabile=False) -> bytes
def esporta_excel(risultato, pubblicabile=False) -> bytes
def dizionario_dati(risultato) -> pd.DataFrame
```

- Un file per tabella: `fact_accessi`, ogni dimensione, `cdc_*` se calcolato.
- `manifest.json`: versione dello schema, data di creazione, versione del pacchetto, righe per tabella, SHA-256 dei file, parametri usati, preset CdC, varianti di codifica, periodo.
- `pubblicabile=True`: niente fact a livello di accesso; solo aggregati con conteggi sotto `k_min_celle` oscurati.

### 3.12 Pipeline (`pipeline.py`)

```python
@dataclass
class Risultato:
    fact: pd.DataFrame
    dimensioni: dict[str, pd.DataFrame]
    rapporto: Rapporto
    passi: list[Passo]
    meta: dict
    parametri: dict
    mappatura: Mappatura
    preset_cdc: str | None = None

def esegui(df_grezzo, mappatura=None, parametri=None, preset_cdc="originale", segreto=None,
           strutture=None) -> Risultato
```

### 3.13 Dati sintetici (`synth.py`)

```python
def genera(n_giorni=365, inizio="2025-01-01", accessi_giorno=250, strutture=3, provincia="PV",
           stile="emur", seme=42, triage="colori_4") -> pd.DataFrame
```

- `stile="emur"`: stesse intestazioni del tracciato EMUR del progetto originale (`codice_istituto`, `id_pz`, `data`, `ora`, ...).
- `stile="alternativo"`: intestazioni diverse (inglesi o abbreviate), data e ora in una sola colonna, triage a 5 livelli, CSV con `;` e virgola decimale: serve a provare la mappatura.
- Distribuzioni plausibili (ora, giorno, stagione, triage per età, esito per triage, permanenza log-normale, comuni pesati per popolazione e distanza dalla struttura, diagnosi ICD-9 coerenti con il capitolo). Nessun dato reale copiato.

## 4. App (`streamlit_app.py`)

- `st.navigation` con pagine in `app_pages/` e sezioni: Inizia, Dati, Analisi, Case della Comunità, Esporta, Informazioni.
- Stato in `st.session_state`: `grezzo`, `nome_file`, `mappatura`, `rapporto`, `risultato`, `parametri`, `segreto`.
- Funzioni condivise dell'app in `app_lib/` (filtri globali, grafici ECharts, mappe pydeck, testi).
- Grafici con `st.echarts_chart` (dati in `dataset.source`), mappe con `st.pydeck_chart`.
- Niente `use_container_width`; `width="stretch"`; `alt=` su grafici e tabelle; icone Material.
- Cache: dati di riferimento con `st.cache_data` globale; risultati derivati dal file caricato in `session_state`.

## 5. Test

- `tests/` con pytest. Ogni modulo ha test con piccoli DataFrame scritti a mano.
- Test di integrazione su dati sintetici.
- Test di confronto con i dati reali solo se esiste la variabile d'ambiente `PTCDC_CONTROLLO` (file YAML con i numeri attesi, fuori dal repository); altrimenti saltati.
