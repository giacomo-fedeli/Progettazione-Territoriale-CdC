"""Elaborazione: preset CdC, pseudonimizzazione, parametri principali, strutture; poi la pipeline completa."""
import re

import pandas as pd
import streamlit as st

from app_lib import componenti, formati, stato
from ptcdc import cdc, config, contract, pipeline, validate

componenti.titolo(
    "Elaborazione",
    "Scegli le regole e i parametri principali, controlla la tabella delle strutture e premi «Elabora».",
)

if stato.grezzo() is None or stato.mappatura() is None:
    componenti.stato_vuoto("Per elaborare serve un file caricato.", titolo="Nessun file caricato",
                           chiave="elaborazione_vuoto")
    st.stop()

rap = stato.rapporto()
if rap is not None and rap.verdetto == validate.NON_COMPATIBILE and stato.rapporto_aggiornato():
    st.error("La tabella non è compatibile: manca la data di arrivo leggibile. Correggi la mappatura.",
             title="Non si può elaborare", icon=":material/cancel:")
    st.page_link(componenti.PAGINA_MAPPATURA, label="Vai alla mappatura", icon=":material/account_tree:")
    st.stop()

par = stato.parametri()
v = stato.versione_dati()


@st.cache_data(show_spinner=False, ttl="1h")
def _preset_disponibili() -> list[dict]:
    return cdc.elenco_preset()


def _testo_lista(valori) -> str:
    """[0, 15, 4.5] -> "0, 15, 4.5" (decimali con il punto: la virgola separa i valori)."""
    return ", ".join(f"{float(x):g}" for x in (valori or []))


def _numeri_separati(testo: str, nome: str) -> list[float]:
    """Numeri separati da virgole, punti e virgola o spazi (decimali con il punto): "0, 15, 45" -> [0, 15, 45]."""
    valori = []
    for p in re.split(r"[;,\s]+", str(testo).strip()):
        if not p:
            continue
        try:
            valori.append(float(p))
        except ValueError:
            raise ValueError(f"«{p}» non è un numero ({nome}).") from None
    if not valori:
        raise ValueError(f"Serve almeno un valore ({nome}).")
    return sorted(set(valori))


preset_elenco = _preset_disponibili()
NESSUN_PRESET = "__nessuno__"
nomi_preset = [p["nome"] for p in preset_elenco] + [NESSUN_PRESET]
etichette_preset = {p["nome"]: f"{p['etichetta']} ({p['criteri']} criteri)" for p in preset_elenco}
etichette_preset[NESSUN_PRESET] = "Nessuna classificazione CdC"
descrizioni_preset = {p["nome"]: p["descrizione"] for p in preset_elenco}
preset_attuale = str(config.valore(par, "cdc.preset", stato.PRESET_PREDEFINITO))
ris_prec = stato.risultato()
if ris_prec is not None:
    preset_attuale = ris_prec.preset_cdc or NESSUN_PRESET

turni = pd.DataFrame(config.valore(par, "tempi.turni", []) or [],
                     columns=["codice", "nome", "inizio", "fine"]).astype({"codice": "string", "nome": "string"})
turni["inizio"] = pd.to_numeric(turni["inizio"], errors="coerce").astype("Int64")
turni["fine"] = pd.to_numeric(turni["fine"], errors="coerce").astype("Int64")

