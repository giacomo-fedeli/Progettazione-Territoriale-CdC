"""Domanda potenziale: quanti accessi al PS sono compatibili con la Casa della Comunità (CdC).

Preset e criteri (attivi e soglie) con riclassificazione su pulsante, imbuto, tre classi con il valore delle
prestazioni, motivi, scenari di presa in carico, quota stimata dai dati, orari spoke e solo hub, confronto tra
due preset. La fact classificata resta in `st.session_state["cdc_classificazione"]` (dict con versione, id,
preset, fact, modificato) e la usano le altre pagine CdC; la quota scelta resta in `st.session_state["cdc_quota"]`.
A schermo vanno solo conteggi aggregati.
"""
import pandas as pd
import streamlit as st

from app_lib import componenti, filtri, formati, grafici, stato
from ptcdc import cdc, config

CHIAVE = "cdc_classificazione"
IN_USO = "__in_uso__"
TESTO_SE_MANCANTE = {"non_classificabile": "non classificabile", "vero": "conta come vero",
                     "falso": "conta come falso", "ignora": "non conta"}

componenti.titolo("Domanda potenziale",
                  "Quanti accessi al Pronto Soccorso potrebbero essere seguiti da una Casa della Comunità (CdC).")
ris = componenti.richiede_risultato(["cdc_domanda"])
if ris is None:
    st.stop()

v = stato.versione_dati()
par = ris.parametri


@st.cache_data(show_spinner=False, ttl="1h")
def _preset_disponibili() -> list[dict]:
    return cdc.elenco_preset()


def _destra(*colonne: str) -> dict:
    """Colonne di numeri già scritti come testo, allineate a destra."""
    return {c: st.column_config.TextColumn(alignment="right") for c in colonne}


def _testo_orario(orario: dict) -> str:
    giorni = sorted(int(g) for g in orario.get("giorni", range(1, 8)))
    nomi = [formati.giorno_settimana(g) for g in giorni]
    if giorni == list(range(giorni[0], giorni[-1] + 1)) and len(giorni) > 1:
        testo_giorni = f"{nomi[0]}-{nomi[-1]}"
    else:
        testo_giorni = ", ".join(nomi)
    inizio, fine = formati.numero_auto(orario.get("inizio", 0)), formati.numero_auto(orario.get("fine", 24))
    return f"{testo_giorni} {inizio}-{fine}"


elenco = _preset_disponibili()
nomi_preset = [p["nome"] for p in elenco]
etichette = {p["nome"]: p["etichetta"] for p in elenco}
descrizioni = {p["nome"]: p["descrizione"] for p in elenco}

# Classificazione in uso: quella scelta in questa pagina, altrimenti quella dell'elaborazione
scelta = st.session_state.get(CHIAVE)
if not (isinstance(scelta, dict) and scelta.get("versione") == v and scelta.get("fact") is not None):
    scelta = None
    if "cdc_classe" in ris.fact.columns:
        info = ris.fact.attrs.get("cdc") or {}
        definizione_ris = info.get("definizione") or cdc.carica_preset(ris.preset_cdc or stato.PRESET_PREDEFINITO)
        scelta = {"versione": v, "id": 0, "preset": definizione_ris, "fact": ris.fact, "modificato": False}

# --- regole ------------------------------------------------------------------------------------------------
st.subheader("Regole di classificazione")
base_attuale = scelta["preset"]["nome"] if scelta else (ris.preset_cdc or stato.PRESET_PREDEFINITO)
nome_preset = st.selectbox(
    "Preset delle regole", nomi_preset, index=nomi_preset.index(base_attuale) if base_attuale in nomi_preset else 0,
    format_func=lambda n: etichette.get(n, n), key=f"cdc_preset_{v}",
    help="Un preset è un insieme di criteri che decide quali accessi sono compatibili con la CdC.")
st.caption(descrizioni.get(nome_preset, ""))

# Se il preset scelto è quello in uso, la tabella parte dalle modifiche già applicate
if scelta and scelta["preset"]["nome"] == nome_preset:
    definizione_base = cdc.carica_preset(scelta["preset"])
else:
    definizione_base = cdc.carica_preset(nome_preset)
