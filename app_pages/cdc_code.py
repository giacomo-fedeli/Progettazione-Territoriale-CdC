"""Code e personale: quanti medici servono in PS per struttura e turno (modello M/M/c, Erlang C).

Tabella del personale modificabile (codice_struttura x turno -> medici) e parametri della coda in un modulo;
`queues.tabella_turni` e `queues.riepilogo_turni` per struttura e turno, medici minimi, scenario con la deviazione
verso le CdC (se gli accessi sono classificati) e `queues.profilo_orario` come mappa di calore giorno x ora.
Il personale applicato resta in `st.session_state["cdc_code_personale"]`. Solo aggregati per struttura, turno e ora.
"""
import numpy as np
import pandas as pd
import streamlit as st

from app_lib import componenti, filtri, formati, grafici, stato
from ptcdc import config, queues

STATI = {queues.STATO_OK: "#15803D", queues.STATO_CRITICO: "#C2410C", queues.STATO_INSTABILE: "#B91C1C",
         queues.STATO_SENZA_PERSONALE: "#64748B"}
ATTUALE, CON_CDC = "Situazione attuale", "Con le CdC"

componenti.titolo("Code e personale",
                  "Quanti medici servono in Pronto Soccorso, per struttura e turno, perché l'attesa media resti sotto "
                  "l'obiettivo.")
ris = componenti.richiede_risultato(["code"])
if ris is None:
    st.stop()

v = stato.versione_dati()
par = ris.parametri
ss = st.session_state


# --- funzioni della pagina ---------------------------------------------------------------------------------------

def _fact_classificata(risultato) -> tuple[pd.DataFrame, str]:
    """Fact in uso con i filtri globali: quella classificata in Domanda potenziale, altrimenti l'elaborazione."""
    scelta = ss.get("cdc_classificazione")
    if isinstance(scelta, dict) and scelta.get("versione") == stato.versione_dati() and scelta.get("fact") is not None:
        fact_cl = scelta["fact"]
        etichetta = scelta["preset"]["etichetta"] + (" con modifiche" if scelta.get("modificato") else "")
    else:
        fact_cl = risultato.fact
        etichetta = (risultato.fact.attrs.get("cdc") or {}).get("etichetta") or ""
    filtrata = filtri.fact_filtrata(risultato)
    if len(filtrata) != len(fact_cl):
        fact_cl = fact_cl.loc[filtrata.index]
    return fact_cl, etichetta


def _riempi(personale: pd.DataFrame | None) -> None:
    """Sostituisce il personale salvato e fa ripartire la tabella modificabile."""
    ss["cdc_code_personale"] = personale
    ss["cdc_code_versione"] = int(ss.get("cdc_code_versione", 0)) + 1


def _intero_o_vuoto(x) -> str:
    return formati.MANCANTE if formati.mancante(x) else formati.numero(x)


def _reali(valori) -> np.ndarray:
    """Numeri (anche Int64 con valori mancanti) come float, con NaN al posto dei mancanti."""
    return pd.Series(valori).astype("Float64").to_numpy(dtype="float64", na_value=np.nan)


def _badge(valori) -> list[list[str]]:
    return [[] if formati.mancante(s) else [str(s)] for s in valori]


# --- dati ---------------------------------------------------------------------------------------------------------

fact, etichetta_cl = _fact_classificata(ris)
st.caption(filtri.descrizione() + (f" · Regole CdC: {etichetta_cl}" if "cdc_classe" in fact.columns else ""))
if fact.empty:
    st.info("Nessun accesso con i filtri scelti nella barra laterale.", icon=":material/filter_alt_off:")
    st.stop()

K_TEMPO, K_ATTESA = f"code_tempo_{v}", f"code_attesa_{v}"
ss.setdefault(K_TEMPO, int(round(float(config.valore(par, "code.tempo_visita_min", 20)))))
ss.setdefault(K_ATTESA, int(round(float(config.valore(par, "code.attesa_obiettivo_min", 15)))))
ss.setdefault("cdc_code_versione", 0)
p = stato.unisci_parametri(par, {"code.tempo_visita_min": float(ss[K_TEMPO]),
                                 "code.attesa_obiettivo_min": float(ss[K_ATTESA])})
quota = float(ss.get("cdc_quota", config.valore(par, "cdc.quota_base", 0.5)))
classificata = "cdc_classe" in fact.columns

try:
    base = queues.tabella_turni(fact, None, p, quota=quota)
except ValueError as errore:
    st.warning(f"I modelli di coda non si possono calcolare: {errore}", icon=":material/block:")
    st.stop()
