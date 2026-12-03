"""Esporta: modello a stella (zip Parquet/CSV), file Excel, versione pubblicabile e istruzioni per Power BI.

I file si costruiscono solo dopo un clic su «Prepara …» e restano nella sessione finché le scelte non
cambiano. L'oggetto `risultato` condiviso non viene mai modificato: i risultati della rete si aggiungono
a una copia (`meta["tabelle_extra"]`).
"""
import dataclasses
import hashlib
import math
import re
from collections.abc import Mapping

import pandas as pd
import streamlit as st

from app_lib import componenti, formati, stato
from ptcdc import config, contract, export, privacy

# Chiavi di st.session_state usate da questa pagina (tutte con il prefisso "esporta_")
FILE_PRONTI = ("esporta_file_zip", "esporta_file_excel")
ANTEPRIMA = "esporta_anteprima"

componenti.titolo(
    "Esporta",
    "Scarica il modello a stella (una tabella per file) per Power BI o altri strumenti, il file Excel e la "
    "versione pubblicabile con le celle piccole oscurate.",
)

ris = stato.risultato()
if ris is None:
    for chiave in (*FILE_PRONTI, ANTEPRIMA):        # niente file di dati rimasti da una sessione precedente
        st.session_state.pop(chiave, None)
    componenti.stato_vuoto(chiave="esporta_vuoto")
    st.stop()

# --------------------------------------------------------------------------------------------
# Funzioni di servizio
# --------------------------------------------------------------------------------------------

FORMATI_FILE = {"Parquet": "parquet", "CSV": "csv", "CSV italiano": "csv"}
FORMATI_PREDEFINITI = ["Parquet", "CSV italiano"]
METODI = {"oscura": "Oscura (cella vuota)", "arrotonda5": "Arrotonda a multipli di 5"}
DESCRIZIONI_TABELLE = {
    export.NOME_FACT: "Una riga per accesso (tabella dei fatti).",
    "agg_accessi_giorno": "Accessi per giorno, struttura, livello di triage in ingresso ed esito.",
    "agg_accessi_mese": "Accessi per mese, struttura, triage ed esito, con attesa e permanenza mediane.",
    "agg_residenza": "Accessi per comune di residenza, fascia d'età e sesso.",
    "agg_ora_settimana": "Accessi per struttura, giorno della settimana e ora di arrivo.",
    "agg_cdc_mese": "Accessi per mese, struttura e classe CdC.",
    "agg_cdc_motivi": "Accessi per classe CdC e motivo.",
    "dim_calendario": "Giorni del periodo con mese, settimana e festivi.",
    "dim_ora": "Ore del giorno con fascia oraria e turno.",
    "dim_fascia_eta": "Fasce d'età.",
    "dim_struttura": "Strutture (Pronto Soccorso) con comune sede e accessi.",
    "dim_paziente": "Una riga per paziente (identificativo pseudonimo).",
    "dim_comune": "Comuni con provincia, regione, coordinate e popolazione per età.",
    "dim_cittadinanza": "Stati di cittadinanza con area e continente.",
    "dim_triage_ingresso": "Codici di triage in ingresso con livello armonizzato.",
    "dim_triage_uscita": "Codici di triage in uscita con livello armonizzato.",
    "dim_esito": "Esiti dell'accesso con gruppo.",
    "dim_modalita_arrivo": "Modalità di arrivo con gruppo.",
    "dim_responsabile_invio": "Responsabile dell'invio con gruppo.",
    "dim_problema_principale": "Problema principale rilevato al triage.",
    "dim_diagnosi": "Diagnosi ICD-9-CM con capitolo e regola CdC.",
    "dim_reparto": "Reparti di ricovero.",
    "dim_cdc_classe": "Classi CdC con ordine di visualizzazione.",
}


def _nome_tabella(nome: object) -> str:
    """Stessa pulizia del nome usata da ptcdc.export: lettere, cifre, trattino basso e trattino."""
    return re.sub(r"[^0-9A-Za-z_\-]+", "_", str(nome)).strip("_").lower() or "tabella"