criteri_base = definizione_base["criteri"]
tab_criteri = cdc.tabella_criteri(definizione_base)
editor = pd.DataFrame({
    "Attivo": tab_criteri["attivo"].astype(bool).to_numpy(),
    "Criterio": tab_criteri["etichetta"].to_numpy(),
    "Campo": tab_criteri["campo"].to_numpy(),
    "Regola": tab_criteri["regola"].to_numpy(),
    "Soglia": pd.array([c.get("soglia") if c["tipo"] in ("massimo", "minimo") else None for c in criteri_base],
                       dtype="Float64"),
    "Se il dato manca": [TESTO_SE_MANCANTE.get(str(s), str(s)) for s in tab_criteri["se_mancante"]],
    "Nota": tab_criteri["nota"].fillna("").to_numpy(),
})
for col in ("Criterio", "Campo", "Regola", "Se il dato manca", "Nota"):
    editor[col] = editor[col].astype("string")

with st.form(f"cdc_form_regole_{v}", border=False):
    modificata = st.data_editor(
        editor, key=f"cdc_criteri_{v}_{nome_preset}", hide_index=True, num_rows="fixed",
        disabled=["Criterio", "Campo", "Regola", "Se il dato manca", "Nota"],
        alt="Criteri del preset con interruttore di attivazione e soglia modificabile",
        column_config={
            "Attivo": st.column_config.CheckboxColumn("Attivo", help="Spegni un criterio per non usarlo."),
            "Soglia": st.column_config.NumberColumn(
                "Soglia", min_value=0, step=5, format="plain",
                help="Solo per i criteri con un massimo o un minimo (per esempio i minuti di trattamento)."),
            "Regola": st.column_config.TextColumn(width="large"),
            "Nota": st.column_config.TextColumn(width="medium"),
        })
    classifica = st.form_submit_button("Classifica di nuovo", icon=":material/rule:", type="primary",
                                       key=f"cdc_classifica_{v}",
                                       help="Applica il preset scelto, con i criteri attivi e le soglie della tabella.")

if classifica:
    definizione = cdc.carica_preset(definizione_base)
    errore = None
    for i, c in enumerate(criteri_base):
        modifiche = {}
        attivo = bool(modificata["Attivo"].iloc[i])
        if attivo != bool(c["attivo"]):
            modifiche["attivo"] = attivo
        soglia = modificata["Soglia"].iloc[i]
        if c["tipo"] in ("massimo", "minimo") and not formati.mancante(soglia) and float(soglia) != float(c["soglia"]):
            modifiche["soglia"] = float(soglia)
        if modifiche:
            definizione = cdc.modifica_criterio(definizione, c["id"], **modifiche)
    if not any(c["attivo"] for c in definizione["criteri"]):
        errore = "Serve almeno un criterio attivo."
    if errore:
        st.error(errore, icon=":material/error:")
    else:
        with st.spinner("Classifico gli accessi…"):
            fact_cl = cdc.classifica(ris.fact, definizione, par)
        id_nuovo = int((scelta or {}).get("id", 0)) + 1
        scelta = {"versione": v, "id": id_nuovo, "preset": definizione, "fact": fact_cl,
                  "modificato": definizione != cdc.carica_preset(nome_preset)}
        st.session_state[CHIAVE] = scelta
        st.toast("Classificazione aggiornata: anche le pagine Rete, Confronto e Code la usano.",
                 icon=":material/check_circle:")

if scelta is None:
    st.info("Gli accessi non sono ancora classificati. Scegli il preset e premi «Classifica di nuovo».",
            icon=":material/info:")
    st.stop()

definizione = scelta["preset"]
info_cl = scelta["fact"].attrs.get("cdc") or {}
attivi = sum(1 for c in definizione["criteri"] if c["attivo"])
testo_uso = (f"In uso: **{definizione['etichetta']}**{' con modifiche' if scelta['modificato'] else ''} · "
             f"{attivi} criteri attivi.")
if nome_preset != definizione["nome"]:
    testo_uso += " Il preset scelto sopra non è ancora applicato: premi «Classifica di nuovo»."
st.caption(f":material/rule: {testo_uso}")
if info_cl.get("saltati"):
    st.warning("Criteri non usati perché il campo è vuoto in tutta la tabella: "
               + formati.elenco(s["etichetta"] for s in info_cl["saltati"]) + ".", icon=":material/warning:")

fact = scelta["fact"]
filtrata = filtri.fact_filtrata(ris)
if len(filtrata) != len(fact):
    fact = fact.loc[filtrata.index]
