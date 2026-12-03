"""Parametri: registro con valore, unità, stato e fonte; modifica dei valori principali; file YAML.

I valori modificati diventano i parametri della sessione (`stato.imposta_parametri`), letti da
`stato.parametri()`: valgono dalla prossima «Elabora». La soglia k delle celle piccole vale subito per
le esportazioni.
"""
import json
import math
import re
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import yaml

from app_lib import componenti, formati, stato
from ptcdc import config

componenti.titolo(
    "Parametri",
    "Ogni valore usato nei calcoli, con unità, stato e fonte. Puoi cambiare i valori principali, salvarli in "
    "un file YAML e ricaricarli.",
)

VERSIONE = "par_versione"            # cambia quando i widget vanno ridisegnati con i nuovi valori
MESSAGGIO = "par_messaggio"           # esito dell'ultima modifica, mostrato una volta
st.session_state.setdefault(VERSIONE, 0)
ver = st.session_state[VERSIONE]

SEZIONI = {"generale": "Generale", "tempi": "Tempi", "eta": "Età", "pazienti": "Pazienti", "triage": "Triage",
           "territorio": "Territorio", "cdc": "Case della Comunità", "rete": "Rete delle sedi",
           "capacita": "Capacità delle sedi", "costi": "Costi", "code": "Code e personale"}
STATI = {"fonte": "Fonte", "ipotesi": "Ipotesi", "non_disponibile": "Non disponibile", "": "Non indicato"}
COLORI_STATI = {"Fonte": "#15803D", "Ipotesi": "#C2410C", "Non disponibile": "#B91C1C", "Non indicato": "#64748B"}
MAX_FOGLIE_FILE = 5000               # un file di parametri ne ha meno di 100: oltre è un file sbagliato


# --------------------------------------------------------------------------------------------
# Funzioni di servizio
# --------------------------------------------------------------------------------------------

def _firma(valore: Any) -> str:
    return json.dumps(valore, sort_keys=True, default=str, ensure_ascii=False)


def _senza_k(par: Mapping) -> dict:
    """Parametri senza la soglia k (che non cambia l'elaborazione, solo le esportazioni)."""
    copia = json.loads(_firma(par))
    copia.get("generale", {}).pop("k_min_celle", None)
    return copia


def _numero_testo(v: float) -> str:
    """Numero all'italiana con i soli decimali necessari (fino a 4): 0.85 -> "0,85"; 44965.97 -> "44.965,97"."""
    testo = f"{float(v):.4f}".rstrip("0").rstrip(".")
    decimali = len(testo.split(".")[1]) if "." in testo else 0
    return formati.numero(v, decimali)


