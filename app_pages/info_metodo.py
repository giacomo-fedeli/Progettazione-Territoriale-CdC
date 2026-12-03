"""Metodo e fonti: passi dell'elaborazione, definizioni degli indicatori, regole CdC, rete, code, limiti e fonti.

La pagina si legge anche senza dati. I numeri citati nel testo (soglie, quote, orari, costi) vengono dai
parametri della sessione (`stato.parametri()`), quindi seguono le modifiche fatte nella pagina Parametri.
Con un risultato elaborato si aggiungono alcune note sui dati in uso (sistema di triage, preset CdC,
anno della popolazione). I colori del triage vengono dalla codifica di ptcdc.
"""
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd
import streamlit as st

from app_lib import componenti, formati, stato
from ptcdc import cdc, codes, config

PAGINA_PARAMETRI = "app_pages/info_parametri.py"
PAGINA_PRIVACY = "app_pages/info_privacy.py"
SISTEMI_TRIAGE = {
    "colori_4": "codici a quattro colori (rosso, giallo, verde, bianco), il sistema usato prima del 2019",
    "numerico_5": "cinque livelli numerici (da 1 a 5) delle linee di indirizzo del 2019",
    "lettere_5": "cinque livelli indicati con lettere (R, A, Z, V, B) delle linee di indirizzo del 2019",
}
SE_MANCANTE = {"non_classificabile": "non valutabile", "vero": "vero", "falso": "falso",
               "ignora": "non conta"}
COLORI_CLASSI = {"Compatibile": "green", "Non classificabile": "orange", "Non compatibile": "gray"}

componenti.titolo(
    "Metodo e fonti",
    "Come lo strumento passa dagli accessi di Pronto Soccorso agli indicatori, alla domanda per le Case della "
    "Comunità (CdC), alla rete delle sedi e ai modelli di coda. Con i limiti e le fonti pubbliche usate.",
)

par = stato.parametri()
ris = stato.risultato()


# --------------------------------------------------------------------------------------------
# Funzioni di servizio (solo testo: niente calcoli sui dati)
# --------------------------------------------------------------------------------------------

def _v(percorso: str, predefinito: Any = None) -> Any:
    """Valore corrente di un parametro (percorso puntato)."""
    return config.valore(par, percorso, predefinito)