def _scalare(v: object) -> bool:
    return v is None or isinstance(v, (str, bool, int, float))


def _tabelle_rete(rete: object) -> dict[str, pd.DataFrame]:
    """Tabelle dai risultati della rete salvati in st.session_state["rete"] (struttura libera).

    Si prendono i DataFrame (anche dentro dizionari annidati) e i dizionari di soli valori semplici
    (per esempio gli indicatori della rete), che diventano una tabella voce / valore / testo.
    """
    trovate: dict[str, pd.DataFrame] = {}

    def aggiungi(nome: str, df: pd.DataFrame) -> None:
        base = _nome_tabella(f"rete_{nome}" if nome else "rete")
        nome_finale, i = base, 2
        while nome_finale in trovate:
            nome_finale, i = f"{base}_{i}", i + 1
        trovate[nome_finale] = df

    def visita(nodo: object, nome: str, livello: int) -> None:
        if isinstance(nodo, pd.Series):
            nodo = nodo.to_frame(name=str(nodo.name or "valore"))
            if not isinstance(nodo.index, pd.RangeIndex):
                nodo = nodo.reset_index()
        if isinstance(nodo, pd.DataFrame):
            if nodo.shape[1] and len(nodo):
                aggiungi(nome, nodo)
            return
        if isinstance(nodo, (list, tuple)) and nodo and all(_scalare(x) for x in nodo):
            # elenco semplice (per esempio i codici delle sedi o le note): una colonna di testo
            aggiungi(nome, pd.DataFrame({"valore": pd.Series([None if x is None else str(x) for x in nodo],
                                                             dtype="string")}))
            return
        if not isinstance(nodo, Mapping) or livello > 3:
            return
        semplici = {str(k): v for k, v in nodo.items() if _scalare(v)}
        if semplici:
            numeri = [float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else math.nan
                      for v in semplici.values()]
            testi = [None if isinstance(v, (int, float)) and not isinstance(v, bool) or v is None else str(v)
                     for v in semplici.values()]
            tabella = pd.DataFrame({"voce": pd.Series(list(semplici), dtype="string"),
                                    "valore": pd.Series(numeri, dtype="float64"),
                                    "testo": pd.Series(testi, dtype="string")})
            aggiungi(nome if len(semplici) == len(nodo) else f"{nome}_valori" if nome else "valori", tabella)
        for k, v in nodo.items():
            if not _scalare(v):
                visita(v, f"{nome}_{k}" if nome else str(k), livello + 1)

    visita(rete, "", 0)
    return trovate


def _tipo_tabella(nome: str) -> str:
    if nome == export.NOME_FACT:
        return "Fatti"
    for prefisso, tipo in (("dim_", "Dimensione"), ("agg_", "Aggregato"), ("rete_", "Rete delle sedi")):
        if nome.startswith(prefisso):
            return tipo
    return "Altro"


def _relazioni(colonne: Mapping[str, list[str]]) -> pd.DataFrame:
    """Relazioni molti a uno tra le tabelle esportate e le dimensioni (da contract.DIMENSIONI)."""
    chiavi = {d: v for d, v in contract.DIMENSIONI.items() if d in colonne}
    if "dim_cdc_classe" in colonne:
        chiavi["dim_cdc_classe"] = ("cdc_classe", "cdc_classe")
    righe = []
    for nome, cols in colonne.items():
        if nome in chiavi:
            continue
        for dim, (chiave_dim, col) in chiavi.items():
            if col in cols and chiave_dim in colonne[dim]:
                righe.append({"Tabella (molti)": nome, "Colonna": col, "Dimensione (uno)": dim, "Chiave": chiave_dim})
    return pd.DataFrame(righe, columns=["Tabella (molti)", "Colonna", "Dimensione (uno)", "Chiave"])