nomi = filtri.nomi_strutture(ris)
turni = {str(t["codice"]): t for t in (config.valore(par, "tempi.turni", []) or [])}


def _nome_turno(codice) -> str:
    t = turni.get(str(codice))
    return str(codice) if t is None else f"{t.get('nome', codice)} ({int(t['inizio'])}-{int(t['fine'])})"


righe = base[["codice_struttura", "turno"]].astype(str).reset_index(drop=True)
salvato = ss.get("cdc_code_personale")
medici_salvati = pd.Series(pd.NA, index=righe.index, dtype="Int64")
if isinstance(salvato, pd.DataFrame) and len(salvato):
    chiavi = salvato.assign(codice_struttura=salvato["codice_struttura"].astype(str),
                            turno=salvato["turno"].astype(str))
    unite = righe.merge(chiavi[["codice_struttura", "turno", "medici"]], on=["codice_struttura", "turno"], how="left")
    medici_salvati = pd.array(pd.to_numeric(unite["medici"], errors="coerce").round(), dtype="Int64")
editor = pd.DataFrame({
    "Struttura": pd.array([filtri.etichetta_struttura(c, nomi) for c in righe["codice_struttura"]], dtype="string"),
    "Turno": pd.array([_nome_turno(t) for t in righe["turno"]], dtype="string"),
    "Medici": medici_salvati,
})

# --- personale e parametri -----------------------------------------------------------------------------------------

st.subheader("Personale e parametri")
with st.form(f"code_form_{v}"):
    col_tab, col_par = st.columns([3, 2])
    with col_tab:
        st.markdown("**Medici presenti per turno**")
        modificata = st.data_editor(
            editor, key=f"code_personale_{v}_{ss['cdc_code_versione']}", hide_index=True, num_rows="fixed",
            disabled=["Struttura", "Turno"], alt="Medici presenti per struttura e turno (modificabile)",
            column_config={"Medici": st.column_config.NumberColumn(
                "Medici", min_value=0, max_value=99, step=1, format="%d",
                help="Medici che visitano in PS nello stesso momento durante il turno. Vuoto = non indicato.")})
    with col_par:
        st.number_input("Durata media di una visita (minuti)", min_value=5, max_value=60, step=1, key=K_TEMPO,
                        persist_state="session",
                        help="Tempo medio che un medico dedica a un paziente. È un'ipotesi: cambia molto con il "
                             "codice di triage.")
        st.number_input("Attesa media obiettivo (minuti)", min_value=5, max_value=120, step=1, key=K_ATTESA,
                        persist_state="session",
                        help="Attesa media in coda che si vuole non superare.")
    applica = st.form_submit_button("Applica", icon=":material/calculate:", type="primary",
                                    key=f"code_applica_{v}",
                                    help="Ricalcola code e medici con la tabella e i parametri qui sopra.")
if applica:
    personale_nuovo = righe.assign(
        medici=pd.to_numeric(modificata["Medici"], errors="coerce").astype("float64").round().astype("Int64").array)
    ss["cdc_code_personale"] = personale_nuovo if personale_nuovo["medici"].notna().any() else None
    st.rerun()

minimi = righe.assign(medici=pd.array(base["medici_minimi"], dtype="Int64"))
with st.container(horizontal=True):
    st.button("Usa i medici minimi", icon=":material/auto_fix_high:", key=f"code_usa_minimi_{v}",
              on_click=_riempi, args=(minimi,),
              help="Riempie la tabella con il numero minimo di medici di ogni turno (poi si può cambiare).")
    st.button("Svuota la tabella", icon=":material/delete_sweep:", key=f"code_svuota_{v}", on_click=_riempi,
              args=(None,), disabled=salvato is None)

personale = None
if isinstance(salvato, pd.DataFrame) and salvato["medici"].notna().any():
    personale = salvato.dropna(subset=["medici"])
tab = queues.tabella_turni(fact, personale, p, quota=quota)
riep = queues.riepilogo_turni(tab)
mu = 60.0 / float(ss[K_TEMPO])
st.caption(f":material/info: **Ipotesi.** Una visita dura in media {formati.numero(ss[K_TEMPO])} minuti (un medico "
           f"visita {formati.numero_auto(mu, 1)} pazienti all'ora); attesa media obiettivo "
           f"{formati.numero(ss[K_ATTESA])} minuti; arrivi casuali a ritmo costante dentro ogni turno; periodo di "
           f"{formati.numero(tab.attrs.get('giorni'))} giorni.")
if tab.attrs.get("accessi_senza_turno"):
    st.caption(f":material/warning: {formati.numero(tab.attrs['accessi_senza_turno'])} accessi senza ora di arrivo "
               "non entrano nel calcolo.")

