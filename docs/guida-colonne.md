# Guida alle colonne

Il file deve avere **una riga per ogni accesso** in Pronto Soccorso. I nomi delle colonne possono essere
diversi da quelli indicati: lo strumento li riconosce dagli alias e, se serve, dai valori.
Data e ora possono stare nella stessa colonna oppure in due colonne separate.
I codici (ISTAT, ICD-9-CM, struttura, esito, triage) vanno lasciati come testo: gli zeri iniziali contano.

Livelli: **obbligatorio** (senza non si può elaborare), **consigliato** (attiva le analisi principali),
**facoltativo** (arricchisce i risultati).

Modello da compilare: [`data/templates/modello_accessi.xlsx`](../data/templates/modello_accessi.xlsx).

_File generato da `scripts/genera_guida_colonne.py`: non modificarlo a mano._

## Identificazione

| Campo | Livello | Descrizione | Esempio | Alcuni nomi riconosciuti |
|---|---|---|---|---|
| **Identificativo accesso** (`id_accesso`) | facoltativo | Codice univoco dell'accesso. Se manca viene generato. | `A0000123` | `id_accesso`, `id_episodio`, `pk_id_episodio`, `numero_accesso`, `n_accesso`, `nosologico` |
| **Codice struttura (PS)** (`codice_struttura`) | consigliato | Codice del Pronto Soccorso o del presidio. Se manca, tutti gli accessi vanno a un'unica struttura. | `PS01` | `codice_istituto`, `cod_istituto`, `codice_ps`, `cod_ps`, `struttura`, `codice_struttura` |

## Paziente

| Campo | Livello | Descrizione | Esempio | Alcuni nomi riconosciuti |
|---|---|---|---|---|
| **Identificativo paziente** (`id_paziente`) | consigliato | Codice pseudonimo del paziente. Serve per ritorni entro 72 ore e utenti frequenti. Viene pseudonimizzato di nuovo al caricamento. | `P0012345` | `id_pz`, `id_paziente`, `codice_paziente`, `cod_paziente`, `id_assistito`, `codice_assistito` |
| **Sesso** (`sesso`) | consigliato | 1/M = maschio, 2/F = femmina, 9 = non rilevato. | `2` | `sesso`, `sex`, `gender`, `genere` |
| **Anno di nascita** (`anno_nascita`) | consigliato | Anno di nascita a 4 cifre. In alternativa: data di nascita oppure età. | `1978` | `anno_nascita`, `anno_di_nascita`, `birth_year`, `year_of_birth`, `yob` |
| **Data di nascita** (`data_nascita`) | facoltativo | Alternativa all'anno di nascita. | `1978-05-14` | `data_nascita`, `data_di_nascita`, `birth_date`, `date_of_birth`, `dob` |
| **Età (anni)** (`eta`) | facoltativo | Età in anni compiuti all'arrivo. Alternativa ad anno o data di nascita. | `47` | `eta`, `eta_anni`, `age`, `age_years`, `eta_accesso` |
| **Cittadinanza** (`cittadinanza`) | facoltativo | Codice ISTAT dello Stato a 3 cifre (100 = Italia). | `100` | `cittadinanza`, `codice_cittadinanza`, `nazionalita`, `stato_cittadinanza`, `citizenship`, `nationality` |
| **Comune di residenza** (`comune_residenza`) | consigliato | Codice ISTAT del comune a 6 cifre (anche codici storici) oppure nome del comune. 999 + codice Stato = residente all'estero. | `018110` | `residenza`, `comune_residenza`, `cod_comune_residenza`, `codice_comune_residenza`, `comune`, `comune_res` |

## Tempi