def _motivo_esclusione(nome: str, df: pd.DataFrame | None) -> str:
    if nome in export.TABELLE_PERSONALI:
        return "Una riga per accesso o per paziente"
    if df is not None and privacy.ha_colonne_individuali(df):
        return "Contiene identificativi o istanti esatti di accesso"
    return "Stesse righe della tabella dei fatti, senza conteggi"


def _anteprima(ris_export, pubblicabile: bool, k: int, metodo: str, extra: Mapping[str, pd.DataFrame]) -> dict:
    """Elenco delle tabelle, dizionario dati e relazioni dell'esportazione (solo conteggi e nomi di colonne)."""
    tabelle = export.tabelle_esportabili(ris_export, pubblicabile, k=k, metodo=metodo)
    dizionario = export.dizionario_dati(ris_export, pubblicabile=pubblicabile, k=k, metodo=metodo)
    righe = []
    for nome, df in tabelle.items():
        conteggi = privacy.colonne_conteggio(df) if pubblicabile and metodo == "oscura" else []
        oscurate = int(df[conteggi].isna().sum().sum()) if conteggi else None
        righe.append({"nome": nome, "tipo": _tipo_tabella(nome), "righe": int(len(df)), "colonne": int(df.shape[1]),
                      "oscurate": oscurate,
                      "descrizione": DESCRIZIONI_TABELLE.get(nome) or ("Risultati della rete delle sedi."
                                                                        if nome.startswith("rete_") else "")})
    escluse = []
    if pubblicabile:
        candidate: dict[str, pd.DataFrame | None] = {export.NOME_FACT: ris_export.fact}
        candidate.update({_nome_tabella(n): d for n, d in (ris_export.dimensioni or {}).items()})
        candidate.update(extra)
        escluse = [{"Tabella": n, "Motivo": _motivo_esclusione(n, d)} for n, d in candidate.items()
                   if n not in tabelle]
    return {"tabelle": pd.DataFrame(righe), "dizionario": dizionario, "escluse": escluse,
            "relazioni": _relazioni({n: [str(c) for c in df.columns] for n, df in tabelle.items()})}


def _mb(n_byte: int) -> str:
    return f"{formati.numero(n_byte / 1_048_576, 1)} MB" if n_byte >= 104_858 else f"{formati.numero(n_byte / 1024)} kB"


def _file_pronto(chiave: str, firma: tuple) -> dict | None:
    """File già preparato con le stesse scelte; quello preparato con scelte diverse si cancella."""
    pronto = st.session_state.get(chiave)
    if pronto is not None and pronto.get("firma") != firma:
        st.session_state.pop(chiave, None)
        return None
    return pronto


def _formati_cambiati() -> None:
    """Un solo tipo di CSV per volta (i file avrebbero lo stesso nome): resta quello appena scelto."""
    scelti = list(st.session_state.get("esporta_formati") or [])
    prima = st.session_state.get("esporta_formati_prima") or []
    if "CSV" in scelti and "CSV italiano" in scelti:
        togli = "CSV italiano" if "CSV italiano" in prima else "CSV"
        scelti.remove(togli)
        st.session_state["esporta_formati"] = scelti
    st.session_state["esporta_formati_prima"] = scelti


# --------------------------------------------------------------------------------------------
# Avvisi sui dati
# --------------------------------------------------------------------------------------------

if not stato.risultato_aggiornato():
    st.warning("La mappatura è cambiata dopo l'ultima elaborazione: l'esportazione usa i risultati "
               "dell'ultima «Elabora».", icon=":material/sync:")
periodo = ris.meta.get("periodo")
st.caption(f":material/dataset: {st.session_state.get('nome_file') or 'Dati elaborati'} · "
           f"{formati.numero(len(ris.fact))} accessi"
           + (f" · {formati.periodo(periodo)}" if periodo else "")
           + (f" · preset CdC «{ris.preset_cdc}»" if ris.preset_cdc else "")
           + ". Si esportano tutto il periodo e tutte le strutture: i filtri delle pagine di analisi non valgono qui.")

# --------------------------------------------------------------------------------------------
# Scelte
# --------------------------------------------------------------------------------------------