st.caption(filtri.descrizione())
if fact.empty:
    st.info("Nessun accesso con i filtri scelti nella barra laterale.", icon=":material/filter_alt_off:")
    st.stop()

schede = st.tabs(["Imbuto e classi", "Motivi", "Scenari", "Orari", "Confronto tra preset"],
                 key="cdc_domanda_scheda", on_change="rerun")

# --- imbuto e classi ---------------------------------------------------------------------------------------
if schede[0].open:
    with schede[0]:
        classi = cdc.riepilogo_classi(fact)
        per_classe = classi.set_index("classe")
        kpi = [("Accessi", formati.numero(len(fact)), "Accessi nel periodo e nelle strutture scelte.")]
        for nome_classe, aiuto in (
                ("Compatibile", "Tutti i criteri attivi sono soddisfatti."),
                ("Non classificabile", "Nessun criterio è falso, ma almeno uno non si può valutare (dato mancante)."),
                ("Non compatibile", "Almeno un criterio attivo è falso.")):
            riga = per_classe.loc[nome_classe]
            valore_eur = riga["valore_prestazioni_eur"]
            if not formati.mancante(valore_eur):
                aiuto += f" Valore delle prestazioni: {formati.euro(valore_eur)}."
            kpi.append(({"Compatibile": "Compatibili", "Non classificabile": "Non classificabili",
                         "Non compatibile": "Non compatibili"}[nome_classe],
                        f"{formati.numero(riga['accessi'])} ({formati.percentuale(riga['quota'])})", aiuto))
        componenti.riga_kpi(kpi)

        imbuto = cdc.imbuto(fact, definizione, par)
        col_imbuto, col_classi = st.columns([3, 2])
        with col_imbuto:
            st.markdown("**Imbuto dei criteri**")
            grafici.mostra(grafici.imbuto(imbuto, "etichetta", "rimasti", formato="intero"),
                           alt=f"Imbuto dei criteri: da {formati.numero(len(fact))} accessi a "
                               f"{formati.numero(imbuto['rimasti'].iloc[-1])} che rispettano tutti i criteri",
                           height=400, key="cdc_grafico_imbuto")
        with col_classi:
            st.markdown("**Tre classi**")
            grafici.mostra(grafici.anello(classi, "classe", "accessi", colori=grafici.COLORI_CLASSI_CDC,
                                          formato="intero"),
                           alt=f"Accessi per classe: compatibili "
                               f"{formati.percentuale(per_classe.loc['Compatibile', 'quota'])}",
                           height=400, key="cdc_grafico_classi")

        tab_classi = formati.tabella(
            classi, {"accessi": "intero", "quota": "percentuale", "valore_prestazioni_eur": "euro",
                     "quota_valore": "percentuale"},
            {"classe": "Classe", "accessi": "Accessi", "quota": "Quota degli accessi",
             "valore_prestazioni_eur": "Valore delle prestazioni", "quota_valore": "Quota del valore"})
        st.dataframe(tab_classi, hide_index=True, alt="Accessi e valore delle prestazioni per classe CdC",
                     column_config=_destra("Accessi", "Quota degli accessi", "Valore delle prestazioni",
                                           "Quota del valore"))
        st.caption("Il valore delle prestazioni è la tariffa delle prestazioni erogate in PS (se il file la "
                   "contiene): dice quanta parte della spesa riguarda accessi che una CdC potrebbe seguire.")

        tab_imbuto = formati.tabella(
            imbuto[["etichetta", "rimasti", "quota_rimasti", "esclusi", "falsi", "non_valutabili"]],
            {"rimasti": "intero", "quota_rimasti": "percentuale", "esclusi": "intero", "falsi": "intero",
             "non_valutabili": "intero"},
            {"etichetta": "Passo", "rimasti": "Accessi rimasti", "quota_rimasti": "Quota sul totale",
             "esclusi": "Esclusi a questo passo", "falsi": "di cui criterio falso",
             "non_valutabili": "di cui non valutabili"})
        st.dataframe(tab_imbuto, hide_index=True, alt="Imbuto dei criteri passo per passo",
                     column_config=_destra("Accessi rimasti", "Quota sul totale", "Esclusi a questo passo",
                                           "di cui criterio falso", "di cui non valutabili"))
        componenti.nota_metodo(
            "Ogni criterio attivo dà, per ogni accesso, **vero**, **falso** oppure **non valutabile** (dato mancante "
            "o codice non leggibile). Un accesso è **non compatibile** se almeno un criterio è falso, **non "
            "classificabile** se nessuno è falso ma almeno uno non si può valutare, **compatibile** se tutti sono "
            "veri.\n\nL'imbuto applica i criteri uno dopo l'altro, nell'ordine del preset: a ogni passo restano gli "
            "accessi che rispettano tutti i criteri visti fin lì. Il punto d'arrivo è il numero dei compatibili.\n\n"
            "**Ipotesi:** le regole sulle diagnosi (ICD-9-CM per prefisso) e il criterio sulla durata del "
            "trattamento sono scelte di metodo, non norme; per questo si possono spegnere o cambiare.")