# --- risultati per turno -------------------------------------------------------------------------------------------

st.subheader("Medici per struttura e turno")
scenari = [ATTUALE, CON_CDC] if classificata else [ATTUALE]
scenario = st.segmented_control("Scenario", scenari, default=ATTUALE, required=True, key=f"code_scenario_{v}",
                                persist_state="session",
                                help="«Con le CdC»: si tolgono dal PS una parte degli accessi compatibili arrivati "
                                     "negli orari della CdC spoke.") if classificata else ATTUALE
cdc = scenario == CON_CDC
kpi = [("Medici minimi", formati.numero(riep["medici_minimi_cdc"] if cdc else riep["medici_minimi"]),
        "Somma dei medici minimi di ogni struttura e turno: il numero più piccolo con la coda stabile e l'attesa "
        "media entro l'obiettivo.",
        (riep["medici_minimi_cdc"] - riep["medici_minimi"]) if cdc else None)]
if personale is not None:
    critici = riep["critici_o_instabili_cdc"] if cdc else riep["critici_o_instabili"]
    instabili = riep["instabili_cdc"] if cdc else riep["instabili"]
    kpi += [
        ("Medici in organico", formati.numero(riep["medici_in_organico"]),
         "Somma dei medici indicati nella tabella (struttura per turno)."),
        ("Turni critici o instabili", f"{formati.numero(critici)} su {formati.numero(riep['celle'])}",
         f"Critico: attesa media oltre l'obiettivo. Instabile ({formati.numero(instabili)}): arrivano più pazienti "
         "di quanti i medici riescono a visitare, la coda cresce senza fine."),
        ("Medici mancanti", formati.numero(riep["medici_mancanti"]),
         "Medici da aggiungere, turno per turno, per arrivare al minimo (situazione attuale)."),
    ]
else:
    kpi.append(("Medici in organico", formati.MANCANTE,
                "Indica i medici presenti nella tabella qui sopra per vedere attese e turni critici."))
componenti.riga_kpi([{"etichetta": e, "valore": val, "aiuto": a, "delta": (d[0] if d else None),
                      "delta_colore": "inverse"} for e, val, a, *d in kpi])
if cdc:
    st.caption(f":material/home_health: Scenario con le CdC: si tolgono dal PS il "
               f"{formati.percentuale(tab.attrs.get('quota_cdc', quota), 0)} degli accessi compatibili arrivati "
               f"nell'orario spoke ({formati.numero(tab['accessi_deviati'].sum())} nel periodo). La quota viene da "
               "Domanda potenziale.")

dati_tab = pd.DataFrame({
    "Struttura": [filtri.etichetta_struttura(c, nomi) for c in tab["codice_struttura"]],
    "Turno": [_nome_turno(t) for t in tab["turno"]],
    "Arrivi all'ora": [formati.numero(x, 1) for x in (tab["lambda_cdc"] if cdc else tab["lambda_h"])],
    "Medici": [_intero_o_vuoto(x) for x in tab["medici"]],
    "Utilizzo": [formati.percentuale(x) for x in (tab["rho_cdc"] if cdc else tab["rho"])],
    "Attesa media stimata": [formati.minuti(x) for x in (tab["wq_cdc_min"] if cdc else tab["wq_min"])],
    "Stato": _badge(tab["stato_cdc"] if cdc else tab["stato"]),
    "Medici minimi": [_intero_o_vuoto(x) for x in (tab["medici_minimi_cdc"] if cdc else tab["medici_minimi"])],
})
if not cdc:
    dati_tab.insert(5, "Probabilità di attendere", [formati.percentuale(x) for x in tab["p_attesa"]])
    dati_tab["Mancanti"] = [_intero_o_vuoto(x) for x in tab["medici_mancanti"]]
    if "attesa_osservata_mediana_min" in tab.columns:
        dati_tab["Attesa osservata (mediana)"] = [formati.minuti(x) for x in tab["attesa_osservata_mediana_min"]]
else:
    dati_tab.insert(3, "Accessi tolti dal PS", [formati.numero(x) for x in tab["accessi_deviati"]])
numeriche = [c for c in dati_tab.columns if c not in ("Struttura", "Turno", "Stato")]
st.dataframe(dati_tab, hide_index=True, alt="Coda M/M/c per struttura e turno: arrivi, medici, utilizzo, attesa, stato",
             column_config={**{c: st.column_config.TextColumn(alignment="right") for c in numeriche},
                            "Stato": st.column_config.MultiselectColumn(
                                "Stato", options=list(STATI), color=list(STATI.values()),
                                help="Ok: attesa entro l'obiettivo. Critico: attesa oltre l'obiettivo. Instabile: "
                                     "la coda cresce senza fine. Grigio: medici non indicati.")})