st.subheader("Cosa esportare")
par = stato.parametri()
k = max(int(config.valore(par, "generale.k_min_celle", export.K_PREDEFINITO)), 0)
# Valore iniziale scritto nello stato (non con `default=`): il callback lo cambia con la Session State API
st.session_state.setdefault("esporta_formati", list(FORMATI_PREDEFINITI))
st.session_state.setdefault("esporta_formati_prima", list(FORMATI_PREDEFINITI))

col_formati, col_tipo = st.columns(2, gap="large")
with col_formati:
    scelti = st.pills(
        "Formati dei file nello zip", list(FORMATI_FILE), selection_mode="multi",
        key="esporta_formati", on_change=_formati_cambiati, persist_state="session",
        help="**Parquet** conserva i tipi delle colonne: è il formato consigliato per Power BI. "
             "**CSV**: virgola come separatore e punto decimale (UTF-8). **CSV italiano**: punto e virgola e "
             "virgola decimale (UTF-8 con BOM), si apre bene in Excel. Un solo tipo di CSV per volta.",
    ) or []
    st.caption("Il file Excel si prepara a parte, qui sotto.")
with col_tipo:
    pubblicabile = st.toggle(
        "Versione pubblicabile (solo aggregati)", key="esporta_pubblicabile", persist_state="session",
        help="Senza righe per accesso o per paziente: solo tabelle aggregate e dimensioni, con i conteggi "
             "piccoli protetti. Adatta a essere condivisa.")
    metodo = "oscura"
    if pubblicabile:
        metodo = st.segmented_control(
            "Celle piccole", list(METODI), format_func=METODI.get, default="oscura", required=True,
            key="esporta_metodo", persist_state="session",
            help="Oscura: i conteggi da 1 a k−1 diventano vuoti. Arrotonda: i conteggi piccoli diventano "
                 "multipli di 5.") or "oscura"

if pubblicabile:
    modo = "diventano vuoti" if metodo == "oscura" else "vengono arrotondati a multipli di 5"
    testo = (f"Le tabelle `fact_accessi` (una riga per accesso) e `dim_paziente` (una riga per paziente) non ci "
             f"sono. Al loro posto ci sono tabelle aggregate (`agg_*`). In ogni tabella i conteggi da 1 a "
             f"{formati.numero(max(k - 1, 0))} {modo}; mediane e quote calcolate su quei pochi accessi si "
             f"svuotano. La soglia è **k = {formati.numero(k)}** (parametro `generale.k_min_celle`).")
    if k <= 1:
        st.warning(testo + " Con k uguale a 0 o 1 nessun conteggio viene protetto: alza la soglia nella "
                   "pagina Parametri.", title="Soglia troppo bassa", icon=":material/warning:")
    else:
        st.info(testo + " Non c'è soppressione secondaria: prima di pubblicare controlla che un totale preso da "
                "un'altra tabella non permetta di ricalcolare una cella oscurata.",
                title="Versione pubblicabile", icon=":material/shield:")
    st.page_link("app_pages/info_parametri.py", label="Cambia la soglia k nella pagina Parametri",
                 icon=":material/tune:")
elif stato.dati_dimostrativi():
    st.caption(":material/science: Dati sintetici: nessun paziente reale.")
elif not ris.meta.get("pseudonimizzato"):
    st.error("L'esportazione completa contiene una riga per accesso e la pseudonimizzazione **non era attiva**: "
             "gli identificativi dei pazienti sono quelli del file. Conserva i file in un luogo protetto e non "
             "condividerli; per condividere usa la versione pubblicabile.", title="Dati personali",
             icon=":material/gpp_bad:")
else:
    st.warning("L'esportazione completa contiene una riga per accesso. Gli identificativi dei pazienti sono "
               "pseudonimi, ma i dati restano personali e sanitari: conservali in un luogo protetto e non "
               "pubblicarli. Per condividere usa la versione pubblicabile.", title="Dati personali",
               icon=":material/lock:")