with st.form(f"form_elaborazione_{v}", border=False):
    st.subheader("Regole e privacy")
    col1, col2 = st.columns([3, 2], vertical_alignment="bottom")
    with col1:
        preset = st.selectbox("Regole per la Casa della Comunità (preset)", nomi_preset,
                              index=nomi_preset.index(preset_attuale) if preset_attuale in nomi_preset else 0,
                              format_func=lambda n: etichette_preset.get(n, n), key=f"elab_preset_{v}",
                              help="Insieme di criteri che decide quali accessi sono compatibili con la CdC. "
                                   "Si può cambiare anche dopo, nella pagina Domanda potenziale.")
    with col2:
        pseudonimizza = st.toggle("Pseudonimizza i pazienti", key=f"elab_pseudo_{v}",
                                  value=bool(config.valore(par, "generale.pseudonimizza_pazienti", True)),
                                  help="Sostituisce l'identificativo del paziente con un codice HMAC-SHA256 che usa "
                                       "una chiave casuale della sessione. Consigliato sempre.")
    if descrizioni_preset:
        st.caption(" · ".join(f"**{etichette_preset[n]}**: {descrizioni_preset[n]}" for n in descrizioni_preset))

    st.subheader("Parametri principali")
    c1, c2 = st.columns(2)
    with c1:
        testo_fasce = st.text_input("Fasce d'età (età iniziali)", value=_testo_lista(config.valore(par, "eta.fasce")),
                                    key=f"elab_fasce_{v}",
                                    help="Età con cui inizia ogni fascia, separate da virgole. L'ultima fascia è "
                                         "aperta (es. 85 e oltre).")
    with c2:
        testo_soglie = st.text_input("Soglie di permanenza (ore)",
                                     value=_testo_lista(config.valore(par, "tempi.soglie_permanenza_ore")),
                                     key=f"elab_soglie_{v}",
                                     help="Ore separate da virgole (decimali con il punto). Si calcola la quota di "
                                          "accessi che resta in PS oltre ciascuna soglia.")
    st.markdown("**Turni**")
    st.caption("Ora di inizio e di fine (0-24) di ogni turno; un turno può passare la mezzanotte (es. 21-7).")
    turni_modificati = st.data_editor(
        turni, key=f"elab_turni_{v}", num_rows="dynamic", hide_index=True, alt="Turni di lavoro",
        column_config={
            "codice": st.column_config.TextColumn("Codice", required=True, max_chars=3),
            "nome": st.column_config.TextColumn("Nome"),
            "inizio": st.column_config.NumberColumn("Inizio (ora)", min_value=0, max_value=24, step=1, required=True),
            "fine": st.column_config.NumberColumn("Fine (ora)", min_value=0, max_value=24, step=1, required=True),
        },
    )

    st.subheader("Strutture")
    st.caption("Nome da mostrare, comune sede (codice ISTAT o nome) e tipo di ogni Pronto Soccorso. Il comune sede "
               "serve per le mappe; se il tipo resta vuoto viene dedotto dai dati.")
    strutture = st.data_editor(
        stato.strutture_iniziali(), key=f"elab_strutture_{v}", num_rows="dynamic", hide_index=True,
        alt="Tabella delle strutture", column_config={
            "codice_struttura": st.column_config.TextColumn("Codice", required=True,
                                                            help="Codice come compare nel file degli accessi"),
            "nome": st.column_config.TextColumn("Nome", help="Nome breve da mostrare nei grafici"),
            "comune_sede": st.column_config.TextColumn("Comune sede", help="Codice ISTAT a 6 cifre o nome"),
            "tipo": st.column_config.SelectboxColumn("Tipo", options=["Generale", "Pediatrico",
                                                                       "Ostetrico-ginecologico"]),
        },
    )
    avvia = st.form_submit_button("Elabora", type="primary", icon=":material/play_arrow:", key=f"elab_avvia_{v}")

if avvia:
    errori = []
    sovrascritture: dict = {}
    try:
        fasce = [int(x) for x in _numeri_separati(testo_fasce, "fasce d'età")]
        if fasce[0] != 0:
            fasce = [0, *fasce]
        sovrascritture["eta.fasce"] = fasce
    except ValueError as e:
        errori.append(str(e))
    try:
        sovrascritture["tempi.soglie_permanenza_ore"] = [int(x) if float(x).is_integer() else x
                                                         for x in _numeri_separati(testo_soglie, "soglie")]
    except ValueError as e:
        errori.append(str(e))
    turni_ok = turni_modificati.dropna(subset=["codice", "inizio", "fine"])
    if turni_ok.empty:
        errori.append("Serve almeno un turno con codice, inizio e fine.")
    else:
        sovrascritture["tempi.turni"] = [
            {"codice": str(r.codice).strip(), "nome": str(r.nome).strip() if not formati.mancante(r.nome)
             else str(r.codice).strip(), "inizio": int(r.inizio), "fine": int(r.fine)}
            for r in turni_ok.itertuples()]
    if errori:
        for e in errori:
            st.error(e, icon=":material/error:")
    else:
        try:
            with st.status("Elaboro i dati…", expanded=True) as s:
                st.write("Pulizia, codifiche, dimensioni del modello a stella e classificazione CdC.")
                ris = stato.elabora(None if preset == NESSUN_PRESET else preset, sovrascritture,
                                    strutture=strutture, pseudonimizza=pseudonimizza)
                s.update(label=f"Elaborazione completata: {formati.numero(len(ris.fact))} accessi in "
                               f"{formati.numero(ris.meta['durata_secondi']['totale'], 1)} secondi",
                         state="complete", expanded=False)
            st.rerun()
        except pipeline.TabellaNonCompatibile as e:
            st.error(str(e), title="La tabella non è compatibile", icon=":material/cancel:")
        except ValueError as e:
            st.error(f"L'elaborazione si è fermata: {e}", title="Errore", icon=":material/error:")

