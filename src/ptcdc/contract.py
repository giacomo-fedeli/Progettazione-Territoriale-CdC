"""Contratto della tabella fatti standardizzata (`fact_accessi`) e delle dimensioni.

`transform.standardizza()` produce sempre TUTTE queste colonne, nello stesso ordine e con questi tipi,
anche quando il campo di origine manca (in quel caso la colonna è tutta vuota).
Tutti gli altri moduli (kpi, cdc, network, queues, export, app) leggono solo queste colonne.

Tipi pandas usati:
- "string"          testo (codici compresi)
- "Int64"           intero con valori mancanti
- "float64"         numero decimale (NaN = mancante)
- "boolean"         vero / falso con valori mancanti
- "datetime64[us]"  data e ora senza fuso orario
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Colonna:
    nome: str
    dtype: str
    descrizione: str


FACT_ACCESSI: tuple[Colonna, ...] = (
    # identificazione
    Colonna("id_accesso", "string", "Identificativo univoco dell'accesso (dato o generato)."),
    Colonna("codice_struttura", "string", "Codice del PS; valore predefinito se il campo manca."),
    Colonna("id_paziente", "string", "Identificativo pseudonimo del paziente (HMAC se attivo)."),
    # paziente
    Colonna("sesso", "string", "M, F oppure vuoto."),
    Colonna("eta", "Int64", "Età in anni all'arrivo (0-110)."),
    Colonna("fascia_eta", "string", "Fascia d'età secondo i parametri (es. 0-14, 15-44, ..., 85+)."),
    Colonna("classe_eta", "string", "Pediatrico (0-14), Adulto (15-64), Anziano (65+)."),
    Colonna("cittadinanza", "string", "Codice ISTAT dello Stato a 3 cifre."),
    Colonna("cittadinanza_area", "string", "Italia, UE, Europa extra UE, Extra Europa, Non decodificato."),
    Colonna("comune_residenza", "string", "Codice ISTAT attuale del comune (6 cifre), vuoto se estero o non valido."),
    Colonna("residenza_tipo", "string", "Italia, Estero, Non valido, Mancante."),
    # tempi
    Colonna("dt_arrivo", "datetime64[us]", "Data e ora di arrivo."),
    Colonna("dt_presa_carico", "datetime64[us]", "Data e ora di presa in carico."),
    Colonna("dt_dimissione", "datetime64[us]", "Data e ora di dimissione."),
    Colonna("data_arrivo", "datetime64[us]", "Data di arrivo (mezzanotte): chiave verso dim_calendario."),
    Colonna("ora_arrivo", "Int64", "Ora di arrivo 0-23: chiave verso dim_ora."),
    Colonna("turno_arrivo", "string", "Codice del turno di arrivo (dai parametri, es. M/P/N)."),
    Colonna("attesa_min", "float64", "Minuti tra arrivo e presa in carico (NaN se mancante o negativo)."),
    Colonna("permanenza_min", "float64", "Minuti tra arrivo e dimissione (NaN se mancante o negativo)."),
    Colonna("trattamento_min", "float64", "Minuti tra presa in carico e dimissione (NaN se mancante o negativo)."),
    # accesso
    Colonna("modalita_arrivo", "string", "Codice della modalità di arrivo (normalizzato)."),
    Colonna("modalita_arrivo_gruppo", "string", "Mezzo di soccorso, Autonomo, Non rilevato, Altro."),
    Colonna("responsabile_invio", "string", "Codice del responsabile dell'invio."),
    Colonna("problema_principale", "string", "Codice del problema principale (2 cifre se numerico)."),
    Colonna("triage_ingresso", "string", "Codice di triage in ingresso normalizzato (es. V oppure 4)."),
    Colonna("triage_ingresso_livello", "Int64", "Livello armonizzato 1-5 (0 = deceduto/nero)."),
    Colonna("triage_ingresso_minore", "boolean", "Vero se livello 4 o 5 (verde o bianco)."),
    Colonna("triage_uscita", "string", "Codice di triage in uscita normalizzato."),
    Colonna("triage_uscita_livello", "Int64", "Livello armonizzato 1-5 (0 = deceduto/nero)."),
    Colonna("triage_uscita_minore", "boolean", "Vero se livello 4 o 5 (verde o bianco)."),
    Colonna("esito", "string", "Codice dell'esito normalizzato."),
    Colonna("esito_gruppo", "string", "Domicilio, Ricovero, Trasferimento, Abbandono, Rifiuto ricovero, "
            "Decesso, Ambulatoriale, OBI, Altro."),
    Colonna("reparto_ricovero", "string", "Codice della disciplina di ricovero."),
    Colonna("regime_erogazione", "string", "Codice del regime di erogazione."),
    Colonna("ticket_eur", "float64", "Ticket in euro."),
    # clinica
    Colonna("diagnosi_principale", "string", "ICD-9-CM normalizzato: maiuscolo, senza punto (es. 4659, V700)."),
    Colonna("diagnosi_capitolo", "string", "Capitolo ICD-9-CM (es. '08 Apparato respiratorio')."),
    Colonna("diagnosi_secondaria", "string", "ICD-9-CM normalizzato della prima diagnosi secondaria."),
    # economia
    Colonna("n_prestazioni", "float64", "Numero di prestazioni."),
    Colonna("valore_prestazioni_eur", "float64", "Valore delle prestazioni in euro."),
    # flag delle anomalie (nessuna riga viene cancellata)
    Colonna("flag_senza_presa_carico", "boolean", "Manca la presa in carico."),
    Colonna("flag_senza_dimissione", "boolean", "Manca la dimissione."),
    Colonna("flag_ordine_tempi", "boolean", "Tempi in ordine sbagliato (una durata negativa)."),
    Colonna("flag_permanenza_lunga", "boolean", "Permanenza oltre la soglia di plausibilità (parametro)."),
    Colonna("flag_triage_mancante", "boolean", "Triage in ingresso mancante."),
    Colonna("flag_esito_mancante", "boolean", "Esito mancante."),
    Colonna("flag_residenza_non_valida", "boolean", "Residenza mancante o non riconosciuta."),
    Colonna("flag_diagnosi_non_valida", "boolean", "Diagnosi principale mancante o con formato non ICD-9-CM."),
    Colonna("flag_eta_non_valida", "boolean", "Età mancante o fuori intervallo."),
    Colonna("flag_sesso_incoerente", "boolean", "Lo stesso paziente ha sesso diverso in accessi diversi."),
    Colonna("flag_duplicato", "boolean", "Stessa struttura, stesso paziente, stesso istante di arrivo."),
    Colonna("flag_codice_sconosciuto", "boolean", "Almeno un campo codificato ha un valore fuori dalle codifiche note."),
)

COLONNE_FACT: tuple[str, ...] = tuple(c.nome for c in FACT_ACCESSI)
DTYPE_FACT: dict[str, str] = {c.nome: c.dtype for c in FACT_ACCESSI}
COLONNE_FLAG: tuple[str, ...] = tuple(c for c in COLONNE_FACT if c.startswith("flag_"))

# Colonne aggiunte da cdc.classifica() (prefisso cdc_):
#   cdc_<id_criterio>  boolean  esito del singolo criterio (vuoto = non valutabile)
#   cdc_classe         string   "Compatibile", "Non classificabile", "Non compatibile"
#   cdc_motivo         string   etichetta del primo criterio falso, o del primo non valutabile
CDC_CLASSI = ("Compatibile", "Non classificabile", "Non compatibile")

# Nomi delle dimensioni prodotte da dims.costruisci_dimensioni() e chiavi di collegamento.
DIMENSIONI: dict[str, tuple[str, str]] = {
    # nome dimensione: (colonna chiave nella dimensione, colonna nella fact)
    "dim_calendario": ("data", "data_arrivo"),
    "dim_ora": ("ora", "ora_arrivo"),
    "dim_fascia_eta": ("fascia_eta", "fascia_eta"),
    "dim_struttura": ("codice_struttura", "codice_struttura"),
    "dim_paziente": ("id_paziente", "id_paziente"),
    "dim_comune": ("cod_istat", "comune_residenza"),
    "dim_cittadinanza": ("codice", "cittadinanza"),
    "dim_triage_ingresso": ("codice", "triage_ingresso"),
    "dim_triage_uscita": ("codice", "triage_uscita"),
    "dim_esito": ("codice", "esito"),
    "dim_modalita_arrivo": ("codice", "modalita_arrivo"),
    "dim_responsabile_invio": ("codice", "responsabile_invio"),
    "dim_problema_principale": ("codice", "problema_principale"),
    "dim_diagnosi": ("codice", "diagnosi_principale"),
    "dim_reparto": ("codice", "reparto_ricovero"),
}


def fact_vuota():
    """Restituisce una fact vuota con tutte le colonne e i tipi del contratto (utile per i test)."""
    import pandas as pd

    return pd.DataFrame({c.nome: pd.Series(dtype=c.dtype) for c in FACT_ACCESSI})


def verifica_fact(df) -> list[str]:
    """Controlla che un DataFrame rispetti il contratto. Restituisce l'elenco dei problemi (vuoto = ok)."""
    problemi: list[str] = []
    for c in FACT_ACCESSI:
        if c.nome not in df.columns:
            problemi.append(f"colonna mancante: {c.nome}")
            continue
        got = str(df[c.nome].dtype)
        if got != c.dtype:
            problemi.append(f"tipo errato per {c.nome}: {got} invece di {c.dtype}")
    return problemi
