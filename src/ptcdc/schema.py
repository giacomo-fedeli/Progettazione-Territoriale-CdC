"""Campi canonici della tabella degli accessi in ingresso.

Questo modulo è il "contratto" verso l'utente: elenca i campi che lo strumento sa usare,
quanto sono importanti, con quali nomi alternativi (alias) li riconosce e a quali analisi servono.
La guida alle colonne dell'app e il modello Excel scaricabile sono generati da qui.

Regole:
- una riga = un accesso in Pronto Soccorso;
- i codici restano sempre testo (gli zeri iniziali contano);
- data e ora possono arrivare in una sola colonna oppure in due colonne separate.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

OBBLIGATORIO = "obbligatorio"
CONSIGLIATO = "consigliato"
FACOLTATIVO = "facoltativo"
LIVELLI = (OBBLIGATORIO, CONSIGLIATO, FACOLTATIVO)

# Tipi logici dei campi in ingresso
DATETIME = "data_ora"   # data e ora nella stessa colonna
DATE = "data"
TIME = "ora"
CODE = "codice"         # testo codificato: si conserva come stringa
ID = "identificativo"
INT = "intero"
FLOAT = "numero"


@dataclass(frozen=True)
class Campo:
    nome: str
    etichetta: str
    tipo: str
    livello: str
    gruppo: str
    descrizione: str
    alias: tuple[str, ...] = ()
    esempio: str = ""
    sistema_codifica: str | None = None  # nome del sistema in reference/codelists.yaml


def _a(*names: str) -> tuple[str, ...]:
    return tuple(names)


CAMPI: tuple[Campo, ...] = (
    # --- identificazione -------------------------------------------------------------------
    Campo("id_accesso", "Identificativo accesso", ID, FACOLTATIVO, "identificazione",
          "Codice univoco dell'accesso. Se manca viene generato.",
          _a("id_accesso", "id_episodio", "pk_id_episodio", "numero_accesso", "n_accesso", "nosologico",
             "id_ps", "access_id", "episode_id", "encounter_id", "visit_id"), "A0000123"),
    Campo("codice_struttura", "Codice struttura (PS)", CODE, CONSIGLIATO, "identificazione",
          "Codice del Pronto Soccorso o del presidio. Se manca, tutti gli accessi vanno a un'unica struttura.",
          _a("codice_istituto", "cod_istituto", "codice_ps", "cod_ps", "struttura", "codice_struttura",
             "presidio", "codice_presidio", "hsp11", "sts11", "facility", "facility_id", "hospital",
             "hospital_id", "site", "site_id", "ed_code", "department"), "030010"),
    Campo("id_paziente", "Identificativo paziente", ID, CONSIGLIATO, "paziente",
          "Codice pseudonimo del paziente. Serve per ritorni entro 72 ore e utenti frequenti. "
          "Viene pseudonimizzato di nuovo al caricamento.",
          _a("id_pz", "id_paziente", "codice_paziente", "cod_paziente", "id_assistito", "codice_assistito",
             "cuni", "cuna", "patient_id", "patient", "mrn", "person_id"), "P0012345"),
    # --- paziente ---------------------------------------------------------------------------
    Campo("sesso", "Sesso", CODE, CONSIGLIATO, "paziente",
          "1/M = maschio, 2/F = femmina, 9 = non rilevato.",
          _a("sesso", "sex", "gender", "genere"), "2", "sesso"),
    Campo("anno_nascita", "Anno di nascita", INT, CONSIGLIATO, "paziente",
          "Anno di nascita a 4 cifre. In alternativa: data di nascita oppure età.",
          _a("anno_nascita", "anno_di_nascita", "birth_year", "year_of_birth", "yob"), "1978"),
    Campo("data_nascita", "Data di nascita", DATE, FACOLTATIVO, "paziente",
          "Alternativa all'anno di nascita.",
          _a("data_nascita", "data_di_nascita", "birth_date", "date_of_birth", "dob"), "1978-05-14"),
    Campo("eta", "Età (anni)", INT, FACOLTATIVO, "paziente",
          "Età in anni compiuti all'arrivo. Alternativa ad anno o data di nascita.",
          _a("eta", "eta_anni", "age", "age_years", "eta_accesso"), "47"),
    Campo("cittadinanza", "Cittadinanza", CODE, FACOLTATIVO, "paziente",
          "Codice ISTAT dello Stato a 3 cifre (100 = Italia).",
          _a("cittadinanza", "codice_cittadinanza", "nazionalita", "stato_cittadinanza", "citizenship",
             "nationality"), "100", "cittadinanza"),
    Campo("comune_residenza", "Comune di residenza", CODE, CONSIGLIATO, "paziente",
          "Codice ISTAT del comune a 6 cifre (anche codici storici) oppure nome del comune. "
          "999 + codice Stato = residente all'estero.",
          _a("residenza", "comune_residenza", "cod_comune_residenza", "codice_comune_residenza", "comune",
             "comune_res", "istat_residenza", "codice_istat_residenza", "cod_istat_residenza",
             "municipality", "residence", "residence_code", "home_municipality"), "012133"),
    # --- tempi --------------------------------------------------------------------------------
    Campo("dt_arrivo", "Data e ora di arrivo", DATETIME, OBBLIGATORIO, "tempi",
          "Momento dell'arrivo o dell'accettazione. In alternativa due colonne: data e ora.",
          _a("dt_arrivo", "data_ora_arrivo", "data_ora_accesso", "data_ora_accettazione", "dataora_arrivo",
             "timestamp_arrivo", "arrival_datetime", "arrival_time", "arrival_ts", "admission_time",
             "registration_time"), "2025-03-14 09:42"),
    Campo("data_arrivo", "Data di arrivo", DATE, OBBLIGATORIO, "tempi",
          "Data dell'arrivo, se data e ora sono in colonne separate.",
          _a("data", "data_arrivo", "data_accesso", "data_accettazione", "data_ingresso", "arrival_date",
             "date"), "2025-03-14"),
    Campo("ora_arrivo", "Ora di arrivo", TIME, CONSIGLIATO, "tempi",
          "Ora dell'arrivo, se data e ora sono in colonne separate.",
          _a("ora", "ora_arrivo", "ora_accesso", "ora_accettazione", "ora_ingresso", "arrival_hour", "time"),
          "09:42"),
    Campo("dt_presa_carico", "Data e ora di presa in carico", DATETIME, CONSIGLIATO, "tempi",
          "Primo contatto con il medico o con il professionista. Serve per i tempi di attesa.",
          _a("dt_presa_carico", "data_ora_presa_carico", "data_ora_presa_in_carico", "data_ora_prcar",
             "data_ora_visita", "doctor_time", "seen_time", "provider_time", "first_contact_time"),
          "2025-03-14 10:19"),
    Campo("data_presa_carico", "Data di presa in carico", DATE, CONSIGLIATO, "tempi",
          "Data della presa in carico, se data e ora sono separate.",
          _a("data_prcar", "data_presa_carico", "data_presa_in_carico", "data_visita"), "2025-03-14"),
    Campo("ora_presa_carico", "Ora di presa in carico", TIME, CONSIGLIATO, "tempi",
          "Ora della presa in carico, se data e ora sono separate.",
          _a("ora_prcar", "ora_presa_carico", "ora_presa_in_carico", "ora_visita"), "10:19"),
    Campo("dt_dimissione", "Data e ora di dimissione", DATETIME, CONSIGLIATO, "tempi",
          "Uscita dal Pronto Soccorso. Serve per permanenza e presenze orarie.",
          _a("dt_dimissione", "data_ora_dimissione", "data_ora_uscita", "data_ora_esito",
             "discharge_datetime", "discharge_time", "departure_time", "exit_time"), "2025-03-14 12:40"),
    Campo("data_dimissione", "Data di dimissione", DATE, CONSIGLIATO, "tempi",
          "Data della dimissione, se data e ora sono separate.",
          _a("data_dim", "data_dimissione", "data_uscita", "data_esito", "discharge_date"), "2025-03-14"),
    Campo("ora_dimissione", "Ora di dimissione", TIME, CONSIGLIATO, "tempi",
          "Ora della dimissione, se data e ora sono separate.",
          _a("ora_dim", "ora_dimissione", "ora_uscita", "ora_esito", "discharge_hour"), "12:40"),
    # --- accesso ------------------------------------------------------------------------------
    Campo("modalita_arrivo", "Modalità di arrivo", CODE, CONSIGLIATO, "accesso",
          "Codice EMUR: 1 ambulanza 118, 3 mezzi propri, 9 non rilevato, ...",
          _a("mod_arr", "modalita_arrivo", "modalita_di_arrivo", "mezzo_arrivo", "arrivo", "arrival_mode",
             "mode_of_arrival"), "3", "modalita_arrivo"),
    Campo("responsabile_invio", "Responsabile dell'invio", CODE, FACOLTATIVO, "accesso",
          "Codice EMUR: 1 medico di famiglia, 5 centrale 118, 6 decisione propria, ...",
          _a("resp_inv", "responsabile_invio", "inviante", "invio", "provenienza", "referral",
             "referral_source"), "6", "responsabile_invio"),
    Campo("problema_principale", "Problema principale", CODE, FACOLTATIVO, "accesso",
          "Problema principale rilevato al triage (codici EMUR 01-25 ed eventuali regionali).",
          _a("probl_pr", "problema_principale", "problema", "sintomo_principale", "motivo_accesso",
             "chief_complaint", "presenting_complaint"), "10", "problema_principale"),
    Campo("triage_ingresso", "Codice di triage in ingresso", CODE, CONSIGLIATO, "accesso",
          "Colori (R, G, V, B, N) oppure livelli 1-5 delle linee guida 2019.",
          _a("triage_ingresso", "triage", "codice_triage", "triage_in", "codice_colore", "colore_triage",
             "colore", "triage_code", "triage_level", "acuity", "esi"), "V", "triage"),
    Campo("triage_uscita", "Codice di triage in uscita", CODE, FACOLTATIVO, "accesso",
          "Codice di gravità assegnato alla dimissione.",
          _a("triage_uscita", "triage_out", "codice_uscita", "colore_uscita", "gravita_uscita",
             "exit_triage"), "V", "triage"),
    Campo("esito", "Esito dell'accesso", CODE, CONSIGLIATO, "accesso",
          "Codice EMUR: 1 domicilio, 2 ricovero, 3 trasferimento, 4 deceduto, 5 rifiuta ricovero, "
          "6-7 abbandono, 8 ambulatoriale, 9 giunto cadavere.",
          _a("esito_tratt", "esito", "esito_trattamento", "esito_ps", "esito_accesso", "outcome",
             "disposition"), "1", "esito"),
    Campo("reparto_ricovero", "Reparto di ricovero", CODE, FACOLTATIVO, "accesso",
          "Codice della disciplina di ricovero (solo per i ricoverati).",
          _a("codrep", "reparto", "reparto_ricovero", "cod_reparto", "disciplina", "ward", "admission_ward"),
          "26", "reparto"),
    Campo("regime_erogazione", "Regime di erogazione", CODE, FACOLTATIVO, "economia",
          "1 SSN, 2 SSN con ticket, 3 Ministero dell'Interno, 9 altro.",
          _a("reg_erog", "regime_erogazione", "regime", "payment_regime"), "1", "regime_erogazione"),
    Campo("ticket", "Ticket", FLOAT, FACOLTATIVO, "economia",
          "Importo del ticket. Valori interi a 7 cifre (es. 0002500) sono letti come centesimi.",
          _a("tck", "ticket", "importo_ticket", "ticket_eur", "copayment"), "25"),
    # --- clinica ------------------------------------------------------------------------------
    Campo("diagnosi_principale", "Diagnosi principale (ICD-9-CM)", CODE, CONSIGLIATO, "clinica",
          "Codice ICD-9-CM con o senza punto (005.9 oppure 0059).",
          _a("diagn_pr", "diagnosi_principale", "diagnosi", "diagnosi_pr", "dx", "dx_primary", "icd9",
             "icd9_principale", "codice_diagnosi", "diagnosis", "primary_diagnosis"), "4659"),
    Campo("diagnosi_secondaria", "Diagnosi secondaria (ICD-9-CM)", CODE, FACOLTATIVO, "clinica",
          "Prima diagnosi secondaria, se presente.",
          _a("diagn_sec", "diagnosi_secondaria", "diagnosi_sec", "dx_secondary", "secondary_diagnosis",
             "icd9_secondaria"), "V700"),
    # --- economia -----------------------------------------------------------------------------
    Campo("n_prestazioni", "Numero di prestazioni", FLOAT, FACOLTATIVO, "economia",
          "Numero di prestazioni erogate durante l'accesso.",
          _a("numero_prestazioni_ps", "n_prestazioni", "numero_prestazioni", "prestazioni", "n_services",
             "number_of_services"), "12"),
    Campo("valore_prestazioni", "Valore delle prestazioni (€)", FLOAT, FACOLTATIVO, "economia",
          "Valore tariffario delle prestazioni dell'accesso, in euro.",
          _a("valore_economico_prestazioni_ps", "valore_prestazioni", "valore_economico", "valore", "importo",
             "tariffa", "valorizzazione", "charges", "tariff", "cost"), "130.50"),
)

CAMPI_PER_NOME: dict[str, Campo] = {c.nome: c for c in CAMPI}

# Gruppi di campi alternativi: basta averne uno per soddisfare il requisito.
GRUPPI_TEMPO = {
    "arrivo": ("dt_arrivo", "data_arrivo", "ora_arrivo"),
    "presa_carico": ("dt_presa_carico", "data_presa_carico", "ora_presa_carico"),
    "dimissione": ("dt_dimissione", "data_dimissione", "ora_dimissione"),
}
GRUPPO_ETA = ("anno_nascita", "data_nascita", "eta")


@dataclass(frozen=True)
class Modulo:
    nome: str
    etichetta: str
    descrizione: str
    # Ogni requisito è una tupla di alternative: è soddisfatto se almeno una è mappata.
    # Le chiavi "arrivo", "presa_carico", "dimissione" ed "eta" indicano i gruppi sopra.
    requisiti: tuple[tuple[str, ...], ...]
    consigliati: tuple[tuple[str, ...], ...] = field(default_factory=tuple)


MODULI: tuple[Modulo, ...] = (
    Modulo("volumi", "Volumi e calendario", "Accessi per giorno, mese, ora, giorno della settimana.",
           (("arrivo",),)),
    Modulo("attese", "Tempi di attesa", "Attesa dall'arrivo alla presa in carico, mediana e P90.",
           (("arrivo",), ("presa_carico",)), (("triage_ingresso",),)),
    Modulo("permanenza", "Permanenza in PS", "Durata dall'arrivo alla dimissione, soglie 4/6/8/24 ore.",
           (("arrivo",), ("dimissione",))),
    Modulo("presenze", "Presenze orarie", "Pazienti presenti in PS ora per ora (affollamento).",
           (("arrivo",), ("dimissione",))),
    Modulo("triage", "Triage", "Distribuzione dei codici e confronto con le attese massime.",
           (("triage_ingresso",),), (("presa_carico",),)),
    Modulo("esiti", "Esiti", "Dimissioni, ricoveri, trasferimenti, abbandoni, decessi.", (("esito",),)),
    Modulo("pazienti", "Pazienti", "Ritorni entro 72 ore e utenti frequenti.",
           (("id_paziente",), ("arrivo",))),
    Modulo("demografia", "Età e sesso", "Piramide per età e sesso.", (("eta",),), (("sesso",),)),
    Modulo("territorio", "Territorio", "Accessi per comune di residenza e tassi per 1.000 abitanti.",
           (("comune_residenza",),)),
    Modulo("tassi_standardizzati", "Tassi standardizzati", "Tassi per età standardizzati sulla "
           "popolazione europea 2013.", (("comune_residenza",), ("eta",))),
    Modulo("diagnosi", "Diagnosi", "Capitoli ICD-9-CM e diagnosi più frequenti.", (("diagnosi_principale",),)),
    Modulo("economia", "Valore economico", "Valore delle prestazioni e ticket.",
           (("valore_prestazioni", "ticket"),)),
    Modulo("cdc_domanda", "Domanda potenziale CdC", "Classificazione degli accessi compatibili con la "
           "Casa della Comunità (tre classi) e scenari.", (("triage_ingresso",), ("esito",)),
           (("diagnosi_principale",), ("presa_carico",), ("dimissione",), ("triage_uscita",))),
    Modulo("rete_cdc", "Rete delle CdC", "Sedi ottimali, bacini, capacità e costi.",
           (("triage_ingresso",), ("esito",), ("comune_residenza",))),
    Modulo("code", "Code e personale", "Modelli di coda (Erlang C) e medici necessari per turno.",
           (("arrivo",),), (("codice_struttura",),)),
)

MODULI_PER_NOME: dict[str, Modulo] = {m.nome: m for m in MODULI}


def normalizza_nome(nome: str) -> str:
    """Normalizza un'intestazione per il confronto con gli alias.

    Minuscole, senza accenti, spazi e simboli trasformati in "_", "_" multipli compressi.
    Esempio: "Modalità  Arrivo" -> "modalita_arrivo".
    """
    s = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^0-9a-zA-Z]+", "_", s).strip("_").lower()
    return re.sub(r"_+", "_", s)


def indice_alias() -> dict[str, str]:
    """Mappa alias normalizzato -> nome del campo canonico (il primo campo vince in caso di doppioni)."""
    idx: dict[str, str] = {}
    for c in CAMPI:
        for a in (c.nome, *c.alias):
            idx.setdefault(normalizza_nome(a), c.nome)
    return idx
