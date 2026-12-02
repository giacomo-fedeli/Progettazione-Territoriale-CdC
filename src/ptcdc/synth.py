"""Generatore di dati sintetici realistici degli accessi in Pronto Soccorso.

I dati sono inventati: nessuna riga viene da dati reali. Le distribuzioni (ore, giorni, stagione, triage,
età, esiti, tempi, diagnosi, valore delle prestazioni) sono parametri del generatore, scelti per essere
plausibili per un Pronto Soccorso generale italiano. Servono per la demo pubblica e per i test.

Uso:

    from ptcdc import synth
    df = synth.genera(n_giorni=365, accessi_giorno=250, strutture=3, provincia="PV")

Due stili di tabella:
- ``"emur"``: le 25 colonne del tracciato EMUR del progetto originale (codici come testo con zeri iniziali);
- ``"alternativo"``: intestazioni in inglese, data e ora in una sola colonna, triage a 5 livelli,
  diagnosi con il punto, comuni a volte scritti per nome. Serve a provare la mappatura automatica.

Il generatore inserisce poche anomalie (dimissioni mancanti, triage mancante, diagnosi mancante,
codici di residenza sbagliati, pazienti con due sessi, permanenze oltre 72 ore) per dare qualcosa
da mostrare ai controlli di qualità.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import riferimenti

STILI: tuple[str, ...] = ("emur", "alternativo")
VARIANTI_TRIAGE: tuple[str, ...] = ("colori_4", "numerico_5", "lettere_5")

COLONNE_EMUR: tuple[str, ...] = (
    "codice_istituto", "id_pz", "sesso", "anno_nascita", "cittadinanza", "residenza", "data", "ora",
    "mod_arr", "resp_inv", "probl_pr", "triage_ingresso", "data_prcar", "ora_prcar", "esito_tratt",
    "data_dim", "ora_dim", "triage_uscita", "codrep", "reg_erog", "tck", "diagn_pr", "diagn_sec",
    "Numero_prestazioni_PS", "Valore_economico_prestazioni_PS",
)
COLONNE_ALTERNATIVO: tuple[str, ...] = (
    "Facility", "PatientID", "Gender", "Age", "Municipality", "ArrivalDateTime", "SeenAt", "DischargedAt",
    "Triage", "Outcome", "ArrivalMode", "Ward", "ICD9", "Charges",
)

# --------------------------------------------------------------------------------------------------
# Parametri del generatore (valori plausibili, non presi da un dataset)
# --------------------------------------------------------------------------------------------------

# Arrivi per ora (0..23), pesi relativi: picco 9-11, minimo 3-5.
_PROFILO_ORARIO = np.array([2.0, 1.5, 1.2, 1.1, 1.0, 1.0, 1.4, 2.7, 5.8, 7.4, 7.6, 7.0,
                            5.9, 5.6, 6.0, 5.9, 5.6, 5.5, 5.5, 5.0, 4.6, 4.3, 3.6, 2.6])
# Fattore per giorno della settimana (lunedì..domenica): il lunedì è il giorno più affollato.
_FATTORE_SETTIMANA = np.array([1.10, 1.00, 1.00, 0.98, 1.00, 0.95, 0.94])
_AMPIEZZA_STAGIONE = 0.06     # +6% al picco invernale, -6% in estate
_GIORNO_PICCO = 20            # giorno dell'anno del picco invernale
_DECADIMENTO_KM = 15.0        # attrazione della struttura: popolazione x exp(-distanza / 15 km)
_DECADIMENTO_FUORI_KM = 30.0  # residenti di altre province: attrazione dei comuni vicini
_QUOTA_PROVINCIA = 0.95       # residenti nella provincia delle strutture
_QUOTA_ALTRE_PROVINCE = 0.04  # residenti in altre province italiane (il resto è estero)
_QUOTA_STRUTTURA_ABITUALE = 0.88

# Accessi per paziente: pazienti abituali (1 + Poisson) e pochi utenti frequenti.
_QUOTA_FREQUENTI = 0.015
_EXTRA_ABITUALI = 0.25
_EXTRA_FREQUENTI = 5.0
_QUOTA_RITORNI_FORZATI = 0.025  # quota di accessi successivi spostati entro 72 ore dal precedente

# Età per fasce [da, a] con peso (in %): mediana ~45, ~12% sotto i 15 anni, ~25% da 65 anni in su.
_FASCE_ETA = ((0, 0, 1.5), (1, 4, 4.0), (5, 9, 3.2), (10, 14, 3.3), (15, 24, 13.0), (25, 34, 12.5),
              (35, 44, 12.5), (45, 54, 13.0), (55, 64, 12.0), (65, 74, 9.5), (75, 84, 10.0),
              (85, 89, 3.8), (90, 94, 1.7), (95, 99, 0.45), (100, 105, 0.05))

# Triage in ingresso (R, G, V, B) per classe d'età: pediatrica, adulta, anziana.
_P_TRIAGE = np.array([[0.005, 0.090, 0.800, 0.105],
                      [0.010, 0.160, 0.775, 0.055],
                      [0.035, 0.380, 0.560, 0.025]])
_P_NERO = (0.00005, 0.0006)  # nero (deceduto) all'arrivo: sotto / da 65 anni

# Attesa arrivo -> presa in carico (minuti): mediana e sigma log-normale per R, G, V, B, N.
_ATTESA_MEDIANA = np.array([6.0, 20.0, 45.0, 66.0, 3.0])
_ATTESA_SIGMA = np.array([1.05, 1.05, 1.25, 0.95, 0.8])
_ATTESA_MAX_MIN = 18 * 60

# Esiti EMUR. Ricovero: quota per triage (R, G, V, B), poi età e diagnosi spostano la probabilità.
_P_RICOVERO = np.array([0.50, 0.33, 0.085, 0.005])
_ESITI_ALTRI = np.array(["1", "3", "4", "5", "6", "7", "8"])
_P_ESITI_ALTRI = np.array([  # quote sul totale del triage: domicilio (resto), trasferimento, decesso, ...
    [0.0, 0.090, 0.0700, 0.0100, 0.0000, 0.003, 0.0020],
    [0.0, 0.035, 0.0035, 0.0100, 0.0010, 0.013, 0.0040],
    [0.0, 0.009, 0.0001, 0.0030, 0.0035, 0.023, 0.0055],
    [0.0, 0.001, 0.0000, 0.0005, 0.0060, 0.028, 0.0050],
])

# Triage in uscita per i non ricoverati: righe = ingresso R, G, V, B; colonne = uscita R, G, V, B.
_P_USCITA = np.array([[0.68, 0.20, 0.10, 0.02],
                      [0.015, 0.45, 0.52, 0.015],
                      [0.0, 0.0, 0.948, 0.052],
                      [0.0, 0.0, 0.35, 0.65]])

# Durata presa in carico -> dimissione (minuti): mediana per esito e triage (R, G, V, B), sigma.
_DURATA_DOMICILIO = (np.array([200.0, 180.0, 70.0, 38.0]), 0.95)
_DURATA_RICOVERO = (np.array([380.0, 820.0, 860.0, 450.0]), 1.0)
_DURATA_ALTRI = {"3": (320.0, 0.85), "4": (200.0, 1.0), "5": (280.0, 0.9), "7": (100.0, 1.0),
                 "9": (35.0, 0.5)}
_PERMANENZA_ABBANDONO_PRE = (110.0, 0.8)  # esito 6: dall'arrivo all'uscita, senza presa in carico

# Prestazioni: mediana per triage (R, G, V, B) se non ricoverato; ricoverati a parte.
_PRESTAZIONI_MEDIANA = np.array([18.0, 11.0, 4.0, 2.0])
_PRESTAZIONI_RICOVERO = 24.0
_PRESTAZIONI_SIGMA = 0.85
_EURO_PRESTAZIONE = (9.4, 0.45)  # mediana e sigma del valore unitario
_TICKET_CENTESIMI = 2500

# Anomalie inserite di proposito (quote sugli accessi o sui pazienti).
_Q_TRIAGE_MANCANTE = 0.002
_Q_DIMISSIONE_MANCANTE_ABBANDONO = 0.97
_Q_DIMISSIONE_MANCANTE_ALTRI = 0.0001
_Q_DIAGNOSI_MANCANTE_ABBANDONO = 0.95
_Q_DIAGNOSI_MANCANTE_PRE_VISITA = 0.80
_Q_DIAGNOSI_MANCANTE_ALTRI = 0.0003
_Q_PERMANENZA_OLTRE_72H = 0.0005
_Q_RESIDENZA = {"mancante": 0.0002, "non_valida": 0.0002, "quattro_cifre": 0.0002, "senza_zeri": 0.0004}
_Q_PAZIENTI_DUE_SESSI = 0.0001
_Q_PROBLEMA_MANCANTE = 0.001
_Q_ATTESA_ZERO = 0.006
_QUOTA_COMUNE_PER_NOME = 0.10  # stile alternativo: comune scritto per nome invece che con il codice

# Cittadinanza (codici ISTAT degli Stati): pesi relativi tra gli stranieri residenti in Italia.
_CITTADINANZE_ESTERE = (
    ("436", 12.0), ("201", 11.0), ("235", 10.0), ("243", 5.5), ("460", 3.0), ("419", 3.0), ("314", 3.0),
    ("330", 2.5), ("305", 2.0), ("344", 2.0), ("450", 2.0), ("443", 2.0), ("615", 2.0), ("609", 1.5),
    ("254", 1.5), ("323", 1.5), ("605", 1.0), ("311", 1.0), ("233", 1.0), ("216", 0.8), ("215", 0.8),
    ("239", 0.6), ("241", 0.5), ("271", 0.8), ("252", 0.6), ("253", 0.6), ("608", 0.8), ("516", 0.8),
    ("404", 0.6), ("423", 0.8),
)
_CITTADINANZE_UE = frozenset({"235", "233", "216", "215", "239"})
# Stato di residenza dei residenti all'estero (codice comune = "999" + codice Stato).
_STATI_RESIDENZA_ESTERA = (
    ("241", 3.0), ("215", 1.5), ("216", 1.5), ("219", 1.0), ("235", 1.0), ("239", 0.6), ("201", 0.6),
    ("536", 0.6), ("232", 0.4), ("206", 0.4), ("203", 0.4), ("436", 0.5), ("605", 0.3), ("314", 0.3),
)
_RESIDENZE_NON_VALIDE = ("000000", "99X999", "ND", "0")

# Diagnosi ICD-9-CM (senza punto) frequenti in PS.
# codice, problema principale, peso, gravità (L lieve, M media, G grave),
# età (T tutte, P pediatrica, A anziani, D adulti e anziani, X età fertile, K neonati), sesso (F/M/""),
# reparto di ricovero tipico, fattore di ricovero.
_DIAGNOSI: tuple[tuple[str, str, float, str, str, str, str, float], ...] = (
    # traumatismi e avvelenamenti
    ("84500", "10", 1.6, "L", "T", "", "36", 0.1),   # distorsione della caviglia
    ("8449", "10", 1.0, "L", "T", "", "36", 0.1),    # distorsione del ginocchio e della gamba
    ("8470", "10", 1.0, "L", "D", "", "36", 0.1),    # distorsione del collo
    ("8472", "10", 0.6, "L", "D", "", "36", 0.1),    # distorsione lombare
    ("8409", "10", 0.5, "L", "T", "", "36", 0.1),    # distorsione della spalla
    ("84200", "10", 0.6, "L", "T", "", "36", 0.1),   # distorsione del polso
    ("9221", "10", 1.0, "L", "T", "", "36", 0.3),    # contusione della parete toracica
    ("92231", "10", 0.6, "L", "T", "", "36", 0.2),   # contusione del dorso
    ("920", "10", 1.0, "L", "T", "", "36", 0.2),     # contusione di faccia, cuoio capelluto e collo
    ("92300", "10", 0.5, "L", "T", "", "36", 0.1),   # contusione della spalla
    ("9233", "10", 0.5, "L", "T", "", "36", 0.1),    # contusione delle dita della mano
    ("92400", "10", 0.4, "L", "T", "", "36", 0.2),   # contusione della coscia
    ("92411", "10", 0.7, "L", "T", "", "36", 0.1),   # contusione del ginocchio
    ("92420", "10", 0.6, "L", "T", "", "36", 0.1),   # contusione del piede
    ("9248", "10", 0.6, "L", "T", "", "36", 0.3),    # contusioni multiple
    ("8730", "10", 0.8, "L", "T", "", "09", 0.1),    # ferita del cuoio capelluto
    ("87342", "10", 0.5, "L", "T", "", "09", 0.1),   # ferita della fronte
    ("8820", "10", 0.7, "L", "T", "", "12", 0.1),    # ferita della mano
    ("8830", "10", 0.8, "L", "T", "", "12", 0.1),    # ferita delle dita della mano
    ("8910", "10", 0.3, "L", "T", "", "09", 0.1),    # ferita del ginocchio e della gamba
    ("8798", "10", 0.3, "L", "T", "", "09", 0.1),    # ferita di sede non specificata
    ("9100", "10", 0.3, "L", "T", "", "09", 0.05),   # abrasione della testa
    ("9160", "10", 0.3, "L", "T", "", "09", 0.05),   # abrasione dell'anca e della gamba
    ("95901", "10", 1.2, "M", "T", "", "30", 0.4),   # trauma cranico non specificato
    ("8500", "10", 0.4, "M", "T", "", "30", 1.0),    # commozione cerebrale senza perdita di coscienza
    ("85011", "10", 0.15, "G", "T", "", "30", 2.0),  # commozione cerebrale con breve perdita di coscienza
    ("85400", "10", 0.1, "G", "A", "", "30", 4.0),   # traumatismo intracranico
    ("8020", "10", 0.25, "M", "D", "", "38", 0.3),   # frattura delle ossa nasali
    ("80700", "10", 0.4, "M", "A", "", "36", 1.0),   # frattura di costa
    ("8052", "10", 0.1, "G", "A", "", "36", 3.0),    # frattura di vertebra dorsale
    ("81000", "10", 0.15, "M", "T", "", "36", 0.6),  # frattura della clavicola
    ("81200", "10", 0.2, "M", "A", "", "36", 1.5),   # frattura dell'omero prossimale
    ("81341", "10", 0.4, "M", "A", "", "36", 1.2),   # frattura del radio distale
    ("81600", "10", 0.3, "L", "T", "", "36", 0.2),   # frattura di falange della mano
    ("82000", "10", 0.15, "G", "A", "", "36", 8.0),  # frattura del collo del femore
    ("82021", "10", 0.12, "G", "A", "", "36", 8.0),  # frattura intertrocanterica del femore
    ("8240", "10", 0.15, "M", "D", "", "36", 1.5),   # frattura del malleolo
    ("8248", "10", 0.15, "M", "T", "", "36", 1.5),   # frattura della caviglia
    ("82520", "10", 0.15, "M", "T", "", "36", 0.4),  # frattura del piede
    ("8260", "10", 0.2, "L", "T", "", "36", 0.1),    # frattura di falange del piede
    ("83100", "10", 0.12, "M", "D", "", "36", 0.5),  # lussazione della spalla
    ("9300", "17", 0.25, "L", "D", "", "34", 0.05),  # corpo estraneo nella cornea
    ("9181", "17", 0.25, "L", "T", "", "34", 0.05),  # abrasione della cornea
    ("9351", "23", 0.05, "M", "T", "", "58", 0.8),   # corpo estraneo nell'esofago
    ("94420", "27", 0.12, "L", "T", "", "12", 0.3),  # ustione della mano
    ("9599", "10", 0.8, "L", "T", "", "36", 0.2),    # traumatismo di sede non specificata
    ("9597", "10", 0.7, "L", "T", "", "36", 0.1),    # traumatismo di ginocchio, gamba, caviglia, piede
    ("9594", "10", 0.6, "L", "T", "", "36", 0.1),    # traumatismo della mano
    ("9593", "10", 0.5, "L", "T", "", "36", 0.1),    # traumatismo di gomito, avambraccio, polso
    ("9592", "10", 0.4, "L", "T", "", "36", 0.1),    # traumatismo di spalla e braccio
    ("9895", "13", 0.15, "L", "T", "", "26", 0.2),   # puntura di insetto
    ("9800", "11", 0.2, "M", "D", "", "26", 0.8),    # intossicazione da alcol
    ("9694", "11", 0.1, "M", "D", "", "40", 2.0),    # avvelenamento da benzodiazepine
    ("9779", "11", 0.08, "M", "T", "", "26", 1.5),   # avvelenamento da farmaco
    ("99520", "13", 0.15, "L", "T", "", "26", 0.3),  # reazione avversa a farmaco
    ("9953", "13", 0.3, "L", "T", "", "26", 0.2),    # allergia non specificata
    ("9951", "13", 0.12, "M", "T", "", "26", 0.8),   # edema angioneurotico
    # sintomi e stati mal definiti
    ("78650", "05", 1.8, "M", "D", "", "08", 0.6),   # dolore toracico
    ("78659", "05", 0.8, "M", "D", "", "08", 0.5),   # altro dolore toracico
    ("78900", "04", 1.8, "M", "T", "", "09", 0.5),   # dolore addominale
    ("78906", "04", 0.6, "L", "D", "", "58", 0.3),   # dolore epigastrico
    ("78903", "04", 0.4, "M", "T", "", "09", 0.8),   # dolore in fossa iliaca destra
    ("7840", "03", 1.0, "L", "T", "", "32", 0.3),    # cefalea
    ("7802", "02", 0.8, "M", "D", "", "26", 1.2),    # sincope e collasso
    ("7804", "03", 1.1, "L", "D", "", "26", 0.4),    # vertigini e capogiri
    ("7806", "12", 1.6, "L", "P", "", "26", 0.5),    # febbre
    ("78605", "06", 0.7, "M", "A", "", "26", 1.5),   # dispnea
    ("7862", "23", 0.4, "L", "T", "", "26", 0.2),    # tosse
    ("78609", "06", 0.2, "M", "T", "", "68", 1.0),   # altre alterazioni del respiro
    ("7850", "14", 0.2, "M", "D", "", "08", 0.8),    # tachicardia
    ("7851", "14", 0.6, "L", "D", "", "08", 0.3),    # palpitazioni
    ("78701", "23", 0.6, "L", "T", "", "26", 0.4),   # nausea con vomito
    ("78791", "23", 0.4, "L", "T", "", "58", 0.3),   # diarrea
    ("78079", "23", 0.7, "L", "A", "", "26", 0.8),   # malessere e affaticamento
    ("78039", "02", 0.25, "M", "T", "", "32", 1.5),  # convulsioni
    ("78031", "02", 0.12, "M", "P", "", "39", 1.0),  # convulsioni febbrili
    ("7820", "03", 0.3, "L", "D", "", "32", 0.4),    # disturbi della sensibilità cutanea
    ("7821", "20", 0.4, "L", "T", "", "52", 0.1),    # eruzione cutanea
    ("7823", "23", 0.3, "L", "A", "", "26", 0.5),    # edema
    ("7881", "22", 0.3, "L", "T", "", "43", 0.2),    # disuria
    ("78820", "22", 0.3, "M", "A", "M", "43", 0.8),  # ritenzione urinaria
    ("7847", "18", 0.5, "L", "T", "", "38", 0.2),    # epistassi
    ("78097", "02", 0.2, "M", "A", "", "26", 2.5),   # alterazione dello stato mentale
    ("7880", "22", 0.9, "M", "D", "", "43", 0.5),    # colica renale
    # fattori che influenzano lo stato di salute (codici V)
    ("V700", "24", 1.4, "L", "T", "", "26", 0.05),   # visita medica generale
    ("V7189", "23", 1.0, "L", "T", "", "26", 0.2),   # osservazione per sospetta condizione
    ("V719", "23", 0.6, "L", "T", "", "26", 0.2),    # osservazione per condizione non specificata
    ("V5832", "23", 0.6, "L", "T", "", "09", 0.02),  # rimozione di punti di sutura
    ("V5831", "23", 0.4, "L", "T", "", "09", 0.02),  # medicazione di ferita chirurgica
    ("V679", "23", 0.8, "L", "T", "", "26", 0.05),   # visita di controllo
    ("V681", "23", 0.4, "L", "T", "", "26", 0.02),   # rilascio di prescrizioni
    ("V600", "25", 0.1, "L", "D", "", "26", 0.2),    # mancanza di alloggio
    ("V221", "19", 0.6, "L", "X", "F", "37", 0.2),   # controllo di gravidanza
    ("V717", "05", 0.5, "M", "D", "", "08", 0.6),    # osservazione per sospetta malattia cardiovascolare
    # apparato respiratorio
    ("4659", "23", 1.8, "L", "P", "", "26", 0.1),    # infezione acuta delle vie aeree superiori
    ("462", "18", 0.8, "L", "P", "", "38", 0.1),     # faringite acuta
    ("4619", "18", 0.3, "L", "D", "", "38", 0.1),    # sinusite acuta
    ("4660", "23", 0.6, "L", "T", "", "26", 0.3),    # bronchite acuta
    ("490", "23", 0.4, "L", "T", "", "26", 0.3),     # bronchite non specificata
    ("486", "12", 0.9, "M", "A", "", "26", 3.0),     # polmonite
    ("49390", "06", 0.4, "M", "T", "", "68", 0.5),   # asma
    ("49392", "06", 0.2, "M", "T", "", "68", 1.2),   # asma con riacutizzazione
    ("49121", "06", 0.4, "M", "A", "", "68", 3.0),   # bronchite cronica ostruttiva riacutizzata
    ("496", "06", 0.3, "M", "A", "", "68", 1.5),     # ostruzione cronica delle vie respiratorie
    ("5119", "06", 0.12, "G", "A", "", "68", 3.5),   # versamento pleurico
    ("51881", "06", 0.25, "G", "A", "", "26", 5.0),  # insufficienza respiratoria acuta
    ("4644", "06", 0.15, "M", "P", "", "39", 1.0),   # laringite ostruttiva
    ("46400", "18", 0.2, "L", "T", "", "38", 0.2),   # laringite acuta
    # sistema circolatorio
    ("4019", "15", 1.2, "L", "A", "", "26", 0.2),    # ipertensione essenziale
    ("42731", "14", 0.9, "M", "A", "", "08", 1.5),   # fibrillazione atriale
    ("4280", "06", 0.6, "G", "A", "", "26", 4.0),    # scompenso cardiaco congestizio
    ("41071", "05", 0.2, "G", "A", "", "50", 7.0),   # infarto subendocardico
    ("4139", "05", 0.3, "M", "A", "", "08", 1.2),    # angina pectoris
    ("4359", "02", 0.3, "G", "A", "", "32", 2.0),    # ischemia cerebrale transitoria
    ("436", "02", 0.3, "G", "A", "", "32", 5.0),     # malattia cerebrovascolare acuta
    ("43491", "02", 0.15, "G", "A", "", "32", 6.0),  # occlusione di arteria cerebrale con infarto
    ("45340", "23", 0.15, "M", "D", "", "26", 1.0),  # trombosi venosa profonda dell'arto inferiore
    ("41519", "06", 0.08, "G", "A", "", "26", 6.0),  # embolia polmonare
    ("4580", "02", 0.25, "L", "A", "", "26", 0.6),   # ipotensione ortostatica
    ("4270", "14", 0.15, "M", "D", "", "08", 0.6),   # tachicardia parossistica sopraventricolare
    ("4275", "01", 0.04, "G", "A", "", "49", 2.0),   # arresto cardiaco
    # sistema osteomuscolare
    ("7242", "23", 1.3, "L", "D", "", "36", 0.1),    # lombalgia
    ("7243", "23", 0.5, "L", "D", "", "36", 0.2),    # sciatica
    ("7231", "23", 0.4, "L", "D", "", "36", 0.05),   # cervicalgia
    ("71946", "23", 0.6, "L", "T", "", "36", 0.1),   # dolore articolare del ginocchio
    ("71941", "23", 0.4, "L", "D", "", "36", 0.05),  # dolore articolare della spalla
    ("7295", "23", 0.8, "L", "T", "", "36", 0.1),    # dolore all'arto
    ("72981", "23", 0.2, "L", "T", "", "36", 0.2),   # tumefazione dell'arto
    ("72610", "23", 0.3, "L", "D", "", "36", 0.05),  # periartrite della spalla
    ("7291", "23", 0.3, "L", "D", "", "26", 0.1),    # mialgia
    ("7245", "23", 0.5, "L", "D", "", "36", 0.1),    # dorsalgia
    # sistema nervoso e organi di senso
    ("3804", "18", 0.4, "L", "T", "", "38", 0.02),   # tappo di cerume
    ("38010", "18", 0.4, "L", "T", "", "38", 0.05),  # otite esterna
    ("38200", "18", 0.7, "L", "P", "", "38", 0.05),  # otite media acuta
    ("3829", "18", 0.4, "L", "P", "", "38", 0.05),   # otite media
    ("37200", "17", 0.5, "L", "T", "", "34", 0.02),  # congiuntivite acuta
    ("37230", "17", 0.6, "L", "T", "", "34", 0.02),  # congiuntivite
    ("3510", "03", 0.15, "M", "D", "", "32", 0.6),   # paralisi di Bell
    ("34690", "03", 0.5, "L", "D", "", "32", 0.2),   # emicrania
    ("34590", "02", 0.3, "M", "T", "", "32", 1.5),   # epilessia
    ("38611", "03", 0.5, "L", "D", "", "38", 0.3),   # vertigine parossistica posizionale
    ("3540", "23", 0.1, "L", "D", "", "36", 0.05),   # sindrome del tunnel carpale
    # apparato digerente
    ("5589", "04", 0.8, "L", "T", "", "58", 0.3),    # gastroenterite non infettiva
    ("5409", "04", 0.25, "G", "T", "", "09", 8.0),   # appendicite acuta
    ("5770", "04", 0.15, "G", "D", "", "58", 7.0),   # pancreatite acuta
    ("57400", "04", 0.15, "M", "D", "", "09", 5.0),  # calcolosi della colecisti con colecistite acuta
    ("57420", "04", 0.3, "M", "D", "", "09", 0.8),   # calcolosi della colecisti senza colecistite
    ("5368", "04", 0.4, "L", "D", "", "58", 0.1),    # dispepsia
    ("53081", "04", 0.3, "L", "D", "", "58", 0.1),   # reflusso esofageo
    ("5609", "04", 0.12, "G", "A", "", "09", 7.0),   # occlusione intestinale
    ("5781", "04", 0.12, "G", "A", "", "58", 5.0),   # melena
    ("56400", "04", 0.35, "L", "T", "", "58", 0.2),  # stipsi
    ("55090", "04", 0.12, "M", "D", "", "09", 1.5),  # ernia inguinale
    ("5225", "21", 0.25, "L", "D", "", "35", 0.05),  # ascesso periapicale
    ("5259", "21", 0.25, "L", "T", "", "35", 0.02),  # disturbo dei denti
    ("56211", "04", 0.15, "M", "A", "", "09", 3.0),  # diverticolite del colon
    # apparato genitourinario
    ("5990", "22", 1.2, "L", "T", "", "26", 0.4),    # infezione delle vie urinarie
    ("5921", "22", 0.4, "M", "D", "", "43", 0.8),    # calcolosi dell'uretere
    ("5920", "22", 0.2, "M", "D", "", "43", 0.5),    # calcolosi del rene
    ("5950", "22", 0.3, "L", "D", "F", "43", 0.1),   # cistite acuta
    ("6202", "19", 0.15, "M", "X", "F", "37", 0.5),  # cisti ovarica
    ("6259", "19", 0.4, "L", "X", "F", "37", 0.2),   # disturbo degli organi genitali femminili
    ("6262", "19", 0.2, "L", "X", "F", "37", 0.3),   # mestruazioni abbondanti
    ("5849", "22", 0.15, "G", "A", "", "29", 5.0),   # insufficienza renale acuta
    # gravidanza
    ("64003", "19", 0.4, "M", "X", "F", "37", 1.5),  # minaccia d'aborto
    ("64303", "19", 0.2, "M", "X", "F", "37", 1.0),  # iperemesi gravidica
    ("64403", "19", 0.3, "M", "X", "F", "37", 2.5),  # minaccia di parto prematuro
    ("63490", "19", 0.2, "M", "X", "F", "37", 2.0),  # aborto spontaneo
    # disturbi mentali
    ("30000", "16", 0.8, "L", "D", "", "40", 0.1),   # stato d'ansia
    ("30001", "16", 0.4, "L", "D", "", "40", 0.05),  # attacco di panico
    ("311", "28", 0.3, "L", "D", "", "40", 0.5),     # disturbo depressivo
    ("2989", "28", 0.2, "M", "D", "", "40", 3.0),    # psicosi
    ("30500", "11", 0.4, "M", "D", "", "26", 0.5),   # abuso di alcol
    ("29590", "28", 0.12, "M", "D", "", "40", 3.0),  # schizofrenia
    ("3089", "16", 0.3, "L", "T", "", "40", 0.1),    # reazione acuta da stress
    ("29620", "28", 0.12, "M", "D", "", "40", 2.5),  # episodio depressivo maggiore
    # malattie infettive
    ("0799", "12", 1.2, "L", "P", "", "24", 0.1),    # infezione virale
    ("0091", "04", 0.5, "L", "P", "", "24", 0.3),    # enterite di presunta origine infettiva
    ("0090", "04", 0.2, "L", "T", "", "24", 0.3),    # colite infettiva
    ("0529", "20", 0.2, "L", "P", "", "24", 0.05),   # varicella
    ("0539", "20", 0.3, "L", "A", "", "24", 0.1),    # herpes zoster
    ("0549", "20", 0.1, "L", "T", "", "24", 0.05),   # herpes simplex
    ("0389", "12", 0.12, "G", "A", "", "24", 8.0),   # setticemia
    ("0340", "18", 0.3, "L", "P", "", "38", 0.05),   # faringite streptococcica
    # pelle e sottocutaneo
    ("6829", "20", 0.5, "L", "T", "", "52", 0.5),    # cellulite e ascesso
    ("6826", "20", 0.3, "L", "D", "", "52", 0.6),    # cellulite della gamba
    ("7089", "13", 0.5, "L", "T", "", "52", 0.1),    # orticaria
    ("6929", "20", 0.3, "L", "T", "", "52", 0.05),   # dermatite da contatto
    ("6809", "20", 0.15, "L", "D", "", "52", 0.1),   # foruncolo
    ("7030", "20", 0.15, "L", "D", "", "09", 0.02),  # unghia incarnita
    # endocrine, sangue, tumori, condizioni perinatali
    ("25000", "23", 0.2, "L", "A", "", "19", 0.5),   # diabete mellito senza complicanze
    ("27651", "23", 0.25, "M", "A", "", "26", 2.0),  # disidratazione
    ("2768", "23", 0.15, "M", "A", "", "26", 2.0),   # ipopotassiemia
    ("2512", "23", 0.15, "M", "D", "", "19", 1.0),   # ipoglicemia
    ("2859", "23", 0.35, "L", "A", "", "26", 1.5),   # anemia
    ("2809", "23", 0.12, "L", "D", "", "26", 0.5),   # anemia sideropenica
    ("1629", "06", 0.15, "G", "A", "", "64", 5.0),   # tumore maligno del polmone
    ("1991", "23", 0.15, "G", "A", "", "64", 4.0),   # tumore maligno di sede non specificata
    ("7746", "23", 0.2, "M", "K", "", "39", 2.0),    # ittero neonatale
    ("7793", "23", 0.15, "L", "K", "", "39", 0.5),   # problemi di alimentazione del neonato
)
# Diagnosi per chi arriva già deceduto (triage nero).
_DIAGNOSI_NERO = (("7981", 0.4), ("7989", 0.3), ("4275", 0.3))
# Diagnosi secondarie frequenti (comorbidità).
_DIAGNOSI_SECONDARIE = (
    ("4019", 3.0), ("25000", 1.5), ("42731", 1.2), ("4280", 0.6), ("496", 0.6), ("V5861", 1.0),
    ("V5869", 0.8), ("2724", 0.8), ("3051", 0.6), ("2859", 0.5), ("5859", 0.5), ("27800", 0.4),
    ("41400", 0.6), ("V4581", 0.3), ("30000", 0.4), ("2449", 0.4),
)
_Q_SECONDARIA = (0.04, 0.16)  # sotto / da 65 anni

# Affinità tra gravità della diagnosi e triage (R, G, V, B).
_AFF_GRAVITA = {"L": (0.05, 0.45, 1.15, 1.9), "M": (0.5, 1.6, 0.85, 0.35), "G": (6.0, 2.4, 0.15, 0.02)}
# Affinità tra profilo d'età della diagnosi e classe d'età (0 anni, 1-14, 15-64, 65+).
_AFF_ETA = {"T": (1.0, 1.0, 1.0, 1.0), "P": (5.0, 5.0, 0.7, 0.4), "A": (0.02, 0.05, 0.7, 3.0),
            "D": (0.05, 0.1, 1.1, 1.1), "X": (0.0, 0.01, 1.6, 0.01), "K": (8.0, 0.0, 0.0, 0.0)}

_TRIAGE_COLORI = np.array(["R", "G", "V", "B", "N"])


# --------------------------------------------------------------------------------------------------
# Funzioni di supporto
# --------------------------------------------------------------------------------------------------

def _lettere(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA (come le colonne di Excel)."""
    s = ""
    i += 1
    while i > 0:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _pasqua(anno: int) -> date:
    """Domenica di Pasqua (calendario gregoriano, algoritmo anonimo)."""
    a, b, c = anno % 19, anno // 100, anno % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    mese = (h + m - 7 * n + 114) // 31
    giorno = (h + m - 7 * n + 114) % 31 + 1
    return date(anno, mese, giorno)