# --- risultato dell'ultima elaborazione ----------------------------------------------------------
ris = stato.risultato()
if ris is None:
    st.stop()

st.divider()
st.subheader("Ultima elaborazione")
if not stato.risultato_aggiornato():
    st.warning("La mappatura è cambiata dopo l'ultima elaborazione: premi «Elabora» per aggiornare i risultati.",
               icon=":material/sync:")
meta = ris.meta
classi = (meta.get("cdc") or {}).get("classi") or {}
kpi = [
    ("Accessi", formati.numero(meta.get("righe", len(ris.fact))), "Righe elaborate: nessuna viene cancellata"),
    ("Periodo", formati.periodo(meta.get("periodo")) if meta.get("periodo") else formati.MANCANTE,
     "Primo e ultimo giorno di arrivo"),
    ("Strutture", formati.numero(len(meta.get("strutture") or [])), "Pronto Soccorso distinti"),
    ("Pseudonimizzazione", "attiva" if meta.get("pseudonimizzato") else "non attiva",
     "Identificativi dei pazienti sostituiti con un codice della sessione"),
]
if classi:
    tot = sum(classi.values()) or 1
    kpi.append(("Compatibili CdC", formati.percentuale(classi.get("Compatibile", 0) / tot),
                f"Accessi compatibili con la Casa della Comunità (preset «{ris.preset_cdc}»)"))
componenti.riga_kpi(kpi)

col_passi, col_flag = st.columns([3, 2])
with col_passi:
    st.markdown("**Passi dell'elaborazione**")
    passi = pd.DataFrame([{"Passo": p.nome.replace("_", " ").capitalize(), "Cosa è successo": p.descrizione,
                           "Righe interessate": formati.numero(p.righe_interessate)} for p in ris.passi])
    st.dataframe(passi, hide_index=True, alt="Passi dell'elaborazione con le righe interessate",
                 column_config={"Cosa è successo": st.column_config.TextColumn(width="large"),
                                "Righe interessate": st.column_config.TextColumn(alignment="right")})
    durate = meta.get("durata_secondi") or {}
    if durate:
        st.caption("Durata: " + " · ".join(f"{k} {formati.numero(s, 1)} s" for k, s in durate.items()
                                          if k != "totale") + f" · **totale {formati.numero(durate.get('totale'), 1)} s**")
with col_flag:
    st.markdown("**Anomalie segnalate**")
    st.caption("Le righe con anomalie restano nei totali: ricevono solo una segnalazione (flag).")
    descrizioni = {c.nome: c.descrizione for c in contract.FACT_ACCESSI}
    flag = meta.get("flag") or {c: int(ris.fact[c].fillna(False).sum()) for c in contract.COLONNE_FLAG}
    n = max(int(meta.get("righe", len(ris.fact))), 1)
    tab_flag = pd.DataFrame([{"Anomalia": descrizioni.get(k, k).rstrip("."), "Accessi": formati.numero(c),
                              "Quota": formati.percentuale(c / n), "_n": c} for k, c in flag.items()])
    tab_flag = tab_flag.sort_values("_n", ascending=False).drop(columns="_n")
    st.dataframe(tab_flag, hide_index=True, alt="Numero di accessi per tipo di anomalia",
                 column_config={"Accessi": st.column_config.TextColumn(alignment="right"),
                                "Quota": st.column_config.TextColumn(alignment="right")})

saltato = (meta.get("cdc") or {}).get("saltato")
if saltato:
    st.info(saltato, icon=":material/info:")
with st.container(horizontal=True):
    st.page_link(componenti.PAGINA_PANORAMICA, label="Vai alla panoramica", icon=":material/dashboard:")
    st.page_link("app_pages/cdc_domanda.py", label="Domanda potenziale CdC", icon=":material/home_health:")
    st.page_link("app_pages/esporta.py", label="Esporta", icon=":material/download:")