def _testo_valore(v: Any, livello: int = 0) -> str:
    """Valore del registro come testo breve (liste separate da punto e virgola)."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return formati.MANCANTE
    if isinstance(v, bool):
        return "sì" if v else "no"
    if isinstance(v, (int, float)):
        return _numero_testo(v)
    if isinstance(v, Mapping):
        testo = "; ".join(f"{k}: {_testo_valore(x, livello + 1)}" for k, x in v.items())
        return f"({testo})" if livello else testo
    if isinstance(v, (list, tuple)):
        if not v:
            return "nessuno"
        testo = "; ".join(_testo_valore(x, livello + 1) for x in v)
        return f"({testo})" if livello else testo
    return str(v)


def _testo_lista(valori: Any) -> str:
    """[0, 15, 4.5] -> "0, 15, 4.5" (decimali con il punto: la virgola separa i valori)."""
    return ", ".join(f"{float(x):g}" for x in (valori or []))


def _numeri_separati(testo: str, nome: str) -> list[float]:
    """Numeri separati da virgole, punti e virgola o spazi (decimali con il punto)."""
    valori = []
    for parte in re.split(r"[;,\s]+", str(testo).strip()):
        if not parte:
            continue
        try:
            valori.append(float(parte))
        except ValueError:
            raise ValueError(f"«{parte}» non è un numero ({nome}).") from None
    if not valori:
        raise ValueError(f"Serve almeno un valore ({nome}).")
    if any(v < 0 for v in valori):
        raise ValueError(f"I valori non possono essere negativi ({nome}).")
    return sorted(set(valori))


def _intero_se_possibile(v: float) -> int | float:
    return int(v) if float(v).is_integer() else v


def _limiti(registro: pd.DataFrame, percorso: str, minimo: float, massimo: float) -> tuple[float, float]:
    """Minimo e massimo dal registro (colonne min e max), altrimenti quelli indicati."""
    riga = registro[registro["percorso"] == percorso]
    if riga.empty:
        return minimo, massimo
    lo, hi = riga["min"].iloc[0], riga["max"].iloc[0]
    return (minimo if pd.isna(lo) else float(lo)), (massimo if pd.isna(hi) else float(hi))


def _foglie(nodo: Any, parti: tuple = (), livello: int = 0) -> Iterator[tuple[tuple, Any]]:
    """Coppie (percorso come tupla di chiavi, valore). Un dizionario con "valore" è un parametro intero."""
    if livello > 12:
        raise ValueError("Il file è annidato troppo in profondità.")
    if isinstance(nodo, Mapping) and nodo and config.CHIAVE_VALORE not in nodo:
        for chiave, figlio in nodo.items():
            yield from _foglie(figlio, (*parti, chiave), livello + 1)
    else:
        yield parti, nodo


def _metti(d: dict, parti: tuple, valore: Any) -> None:
    nodo = d
    for p in parti[:-1]:
        nodo = nodo.setdefault(p, {})
    nodo[parti[-1]] = valore


def _controlla_file(dati: Any, predefiniti: pd.DataFrame) -> tuple[dict, list[str], list[str]]:
    """Separa i valori accettati da quelli scartati (sconosciuti, di tipo sbagliato o fuori intervallo).

    Restituisce (sovrascritture annidate, percorsi accettati, motivi degli scarti).
    """
    if not isinstance(dati, Mapping):
        raise ValueError("Il file deve contenere un elenco di parametri (chiave: valore).")
    noti = {r.percorso: r for r in predefiniti.itertuples(index=False)}
    accettati: dict = {}
    percorsi: list[str] = []
    scarti: list[str] = []
    for n, (parti, grezzo) in enumerate(_foglie(dati)):
        if n >= MAX_FOGLIE_FILE:
            raise ValueError("Il file contiene troppi valori: non sembra un file di parametri.")
        percorso = ".".join(str(p) for p in parti)
        if not parti or percorso == "versione":
            continue
        valore = grezzo[config.CHIAVE_VALORE] if isinstance(grezzo, Mapping) and config.CHIAVE_VALORE in grezzo \
            else grezzo
        riga = noti.get(percorso)
        if riga is None:
            if any(percorso.startswith(f"{p}.") for p in noti):
                _metti(accettati, parti, grezzo)       # voce interna di un parametro composto
                percorsi.append(percorso)
            elif any(p.startswith(f"{percorso}.") for p in noti):
                scarti.append(f"`{percorso}`: è una sezione, non un valore")
            else:
                scarti.append(f"`{percorso}`: parametro sconosciuto")
            continue
        atteso = riga.valore
        if isinstance(atteso, bool):
            ok = isinstance(valore, bool)
        elif isinstance(atteso, (int, float)):
            ok = isinstance(valore, (int, float)) and not isinstance(valore, bool) and math.isfinite(valore)
        elif isinstance(atteso, list):
            ok = isinstance(valore, list)
        elif isinstance(atteso, str):
            ok = isinstance(valore, str)
        else:
            ok = True
        if not ok:
            scarti.append(f"`{percorso}`: tipo di valore non valido")
            continue
        if isinstance(valore, (int, float)) and not isinstance(valore, bool):
            if (pd.notna(riga.min) and valore < riga.min) or (pd.notna(riga.max) and valore > riga.max):
                scarti.append(f"`{percorso}`: {_testo_valore(valore)} è fuori dall'intervallo "
                              f"{_testo_valore(riga.min)}–{_testo_valore(riga.max)}")
                continue
        _metti(accettati, parti, grezzo)
        percorsi.append(percorso)
    return accettati, percorsi, scarti


def _yaml_parametri(par: Mapping) -> bytes:
    """Parametri correnti in YAML (con `config.salva_parametri`, in una cartella temporanea)."""
    with tempfile.TemporaryDirectory() as cartella:
        percorso = config.salva_parametri(par, Path(cartella) / "parametri.yaml")
        return percorso.read_bytes()


def _ripristina() -> None:
    stato.imposta_parametri({})
    st.session_state[VERSIONE] = st.session_state.get(VERSIONE, 0) + 1
    st.session_state[MESSAGGIO] = ("success", "Ripristinati i valori predefiniti. Valgono dalla prossima «Elabora».")


# --------------------------------------------------------------------------------------------
# Stato attuale
# --------------------------------------------------------------------------------------------

par = stato.parametri()
predefiniti = config.registro()
registro = config.registro(par)

messaggio = st.session_state.pop(MESSAGGIO, None)
if messaggio:
    tipo, testo = messaggio
    (st.success if tipo == "success" else st.warning)(testo, icon=":material/check_circle:" if tipo == "success"
                                                       else ":material/warning:")

st.info("Le modifiche valgono per questa sessione dalla prossima **«Elabora»** (pagina Elaborazione). "
        "La soglia k delle celle piccole vale subito per le esportazioni. Per conservare i valori scarica il "
        "file YAML e ricaricalo la volta successiva.", icon=":material/info:")

ris = stato.risultato()
if ris is not None and _firma(_senza_k(ris.parametri)) != _firma(_senza_k(par)):
    st.warning("I parametri sono cambiati dopo l'ultima elaborazione: i risultati che vedi usano ancora i "
               "valori precedenti. Premi «Elabora» per aggiornarli.", icon=":material/sync:")
    st.page_link(componenti.PAGINA_ELABORAZIONE, label="Vai all'elaborazione", icon=":material/play_circle:")

valore_par = {r.percorso: r.valore for r in registro.itertuples(index=False)}
pred_par = {r.percorso: r.valore for r in predefiniti.itertuples(index=False)}
modificati = [p for p, v in valore_par.items() if p not in pred_par or _firma(v) != _firma(pred_par[p])]
componenti.riga_kpi([
    ("Parametri", formati.numero(len(registro)), "Valori nel registro"),
    ("Con fonte", formati.numero(int((registro["stato"] == "fonte").sum())), "Valori presi da una fonte citata"),
    ("Ipotesi", formati.numero(int((registro["stato"] == "ipotesi").sum())),
     "Scelte ragionevoli ma da verificare con i dati del proprio territorio"),
    ("Modificati", formati.numero(len(modificati)), "Valori diversi da quelli predefiniti in questa sessione"),
])

scheda_valori, scheda_registro, scheda_file = st.tabs(["Valori principali", "Registro completo", "File YAML"])

# --------------------------------------------------------------------------------------------
# Valori principali
# --------------------------------------------------------------------------------------------

with scheda_valori:
    costi = config.valore(par, "costi", {}) or {}
    preset_costi = [k for k, v in costi.items() if isinstance(v, Mapping)] or ["base"]
    preset_attuale = str(config.valore(par, "costi.preset", "base"))
    k_min, k_max = _limiti(registro, "generale.k_min_celle", 0, 50)
    q_min, q_max = _limiti(registro, "cdc.quota_base", 0, 1)
    tv_min, tv_max = _limiti(registro, "code.tempo_visita_min", 5, 60)
    ao_min, ao_max = _limiti(registro, "code.attesa_obiettivo_min", 5, 120)

    with st.form(f"par_form_{ver}", border=False):
        st.markdown("**Privacy ed esportazioni**")
        c1, c2 = st.columns(2)
        k = c1.number_input(
            "Soglia per le celle piccole (k)", min_value=int(k_min), max_value=int(k_max), step=1,
            value=int(config.valore(par, "generale.k_min_celle", 10)), key=f"par_k_{ver}",
            help="Nelle esportazioni pubblicabili i conteggi da 1 a k−1 vengono oscurati. Valori tipici tra 3 e 11.")

        st.markdown("**Tempi ed età**")
        c1, c2 = st.columns(2)
        testo_soglie = c1.text_input(
            "Soglie di permanenza (ore)", value=_testo_lista(config.valore(par, "tempi.soglie_permanenza_ore")),
            key=f"par_soglie_{ver}", help="Ore separate da virgole (decimali con il punto). Si calcola la quota di "
                                          "accessi che resta in Pronto Soccorso oltre ciascuna soglia.")
        testo_fasce = c2.text_input(
            "Fasce d'età (età iniziali)", value=_testo_lista(config.valore(par, "eta.fasce")), key=f"par_fasce_{ver}",
            help="Età con cui inizia ogni fascia, separate da virgole. L'ultima fascia è aperta (per esempio 85 e "
                 "oltre).")

        st.markdown("**Pazienti**")
        c1, c2 = st.columns(2)
        ritorno = c1.number_input(
            "Ritorno entro (ore)", min_value=1, max_value=720, step=1,
            value=int(config.valore(par, "pazienti.ritorno_entro_ore", 72)), key=f"par_ritorno_{ver}",
            help="Un nuovo accesso dello stesso paziente entro queste ore dalla dimissione è un ritorno.")
        frequente = c2.number_input(
            "Utente frequente (accessi all'anno)", min_value=2, max_value=50, step=1,
            value=int(config.valore(par, "pazienti.utente_frequente_accessi_anno", 4)), key=f"par_frequente_{ver}",
            help="Soglia annua; con periodi diversi da un anno viene riportata alla durata del periodo.")

        st.markdown("**Case della Comunità e rete**")
        c1, c2 = st.columns(2)
        quota = c1.number_input(
            "Quota base di presa in carico (%)", min_value=float(q_min * 100), max_value=float(q_max * 100),
            step=5.0, format="%.0f", value=float(config.valore(par, "cdc.quota_base", 0.5)) * 100,
            key=f"par_quota_{ver}",
            help="Parte degli accessi compatibili che una Casa della Comunità potrebbe davvero prendere in carico. "
                 "È un'ipotesi: la pagina Domanda potenziale la stima anche dai dati.")
        costo = c2.segmented_control(
            "Preset dei costi", preset_costi, default=preset_attuale if preset_attuale in preset_costi else None,
            required=True, format_func=str.capitalize, key=f"par_costi_{ver}",
            help="Insieme di costi orari, del personale e delle sedi usato per stimare il costo della rete.")

        st.markdown("**Code e personale**")
        c1, c2 = st.columns(2)
        visita = c1.number_input(
            "Tempo medio di visita (minuti)", min_value=int(tv_min), max_value=int(tv_max), step=1,
            value=int(config.valore(par, "code.tempo_visita_min", 20)), key=f"par_visita_{ver}",
            help="Il flusso dei dati di Pronto Soccorso non registra il tempo di visita: è un'ipotesi.")
        attesa = c2.number_input(
            "Attesa obiettivo (minuti)", min_value=int(ao_min), max_value=int(ao_max), step=1,
            value=int(config.valore(par, "code.attesa_obiettivo_min", 15)), key=f"par_attesa_{ver}",
            help="Attesa media che il numero di medici dovrebbe garantire nel modello di coda.")

        applica = st.form_submit_button("Applica le modifiche", type="primary", icon=":material/check:",
                                        key=f"par_applica_{ver}")

    st.button("Ripristina tutti i valori predefiniti", icon=":material/restart_alt:", key="par_ripristina",
              on_click=_ripristina, help="Annulla tutte le modifiche fatte in questa sessione, anche quelle "
                                         "caricate da file.")

    if applica:
        errori: list[str] = []
        sovra: dict[str, Any] = {
            "generale.k_min_celle": int(k),
            "pazienti.ritorno_entro_ore": int(ritorno),
            "pazienti.utente_frequente_accessi_anno": int(frequente),
            "cdc.quota_base": round(float(quota) / 100, 4),
            "costi.preset": str(costo or preset_attuale),
            "code.tempo_visita_min": int(visita),
            "code.attesa_obiettivo_min": int(attesa),
        }
        try:
            sovra["tempi.soglie_permanenza_ore"] = [_intero_se_possibile(x)
                                                    for x in _numeri_separati(testo_soglie, "soglie di permanenza")]
        except ValueError as e:
            errori.append(str(e))
        try:
            fasce = [int(x) for x in _numeri_separati(testo_fasce, "fasce d'età")]
            sovra["eta.fasce"] = fasce if fasce[0] == 0 else [0, *fasce]
        except ValueError as e:
            errori.append(str(e))
        if errori:
            for e in errori:
                st.error(e, icon=":material/error:")
        else:
            stato.imposta_parametri(stato.unisci_parametri(par, sovra))
            st.session_state[VERSIONE] = ver + 1
            st.session_state[MESSAGGIO] = ("success", "Parametri aggiornati. Valgono dalla prossima «Elabora».")
            st.rerun()

# --------------------------------------------------------------------------------------------
# Registro completo
# --------------------------------------------------------------------------------------------

with scheda_registro:
    st.caption("**Stato**: *fonte* = valore preso da una fonte citata; *ipotesi* = scelta ragionevole da verificare "
               "con i dati del proprio territorio; *non disponibile* = manca e va inserito; *non indicato* = "
               "impostazione tecnica.")
    vista = pd.DataFrame({
        "sezione": registro["percorso"].str.split(".").str[0],
        "Parametro": registro["percorso"].astype("string"),
        "Valore": pd.Series([_testo_valore(v) for v in registro["valore"]], dtype="string"),
        "Unità": registro["unita"].fillna(formati.MANCANTE).astype("string"),
        "Intervallo": pd.Series([formati.MANCANTE if pd.isna(lo) and pd.isna(hi)
                                 else f"{_testo_valore(None if pd.isna(lo) else lo)} – "
                                      f"{_testo_valore(None if pd.isna(hi) else hi)}"
                                 for lo, hi in zip(registro["min"], registro["max"], strict=True)], dtype="string"),
        "stato": [STATI.get(str(s) if pd.notna(s) else "", str(s)) for s in registro["stato"]],
        "Fonte": registro["fonte"].fillna("").astype("string"),
        "Nota": registro["nota"].fillna("").astype("string"),
        "Modificato": [p in set(modificati) for p in registro["percorso"]],
    })
    sezioni_presenti = list(dict.fromkeys(vista["sezione"]))
    stati_presenti = [s for s in STATI.values() if s in set(vista["stato"])]
    with st.container(horizontal=True, vertical_alignment="bottom"):
        scelte_sezioni = st.multiselect("Sezioni", sezioni_presenti, format_func=lambda s: SEZIONI.get(s, s),
                                        placeholder="Tutte", key="par_filtro_sezioni")
        scelti_stati = st.pills("Stato", stati_presenti, selection_mode="multi", key="par_filtro_stati")
        solo_modificati = st.toggle("Solo valori modificati", key="par_filtro_modificati")
    filtro = pd.Series(True, index=vista.index)
    if scelte_sezioni:
        filtro &= vista["sezione"].isin(scelte_sezioni)
    if scelti_stati:
        filtro &= vista["stato"].isin(scelti_stati)
    if solo_modificati:
        filtro &= vista["Modificato"]
    mostrata = vista[filtro].drop(columns="sezione").copy()
    mostrata.insert(4, "Stato", [[s] for s in mostrata.pop("stato")])
    st.caption(f"{formati.numero(len(mostrata))} parametri su {formati.numero(len(vista))}.")
    st.dataframe(
        mostrata, hide_index=True, alt="Registro dei parametri con valore, unità, stato e fonte",
        key="par_registro",
        column_config={
            "Parametro": st.column_config.TextColumn(pinned=True),
            "Stato": st.column_config.MultiselectColumn("Stato", options=list(COLORI_STATI),
                                                        color=list(COLORI_STATI.values()), width="small"),
            "Fonte": st.column_config.TextColumn(width="large"),
            "Nota": st.column_config.TextColumn(width="large"),
            "Modificato": st.column_config.CheckboxColumn("Modificato", width="small"),
        },
    )

# --------------------------------------------------------------------------------------------
# File YAML
# --------------------------------------------------------------------------------------------

with scheda_file:
    st.markdown("**Scarica i parametri attuali**")
    st.caption("Tutti i valori della sessione, modifiche comprese, in un file YAML leggibile e modificabile con un "
               "editor di testo. Si può ricaricare qui oppure usare con la libreria e la riga di comando.")
    st.download_button("Scarica i parametri (YAML)", _yaml_parametri(par), file_name="parametri_ptcdc.yaml",
                       mime="application/x-yaml", icon=":material/download:", key="par_scarica_yaml",
                       on_click="ignore")

    st.markdown("**Carica un file di parametri**")
    st.caption("Basta un file con i soli valori da cambiare, per esempio `rete:` e sotto `fattore_strada: 1.4`. "
               "I valori sconosciuti, di tipo sbagliato o fuori dall'intervallo ammesso vengono scartati.")
    caricato = st.file_uploader("File YAML dei parametri", type=["yaml", "yml"], key=f"par_file_{ver}",
                                max_upload_size=1)
    if st.button("Applica il file", icon=":material/upload:", key="par_applica_file", disabled=caricato is None):
        try:
            dati = yaml.safe_load(caricato.getvalue().decode("utf-8-sig"))
            accettati, percorsi, scarti = _controlla_file(dati, predefiniti)
        except (yaml.YAMLError, UnicodeDecodeError, ValueError, RecursionError) as errore:
            st.error(f"Il file non si può usare: {errore}", icon=":material/error:")
        else:
            if accettati:
                stato.imposta_parametri(stato.unisci_parametri(par, accettati))
                st.session_state[VERSIONE] = ver + 1
                testo = (f"Caricati {formati.numero(len(percorsi))} valori dal file. Valgono dalla prossima "
                         "«Elabora».")
                if scarti:
                    testo += f" Scartati {formati.numero(len(scarti))}: " + "; ".join(scarti[:10]) + (
                        " …" if len(scarti) > 10 else ".")
                st.session_state[MESSAGGIO] = ("warning" if scarti else "success", testo)
                st.rerun()
            elif scarti:
                st.error("Nessun valore applicato. " + "; ".join(scarti[:10]) + (" …" if len(scarti) > 10 else "."),
                         icon=":material/error:")
            else:
                st.warning("Il file non contiene parametri.", icon=":material/warning:")