def _festivi(giorni: pd.DatetimeIndex) -> np.ndarray:
    """Vero per i festivi nazionali italiani (Pasqua e Pasquetta comprese), per qualsiasi anno."""
    fissi = ((1, 1), (1, 6), (4, 25), (5, 1), (6, 2), (8, 15), (11, 1), (12, 8), (12, 25), (12, 26))
    feste: set[date] = set()
    for anno in sorted(set(giorni.year)):
        feste.update(date(anno, m, g) for m, g in fissi)
        p = _pasqua(anno)
        feste.update((p, p + timedelta(days=1)))
    return np.array([d in feste for d in giorni.date], dtype=bool)


def _haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Distanza in linea d'aria (km) con broadcasting numpy."""
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(x, dtype=float)) for x in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def _filtra_provincia(comuni: pd.DataFrame, provincia: str) -> pd.Series:
    """Maschera dei comuni della provincia (sigla, codice a 3 cifre o nome)."""
    p = str(provincia).strip()
    mask = comuni["sigla_prov"].str.upper() == p.upper()
    if not mask.any() and p.isdigit():
        mask = comuni["cod_prov"] == p.zfill(3)
    if not mask.any():
        mask = comuni["provincia"].str.casefold() == p.casefold()
    mask = mask.fillna(False).astype(bool)
    if not mask.any():
        raise ValueError(f"Provincia non trovata: {provincia!r} (usare la sigla, es. 'PV')")
    return mask