def _n(x: Any, decimali: int = 2) -> str:
    """Numero all'italiana senza decimali inutili: 1.3 -> "1,3"; 40000 -> "40.000"."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return formati.MANCANTE
    testo = f"{v:.{decimali}f}".rstrip("0").rstrip(".")
    return formati.numero(v, len(testo.split(".")[1]) if "." in testo else 0)


def _q(x: Any) -> str:
    """Quota come percentuale: 0.5 -> "50%"; 0.125 -> "12,5%"."""
    try:
        return f"{_n(float(x) * 100, 1)}%"
    except (TypeError, ValueError):
        return formati.MANCANTE


def _elenco(valori: Iterable[Any], fmt=_n) -> str:
    return formati.elenco([fmt(x) for x in valori or []]) or formati.MANCANTE


def _ora(h: Any) -> str:
    h = float(h)
    ore, minuti = int(h), int(round((h - int(h)) * 60))
    return f"{ore}" if not minuti else f"{ore}:{minuti:02d}"


def _orario(orario: Any) -> str:
    """{giorni: [1..6], inizio: 8, fine: 20} -> "lunedì–sabato, dalle 8 alle 20, chiusa nei festivi"."""
    if not isinstance(orario, Mapping):
        return formati.MANCANTE
    giorni = sorted({int(g) for g in orario.get("giorni", range(1, 8))})
    inizio, fine = float(orario.get("inizio", 0)), float(orario.get("fine", 24))
    if giorni == list(range(1, 8)):
        testo_giorni = "tutti i giorni"
    elif giorni and giorni == list(range(giorni[0], giorni[-1] + 1)):
        testo_giorni = f"{formati.GIORNI_LUNGHI[giorni[0] - 1]}–{formati.GIORNI_LUNGHI[giorni[-1] - 1]}"
    else:
        testo_giorni = formati.elenco(formati.giorno_settimana(g, lungo=True) for g in giorni)
    testo_ore = "24 ore su 24" if inizio <= 0 and fine >= 24 else f"dalle {_ora(inizio)} alle {_ora(fine)}"
    aperta_festivi = bool(orario.get("aperto_festivi", 7 in giorni))
    return f"{testo_giorni}, {testo_ore}" + ("" if aperta_festivi else ", chiusa nei festivi")


def _per_livello(d: Any) -> dict[int, Any]:
    """{1: 0, "2": 15} -> {1: 0, 2: 15} (chiavi intere, valori come sono)."""
    out: dict[int, Any] = {}
    for k, x in (d or {}).items() if isinstance(d, Mapping) else ():
        try:
            out[int(k)] = x
        except (TypeError, ValueError):
            continue
    return out


def _euro(x: Any) -> str:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return formati.MANCANTE
    return formati.euro(v, 2 if not v.is_integer() and v < 1000 else 0)


def _tabella_triage() -> tuple[pd.DataFrame, list[str], list[str], list[str], list[str], list[int]]:
    """Livelli 2019 con attesa massima e obiettivo, e i colori del sistema a 4 colori che vi confluiscono."""
    cinque = codes.tabella_codifica("triage", "numerico_5").sort_values("livello")
    quattro = codes.tabella_codifica("triage", "colori_4").sort_values("ordine")
    mappa = {str(k).strip().upper(): v for k, v in (_v("triage.livello_da_colore", {}) or {}).items()}
    livello_colore: dict[str, int] = {}
    for r in quattro.itertuples(index=False):
        try:
            livello_colore[str(r.etichetta)] = int(mappa.get(str(r.codice).upper(), r.livello))
        except (TypeError, ValueError):
            continue
    massimi = _per_livello(_v("triage.attesa_massima_min"))
    obiettivi = _per_livello(_v("triage.quota_obiettivo_entro_attesa"))
    righe = []
    senza_colore = []
    for r in cinque.itertuples(index=False):
        liv = int(r.livello)
        colori = [e for e, lv in livello_colore.items() if lv == liv]
        if not colori:
            senza_colore.append(liv)
        massimo = massimi.get(liv)
        righe.append({
            "Livello 2019": [str(r.etichetta)],
            "Significato": str(r.descrizione),
            "Attesa massima": formati.MANCANTE if massimo is None else
            ("immediato" if float(massimo) == 0 else formati.minuti(massimo)),
            "Obiettivo": f"{_q(obiettivi[liv])} entro l'attesa massima" if liv in obiettivi else formati.MANCANTE,
            "Colori del sistema precedente": colori,
        })
    tabella = pd.DataFrame(righe)
    return (tabella, cinque["etichetta"].astype(str).tolist(), cinque["colore"].astype(str).tolist(),
            quattro["etichetta"].astype(str).tolist(), quattro["colore"].astype(str).tolist(), senza_colore)


def _tabella_costi() -> pd.DataFrame:
    """Voci di costo per preset (basso, base, alto) dal registro dei parametri."""
    costi = _v("costi", {}) or {}
    preset = [k for k, x in costi.items() if isinstance(x, Mapping)]
    in_uso = str(_v("costi.preset", "base"))
    voci = [
        ("euro_ora_medico", "Costo orario del medico", _euro),
        ("costo_fte_infermiere", "Costo annuo di un infermiere a tempo pieno", _euro),
        ("ore_fte", "Ore annue di un tempo pieno", _n),
        ("infermieri_per_medico", "Infermieri per medico presente", _n),
        ("amministrativi_hub", "Amministrativi per sede hub", _n),
        ("amministrativi_spoke", "Amministrativi per sede spoke", _n),
        ("costo_sede_hub", "Costo annuo della sede hub", _euro),
        ("costo_sede_spoke", "Costo annuo della sede spoke", _euro),
    ]
    righe = []
    for chiave, etichetta, fmt in voci:
        riga = {"Voce": etichetta}
        for p in preset:
            valore = config.valore(costi[p], chiave)
            if valore is None and chiave == "infermieri_per_medico":
                valore = 1                     # valore usato dalla libreria se manca
            riga[p.capitalize() + (" (in uso)" if p == in_uso else "")] = (formati.MANCANTE if valore is None
                                                                          else fmt(valore))
        righe.append(riga)
    return pd.DataFrame(righe)


# --------------------------------------------------------------------------------------------
# Note sui dati in uso
# --------------------------------------------------------------------------------------------

preset_in_uso = (ris.preset_cdc if ris is not None and ris.preset_cdc else None) or str(_v("cdc.preset", "originale"))
anno_popolazione = None
if ris is not None:
    dim_comune = (ris.dimensioni or {}).get("dim_comune")
    if isinstance(dim_comune, pd.DataFrame) and "anno_popolazione" in dim_comune.columns:
        anni = pd.to_numeric(dim_comune["anno_popolazione"], errors="coerce").dropna()
        if len(anni):
            anno_popolazione = int(anni.mode().iloc[0])
    sistema = ris.meta.get("triage_sistema")
    note = [f"{formati.numero(len(ris.fact))} accessi elaborati"]
    if ris.meta.get("periodo"):
        note.append(f"periodo {formati.periodo(ris.meta['periodo'])}")
    if sistema:
        note.append(f"triage in {SISTEMI_TRIAGE.get(str(sistema), str(sistema))}")
    note.append(f"preset CdC «{ris.preset_cdc}»" if ris.preset_cdc else "nessuna classificazione CdC")
    st.caption(":material/dataset: Nei dati in uso: " + "; ".join(note) + ".")
st.caption(":material/tune: I valori citati in questa pagina sono quelli dei parametri correnti: se li cambi nella "
           "pagina Parametri, il testo si aggiorna.")

scheda_passi, scheda_kpi, scheda_cdc, scheda_rete, scheda_code, scheda_limiti, scheda_fonti = st.tabs(
    ["Passi", "Indicatori", "Case della Comunità", "Rete delle sedi", "Code e personale", "Limiti", "Fonti"])

# --------------------------------------------------------------------------------------------
# Passi dell'elaborazione
# --------------------------------------------------------------------------------------------

with scheda_passi:
    st.subheader("Dal file agli indicatori")
    st.markdown(
        "1. **Lettura.** Il file (CSV anche compresso, Excel con la scelta del foglio, Parquet) viene letto in "
        "memoria. Separatore e codifica dei caratteri si riconoscono da soli. I codici (comuni ISTAT, diagnosi "
        "ICD-9-CM, strutture) restano testo, con gli zeri iniziali.\n"
        "2. **Mappatura.** Ogni colonna del file viene collegata a un campo dello strumento, dal nome (tracciato "
        "EMUR, abbreviazioni, nomi inglesi) o dai valori. Ogni proposta ha un grado di fiducia: i campi incerti "
        "vanno confermati.\n"
        "3. **Compatibilità.** Punteggio, stato di ogni campo, controlli logici (per esempio una dimissione "
        "prima dell'arrivo) e analisi che si possono fare con le colonne presenti. Senza data e ora di arrivo "
        "la tabella non si può elaborare.\n"
        "4. **Pulizia e conversione.** Date e ore (anche i numeri seriali di Excel), durate in minuti, età e "
        "fasce d'età, codici di triage, esito, arrivo e invio riconosciuti, comuni di residenza (anche codici "
        "soppressi o fusi, portati al codice attuale), pseudonimizzazione dei pazienti. **Nessuna riga viene "
        "cancellata**: le anomalie diventano segnalazioni (colonne `flag_*`) e gli accessi restano nei totali.\n"
        "5. **Modello a stella.** Una tabella dei fatti (una riga per accesso) e le dimensioni: calendario con i "
        "festivi, ore e turni, fasce d'età, triage, esiti, modalità di arrivo, diagnosi con il capitolo "
        "ICD-9-CM, comuni con popolazione e coordinate, cittadinanza, strutture, pazienti.\n"
        "6. **Classificazione CdC.** Con il preset scelto ogni accesso riceve una classe e un motivo.\n"
        "7. **Analisi ed esportazione.** Le pagine calcolano gli indicatori sui dati filtrati (periodo e "
        "strutture). L'esportazione scrive il modello a stella con il dizionario dei dati e un manifest con "
        "parametri, preset e mappatura: ogni numero si può ricalcolare."
    )
    st.info("Le pagine mostrano solo dati aggregati (conteggi, mediane, tassi), mai le righe dei singoli accessi "
            "o pazienti.", icon=":material/shield:")
    st.page_link(PAGINA_PRIVACY, label="Come vengono protetti i dati", icon=":material/privacy_tip:")

# --------------------------------------------------------------------------------------------
# Indicatori
# --------------------------------------------------------------------------------------------

with scheda_kpi:
    st.subheader("Tempi")
    st.markdown(
        "- **Attesa**: minuti dall'arrivo alla presa in carico (inizio della visita medica). "
        "**Permanenza**: minuti dall'arrivo alla dimissione, cioè all'uscita dal Pronto Soccorso.\n"
        "- **Mediana e 90° percentile (P90).** La mediana è il valore centrale: metà degli accessi ha un tempo "
        "più breve, metà più lungo. Il P90 è il tempo entro cui rientrano 9 accessi su 10. Non si usa la media, "
        "perché pochi accessi molto lunghi la spostano molto. Il calcolo usa l'interpolazione lineare, come la "
        "funzione PERCENTILE.INC di Excel.\n"
        f"- **Valori non plausibili.** Attese oltre {_n(_v('tempi.attesa_plausibile_max_ore', 24))} ore, "
        f"permanenze oltre {_n(_v('tempi.permanenza_plausibile_max_ore', 72))} ore o durate negative ricevono "
        "una segnalazione: l'accesso resta nei conteggi.\n"
        f"- **Soglie di permanenza**: quota di accessi rimasti in Pronto Soccorso oltre "
        f"{_elenco(_v('tempi.soglie_permanenza_ore', []))} ore.\n"
        "- **Presenze orarie**: pazienti presenti in Pronto Soccorso a ogni ora piena (arrivati e non ancora "
        "dimessi). Gli accessi senza dimissione non si contano (leggera sottostima) e le prime ore del periodo "
        "mancano dei pazienti arrivati prima dell'inizio dei dati."
    )

    st.subheader("Triage e attese massime")
    tabella, opz5, col5, opz4, col4, senza_colore = _tabella_triage()
    st.markdown(
        "Le linee di indirizzo nazionali del 2019 hanno cinque livelli, ognuno con un'attesa massima e un "
        "obiettivo: la quota di pazienti da prendere in carico entro quell'attesa. I dati più vecchi usano "
        "quattro colori. Lo strumento riconosce i due sistemi e porta tutto ai cinque livelli con la tabella "
        "qui sotto (parametro `triage.livello_da_colore`)."
    )
    st.dataframe(
        tabella, hide_index=True, key="metodo_triage",
        alt="Livelli di triage 2019 con attesa massima, obiettivo e colori del sistema precedente",
        column_config={
            "Livello 2019": st.column_config.MultiselectColumn("Livello 2019", options=opz5, color=col5,
                                                               width="small"),
            "Colori del sistema precedente": st.column_config.MultiselectColumn(
                "Colori del sistema precedente", options=opz4, color=col4, width="medium",
                help="Colori del sistema a quattro colori che vengono contati in questo livello."),
            "Significato": st.column_config.TextColumn(width="medium"),
        },
    )
    if senza_colore:
        st.caption(f":material/info: Nessun colore del vecchio sistema corrisponde al livello "
                   f"{formati.elenco(str(x) for x in senza_colore)}: con i dati a quattro colori il confronto con "
                   "gli obiettivi del 2019 è solo indicativo. Il nero (deceduto) diventa livello 0 e non entra "
                   "negli obiettivi.")

    st.subheader("Pazienti")
    ritorno = _v("pazienti.ritorno_entro_ore", 72)
    frequente = _v("pazienti.utente_frequente_accessi_anno", 4)
    st.markdown(
        f"- **Ritorni entro {_n(ritorno)} ore.** Un ritorno è l'accesso successivo dello stesso paziente, in "
        f"qualsiasi struttura, entro {_n(ritorno)} ore dalla dimissione precedente (dall'arrivo, se la "
        "dimissione manca). Due accessi che si sovrappongono, per esempio un trasferimento, non sono un ritorno. "
        "Gli accessi vicini alla fine del periodo hanno meno tempo per un ritorno: leggera sottostima.\n"
        f"- **Utenti frequenti.** Pazienti con almeno {_n(frequente)} accessi in un anno. Con periodi diversi "
        "da un anno la soglia si riporta alla durata del periodo (soglia × giorni ÷ 365, arrotondata, mai sotto "
        "2). Per esempio con sei mesi di dati e soglia 4 bastano 2 accessi.\n"
        "- Ritorni e utenti frequenti si calcolano sugli identificativi pseudonimi: servono pazienti "
        "identificati in modo coerente nel file. A schermo si vedono solo totali e quote."
    )

    st.subheader("Territorio")
    tasso_per = _v("territorio.tasso_per", 1000)
    anno = f" (anno {anno_popolazione})" if anno_popolazione else ""
    st.markdown(
        f"- **Tasso per {_n(tasso_per)} abitanti**: accessi annui dei residenti in un comune diviso la "
        f"popolazione residente ISTAT{anno}, per {_n(tasso_per)}. Gli anni-persona sono popolazione × giorni "
        "del periodo ÷ 365. Contano solo i residenti in Italia con il comune riconosciuto. L'intervallo di "
        "confidenza al 95% è quello esatto per i conteggi (distribuzione di Poisson).\n"
        "- **Tasso standardizzato per età**: il tasso che il comune avrebbe se la sua popolazione avesse la "
        "stessa composizione per età della popolazione standard europea 2013 (ESP 2013, 18 fasce di cinque "
        "anni). Serve a confrontare comuni più giovani e più anziani. Gli accessi senza età vengono ripartiti "
        "tra le fasce in proporzione a quelli con età nota.\n"
        "- **Concentrazione**: quota degli accessi dei residenti che viene dai 10 comuni con più accessi."
    )

    st.subheader("Quote, periodo e valori annui")
    st.markdown(
        "- Nelle quote il denominatore conta solo gli accessi con il dato compilato.\n"
        "- Il periodo va dal primo all'ultimo giorno con accessi, estremi compresi. I valori annui sono i "
        "valori del periodo × 365 ÷ giorni del periodo. Con meno di un anno di dati non si tiene conto della "
        "stagionalità.\n"
        "- **Valore tariffario**: se il file ha il valore delle prestazioni secondo il tariffario, lo strumento "
        "ne fa la somma. È un valore convenzionale, non un costo sostenuto né un risparmio (vedi *Limiti*)."
    )

# --------------------------------------------------------------------------------------------
# Case della Comunità
# --------------------------------------------------------------------------------------------

with scheda_cdc:
    st.subheader("Tre classi per ogni accesso")
    st.markdown(
        "Un **preset** è un insieme di criteri (triage, diagnosi, esito, durata…). Per ogni accesso ogni "
        "criterio attivo dà *vero*, *falso* oppure *non valutabile* (manca il dato). Poi:"
    )
    col1, col2, col3 = st.columns(3)
    for colonna, (classe, testo) in zip((col1, col2, col3), (
            ("Compatibile", "Tutti i criteri sono veri: l'accesso poteva essere gestito da una Casa della "
                            "Comunità."),
            ("Non classificabile", "Nessun criterio è falso, ma almeno uno non si può valutare perché manca "
                                   "il dato."),
            ("Non compatibile", "Almeno un criterio è falso: l'accesso aveva bisogno del Pronto Soccorso."),
    ), strict=True):
        with colonna.container(border=True, height="stretch"):
            st.badge(classe, color=COLORI_CLASSI[classe])
            st.markdown(testo)
    st.markdown(
        "Il **motivo** di un accesso è il primo criterio falso, nell'ordine del preset; se nessuno è falso, il "
        "primo non valutabile. Un criterio il cui dato manca in tutta la tabella viene saltato e segnalato."
    )

    st.subheader("Preset disponibili")
    try:
        elenco = pd.DataFrame(cdc.elenco_preset())
    except (OSError, ValueError):
        elenco = pd.DataFrame(columns=["nome", "etichetta", "descrizione", "criteri"])
    if len(elenco):
        vista = pd.DataFrame({
            "Preset": elenco["nome"].astype("string"),
            "Nome": elenco["etichetta"].astype("string"),
            "Descrizione": elenco["descrizione"].astype("string"),
            "Criteri attivi": [formati.numero(x) for x in elenco["criteri"]],
            "In uso": elenco["nome"].astype(str).eq(preset_in_uso).tolist(),
        })
        st.dataframe(vista, hide_index=True, key="metodo_preset", alt="Preset delle regole CdC con descrizione",
                     column_config={"Descrizione": st.column_config.TextColumn(width="large"),
                                    "Criteri attivi": st.column_config.TextColumn(alignment="right"),
                                    "In uso": st.column_config.CheckboxColumn(width="small")})
    try:
        criteri = cdc.tabella_criteri(preset_in_uso)
    except (OSError, ValueError):
        criteri = None
    if criteri is not None and len(criteri):
        with st.expander(f"Criteri del preset «{preset_in_uso}»", icon=":material/rule:"):
            st.dataframe(
                pd.DataFrame({
                    "Ordine": criteri["ordine"].astype(int),
                    "Criterio": criteri["etichetta"],
                    "Campo": criteri["campo"],
                    "Regola": criteri["regola"],
                    "Se il dato manca": [SE_MANCANTE.get(str(x), str(x)) for x in criteri["se_mancante"]],
                    "Attivo": criteri["attivo"].astype(bool),
                    "Si può spegnere": criteri["facoltativo"].astype(bool),
                }),
                hide_index=True, key="metodo_criteri", alt=f"Criteri del preset CdC {preset_in_uso}",
                column_config={"Regola": st.column_config.TextColumn(width="large")})
            st.caption("I preset sono file YAML leggibili: si possono copiare e adattare senza toccare il codice. "
                       "Nella pagina Domanda potenziale si possono spegnere i criteri facoltativi.")

    st.subheader("Scenari di presa in carico")
    quote = [float(x) for x in (_v("cdc.quote_presa_in_carico", []) or [])]
    base = _v("cdc.quota_base", 0.5)
    q_ampio = _v("cdc.quota_compatibili_scenario_ampio", max(quote) if quote else base)
    st.markdown(
        "Non tutti gli accessi compatibili andrebbero davvero in una Casa della Comunità. Gli scenari applicano "
        f"una quota di presa in carico ai compatibili: {_elenco(quote, _q)} (la quota base è {_q(base)}). Lo "
        f"scenario **ampio** prende {_q(q_ampio)} dei compatibili più "
        f"{_q(_v('cdc.quota_non_classificabili_scenario_ampio', 0.3))} dei non classificabili. I risultati sono "
        "riportati a un anno.\n\n"
        "La **quota stimata dai dati** guarda i compatibili arrivati per decisione propria (campo «responsabile "
        "dell'invio») e con mezzi propri, negli orari della CdC spoke: è un indizio di quanta domanda potrebbe "
        "spostarsi, non una previsione."
    )

    st.subheader("Orari di apertura (DM 77/2022)")
    st.markdown(
        f"- **CdC hub**: {_orario(_v('cdc.orario_hub'))}.\n"
        f"- **CdC spoke**: {_orario(_v('cdc.orario_spoke'))}.\n\n"
        "Le pagine contano quanti accessi compatibili arrivano quando la CdC è aperta: solo quelli potrebbero "
        "spostarsi. I festivi (nazionali, Pasqua e Pasquetta comprese, più quelli aggiunti nei parametri) "
        "contano come giorni di chiusura per le sedi che non aprono la domenica."
    )

# --------------------------------------------------------------------------------------------
# Rete delle sedi
# --------------------------------------------------------------------------------------------

with scheda_rete:
    st.subheader("Domanda e candidati")
    st.markdown(
        "- **Domanda di un comune**: accessi compatibili annui dei suoi residenti.\n"
        "- **Territorio di analisi**: le province scelte oppure il gruppo più piccolo di province che copre "
        f"{_q(_v('territorio.quota_accessi_province', 0.8))} degli accessi dei residenti; dentro, i comuni con "
        f"almeno {_n(_v('rete.tasso_minimo_territorio', 50))} accessi annui per 1.000 abitanti. Gli altri comuni "
        "sono domanda esterna: si contano, ma non decidono dove mettere le sedi.\n"
        f"- **Candidati**: comuni del territorio con almeno {_n(_v('rete.popolazione_minima_sede', 5000))} "
        "abitanti, più le sedi obbligate indicate nei parametri.\n"
        f"- **Distanze**: linea d'aria tra i punti dei comuni × fattore strada "
        f"{_n(_v('rete.fattore_strada', 1.3))}; tempi a {_n(_v('rete.velocita_kmh', 45))} km/h. Se carichi una "
        "matrice delle distanze o dei tempi (per esempio quelle ISTAT), si usa quella."
    )

    st.subheader("Scelta delle sedi")
    st.markdown(
        "- **p-median**: sceglie *k* sedi che rendono minima la somma delle distanze pesate per la domanda. "
        "Ogni comune va alla sede più vicina. Il problema si risolve in modo esatto con la programmazione "
        f"lineare intera (SciPy, risolutore HiGHS); le coppie oltre {_n(_v('rete.distanza_massima_km', 15))} km "
        "sono escluse. Per problemi molto grandi si usa un metodo approssimato, segnalato nei risultati.\n"
        "- **Copertura massima**: sceglie *k* sedi che coprono più domanda possibile entro "
        f"{_n(_v('rete.copertura_km', 10))} km.\n"
        f"- **Frontiera**: si risolve il p-median per *k* da 1 a {_n(_v('rete.numero_massimo_sedi', 10))}. Il "
        f"numero **consigliato** è il più piccolo che porta {_q(_v('rete.copertura_quota_obiettivo', 0.9))} "
        f"della domanda entro {_n(_v('rete.copertura_km', 10))} km.\n"
        "- **Equità**: distanza media e P90, quota di domanda entro la soglia, indice di Gini delle distanze, "
        "comuni peggio serviti."
    )

    st.subheader("Hub, spoke, capacità e costi")
    abitanti_hub = _v("rete.abitanti_hub", 40000)
    visite = _v("capacita.visite_ora_medico", 3)
    utilizzo = _v("capacita.utilizzo_massimo", 0.85)
    st.markdown(
        f"- **Hub o spoke**: una sede è hub se il suo bacino ha almeno {_n(abitanti_hub)} abitanti (il DM 77/2022 "
        "prevede una CdC hub ogni 40.000–50.000 abitanti), altrimenti è spoke. Gli orari sono quelli della "
        "scheda *Case della Comunità*.\n"
        f"- **Presa in carico** = domanda del bacino negli orari di apertura × quota base ({_q(_v('cdc.quota_base'))}).\n"
        f"- **Medici presenti** = il numero intero più piccolo che regge l'ora di punta: picco orario ÷ "
        f"({_n(visite)} visite all'ora × utilizzo massimo {_q(utilizzo)}), almeno 1.\n"
        "- **Capacità annua** = ore di apertura in un anno × medici × visite all'ora × utilizzo massimo. "
        "Le visite **gestite** sono il minimo tra presa in carico e capacità; la **saturazione** è presa in "
        "carico ÷ capacità.\n"
        "- **Costo annuo di una sede** = ore di presenza dei medici × costo orario + infermieri a tempo pieno × "
        "costo annuo + amministrativi × costo annuo + costo della sede. Gli infermieri a tempo pieno sono le ore "
        "dei medici ÷ ore annue di un tempo pieno × infermieri per medico. Il **costo per visita** è il costo "
        "annuo ÷ visite gestite."
    )
    st.markdown("**Valori dei tre preset di costo**")
    st.dataframe(_tabella_costi(), hide_index=True, key="metodo_costi",
                 alt="Voci di costo dei preset basso, base e alto usate per la rete delle sedi")
    st.caption("Fonti e stato di ogni valore (fonte citata oppure ipotesi) sono nella pagina Parametri. Il costo "
               "degli amministrativi usa il costo annuo dell'infermiere se non è indicato a parte.")
    st.markdown(
        "**Ipotesi del modello.** Ogni residente va alla sede più vicina; la domanda è quella osservata nel "
        "periodo, riportata a un anno; tutte le sedi hanno la stessa produttività; il personale e i costi sono "
        "medie. La rete proposta è un punto di partenza per la discussione, non una decisione: vincoli di "
        "edifici, trasporti e personale vanno aggiunti da chi programma."
    )

# --------------------------------------------------------------------------------------------
# Code e personale
# --------------------------------------------------------------------------------------------

with scheda_code:
    st.subheader("Modello di coda M/M/c (Erlang C)")
    turni = _v("tempi.turni", []) or []
    testo_turni = formati.elenco(
        f"{t.get('nome', t.get('codice', ''))} {_ora(t.get('inizio', 0))}–{_ora(t.get('fine', 24))}"
        for t in turni if isinstance(t, Mapping))
    st.markdown(
        "Ogni struttura in ogni turno"
        + (f" ({testo_turni})" if testo_turni else "")
        + " è trattata come una coda con *c* medici che lavorano in parallelo.\n\n"
        "- **λ (arrivi all'ora)** = arrivi nel turno ÷ (giorni del periodo × ore del turno).\n"
        f"- **μ (visite all'ora di un medico)** = 60 ÷ tempo medio di visita ({_n(_v('code.tempo_visita_min', 20))} "
        "minuti, un'ipotesi: il flusso EMUR non registra il tempo di visita).\n"
        "- **c** = medici presenti, dalla tabella del personale.\n"
        "- **Utilizzo** ρ = λ ÷ (c × μ). Se ρ è 1 o più, la coda cresce senza fine: stato **instabile**."
    )
    st.markdown("Probabilità di dover attendere (formula di Erlang C) e attesa media in coda:")
    st.latex(r"C(c,a)=\frac{\dfrac{a^{c}}{c!}\,\dfrac{c}{c-a}}{\displaystyle\sum_{k=0}^{c-1}\frac{a^{k}}{k!}"
             r"+\dfrac{a^{c}}{c!}\,\dfrac{c}{c-a}}\qquad a=\frac{\lambda}{\mu}")
    st.latex(r"W_q=\frac{C(c,a)}{c\,\mu-\lambda}")
    obiettivo = _v("code.attesa_obiettivo_min", 15)
    st.markdown(
        f"- **Stato**: *instabile* se ρ ≥ 1; *critico* se l'attesa media supera l'obiettivo di {_n(obiettivo)} "
        "minuti; altrimenti *ok*.\n"
        f"- **Medici minimi**: il numero più piccolo di medici con coda stabile e attesa media entro "
        f"{_n(obiettivo)} minuti (la ricerca si ferma a {_n(_v('code.medici_massimi_ricerca', 15))}).\n"
        f"- **Scenario con le CdC**: dagli arrivi si toglie la quota base ({_q(_v('cdc.quota_base'))}) dei "
        "compatibili arrivati negli orari della CdC spoke.\n"
        "- **Priorità**: con classi di triage diverse si usa la formula classica delle code con priorità senza "
        "interruzione (chi ha priorità più alta passa avanti, ma non interrompe una visita già iniziata)."
    )
    st.markdown(
        "**Ipotesi del modello.** Arrivi casuali e indipendenti (processo di Poisson), tempi di visita "
        "esponenziali e uguali per tutti, medici equivalenti, situazione stabile dentro ogni turno. È un "
        "indicatore di capacità, utile per confrontare turni e scenari: non è una previsione delle attese "
        "osservate, che dipendono anche da esami, consulenze e posti letto."
    )

# --------------------------------------------------------------------------------------------
# Limiti
# --------------------------------------------------------------------------------------------

with scheda_limiti:
    st.subheader("Cosa i numeri non dicono")
    st.markdown(
        "- **Nessuna relazione di causa.** Gli indicatori descrivono cosa è successo, non perché. Un tasso alto "
        "in un comune può dipendere dalla distanza dal Pronto Soccorso, dall'offerta di medicina generale, "
        "dall'età, dal turismo: lo strumento non distingue tra queste cause.\n"
        "- **Il valore tariffario non è un risparmio.** È il valore delle prestazioni secondo il tariffario. "
        "Spostare un accesso in una Casa della Comunità non elimina il costo: lo sposta, e la CdC ha i suoi "
        "costi (vedi la scheda *Rete delle sedi*).\n"
        "- **Le distanze sono stime**, salvo quando carichi una matrice delle distanze o dei tempi: linea d'aria "
        f"× {_n(_v('rete.fattore_strada', 1.3))} e velocità media di {_n(_v('rete.velocita_kmh', 45))} km/h, "
        "senza traffico, montagne o ponti.\n"
        "- **Triage a quattro colori e a cinque livelli.** Non esiste una corrispondenza ufficiale: lo strumento "
        "usa la tabella della scheda *Indicatori*, che si può cambiare nei parametri. Con i dati a quattro "
        "colori il confronto con le attese massime del 2019 è indicativo.\n"
        "- **Domanda potenziale, non domanda reale.** Le classi CdC dipendono dalle regole del preset e dalla "
        "qualità delle diagnosi registrate; la quota di presa in carico è un'ipotesi.\n"
        "- **Qualità dei dati.** I risultati valgono quanto i dati di partenza: le anomalie sono segnalate, non "
        "corrette a mano. Controlla la pagina Compatibilità prima di usare i numeri.\n"
        "- **Popolazione.** Si usano i residenti ISTAT"
        + (f" del {anno_popolazione}" if anno_popolazione else "")
        + ": domiciliati, studenti fuori sede e turisti non sono nel denominatore.\n"
        "- **Modelli semplici.** Rete e code usano ipotesi esplicite (medie, stabilità nel turno, sede più "
        "vicina). Servono a confrontare alternative, non a prevedere il futuro.\n"
        "- **Dati dimostrativi.** I dati di prova sono sintetici: i loro numeri non descrivono nessun territorio "
        "reale."
    )
    st.warning("Lo strumento serve alla programmazione a livello di popolazione. Non è un dispositivo medico e "
               "non dà indicazioni su singoli pazienti.", icon=":material/health_and_safety:")
    st.page_link(PAGINA_PRIVACY, label="Privacy e uso dei dati", icon=":material/privacy_tip:")

# --------------------------------------------------------------------------------------------
# Fonti
# --------------------------------------------------------------------------------------------

with scheda_fonti:
    st.subheader("Fonti normative e dei dati")
    fonti = pd.DataFrame({
        "Fonte": [
            "Decreto del Ministero della Salute 23 maggio 2022, n. 77",
            "Accordo Stato-Regioni del 1° agosto 2019",
            "Decreto del Ministero della Salute 17 dicembre 2008",
            "ISTAT – dati su comuni e popolazione",
            "Eurostat – popolazione standard europea 2013 (ESP 2013)",
            "Classificazione ICD-9-CM",
        ],
        "Cosa contiene": [
            "Modelli e standard dell'assistenza territoriale: Case della Comunità hub e spoke, bacini di "
            "popolazione, orari di apertura.",
            "Linee di indirizzo nazionali sul triage intraospedaliero: cinque livelli di priorità e attese "
            "massime.",
            "Sistema informativo per l'emergenza-urgenza (flusso EMUR): tracciato e codifiche degli accessi in "
            "Pronto Soccorso.",
            "Popolazione residente per età e sesso, confini e codici dei comuni con le variazioni storiche, "
            "elenco degli Stati esteri. Licenza CC BY 4.0.",
            "Pesi per età usati per i tassi standardizzati.",
            "Codici delle diagnosi e loro capitoli, usati per le regole CdC sulle diagnosi.",
        ],
        "Dove si usa": [
            "Domanda CdC, orari, rete delle sedi (hub e spoke)",
            "Livelli di triage, rispetto delle attese massime",
            "Riconoscimento delle colonne e dei codici",
            "Tassi per comune, mappa, rete delle sedi",
            "Tassi standardizzati per età",
            "Diagnosi più frequenti, classificazione CdC",
        ],
    })
    st.table(fonti, hide_index=True, alt="Fonti normative e dei dati usate dallo strumento")
    st.markdown(
        "Ogni valore numerico usato nei calcoli (soglie, quote, costi, tempi) è nel **registro dei parametri**, "
        "con l'unità di misura, la fonte quando c'è, oppure l'indicazione che si tratta di un'ipotesi da "
        "verificare con i dati del proprio territorio."
    )
    st.page_link(PAGINA_PARAMETRI, label="Apri il registro dei parametri", icon=":material/tune:")