# --- motivi ------------------------------------------------------------------------------------------------
if schede[1].open:
    with schede[1]:
        motivi = cdc.motivi(fact)
        if motivi.empty:
            st.info("Tutti gli accessi sono compatibili: non ci sono motivi di esclusione.", icon=":material/info:")
        else:
            st.markdown("**Perché un accesso non è compatibile**")
            st.caption("Per ogni accesso conta solo il primo criterio falso (o, se nessuno è falso, il primo non "
                       "valutabile), nell'ordine del preset.")
            grafico_motivi = motivi.rename(columns={"accessi": "Accessi"})
            grafici.mostra(grafici.barre(grafico_motivi, "motivo", "Accessi", serie="classe", orizzontale=True,
                                         impilate=True, colori=grafici.COLORI_CLASSI_CDC, formato="intero"),
                           alt=f"Motivi di esclusione: il più frequente è «{motivi['motivo'].iloc[0]}»",
                           height=max(260, 46 * motivi["motivo"].nunique() + 80), key="cdc_grafico_motivi")
            tab_motivi = formati.tabella(
                motivi, {"accessi": "intero", "quota_classe": "percentuale", "quota_totale": "percentuale"},
                {"classe": "Classe", "motivo": "Motivo", "accessi": "Accessi", "quota_classe": "Quota nella classe",
                 "quota_totale": "Quota sul totale"})
            st.dataframe(tab_motivi, hide_index=True, alt="Accessi non compatibili e non classificabili per motivo",
                         column_config=_destra("Accessi", "Quota nella classe", "Quota sul totale"))

        st.markdown("**Peso di ogni criterio**")
        dettaglio = cdc.dettaglio_criteri(fact, definizione, par)
        tab_dettaglio = formati.tabella(
            dettaglio[["etichetta", "campo", "veri", "falsi", "non_valutabili", "ignorati", "compatibili_se_spento"]],
            {c: "intero" for c in ("veri", "falsi", "non_valutabili", "ignorati", "compatibili_se_spento")},
            {"etichetta": "Criterio", "campo": "Campo", "veri": "Veri", "falsi": "Falsi",
             "non_valutabili": "Non valutabili", "ignorati": "Non contati (dato assente)",
             "compatibili_se_spento": "Compatibili in più se spento"})
        st.dataframe(tab_dettaglio, hide_index=True, alt="Esito di ogni criterio e compatibili in più spegnendolo",
                     column_config=_destra("Veri", "Falsi", "Non valutabili", "Non contati (dato assente)",
                                           "Compatibili in più se spento"))
        st.caption("«Compatibili in più se spento» conta gli accessi che falliscono solo quel criterio: spegnendolo "
                   "diventerebbero compatibili. Aiuta a capire quanto pesa ogni scelta.")

# --- scenari -----------------------------------------------------------------------------------------------
quota_base_parametro = float(config.valore(par, "cdc.quota_base", 0.5))
st.session_state.setdefault("cdc_quota_presa", int(round(quota_base_parametro * 100)))
st.session_state["cdc_quota"] = st.session_state["cdc_quota_presa"] / 100     # letta da Rete e Code


def _usa_quota(percento: int) -> None:
    st.session_state["cdc_quota_presa"] = int(percento)