# Risultati della rete (se la pagina Rete delle sedi li ha calcolati)
tutte_rete = _tabelle_rete(st.session_state.get("rete") or {})
extra: dict[str, pd.DataFrame] = {}
if tutte_rete:
    # la chiave cambia con l'elenco delle tabelle: con nuovi risultati della rete la scelta riparte da "tutte"
    impronta_rete = hashlib.sha256("|".join(tutte_rete).encode("utf-8")).hexdigest()[:8]
    nomi_rete = st.multiselect(
        "Risultati della rete da includere", list(tutte_rete), default=list(tutte_rete),
        key=f"esporta_rete_{impronta_rete}",
        format_func=lambda n: f"{n} ({formati.numero(len(tutte_rete[n]))} righe)",
        help="Tabelle calcolate nella pagina Rete delle sedi. Sono aggregati per comune o per sede.")
    extra = {n: tutte_rete[n] for n in nomi_rete}
else:
    st.caption(":material/hub: Nessun risultato della rete delle sedi da aggiungere: calcolali nella pagina "
               "Rete delle sedi se vuoi esportarli.")

# Copia del risultato con le tabelle in più: l'oggetto condiviso non cambia
if extra:
    ris_export = dataclasses.replace(ris, meta={**ris.meta, "tabelle_extra": {**(ris.meta.get("tabelle_extra") or {}),
                                                                              **extra}})
else:
    ris_export = ris

firma = (id(ris), stato.versione_dati(), bool(pubblicabile), k if pubblicabile else None,
         metodo if pubblicabile else None, tuple((n, id(df), df.shape) for n, df in extra.items()))

# --------------------------------------------------------------------------------------------
# Anteprima (calcolata una volta per ogni combinazione di scelte)
# --------------------------------------------------------------------------------------------

anteprima = st.session_state.get(ANTEPRIMA)
if anteprima is None or anteprima.get("firma") != firma:
    try:
        anteprima = {"firma": firma, **_anteprima(ris_export, pubblicabile, k, metodo, extra)}
    except ValueError as errore:
        st.error(f"Non riesco a preparare l'esportazione: {errore}", icon=":material/error:")
        st.stop()
    st.session_state[ANTEPRIMA] = anteprima
elenco: pd.DataFrame = anteprima["tabelle"]

kpi = [
    ("Tabelle", formati.numero(len(elenco)), "Una tabella per file (o per foglio Excel)"),
    ("Righe in totale", formati.numero(int(elenco["righe"].sum()) if len(elenco) else 0),
     "Somma delle righe di tutte le tabelle"),
    ("Colonne descritte", formati.numero(len(anteprima["dizionario"])), "Righe del dizionario dati"),
    ("Tipo", "Pubblicabile" if pubblicabile else "Completa",
     "Pubblicabile: solo aggregati con celle piccole protette. Completa: anche una riga per accesso."),
]
if pubblicabile and metodo == "oscura":
    kpi.append(("Celle oscurate", formati.numero(int(elenco["oscurate"].fillna(0).sum())),
                f"Conteggi da 1 a {formati.numero(max(k - 1, 0))} resi vuoti, in tutte le tabelle"))
componenti.riga_kpi(kpi)

# --------------------------------------------------------------------------------------------
# File da scaricare (preparati solo dopo un clic)
# --------------------------------------------------------------------------------------------

st.subheader("Scarica")
formati_lib = tuple(dict.fromkeys(FORMATI_FILE[f] for f in scelti))
csv_italiano = "CSV italiano" in scelti
oggi = f"{formati.oggi():%Y%m%d}"
tipo_nome = "pubblicabile" if pubblicabile else "completo"
firma_zip = (*firma, formati_lib, csv_italiano)
righe_fact = 0 if pubblicabile else len(ris.fact)