componenti.scarica_csv(tab, "code_turni.csv", "Scarica la tabella (CSV)", key=f"code_scarica_{v}")

grafico = pd.DataFrame({"Turno": [f"{c} · {t}" for c, t in zip(tab["codice_struttura"], tab["turno"], strict=True)],
                        "Medici minimi": _reali(tab["medici_minimi"])})
serie = ["Medici minimi"]
if classificata:
    grafico["Minimi con le CdC"] = _reali(tab["medici_minimi_cdc"])
    serie.append("Minimi con le CdC")
if personale is not None:
    grafico["Medici in organico"] = _reali(tab["medici"])
    serie.append("Medici in organico")
grafici.mostra(grafici.barre(grafico, "Turno", serie, formato="intero"),
               alt=f"Medici minimi per struttura e turno: in totale {formati.numero(riep['medici_minimi'])}",
               height=320, key="code_grafico_minimi")
st.caption("Turni: codice della struttura · codice del turno.")

# --- profilo orario ------------------------------------------------------------------------------------------------

st.subheader("Medici necessari ora per ora")
prof = queues.profilo_orario(fact, p, personale=personale, quota=quota)
strutture = prof["codice_struttura"].astype(str).unique().tolist()
if len(strutture) > 1:
    struttura = st.selectbox("Struttura", strutture, format_func=lambda c: filtri.etichetta_struttura(c, nomi),
                             key=f"code_struttura_{v}", persist_state="session")
else:
    struttura = strutture[0]
sel = prof[prof["codice_struttura"].astype(str).eq(struttura).to_numpy()].copy()
colonna = "medici_necessari_cdc" if cdc and "medici_necessari_cdc" in sel.columns else "medici_necessari"
sel["Ora"] = [f"{int(o):02d}" for o in sel["ora"]]
sel["Giorno"] = [formati.giorno_settimana(g) for g in sel["giorno_settimana"]]
sel["valore"] = _reali(sel[colonna])
giorni = [formati.giorno_settimana(g) for g in range(1, 8)]
picco = sel.loc[sel["valore"].idxmax()] if sel["valore"].notna().any() else None
grafici.mostra(grafici.heatmap(sel, "Ora", "Giorno", "valore", formato="intero",
                               ordine_x=[f"{h:02d}" for h in range(24)], ordine_y=list(reversed(giorni)),
                               nome_valore="Medici necessari"),
               alt=f"Medici necessari per giorno e ora in {filtri.etichetta_struttura(struttura, nomi)}"
                   + (f": massimo {formati.numero(picco['valore'])} {picco['Giorno']} alle {picco['Ora']}"
                      if picco is not None else ""),
               height=340, key="code_grafico_profilo")
testo = (f"Arrivi medi in quel giorno e ora (arrivi / numero di quei giorni nel periodo) e medici minimi per tenere "
         f"l'attesa media entro {formati.numero(ss[K_ATTESA])} minuti, ora per ora.")
if "stato" in sel.columns and personale is not None:
    scoperte = int(sel["stato"].astype("string").isin([queues.STATO_CRITICO, queues.STATO_INSTABILE]).sum())
    testo += (f" Con i medici del turno, {formati.numero(scoperte)} ore della settimana su 168 hanno un'attesa oltre "
              "l'obiettivo (situazione attuale).")
st.caption(testo)

componenti.nota_metodo(
    "Ogni struttura e turno è una coda **M/M/c**: i pazienti arrivano a caso (in media λ all'ora), c medici "
    "visitano in parallelo e ognuno visita μ pazienti all'ora. La formula di **Erlang C** dà la probabilità di "
    "dover aspettare e l'attesa media; i **medici minimi** sono il numero più piccolo con utilizzo sotto il 100% e "
    "attesa media entro l'obiettivo.\n\n"
    "Il modello è **stazionario**: tratta ogni turno (o ogni ora) come se gli arrivi fossero costanti e la coda "
    "fosse in equilibrio. È una misura della capacità che serve, non una previsione delle attese vere, che "
    "dipendono anche da triage, esami e ricoveri.\n\n"
    "Nello **scenario con le CdC** si tolgono dagli arrivi del PS la quota scelta degli accessi compatibili "
    "arrivati negli orari della CdC spoke, e si ricalcolano utilizzo, attesa e medici minimi.\n\n"
    "**Ipotesi:** la durata della visita è un valore medio scelto da te, uguale per tutti i pazienti; il modello "
    "non considera le priorità del triage.",
    titolo="Come funziona il modello di coda")