| Campo | Livello | Descrizione | Esempio | Alcuni nomi riconosciuti |
|---|---|---|---|---|
| **Data e ora di arrivo** (`dt_arrivo`) | obbligatorio | Momento dell'arrivo o dell'accettazione. In alternativa due colonne: data e ora. | `2025-03-14 09:42` | `dt_arrivo`, `data_ora_arrivo`, `data_ora_accesso`, `data_ora_accettazione`, `dataora_arrivo`, `timestamp_arrivo` |
| **Data di arrivo** (`data_arrivo`) | obbligatorio | Data dell'arrivo, se data e ora sono in colonne separate. | `2025-03-14` | `data`, `data_arrivo`, `data_accesso`, `data_accettazione`, `data_ingresso`, `arrival_date` |
| **Ora di arrivo** (`ora_arrivo`) | consigliato | Ora dell'arrivo, se data e ora sono in colonne separate. | `09:42` | `ora`, `ora_arrivo`, `ora_accesso`, `ora_accettazione`, `ora_ingresso`, `arrival_hour` |
| **Data e ora di presa in carico** (`dt_presa_carico`) | consigliato | Primo contatto con il medico o con il professionista. Serve per i tempi di attesa. | `2025-03-14 10:19` | `dt_presa_carico`, `data_ora_presa_carico`, `data_ora_presa_in_carico`, `data_ora_prcar`, `data_ora_visita`, `doctor_time` |
| **Data di presa in carico** (`data_presa_carico`) | consigliato | Data della presa in carico, se data e ora sono separate. | `2025-03-14` | `data_prcar`, `data_presa_carico`, `data_presa_in_carico`, `data_visita` |
| **Ora di presa in carico** (`ora_presa_carico`) | consigliato | Ora della presa in carico, se data e ora sono separate. | `10:19` | `ora_prcar`, `ora_presa_carico`, `ora_presa_in_carico`, `ora_visita` |
| **Data e ora di dimissione** (`dt_dimissione`) | consigliato | Uscita dal Pronto Soccorso. Serve per permanenza e presenze orarie. | `2025-03-14 12:40` | `dt_dimissione`, `data_ora_dimissione`, `data_ora_uscita`, `data_ora_esito`, `discharge_datetime`, `discharge_time` |
| **Data di dimissione** (`data_dimissione`) | consigliato | Data della dimissione, se data e ora sono separate. | `2025-03-14` | `data_dim`, `data_dimissione`, `data_uscita`, `data_esito`, `discharge_date` |
| **Ora di dimissione** (`ora_dimissione`) | consigliato | Ora della dimissione, se data e ora sono separate. | `12:40` | `ora_dim`, `ora_dimissione`, `ora_uscita`, `ora_esito`, `discharge_hour` |

## Accesso

| Campo | Livello | Descrizione | Esempio | Alcuni nomi riconosciuti |
|---|---|---|---|---|
| **Modalità di arrivo** (`modalita_arrivo`) | consigliato | Codice EMUR: 1 ambulanza 118, 3 mezzi propri, 9 non rilevato, ... | `3` | `mod_arr`, `modalita_arrivo`, `modalita_di_arrivo`, `mezzo_arrivo`, `arrivo`, `arrival_mode` |
| **Responsabile dell'invio** (`responsabile_invio`) | facoltativo | Codice EMUR: 1 medico di famiglia, 5 centrale 118, 6 decisione propria, ... | `6` | `resp_inv`, `responsabile_invio`, `inviante`, `invio`, `provenienza`, `referral` |
| **Problema principale** (`problema_principale`) | facoltativo | Problema principale rilevato al triage (codici EMUR 01-25 ed eventuali regionali). | `10` | `probl_pr`, `problema_principale`, `problema`, `sintomo_principale`, `motivo_accesso`, `chief_complaint` |
| **Codice di triage in ingresso** (`triage_ingresso`) | consigliato | Colori (R, G, V, B, N) oppure livelli 1-5 delle linee guida 2019. | `V` | `triage_ingresso`, `triage`, `codice_triage`, `triage_in`, `codice_colore`, `colore_triage` |
| **Codice di triage in uscita** (`triage_uscita`) | facoltativo | Codice di gravità assegnato alla dimissione. | `V` | `triage_uscita`, `triage_out`, `codice_uscita`, `colore_uscita`, `gravita_uscita`, `exit_triage` |
| **Esito dell'accesso** (`esito`) | consigliato | Codice EMUR: 1 domicilio, 2 ricovero, 3 trasferimento, 4 deceduto, 5 rifiuta ricovero, 6-7 abbandono, 8 ambulatoriale, 9 giunto cadavere. | `1` | `esito_tratt`, `esito`, `esito_trattamento`, `esito_ps`, `esito_accesso`, `outcome` |
| **Reparto di ricovero** (`reparto_ricovero`) | facoltativo | Codice della disciplina di ricovero (solo per i ricoverati). | `26` | `codrep`, `reparto`, `reparto_ricovero`, `cod_reparto`, `disciplina`, `ward` |