col_zip, col_excel = st.columns(2, border=True)
with col_zip:
    st.markdown(":material/folder_zip: **Archivio zip**")
    st.caption(f"Un file per tabella ({', '.join(scelti) or 'nessun formato scelto'}), più `dizionario_dati.csv`, "
               "`LEGGIMI.txt` con le istruzioni e `manifest.json` con righe e impronta SHA-256 di ogni file.")
    if st.button("Prepara lo zip", key="esporta_prepara_zip", icon=":material/build:", type="primary",
                 disabled=not formati_lib, help=None if formati_lib else "Scegli almeno un formato."):
        try:
            with st.spinner("Preparo lo zip…"):
                dati = export.esporta_zip(ris_export, formati_lib, pubblicabile, csv_italiano=csv_italiano, k=k,
                                          metodo=metodo)
            st.session_state["esporta_file_zip"] = {"firma": firma_zip, "dati": dati,
                                                    "nome": f"ptcdc_{tipo_nome}_{oggi}.zip"}
        except (ValueError, TypeError, OSError, MemoryError) as errore:
            st.error(f"Lo zip non si è potuto preparare: {errore}", icon=":material/error:")
    pronto = _file_pronto("esporta_file_zip", firma_zip)
    if pronto is not None:
        st.download_button(f"Scarica lo zip ({_mb(len(pronto['dati']))})", pronto["dati"], file_name=pronto["nome"],
                           mime="application/zip", icon=":material/download:", key="esporta_scarica_zip",
                           on_click="ignore", type="primary")
    elif not formati_lib:
        st.caption(":material/info: Scegli almeno un formato.")

with col_excel:
    st.markdown(":material/table_view: **File Excel**")
    st.caption("Un foglio per tabella, più i fogli LEGGIMI e dizionario dati. I codici restano testo, con gli "
               "zeri iniziali. Comodo per le tabelle piccole e per la versione pubblicabile.")
    if righe_fact > export.RIGHE_MAX_EXCEL:
        st.caption(f":material/warning: La tabella dei fatti ha più di {formati.numero(export.RIGHE_MAX_EXCEL)} "
                   "righe: in Excel diventa un foglio con una nota. Usa Parquet o CSV.")
    elif righe_fact > 50_000:
        st.caption(":material/info: Con una riga per accesso il file Excel è grande: per Power BI è meglio "
                   "lo zip Parquet.")
    if st.button("Prepara il file Excel", key="esporta_prepara_excel", icon=":material/build:"):
        try:
            with st.spinner("Preparo il file Excel…"):
                dati = export.esporta_excel(ris_export, pubblicabile, k=k, metodo=metodo)
            st.session_state["esporta_file_excel"] = {"firma": firma, "dati": dati,
                                                      "nome": f"ptcdc_{tipo_nome}_{oggi}.xlsx"}
        except (ValueError, TypeError, OSError, MemoryError) as errore:
            st.error(f"Il file Excel non si è potuto preparare: {errore}", icon=":material/error:")
    pronto = _file_pronto("esporta_file_excel", firma)
    if pronto is not None:
        st.download_button(f"Scarica il file Excel ({_mb(len(pronto['dati']))})", pronto["dati"],
                           file_name=pronto["nome"], icon=":material/download:", key="esporta_scarica_excel",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           on_click="ignore", type="primary")

st.caption("I file si preparano solo quando premi il pulsante e restano pronti finché non cambi le scelte. "
           "Il manifest registra parametri, preset CdC e mappatura delle colonne: l'esportazione si può ricalcolare.")

# --------------------------------------------------------------------------------------------
# Tabelle e dizionario dati
# --------------------------------------------------------------------------------------------

st.subheader("Tabelle esportate")
vista = pd.DataFrame({
    "Tabella": elenco["nome"].astype("string"),
    "Tipo": elenco["tipo"].astype("string"),
    "Righe": [formati.numero(v) for v in elenco["righe"]],
    "Colonne": [formati.numero(v) for v in elenco["colonne"]],
    "Contenuto": elenco["descrizione"].astype("string"),
})
config_colonne = {"Righe": st.column_config.TextColumn(alignment="right"),
                  "Colonne": st.column_config.TextColumn(alignment="right"),
                  "Contenuto": st.column_config.TextColumn(width="large")}