@st.fragment
def _sezione_scenari(fact: pd.DataFrame, par: dict) -> None:
    """Scenari di presa in carico e quota stimata dai dati (si aggiorna da sola quando cambia la quota)."""
    quota_pct = st.slider("Quota di presa in carico dei compatibili", 0, 100, step=5, format="%d%%",
                          key="cdc_quota_presa", persist_state="session",
                          help="Quota dei compatibili che si rivolgerebbe davvero alla CdC. È un'ipotesi: sotto "
                               "c'è una stima ricavata dai dati. Le pagine Rete e Code usano questa quota.")
    quota = quota_pct / 100
    st.session_state["cdc_quota"] = quota
    sc = cdc.scenari(fact, stato.unisci_parametri(par, {"cdc.quota_base": quota}))
    sc["scenario"] = sc["scenario"].str.replace(" (base)", " (scelta)", regex=False)
    scelto = sc[sc["base"]].iloc[0] if sc["base"].any() else sc.iloc[0]
    componenti.riga_kpi([
        ("Accessi presi in carico all'anno", formati.numero(scelto["annui"]),
         f"Con la quota scelta ({formati.percentuale(quota, 0)}) dei compatibili."),
        ("Riduzione degli accessi in PS", formati.percentuale(scelto["riduzione_accessi_ps"]),
         "Accessi presi in carico sul totale degli accessi."),
        ("Compatibili nel periodo", formati.numero(sc.attrs.get("compatibili")),
         "Base di calcolo degli scenari."),
    ])
    colori_barre = {s: (grafici.palette()[0] if b else grafici.COLORE_MANCANTE)
                    for s, b in zip(sc["scenario"], sc["base"], strict=True)}
    grafici.mostra(grafici.barre(sc.rename(columns={"annui": "Accessi all'anno"}), "scenario", "Accessi all'anno",
                                 colori=colori_barre, formato="intero", etichette=True),
                   alt=f"Accessi presi in carico all'anno per scenario: {formati.numero(scelto['annui'])} con la "
                       "quota scelta", height=320, key="cdc_grafico_scenari")
    tab_sc = formati.tabella(
        sc[["scenario", "quota", "quota_non_classificabili", "accessi_presi_in_carico", "annui",
            "riduzione_accessi_ps"]],
        {"quota": lambda x: formati.percentuale(x, 0), "quota_non_classificabili": lambda x: formati.percentuale(x, 0),
         "accessi_presi_in_carico": "intero", "annui": "intero", "riduzione_accessi_ps": "percentuale"},
        {"scenario": "Scenario", "quota": "Quota dei compatibili", "quota_non_classificabili":
         "Quota dei non classificabili", "accessi_presi_in_carico": "Accessi nel periodo",
         "annui": "Accessi all'anno", "riduzione_accessi_ps": "Riduzione accessi PS"})
    st.dataframe(tab_sc, hide_index=True, alt="Scenari di presa in carico da parte delle CdC",
                 column_config=_destra("Quota dei compatibili", "Quota dei non classificabili",
                                       "Accessi nel periodo", "Accessi all'anno", "Riduzione accessi PS"))
    q_ncl = config.valore(par, "cdc.quota_non_classificabili_scenario_ampio", 0.3)
    st.caption(f":material/info: **Ipotesi.** Quota di presa in carico scelta qui (il parametro predefinito è "
               f"{formati.percentuale(quota_base_parametro, 0)}, stato «ipotesi»). Lo scenario «Ampio» aggiunge il "
               f"{formati.percentuale(q_ncl, 0)} dei non classificabili. Valori all'anno = valori del periodo × 365 "
               f"/ {formati.numero(sc.attrs.get('giorni'))} giorni.")
    if sc.attrs.get("avviso"):
        st.warning(sc.attrs["avviso"], icon=":material/calendar_month:")

    st.markdown("**Quota stimata dai dati**")
    qd = cdc.quota_da_dati(fact, par)
    passi = pd.DataFrame(qd["passi"])
    col_passi, col_testo = st.columns([3, 2])
    with col_passi:
        grafici.mostra(grafici.imbuto(passi, "passo", "accessi", formato="intero"),
                       alt=f"Dai compatibili a quelli arrivati da soli in orario spoke: quota stimata "
                           f"{formati.percentuale(qd['quota_stimata'])}", height=260, key="cdc_grafico_quota_dati")
    with col_testo:
        st.metric("Quota stimata", formati.percentuale(qd["quota_stimata"]), border=True,
                  help="Compatibili arrivati per decisione propria, con mezzi propri, nell'orario spoke, diviso "
                       "tutti i compatibili.")
        arrotondata = qd["quota_arrotondata"]
        if not formati.mancante(arrotondata):
            pct = int(round(arrotondata * 100))
            st.button(f"Usa {pct}% come quota", icon=":material/input:", key="cdc_usa_quota",
                      on_click=_usa_quota, args=(pct,), disabled=pct == quota_pct,
                      help="Porta la quota stimata (arrotondata al 5%) nel cursore qui sopra.")
    st.caption(f"Si contano i compatibili arrivati **senza invio del medico** e **con mezzi propri**, nell'orario "
               f"della CdC spoke ({_testo_orario(qd['orario_spoke'])}, festivi esclusi). Sono le persone che "
               "con più probabilità andrebbero davvero alla CdC: è un'indicazione, non una previsione.")
    for nota in qd["note"]:
        st.caption(f":material/warning: {nota}")