def _scegli(rng: np.random.Generator, pesi, n: int) -> np.ndarray:
    p = np.asarray(pesi, dtype=float)
    return rng.choice(len(p), size=n, p=p / p.sum())


def _lognormale(rng: np.random.Generator, mediana, sigma, n: int) -> np.ndarray:
    return np.asarray(mediana, dtype=float) * np.exp(rng.normal(0.0, 1.0, n) * np.asarray(sigma, dtype=float))


def _pesi_eta() -> np.ndarray:
    w = np.zeros(106)
    for da, a, peso in _FASCE_ETA:
        w[da:a + 1] = peso / (a - da + 1)
    return w / w.sum()


def _classe_eta(eta: np.ndarray) -> np.ndarray:
    """0 = meno di 1 anno, 1 = 1-14, 2 = 15-64, 3 = 65 e oltre."""
    return np.select([eta < 1, eta < 15, eta < 65], [0, 1, 2], 3)


def _fine_precedente(arr_o: np.ndarray, paz_o: np.ndarray, perm_o: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per accessi ordinati per paziente e arrivo: (stesso paziente del precedente, fine più tarda dei precedenti).

    Massimo cumulato per gruppo senza cicli: ogni paziente riceve una base molto grande (2**32 secondi).
    """
    t0 = int(arr_o.min()) if len(arr_o) else 0
    base = paz_o.astype(np.int64) << 32
    cm = np.maximum.accumulate(arr_o + perm_o - t0 + base)
    stesso = np.r_[False, paz_o[1:] == paz_o[:-1]]
    fine_prec = np.r_[np.int64(0), cm[:-1] - base[1:] + t0]
    return stesso, fine_prec


def _separa_accessi(arrivo: np.ndarray, paz: np.ndarray, sec_perm: np.ndarray, n_paz: int, fine: int,
                    rng: np.random.Generator, passi: int = 8) -> tuple[np.ndarray, np.ndarray, int]:
    """Evita che due accessi dello stesso paziente si sovrappongano.

    L'accesso che inizia prima della fine del precedente (più un'ora) viene spostato in avanti di giorni
    interi, così l'ora del giorno non cambia. Se esce dal periodo o resta sovrapposto dopo alcuni passi,
    passa a un paziente nuovo (stessi attributi del paziente di origine).
    """
    arrivo, paz = arrivo.copy(), paz.copy()
    nuovi: list[np.ndarray] = []
    for passo in range(passi + 1):
        o = np.lexsort((arrivo, paz))
        stesso, fine_prec = _fine_precedente(arrivo[o], paz[o], sec_perm[o])
        sov = stesso & (arrivo[o] < fine_prec + 3600)
        if not sov.any():
            break
        k = o[sov]
        if passo == passi:
            nuovi.append(k)
            break
        giorni = np.ceil((fine_prec[sov] + 3600 - arrivo[k]) / 86400).astype(np.int64)
        spostato = arrivo[k] + (giorni + rng.integers(0, 6, len(k))) * 86400
        dentro = spostato < fine
        arrivo[k[dentro]] = spostato[dentro]
        if (~dentro).any():
            fuori = k[~dentro]
            paz[fuori] = n_paz + np.arange(len(fuori))
            n_paz += len(fuori)
    for k in nuovi:
        paz[k] = n_paz + np.arange(len(k))
        n_paz += len(k)
    return arrivo, paz, n_paz


def _ritorni_ravvicinati(arrivo: np.ndarray, paz: np.ndarray, sec_perm: np.ndarray, fine: int,
                         rng: np.random.Generator) -> np.ndarray:
    """Avvicina alcuni accessi successivi al precedente (ritorno tra 1 e 60 ore dopo l'uscita).

    Si sposta un accesso solo se non si sovrappone al successivo dello stesso paziente.
    """
    n = len(arrivo)
    ordine = np.lexsort((arrivo, paz))
    paz_o, arr_o, perm_o = paz[ordine], arrivo[ordine].copy(), sec_perm[ordine]
    stesso_prec = np.r_[False, paz_o[1:] == paz_o[:-1]]
    stesso_succ = np.r_[paz_o[1:] == paz_o[:-1], False]
    scelto = stesso_prec & (rng.random(n) < _QUOTA_RITORNI_FORZATI)
    scelto &= ~np.r_[False, scelto[:-1]]
    fine_prec = np.r_[arr_o[:1] + perm_o[:1], arr_o[:-1] + perm_o[:-1]]
    nuovo = fine_prec + rng.integers(3600, 60 * 3600, size=n)
    lontano = np.iinfo(np.int64).max // 4
    succ_arr = np.where(stesso_succ, np.r_[arr_o[1:], lontano], lontano)
    scelto &= (nuovo + perm_o + 3600 < succ_arr) & (nuovo < fine) & (nuovo < arr_o)
    arr_o[scelto] = nuovo[scelto]
    risultato = np.empty_like(arrivo)
    risultato[ordine] = arr_o
    return risultato


# --------------------------------------------------------------------------------------------------
# Strutture
# --------------------------------------------------------------------------------------------------

def genera_strutture(provincia: str = "PV", n: int = 3) -> pd.DataFrame:
    """Strutture di PS inventate, poste nei comuni più popolosi della provincia.

    Colonne: codice_struttura ("PS01", ...), nome ("PS Ospedale A", ...), comune_sede (codice ISTAT), tipo.
    Se le strutture sono più dei comuni, alcuni comuni ne ospitano più di una.
    """
    if int(n) < 1:
        raise ValueError("Serve almeno una struttura")
    n = int(n)
    com = riferimenti.comuni()
    cp = com[_filtra_provincia(com, provincia)].copy()
    cp["pop"] = cp["pop_tot"].astype("float64").fillna(0)
    cp = cp.sort_values(["pop", "cod_istat"], ascending=[False, True], kind="stable")
    sedi = cp["cod_istat"].to_numpy()[np.arange(n) % len(cp)]
    larghezza = max(2, len(str(n)))
    return pd.DataFrame({
        "codice_struttura": pd.array([f"PS{i + 1:0{larghezza}d}" for i in range(n)], dtype="string"),
        "nome": pd.array([f"PS Ospedale {_lettere(i)}" for i in range(n)], dtype="string"),
        "comune_sede": pd.array(sedi, dtype="string"),
        "tipo": pd.array(["generale"] * n, dtype="string"),
    })


# --------------------------------------------------------------------------------------------------
# Generazione
# --------------------------------------------------------------------------------------------------

def genera(n_giorni: int = 365, inizio: str = "2025-01-01", accessi_giorno: float = 250,
           strutture: int | pd.DataFrame = 3, provincia: str = "PV", stile: str = "emur", seme: int = 42,
           triage: str | None = None) -> pd.DataFrame:
    """Genera una tabella sintetica degli accessi in PS (una riga per accesso).

    - ``n_giorni``, ``inizio``: periodo degli arrivi; ``accessi_giorno``: media giornaliera.
    - ``strutture``: numero di strutture (create con `genera_strutture`) oppure una tabella con
      ``codice_struttura`` e ``comune_sede``.
    - ``provincia``: sigla (es. "PV"), codice o nome della provincia delle strutture.
    - ``stile``: "emur" (tracciato EMUR) oppure "alternativo" (intestazioni inglesi, per la mappatura).
    - ``triage``: "colori_4" (R/G/V/B/N), "numerico_5" (1-5) o "lettere_5" (R/A/Z/V/B/N).
      Se manca: "colori_4" per lo stile emur, "numerico_5" per lo stile alternativo.
    - ``seme``: stesso seme, stessa tabella.
    """
    if stile not in STILI:
        raise ValueError(f"Stile sconosciuto: {stile!r}. Valori ammessi: {', '.join(STILI)}")
    if triage is None:
        triage = "colori_4" if stile == "emur" else "numerico_5"
    if triage not in VARIANTI_TRIAGE:
        raise ValueError(f"Variante di triage sconosciuta: {triage!r}. Valori ammessi: {', '.join(VARIANTI_TRIAGE)}")
    if int(n_giorni) < 1 or float(accessi_giorno) <= 0:
        raise ValueError("n_giorni deve essere almeno 1 e accessi_giorno maggiore di zero")
    if isinstance(strutture, pd.DataFrame):
        tab_st = strutture.reset_index(drop=True)
        for col in ("codice_struttura", "comune_sede"):
            if col not in tab_st.columns:
                raise ValueError(f"Nella tabella delle strutture manca la colonna {col!r}")
    else:
        tab_st = genera_strutture(provincia, int(strutture))
    b = _genera_base(int(n_giorni), pd.Timestamp(inizio).normalize(), float(accessi_giorno), tab_st,
                     provincia, np.random.default_rng(seme))
    if stile == "emur":
        return _formatta_emur(b, triage)
    return _formatta_alternativo(b, triage)


def _genera_base(n_giorni: int, inizio: pd.Timestamp, accessi_giorno: float, tab_st: pd.DataFrame,
                 provincia: str, rng: np.random.Generator) -> dict:
    """Genera tutti gli attributi come array numpy (un elemento per accesso)."""
    # --- calendario e numero di accessi per giorno ---------------------------------------------
    giorni = pd.date_range(inizio, periods=n_giorni, freq="D")
    dow = np.asarray(giorni.day_of_week)
    doy = np.asarray(giorni.day_of_year)
    stagione = 1 + _AMPIEZZA_STAGIONE * np.cos(2 * np.pi * (doy - _GIORNO_PICCO) / 365.25)
    fattore = np.where(_festivi(giorni), _FATTORE_SETTIMANA[6], _FATTORE_SETTIMANA[dow]) * stagione
    n_giorno = rng.poisson(accessi_giorno * fattore / fattore.mean())
    n = int(n_giorno.sum())
    if n == 0:
        return {"n": 0}

    sec_giorno = giorni.values.astype("datetime64[s]").astype(np.int64)
    idx_giorno = np.repeat(np.arange(n_giorni), n_giorno)
    profilo = _PROFILO_ORARIO / _PROFILO_ORARIO.sum()
    ora = rng.choice(24, size=n, p=profilo)
    arrivo = np.sort(sec_giorno[idx_giorno] + ora * 3600 + rng.integers(0, 3600, size=n))
    fine_periodo = int(sec_giorno[-1]) + 86400

    # --- strutture e attrazione dei comuni --------------------------------------------------------
    com = riferimenti.comuni()
    in_prov = _filtra_provincia(com, provincia).to_numpy()
    pop = com["pop_tot"].astype("float64").fillna(0).to_numpy()
    lat, lon = com["lat"].to_numpy(float), com["lon"].to_numpy(float)
    cod_com = com["cod_istat"].to_numpy(dtype=object)
    pos = pd.Series(np.arange(len(com)), index=com["cod_istat"].astype(str))
    sede = tab_st["comune_sede"].astype("string").to_numpy(dtype=object)
    if not pd.Index(sede).isin(pos.index).all():
        raise ValueError("Alcuni comuni sede delle strutture non sono codici ISTAT attuali")
    i_sede = pos.loc[list(sede)].to_numpy()
    n_st = len(tab_st)
    dist = _haversine_km(lat[:, None], lon[:, None], lat[i_sede][None, :], lon[i_sede][None, :])
    i_prov = np.flatnonzero(in_prov)
    i_fuori = np.flatnonzero(~in_prov)
    attr = pop[i_prov, None] * np.exp(-dist[i_prov] / _DECADIMENTO_KM)   # comuni x strutture
    massa = attr.sum(axis=0)
    p_st = massa / massa.sum() if massa.sum() > 0 else np.full(n_st, 1 / n_st)

    # --- pazienti ---------------------------------------------------------------------------------
    f_per = float(np.clip((n_giorni / 365.0) ** 0.3, 0.2, 2.0))
    media = 1 + f_per * ((1 - _QUOTA_FREQUENTI) * _EXTRA_ABITUALI + _QUOTA_FREQUENTI * _EXTRA_FREQUENTI)
    conteggi: list[np.ndarray] = []
    totale = 0
    while totale < n:
        m = int((n - totale) / media * 1.1) + 10
        freq = rng.random(m) < _QUOTA_FREQUENTI
        c = 1 + np.where(freq, rng.poisson(_EXTRA_FREQUENTI * f_per, m), rng.poisson(_EXTRA_ABITUALI * f_per, m))
        conteggi.append(c)
        totale += int(c.sum())
    cnt = np.concatenate(conteggi)
    cum = np.cumsum(cnt)
    n_paz = int(np.searchsorted(cum, n) + 1)
    cnt = cnt[:n_paz].copy()
    cnt[-1] -= int(cum[n_paz - 1] - n)
    paz = np.repeat(np.arange(n_paz), cnt)[rng.permutation(n)]

    # attributi del paziente (costanti tra gli accessi)
    eta0 = rng.choice(106, size=n_paz, p=_pesi_eta())
    p_f = np.select([eta0 < 15, eta0 < 65, eta0 < 85], [0.46, 0.505, 0.53], 0.64)
    femmina_paz = rng.random(n_paz) < p_f
    st_abituale = rng.choice(n_st, size=n_paz, p=p_st)

    u = rng.random(n_paz)
    tipo_res = np.select([u < _QUOTA_PROVINCIA, u < _QUOTA_PROVINCIA + _QUOTA_ALTRE_PROVINCE], [0, 1], 2)
    residenza = np.empty(n_paz, dtype=object)
    for s in range(n_st):
        sel = np.flatnonzero((tipo_res == 0) & (st_abituale == s))
        if len(sel):
            residenza[sel] = cod_com[i_prov[_scegli(rng, attr[:, s] + 1e-12, len(sel))]]
        sel = np.flatnonzero((tipo_res == 1) & (st_abituale == s))
        if len(sel) and len(i_fuori):
            vicino = pop[i_fuori] * np.exp(-dist[i_fuori, s] / _DECADIMENTO_FUORI_KM)
            w = 0.65 * vicino / max(vicino.sum(), 1e-12) + 0.35 * pop[i_fuori] / max(pop[i_fuori].sum(), 1e-12)
            residenza[sel] = cod_com[i_fuori[_scegli(rng, w, len(sel))]]
        elif len(sel):
            tipo_res[sel] = 0
            residenza[sel] = cod_com[i_prov[_scegli(rng, attr[:, s] + 1e-12, len(sel))]]
    sel = np.flatnonzero(tipo_res == 2)
    stati = np.array([c for c, _ in _STATI_RESIDENZA_ESTERA], dtype=object)
    stato_res = stati[_scegli(rng, [w for _, w in _STATI_RESIDENZA_ESTERA], len(sel))]
    residenza[sel] = "999" + stato_res

    # cittadinanza
    estere = np.array([c for c, _ in _CITTADINANZE_ESTERE], dtype=object)
    straniero = rng.random(n_paz) < np.where(eta0 < 65, 0.115, 0.02)
    cittadinanza = np.full(n_paz, "100", dtype=object)
    cittadinanza[straniero] = estere[_scegli(rng, [w for _, w in _CITTADINANZE_ESTERE], int(straniero.sum()))]
    stesso_stato = rng.random(len(sel)) < 0.8
    cittadinanza[sel] = np.where(stesso_stato, stato_res, "100")
    stp_paz = (cittadinanza != "100") & ~np.isin(cittadinanza, list(_CITTADINANZE_UE)) & (rng.random(n_paz) < 0.15)

    # anomalie della residenza (per paziente, solo codici italiani)
    italiano = tipo_res < 2
    u = rng.random(n_paz)
    q = _Q_RESIDENZA
    soglie = np.cumsum([q["mancante"], q["non_valida"], q["quattro_cifre"], q["senza_zeri"]])
    anom = np.where(italiano, np.searchsorted(soglie, u, side="right"), 4)   # 4 = nessuna anomalia
    res_ok = residenza.copy()
    residenza[anom == 0] = None
    k = np.flatnonzero(anom == 1)
    residenza[k] = np.array(_RESIDENZE_NON_VALIDE, dtype=object)[rng.integers(0, len(_RESIDENZE_NON_VALIDE), len(k))]
    k = np.flatnonzero(anom == 2)
    residenza[k] = pd.Series(res_ok[k], dtype="string").str[2:].to_numpy(dtype=object)          # 4 cifre
    k = np.flatnonzero(anom == 3)
    residenza[k] = pd.Series(res_ok[k], dtype="string").str.lstrip("0").to_numpy(dtype=object)  # zeri persi
    residenza_anomala = anom < 4

    # --- attributi dell'accesso -------------------------------------------------------------------
    anno_inizio = inizio.year
    anno_arrivo = arrivo.astype("datetime64[s]").astype("datetime64[Y]").astype(int) + 1970
    anno_nascita = anno_inizio - eta0
    eta = np.clip(anno_arrivo - anno_nascita[paz], 0, None)
    classe = _classe_eta(eta)
    gruppo3 = np.minimum(np.maximum(classe - 1, 0), 2)        # 0 pediatrico, 1 adulto, 2 anziano
    femmina = femmina_paz[paz]
    struttura = np.where(rng.random(n) < _QUOTA_STRUTTURA_ABITUALE, st_abituale[paz],
                         rng.choice(n_st, size=n, p=p_st))

    # triage in ingresso (0 R, 1 G, 2 V, 3 B, 4 N)
    tri = np.empty(n, dtype=np.int64)
    for g in range(3):
        k = np.flatnonzero(gruppo3 == g)
        tri[k] = _scegli(rng, _P_TRIAGE[g], len(k))
    tri[rng.random(n) < np.where(gruppo3 == 2, _P_NERO[1], _P_NERO[0])] = 4

    # diagnosi principale secondo triage, classe d'età e sesso
    dx_cod = np.array([d[0] for d in _DIAGNOSI], dtype=object)
    dx_prob = np.array([d[1] for d in _DIAGNOSI], dtype=object)
    dx_peso = np.array([d[2] for d in _DIAGNOSI])
    dx_aff_g = np.array([_AFF_GRAVITA[d[3]] for d in _DIAGNOSI])            # diagnosi x triage
    dx_aff_e = np.array([_AFF_ETA[d[4]] for d in _DIAGNOSI])                # diagnosi x classe d'età
    dx_sesso = np.array([d[5] for d in _DIAGNOSI], dtype=object)
    dx_rep = np.array([d[6] for d in _DIAGNOSI], dtype=object)
    dx_ric = np.array([d[7] for d in _DIAGNOSI])
    i_dx = np.full(n, -1, dtype=np.int64)
    for t in range(4):
        for c in range(4):
            for f in (False, True):
                k = np.flatnonzero((tri == t) & (classe == c) & (femmina == f))
                if not len(k):
                    continue
                w = dx_peso * dx_aff_g[:, t] * dx_aff_e[:, c] * (dx_sesso != ("M" if f else "F"))
                i_dx[k] = _scegli(rng, w, len(k))
    nero = tri == 4
    cod_dx = np.where(i_dx >= 0, dx_cod[np.maximum(i_dx, 0)], None).astype(object)
    cod_dx[nero] = np.array([c for c, _ in _DIAGNOSI_NERO], dtype=object)[
        _scegli(rng, [w for _, w in _DIAGNOSI_NERO], int(nero.sum()))]
    problema = np.where(i_dx >= 0, dx_prob[np.maximum(i_dx, 0)], "01").astype(object)

    # esito
    esito = np.full(n, "1", dtype=object)
    fatt_eta = np.array([0.5, 1.0, 2.2])[gruppo3] * dx_ric[np.maximum(i_dx, 0)]
    p_ric = np.zeros(n)
    for t in range(4):
        k = np.flatnonzero(tri == t)
        if not len(k):
            continue
        p = fatt_eta[k]
        for _ in range(4):   # taratura: la media del triage resta quella del parametro
            p = np.minimum(p * _P_RICOVERO[t] / max(p.mean(), 1e-12), 0.95)
        p_ric[k] = p
    ricoverato = (rng.random(n) < p_ric) & ~nero
    esito[ricoverato] = "2"
    for t in range(4):
        k = np.flatnonzero((tri == t) & ~ricoverato)
        if not len(k):
            continue
        pa = _P_ESITI_ALTRI[t] / (1 - _P_RICOVERO[t])
        pa[0] = max(0.0, 1 - pa[1:].sum())
        esito[k] = _ESITI_ALTRI[_scegli(rng, pa, len(k))]
    esito[nero] = np.where(rng.random(int(nero.sum())) < 0.85, "9", "4")

    # triage in uscita
    tri_u = np.empty(n, dtype=np.int64)
    for t in range(4):
        k = np.flatnonzero(tri == t)
        tri_u[k] = _scegli(rng, _P_USCITA[t], len(k))
    grave = np.isin(esito, ["2", "3", "5"])
    v = rng.random(n)
    tri_u = np.where(grave & (tri == 0), np.where(v < 0.8, 0, 1), tri_u)
    tri_u = np.where(grave & (tri == 1), np.where(v < 0.6, 1, 2), tri_u)
    tri_u = np.where(grave & (tri == 2), np.where(v < 0.1, 1, 2), tri_u)
    tri_u = np.where(grave & (tri == 3), 2, tri_u)
    tri_u[np.isin(esito, ["4", "9"])] = 4

    # attesa e durata (in minuti)
    affollamento = (_PROFILO_ORARIO / _PROFILO_ORARIO.mean()) ** 0.3
    quota_st = np.bincount(struttura, minlength=n_st) / n
    fatt_st = (np.maximum(quota_st, 1e-9) / quota_st[quota_st > 0].mean()) ** 0.25
    ora_arr = (arrivo % 86400) // 3600
    attesa = _lognormale(rng, _ATTESA_MEDIANA[tri], _ATTESA_SIGMA[tri], n) * affollamento[ora_arr] * fatt_st[struttura]
    attesa = np.minimum(attesa, _ATTESA_MAX_MIN)
    attesa[rng.random(n) < _Q_ATTESA_ZERO] = 0.0
    tri4 = np.minimum(tri, 3)
    durata = _lognormale(rng, _DURATA_DOMICILIO[0][tri4], _DURATA_DOMICILIO[1], n)
    k = esito == "2"
    durata[k] = _lognormale(rng, _DURATA_RICOVERO[0][tri4[k]], _DURATA_RICOVERO[1], int(k.sum()))
    for e, (med, sig) in _DURATA_ALTRI.items():
        k = esito == e
        durata[k] = _lognormale(rng, med, sig, int(k.sum()))
    lunga = (rng.random(n) < _Q_PERMANENZA_OLTRE_72H) & np.isin(esito, ["1", "2"])
    durata[lunga] = rng.uniform(72 * 60, 9 * 24 * 60, int(lunga.sum())) - attesa[lunga]
    pre_visita = esito == "6"
    permanenza = attesa + durata
    permanenza[pre_visita] = _lognormale(rng, *_PERMANENZA_ABBANDONO_PRE, int(pre_visita.sum()))
    sec_attesa = np.round(attesa * 60).astype(np.int64)
    sec_perm = np.maximum(np.round(permanenza * 60).astype(np.int64), sec_attesa + 60)
    sec_perm[pre_visita] = np.round(permanenza[pre_visita] * 60).astype(np.int64)

    # accessi dello stesso paziente: mai sovrapposti; alcuni ritorni entro 72 ore.
    # Da qui gli attributi del paziente si leggono con paz_attr (il paziente "di origine"):
    # un accesso che non trova posto passa a un paziente nuovo con gli stessi attributi.
    paz_attr = paz.copy()
    arrivo, paz, n_paz = _separa_accessi(arrivo, paz, sec_perm, n_paz, fine_periodo, rng)
    arrivo = _ritorni_ravvicinati(arrivo, paz, sec_perm, fine_periodo, rng)
    ordine = np.lexsort((arrivo, paz))
    paz_o = paz[ordine]
    stesso_succ = np.r_[paz_o[1:] == paz_o[:-1], False]

    # pazienti con due sessi diversi: si cambia il sesso nell'ultimo accesso
    multi = np.flatnonzero(np.bincount(paz, minlength=n_paz) >= 2)
    n_due = min(len(multi), max(2, int(round(n_paz * _Q_PAZIENTI_DUE_SESSI))))
    due_sessi = rng.choice(multi, size=n_due, replace=False) if n_due else np.array([], dtype=np.int64)
    ultimo = np.full(n_paz, -1, dtype=np.int64)
    ultimo[paz_o[~stesso_succ]] = ordine[~stesso_succ]   # indice dell'ultimo accesso di ogni paziente
    femmina = femmina.copy()
    femmina[ultimo[due_sessi]] = ~femmina[ultimo[due_sessi]]

    # dati mancanti (anomalie)
    abbandono = esito == "7"
    manca_dim = np.where(abbandono, rng.random(n) < _Q_DIMISSIONE_MANCANTE_ABBANDONO,
                         rng.random(n) < _Q_DIMISSIONE_MANCANTE_ALTRI)
    manca_pc = pre_visita.copy()
    q_dx = np.select([abbandono, pre_visita], [_Q_DIAGNOSI_MANCANTE_ABBANDONO, _Q_DIAGNOSI_MANCANTE_PRE_VISITA],
                     _Q_DIAGNOSI_MANCANTE_ALTRI)
    cod_dx_pieno = cod_dx.copy()
    cod_dx[rng.random(n) < q_dx] = None
    manca_triage = rng.random(n) < _Q_TRIAGE_MANCANTE
    problema[rng.random(n) < _Q_PROBLEMA_MANCANTE] = None

    # diagnosi secondaria
    sec = rng.random(n) < np.where(gruppo3 == 2, _Q_SECONDARIA[1], _Q_SECONDARIA[0])
    sec &= pd.notna(cod_dx)
    n_sec = int(sec.sum())
    lista = np.array([c for c, _ in _DIAGNOSI_SECONDARIE], dtype=object)
    dx2 = lista[_scegli(rng, [w for _, w in _DIAGNOSI_SECONDARIE], n_sec)]
    altra = rng.random(n_sec) < 0.3
    dx2[altra] = dx_cod[_scegli(rng, dx_peso, int(altra.sum()))]
    uguale = rng.random(n_sec) < 0.05
    dx2[uguale] = cod_dx[sec][uguale]
    diagn_sec = np.full(n, None, dtype=object)
    diagn_sec[sec] = dx2

    # reparto di ricovero
    reparto = np.full(n, None, dtype=object)
    k = np.flatnonzero(esito == "2")
    rep = dx_rep[np.maximum(i_dx[k], 0)].copy()
    w = rng.random(len(k))
    rep = np.where((classe[k] <= 1) & (w < 0.7) & (rep != "37"), "39", rep)
    rep = np.where((tri[k] == 0) & (w < 0.25), np.where(rep == "08", "50", "49"), rep)
    rep = np.where((gruppo3[k] == 2) & (rep == "26") & (w > 0.8), "21", rep)
    reparto[k] = rep

    # modalità di arrivo e responsabile dell'invio
    p_socc = np.array([0.84, 0.42, 0.12, 0.04, 0.95])[tri] * np.array([0.5, 1.0, 1.5])[gruppo3]
    soccorso = rng.random(n) < np.minimum(p_socc, 0.97)
    mod_arr = np.full(n, "3", dtype=object)
    k = np.flatnonzero(soccorso)
    mod_arr[k] = np.array(["1", "2", "4", "5", "6", "7"], dtype=object)[
        _scegli(rng, [0.885, 0.055, 0.012, 0.0005, 0.0005, 0.047], len(k))]
    mod_arr[rng.random(n) < 0.023] = "9"
    resp = np.full(n, "6", dtype=object)
    regole = (
        (np.isin(mod_arr, ["1", "4", "5", "6"]), ["5", "4", "9", "6"], [0.93, 0.02, 0.03, 0.02]),
        (mod_arr == "2", ["4", "9", "1", "6"], [0.35, 0.25, 0.10, 0.30]),
        (mod_arr == "7", ["9", "6", "7", "5"], [0.60, 0.30, 0.05, 0.05]),
        (np.isin(mod_arr, ["3", "9"]), ["6", "1", "2", "3", "9", "4"], [0.876, 0.025, 0.003, 0.009, 0.084, 0.003]),
    )
    for mask, codici, pesi in regole:
        k = np.flatnonzero(mask)
        resp[k] = np.array(codici, dtype=object)[_scegli(rng, pesi, len(k))]

    # prestazioni e valore economico
    med = np.where(esito == "2", _PRESTAZIONI_RICOVERO, _PRESTAZIONI_MEDIANA[tri4])
    med = np.where(abbandono, med * 0.5, med)
    n_prest = np.maximum(1, np.round(_lognormale(rng, med, _PRESTAZIONI_SIGMA, n))).astype(np.int64)
    n_prest = np.minimum(n_prest, 150)
    n_prest[pre_visita | (esito == "9")] = 1
    unitario = _lognormale(rng, _EURO_PRESTAZIONE[0], _EURO_PRESTAZIONE[1], n)
    valore = n_prest * unitario * np.where(tri <= 1, 1.15, 1.0) + rng.uniform(1.5, 22.0, n)
    valore = np.round(valore, 2)

    # regime di erogazione e ticket
    ticket = (tri_u == 3) & (eta >= 14) & np.isin(esito, ["1", "7", "8"]) & ~manca_triage & (rng.random(n) < 0.40)
    reg = np.full(n, "1", dtype=object)
    reg[stp_paz[paz_attr]] = "3"
    ticket &= reg != "3"
    reg[ticket] = "2"
    reg[~ticket & (rng.random(n) < 0.0015)] = "2"     # incoerenza: regime con ticket ma ticket zero
    reg[rng.random(n) < 0.0002] = "9"

    # età all'arrivo definitivo (alcuni arrivi sono stati spostati di qualche giorno)
    anno_arrivo = arrivo.astype("datetime64[s]").astype("datetime64[Y]").astype(int) + 1970
    eta = np.clip(anno_arrivo - anno_nascita[paz_attr], 0, None)

    return {
        "n": n, "arrivo": arrivo, "sec_attesa": sec_attesa, "sec_perm": sec_perm,
        "manca_pc": manca_pc, "manca_dim": manca_dim, "struttura": struttura,
        "cod_struttura": tab_st["codice_struttura"].astype("string").to_numpy(dtype=object),
        "paz": paz, "n_paz": n_paz, "femmina": femmina, "anno_nascita": anno_nascita[paz_attr], "eta": eta,
        "cittadinanza": cittadinanza[paz_attr], "residenza": residenza[paz_attr],
        "residenza_anomala": residenza_anomala[paz_attr],
        "mod_arr": mod_arr, "resp_inv": resp, "problema": problema, "tri": tri, "tri_u": tri_u,
        "manca_triage": manca_triage, "esito": esito, "reparto": reparto, "reg": reg, "ticket": ticket,
        "dx": cod_dx, "dx_pieno": cod_dx_pieno, "dx_sec": diagn_sec, "n_prest": n_prest, "valore": valore,
        "rng": rng, "nomi_comuni": dict(zip(com["cod_istat"].astype(str), com["comune"].astype(str), strict=True)),
    }


# --------------------------------------------------------------------------------------------------
# Formattazione
# --------------------------------------------------------------------------------------------------

def _triage_codici(tri: np.ndarray, esito: np.ndarray, u: np.ndarray, variante: str) -> np.ndarray:
    """Converte il triage interno (0 R, 1 G, 2 V, 3 B, 4 N) nella variante richiesta."""
    if variante == "colori_4":
        return _TRIAGE_COLORI[tri].astype(object)
    grave = np.isin(esito, ["2", "3", "4", "5"])
    livello = np.select([tri == 0, tri == 1, tri == 2, tri == 3], [1, 2, 4, 5], 1)
    livello = np.where((tri == 1) & (u >= np.where(grave, 0.6, 0.35)), 3, livello)
    livello = np.where((tri == 2) & (u < np.where(grave, 0.4, 0.12)), 3, livello)
    if variante == "numerico_5":
        return livello.astype(str).astype(object)
    lettere = np.array(["", "R", "A", "Z", "V", "B"], dtype=object)[livello]
    lettere[tri == 4] = "N"
    return lettere


def _testo(valori, mancante=None) -> pd.Series:
    s = pd.Series(np.asarray(valori, dtype=object), dtype="string")
    if mancante is not None:
        s[np.asarray(mancante, dtype=bool)] = pd.NA
    return s


# Posizioni dei caratteri nella forma ISO "AAAA-MM-GGTHH:MM:SS" (0-18); 19 = "/", 20 = spazio.
_FORMATI_DATA: dict[str, tuple[int, ...]] = {
    "%Y-%m-%d": (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    "%H:%M:%S": (11, 12, 13, 14, 15, 16, 17, 18),
    "%d/%m/%Y %H:%M": (8, 9, 19, 5, 6, 19, 0, 1, 2, 3, 20, 11, 12, 13, 14, 15),
}


def _data_ora(sec: np.ndarray, formato: str, mancante=None) -> pd.Series:
    """Secondi dal 1970 -> testo nel formato indicato (vettoriale, più veloce di strftime)."""
    iso = np.datetime_as_string(np.asarray(sec, dtype=np.int64).astype("datetime64[s]"), unit="s")
    car = np.ascontiguousarray(iso, dtype="<U19").view("<U1").reshape(-1, 19)
    car = np.concatenate([car, np.full((len(car), 2), ["/", " "])], axis=1)
    pos = list(_FORMATI_DATA[formato])
    testo = np.ascontiguousarray(car[:, pos]).view(f"<U{len(pos)}").ravel()
    s = pd.Series(testo, dtype="string")
    if mancante is not None:
        s[np.asarray(mancante, dtype=bool)] = pd.NA
    return s


def _ordina(b: dict) -> np.ndarray:
    return np.lexsort((b["struttura"], b["arrivo"]))


def _id_pazienti(b: dict, prefisso: str) -> np.ndarray:
    larghezza = max(7, len(str(b["n_paz"])))
    numeri = pd.Series(b["rng"].permutation(b["n_paz"]) + 1).astype("string").str.zfill(larghezza)
    return (prefisso + numeri).to_numpy(dtype=object)[b["paz"]]


def _formatta_emur(b: dict, variante: str) -> pd.DataFrame:
    if b["n"] == 0:
        return pd.DataFrame({c: pd.Series(dtype="string") for c in COLONNE_EMUR})
    o = _ordina(b)
    rng = b["rng"]
    u_in, u_out = rng.random(b["n"]), rng.random(b["n"])
    arr = b["arrivo"]
    pc = arr + b["sec_attesa"]
    dim = arr + b["sec_perm"]
    mt = b["manca_triage"]
    tri_in = _triage_codici(b["tri"], b["esito"], u_in, variante)
    tri_out = _triage_codici(b["tri_u"], b["esito"], u_out, variante)
    df = pd.DataFrame({
        "codice_istituto": _testo(b["cod_struttura"][b["struttura"]]),
        "id_pz": _testo(_id_pazienti(b, "PZ")),
        "sesso": _testo(np.where(b["femmina"], "2", "1")),
        "anno_nascita": pd.array(b["anno_nascita"], dtype="Int64"),
        "cittadinanza": _testo(b["cittadinanza"]),
        "residenza": _testo(b["residenza"]),
        "data": _data_ora(arr, "%Y-%m-%d"),
        "ora": _data_ora(arr, "%H:%M:%S"),
        "mod_arr": _testo(b["mod_arr"]),
        "resp_inv": _testo(b["resp_inv"]),
        "probl_pr": _testo(b["problema"]),
        "triage_ingresso": _testo(tri_in, mt),
        "data_prcar": _data_ora(pc, "%Y-%m-%d", b["manca_pc"]),
        "ora_prcar": _data_ora(pc, "%H:%M:%S", b["manca_pc"]),
        "esito_tratt": _testo(b["esito"]),
        "data_dim": _data_ora(dim, "%Y-%m-%d", b["manca_dim"]),
        "ora_dim": _data_ora(dim, "%H:%M:%S", b["manca_dim"]),
        "triage_uscita": _testo(tri_out, mt),
        "codrep": _testo(b["reparto"]),
        "reg_erog": _testo(b["reg"]),
        "tck": _testo(np.where(b["ticket"], f"{_TICKET_CENTESIMI:07d}", "0000000")),
        "diagn_pr": _testo(b["dx"]),
        "diagn_sec": _testo(b["dx_sec"]),
        "Numero_prestazioni_PS": pd.array(b["n_prest"], dtype="Int64"),
        "Valore_economico_prestazioni_PS": b["valore"].astype("float64"),
    })
    return df.iloc[o].reset_index(drop=True)


def _icd9_con_punto(codici: np.ndarray) -> pd.Series:
    """Aggiunge il punto ICD-9-CM: 4659 -> 465.9, V700 -> V70.0, E8889 -> E888.9."""
    s = pd.Series(np.asarray(codici, dtype=object), dtype="string")
    e = s.str.startswith("E").fillna(False).to_numpy(dtype=bool)
    sinistra, destra = s.str[:3], s.str[3:]
    sinistra[e], destra[e] = s[e].str[:4], s[e].str[4:]
    return sinistra.where(destra.fillna("") == "", sinistra + "." + destra)


def _formatta_alternativo(b: dict, variante: str) -> pd.DataFrame:
    if b["n"] == 0:
        return pd.DataFrame({c: pd.Series(dtype="string") for c in COLONNE_ALTERNATIVO})
    o = _ordina(b)
    rng = b["rng"]
    n = b["n"]
    arr = b["arrivo"]
    pc = arr + b["sec_attesa"]
    dim = arr + b["sec_perm"]
    fmt = "%d/%m/%Y %H:%M"
    # comune: codice ISTAT per la maggior parte delle righe, a volte il nome (anche in maiuscolo)
    res = pd.Series(b["residenza"], dtype="string")
    nome = res.map(b["nomi_comuni"]).astype("string")
    per_nome = (nome.notna() & pd.Series(rng.random(n) < _QUOTA_COMUNE_PER_NOME)).to_numpy(dtype=bool)
    maiuscolo = rng.random(n) < 0.5
    comune = res.copy()
    comune[per_nome] = nome[per_nome]
    comune[per_nome & maiuscolo] = nome[per_nome & maiuscolo].str.upper()
    df = pd.DataFrame({
        "Facility": _testo(b["cod_struttura"][b["struttura"]]),
        "PatientID": _testo(_id_pazienti(b, "PT")),
        "Gender": _testo(np.where(b["femmina"], "F", "M")),
        "Age": pd.array(b["eta"], dtype="Int64"),
        "Municipality": comune,
        "ArrivalDateTime": _data_ora(arr, fmt),
        "SeenAt": _data_ora(pc, fmt, b["manca_pc"]),
        "DischargedAt": _data_ora(dim, fmt, b["manca_dim"]),
        "Triage": _testo(_triage_codici(b["tri"], b["esito"], rng.random(n), variante), b["manca_triage"]),
        "Outcome": _testo(b["esito"]),
        "ArrivalMode": _testo(b["mod_arr"]),
        "Ward": _testo(b["reparto"]),
        "ICD9": _icd9_con_punto(b["dx"]),
        "Charges": b["valore"].astype("float64"),
    })
    return df.iloc[o].reset_index(drop=True)