if pubblicabile and metodo == "oscura":
    vista.insert(4, "Celle oscurate", [formati.numero(v) for v in elenco["oscurate"].fillna(0)])
    config_colonne["Celle oscurate"] = st.column_config.TextColumn(alignment="right")
st.dataframe(vista, hide_index=True, alt="Tabelle dell'esportazione con numero di righe e di colonne",
             column_config=config_colonne, key="esporta_elenco")
if anteprima["escluse"]:
    st.caption(":material/block: Tabelle escluse dalla versione pubblicabile: "
               + "; ".join(f"`{e['Tabella']}` ({e['Motivo'].lower()})" for e in anteprima["escluse"]) + ".")

st.subheader("Dizionario dei dati")
st.caption("Una riga per colonna esportata: tabella, colonna, tipo e descrizione. È anche nello zip "
           "(`dizionario_dati.csv`) e nel file Excel.")
dizionario: pd.DataFrame = anteprima["dizionario"]
with st.container(horizontal=True, vertical_alignment="bottom"):
    tabella_scelta = st.selectbox("Tabella", ["Tutte", *elenco["nome"].tolist()], key="esporta_diz_tabella",
                                  width=320)
    componenti.scarica_csv(dizionario, "dizionario_dati.csv", "Scarica il dizionario (CSV)",
                           key="esporta_scarica_dizionario")
diz_vista = dizionario if tabella_scelta == "Tutte" else dizionario[dizionario["tabella"] == tabella_scelta]
st.dataframe(diz_vista.rename(columns={"tabella": "Tabella", "colonna": "Colonna", "tipo": "Tipo",
                                       "descrizione": "Descrizione"}),
             hide_index=True, alt="Dizionario dei dati: descrizione di ogni colonna esportata", height=360,
             column_config={"Descrizione": st.column_config.TextColumn(width="large")}, key="esporta_dizionario")

# --------------------------------------------------------------------------------------------
# Power BI
# --------------------------------------------------------------------------------------------

st.subheader("Caricare i dati in Power BI")
prima = "fact_accessi" if not pubblicabile else (elenco["nome"].iloc[0] if len(elenco) else "agg_accessi_giorno")
st.markdown(
    "1. Prepara lo **zip in formato Parquet** (un file per tabella) ed estrailo in una cartella del computer, "
    "per esempio `C:\\Dati\\pronto_soccorso\\`.\n"
    "2. In Power BI Desktop: *Trasforma dati › Gestisci parametri › Nuovo parametro*. Nome `CartellaDati`, "
    "tipo *Testo*, valore = percorso della cartella **con la barra finale**.\n"
    "3. Per ogni tabella: *Nuova origine › Query vuota › Editor avanzato*. Incolla il testo qui sotto, cambia "
    "il nome del file e dai alla query il nome della tabella.\n"
    "4. Crea le relazioni dell'elenco qui sotto: *molti a uno*, filtro in una sola direzione.\n"
    "5. Segna `dim_calendario` come tabella data (colonna `data`) e imposta il tipo *Data* per le colonne di "
    "data, che arrivano come data e ora.\n"
    "6. Per un altro periodo o altre strutture basta sostituire i file nella cartella: nomi e tipi delle colonne "
    "restano gli stessi finché `schema_version` nel `manifest.json` non cambia."
)
st.code(f'let\n    Origine = Parquet.Document(File.Contents(CartellaDati & "{prima}.parquet"))\nin\n    Origine',
        language=None)
relazioni: pd.DataFrame = anteprima["relazioni"]
if len(relazioni):
    st.dataframe(relazioni, hide_index=True, alt="Relazioni da creare in Power BI tra tabelle e dimensioni",
                 key="esporta_relazioni")
else:
    st.caption("Nessuna relazione da creare con le tabelle scelte.")
st.caption("Le stesse istruzioni, anche per i file CSV, sono nel file `LEGGIMI.txt` dentro lo zip. "
           "I codici restano testo: non trasformarli in numeri, altrimenti si perdono gli zeri iniziali.")