if schede[2].open:
    with schede[2]:
        _sezione_scenari(fact, par)
        componenti.nota_metodo(
            "Uno scenario dice quanti accessi compatibili una CdC prenderebbe davvero in carico: **accessi presi in "
            "carico = quota × compatibili** (più, nello scenario ampio, una parte dei non classificabili). La "
            "riduzione degli accessi in PS è questo numero diviso il totale degli accessi.\n\n"
            "La **quota stimata dai dati** guarda chi è arrivato da solo (senza invio del medico e con mezzi propri) "
            "negli orari della CdC spoke: sono gli accessi più facili da spostare.")

# --- orari -------------------------------------------------------------------------------------------------
if schede[3].open:
    with schede[3]:
        orario_spoke = config.valore(par, "cdc.orario_spoke", {"giorni": [1, 2, 3, 4, 5, 6], "inizio": 8, "fine": 20})
        orario_hub = config.valore(par, "cdc.orario_hub", {"giorni": list(range(1, 8)), "inizio": 0, "fine": 24})
        per_orario = cdc.per_orario_cdc(fact, par)
        descrizione_fascia = {
            "Orario spoke": f"Arrivati quando sono aperte sia le CdC spoke sia le hub ({_testo_orario(orario_spoke)}, "
                            "festivi esclusi).",
            "Solo hub": f"Arrivati quando è aperta solo la CdC hub ({_testo_orario(orario_hub)}): notte, domenica e "
                        "festivi.",
            "Fuori orario CdC": "Arrivati quando nessuna CdC è aperta.",
            "Ora non disponibile": "Accessi senza ora di arrivo leggibile.",
        }
        componenti.riga_kpi([
            (r["fascia"], f"{formati.numero(r['accessi'])} ({formati.percentuale(r['quota'])})",
             descrizione_fascia.get(r["fascia"], "") + f" All'anno: {formati.numero(r['annui'])}.")
            for _, r in per_orario.iterrows()
        ])
        st.caption("Conta i soli accessi compatibili. Gli orari vengono dai parametri cdc.orario_spoke e "
                   "cdc.orario_hub (DM 77/2022: spoke almeno 12 ore per 6 giorni, hub 24 ore su 7).")

        matrice = cdc.per_orario_cdc(fact, par, matrice=True)
        matrice["Ora"] = [f"{int(o):02d}" for o in matrice["ora"]]
        matrice["Giorno"] = [formati.giorno_settimana(g) for g in matrice["giorno_settimana"]]
        giorni_ordine = [formati.giorno_settimana(g) for g in range(1, 8)]
        st.markdown("**Compatibili per giorno e ora di arrivo (media per giorno)**")
        picco = matrice.loc[matrice["accessi_medi"].idxmax()] if matrice["accessi_medi"].notna().any() else None
        grafici.mostra(grafici.heatmap(matrice, "Ora", "Giorno", "accessi_medi", formato="decimale",
                                       ordine_x=[f"{h:02d}" for h in range(24)], ordine_y=list(reversed(giorni_ordine)),
                                       nome_valore="Compatibili medi"),
                       alt="Compatibili medi per giorno della settimana e ora"
                           + (f": picco {picco['Giorno']} alle {picco['Ora']}" if picco is not None else ""),
                       height=340, key="cdc_grafico_matrice")
        st.caption(f"Le celle di {_testo_orario(orario_spoke)} sono nell'orario della CdC spoke; le altre sono "
                   "coperte solo dalla CdC hub. Media = arrivi in quella cella / numero di quei giorni nel periodo.")