## Clinica

| Campo | Livello | Descrizione | Esempio | Alcuni nomi riconosciuti |
|---|---|---|---|---|
| **Diagnosi principale (ICD-9-CM)** (`diagnosi_principale`) | consigliato | Codice ICD-9-CM con o senza punto (005.9 oppure 0059). | `4659` | `diagn_pr`, `diagnosi_principale`, `diagnosi`, `diagnosi_pr`, `dx`, `dx_primary` |
| **Diagnosi secondaria (ICD-9-CM)** (`diagnosi_secondaria`) | facoltativo | Prima diagnosi secondaria, se presente. | `V700` | `diagn_sec`, `diagnosi_secondaria`, `diagnosi_sec`, `dx_secondary`, `secondary_diagnosis`, `icd9_secondaria` |

## Economia

| Campo | Livello | Descrizione | Esempio | Alcuni nomi riconosciuti |
|---|---|---|---|---|
| **Regime di erogazione** (`regime_erogazione`) | facoltativo | 1 SSN, 2 SSN con ticket, 3 Ministero dell'Interno, 9 altro. | `1` | `reg_erog`, `regime_erogazione`, `regime`, `payment_regime` |
| **Ticket** (`ticket`) | facoltativo | Importo del ticket. Valori interi a 7 cifre (es. 0002500) sono letti come centesimi. | `25` | `tck`, `ticket`, `importo_ticket`, `ticket_eur`, `copayment` |
| **Numero di prestazioni** (`n_prestazioni`) | facoltativo | Numero di prestazioni erogate durante l'accesso. | `12` | `numero_prestazioni_ps`, `n_prestazioni`, `numero_prestazioni`, `prestazioni`, `n_services`, `number_of_services` |
| **Valore delle prestazioni (€)** (`valore_prestazioni`) | facoltativo | Valore tariffario delle prestazioni dell'accesso, in euro. | `130.50` | `valore_economico_prestazioni_ps`, `valore_prestazioni`, `valore_economico`, `valore`, `importo`, `tariffa` |

## Analisi e colonne necessarie

| Analisi | Serve | Consigliato |
|---|---|---|
| **Volumi e calendario**: Accessi per giorno, mese, ora, giorno della settimana. | data e ora di arrivo | - |
| **Tempi di attesa**: Attesa dall'arrivo alla presa in carico, mediana e P90. | data e ora di arrivo; presa in carico | codice di triage in ingresso |
| **Permanenza in PS**: Durata dall'arrivo alla dimissione, soglie 4/6/8/24 ore. | data e ora di arrivo; dimissione | - |
| **Presenze orarie**: Pazienti presenti in PS ora per ora (affollamento). | data e ora di arrivo; dimissione | - |
| **Triage**: Distribuzione dei codici e confronto con le attese massime. | codice di triage in ingresso | presa in carico |
| **Esiti**: Dimissioni, ricoveri, trasferimenti, abbandoni, decessi. | esito dell'accesso | - |
| **Pazienti**: Ritorni entro 72 ore e utenti frequenti. | identificativo paziente; data e ora di arrivo | - |
| **Età e sesso**: Piramide per età e sesso. | età (o anno o data di nascita) | sesso |
| **Territorio**: Accessi per comune di residenza e tassi per 1.000 abitanti. | comune di residenza | - |
| **Tassi standardizzati**: Tassi per età standardizzati sulla popolazione europea 2013. | comune di residenza; età (o anno o data di nascita) | - |
| **Diagnosi**: Capitoli ICD-9-CM e diagnosi più frequenti. | diagnosi principale (icd-9-cm) | - |
| **Valore economico**: Valore delle prestazioni e ticket. | valore delle prestazioni (€) oppure ticket | - |
| **Domanda potenziale CdC**: Classificazione degli accessi compatibili con la Casa della Comunità (tre classi) e scenari. | codice di triage in ingresso; esito dell'accesso | diagnosi principale (icd-9-cm); presa in carico; dimissione; codice di triage in uscita |
| **Rete delle CdC**: Sedi ottimali, bacini, capacità e costi. | codice di triage in ingresso; esito dell'accesso; comune di residenza | - |
| **Code e personale**: Modelli di coda (Erlang C) e medici necessari per turno. | data e ora di arrivo | codice struttura (ps) |