# --- confronto tra preset -----------------------------------------------------------------------------------
if schede[4].open:
    with schede[4]:
        st.caption("Applica due preset agli stessi accessi e mostra quanti cambiano classe. Il calcolo parte solo con "
                   "il pulsante.")
        opzioni = [IN_USO, *nomi_preset]
        nomi_opzioni = {IN_USO: "Regole in uso", **etichette}
        altro = next((n for n in nomi_preset if n != definizione["nome"]), nomi_preset[0])
        with st.form(f"cdc_form_confronto_{v}", border=False):
            col_a, col_b = st.columns(2)
            preset_a = col_a.selectbox("Primo preset", opzioni, index=0, format_func=lambda n: nomi_opzioni.get(n, n),
                                       key=f"cdc_confronto_a_{v}")
            preset_b = col_b.selectbox("Secondo preset", opzioni, index=opzioni.index(altro),
                                       format_func=lambda n: nomi_opzioni.get(n, n), key=f"cdc_confronto_b_{v}")
            confronta = st.form_submit_button("Confronta", icon=":material/compare:", key=f"cdc_confronta_{v}")
        firma_confronto = (v, scelta["id"], repr(st.session_state.get("filtri")), preset_a, preset_b)
        if confronta:
            presets = [definizione if p == IN_USO else p for p in (preset_a, preset_b)]
            with st.spinner("Confronto i preset…"):
                esito = cdc.confronta_preset(fact, presets, par)
            st.session_state["cdc_confronto_preset"] = {"firma": firma_confronto, "esito": esito,
                                                        "nomi": [nomi_opzioni.get(p, p) for p in (preset_a, preset_b)]}
        salvato = st.session_state.get("cdc_confronto_preset")
        if salvato and salvato.get("firma") == firma_confronto:
            esito, (nome_a, nome_b) = salvato["esito"], salvato["nomi"]
            riep = esito["riepilogo"]
            st.metric("Stessa classe con i due preset", formati.percentuale(esito["concordanza"]), border=True,
                      width="content", help="Quota degli accessi che restano nella stessa classe.")
            lunga = pd.DataFrame([
                {"Classe": cl, "Preset": nome, "Accessi": int(r[col])}
                for nome, (_, r) in zip((nome_a, nome_b), riep.iterrows(), strict=True)
                for cl, col in (("Compatibile", "compatibili"), ("Non classificabile", "non_classificabili"),
                                ("Non compatibile", "non_compatibili"))
            ])
            if nome_a == nome_b:
                lunga["Preset"] = lunga["Preset"] + [" (1)"] * 3 + [" (2)"] * 3
            grafici.mostra(grafici.barre(lunga, "Classe", "Accessi", serie="Preset", formato="intero"),
                           alt=f"Accessi per classe con i due preset: compatibili "
                               f"{formati.numero(riep['compatibili'].iloc[0])} contro "
                               f"{formati.numero(riep['compatibili'].iloc[1])}",
                           height=320, key="cdc_grafico_confronto")
            tab_riep = pd.DataFrame({
                "Preset": [nome_a, nome_b],
                "Compatibili": [f"{formati.numero(r['compatibili'])} ({formati.percentuale(r['quota_compatibili'])})"
                                for _, r in riep.iterrows()],
                "Non classificabili": [f"{formati.numero(r['non_classificabili'])} "
                                       f"({formati.percentuale(r['quota_non_classificabili'])})"
                                       for _, r in riep.iterrows()],
                "Non compatibili": [f"{formati.numero(r['non_compatibili'])} "
                                    f"({formati.percentuale(r['quota_non_compatibili'])})" for _, r in riep.iterrows()],
                "Criteri saltati": [str(x) if x else "nessuno" for x in riep["criteri_saltati"].fillna("")],
            })
            st.dataframe(tab_riep, hide_index=True, alt="Accessi per classe con ciascun preset",
                         column_config=_destra("Compatibili", "Non classificabili", "Non compatibili"))
            incrocio = esito["incrocio"]
            if incrocio is not None:
                st.markdown(f"**Come cambiano le classi** (righe: {nome_a}; colonne: {nome_b})")
                tab_inc = incrocio.copy()
                tab_inc.index = [str(i) for i in tab_inc.index]
                tab_inc = tab_inc.map(formati.numero).reset_index(names="Classe con il primo preset")
                st.dataframe(tab_inc, hide_index=True, alt="Tabella incrociata delle classi tra i due preset",
                             column_config=_destra(*[c for c in tab_inc.columns if c != "Classe con il primo preset"]))
        else:
            st.info("Scegli due preset e premi «Confronta».", icon=":material/compare:")
