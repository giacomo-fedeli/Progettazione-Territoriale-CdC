"""Attese e permanenza: tempi per triage e struttura, attese massime 2019, soglie di permanenza, presenze orarie.

Solo dati aggregati calcolati con `ptcdc.kpi` sulla fact filtrata. Senza orario di presa in carico mancano le
attese; senza orario di dimissione mancano permanenza e presenze (lo spiega `componenti.richiede_moduli`).
"""
from __future__ import annotations

import html
from typing import Any

import pandas as pd
import streamlit as st

from app_lib import componenti, filtri, formati, grafici, stato
from ptcdc import codes, config, kpi

ATTESA = "Attesa"
PERMANENZA = "Permanenza"
MEDIA = "Media"
P90 = "90° percentile"
GRIGIO = "#64748B"
TRASPARENZA_P90 = 0.45


def _con_articolo(q: float, maiuscola: bool = False) -> str:
    """Quota con l'articolo giusto: "il 72,1%", "l'81,4%", "l'11,0%", "lo 0,4%"."""
    testo = formati.percentuale(q)
    intero = testo.split(",")[0].rstrip("%")
    articolo = "l'" if intero in ("1", "11") or intero.startswith("8") else "lo " if intero == "0" else "il "
    return (articolo.capitalize() if maiuscola else articolo) + testo


def _scheda(titolo: str, sottotitolo: str) -> None:
    """Titolo (una frase che dice cosa mostra il grafico) e riga di spiegazione."""
    st.subheader(titolo, anchor=False)
    st.caption(sottotitolo)


def _barre_mediana_p90(categorie: list[str], mediane: list[float], p90: list[float], colori: list[str],
                       in_ore: bool) -> dict:
    """Barre affiancate mediana / P90 per categoria (P90 più chiaro), tooltip in minuti all'italiana.

    I valori sono in minuti; con `in_ore=True` l'asse mostra le ore (permanenze lunghe).
    """
    def voce(v: Any, colore: str, nome: str, categoria: str, opacita: float) -> dict:
        valore = None if formati.mancante(v) else round(float(v) / (60 if in_ore else 1), 2)
        return {"value": valore, "itemStyle": {"color": colore, "opacity": opacita},
                "tooltip": {"formatter": f"{html.escape(categoria)}<br/>{nome}: <b>{formati.minuti(v)}</b>"}}

    return {
        "legend": {"top": 0, "data": ["Mediana", P90]},
        "tooltip": {"trigger": "item"},
        "xAxis": {"type": "category", "data": categorie, "axisLabel": {"interval": 0, "width": 120,
                                                                         "overflow": "truncate"}},
        "yAxis": {"type": "value", "name": "ore" if in_ore else "minuti"},
        "series": [
            {"type": "bar", "name": "Mediana", "itemStyle": {"color": GRIGIO},
             "data": [voce(v, c, "Mediana", k, 1.0) for v, c, k in zip(mediane, colori, categorie, strict=True)]},
            {"type": "bar", "name": P90, "itemStyle": {"color": GRIGIO, "opacity": TRASPARENZA_P90},
             "data": [voce(v, c, P90, k, TRASPARENZA_P90) for v, c, k in zip(p90, colori, categorie, strict=True)]},
        ],
    }


def _colore_testo() -> str:
    """Colore ben visibile sullo sfondo del tema (per il segno dell'obiettivo)."""
    try:
        scuro = getattr(st.context.theme, "type", None) == "dark"
    except Exception:  # fuori da una sessione del browser (test)
        scuro = False
    return "#E2E8F0" if scuro else "#0F172A"


def _colori_livello(variante: str | None) -> dict[int, str]:
    """Colore per livello 1-5: prima la variante dei dati, poi la scala a cinque livelli."""
    out: dict[int, str] = {}
    for v in (variante, "numerico_5"):
        try:
            tab = codes.tabella_codifica("triage", v)
        except (KeyError, ValueError):
            continue
        for liv, colore in zip(tab["livello"].tolist(), tab["colore"].astype(str).tolist(), strict=True):
            if not formati.mancante(liv):
                out.setdefault(int(liv), colore)
    return out


componenti.titolo("Attese e permanenza", "Quanto si aspetta e quanto si resta in Pronto Soccorso, per triage e "
                  "struttura, e quanti pazienti sono presenti ora per ora.", icona=":material/hourglass_bottom:")

ris = stato.risultato()
if ris is None:
    componenti.stato_vuoto(chiave="attese_vuoto")
    st.stop()

fact = filtri.fact_filtrata(ris)
st.caption(f":material/filter_alt: {filtri.descrizione(ris)}")
if fact.empty:
    st.warning("Nessun accesso con i filtri scelti. Allarga il periodo o togli la scelta delle strutture nella "
               "barra laterale.", icon=":material/filter_alt_off:")
    st.stop()

# Avvisi sulle analisi che mancano (una volta sola, in alto), poi le sezioni disponibili
componenti.richiede_moduli(ris, ["attese", "permanenza", "presenze", "triage"])
stati = ris.meta.get("moduli") or {}
ok_attese = stati.get("attese") != "non disponibile" and fact["attesa_min"].notna().any()
ok_permanenza = stati.get("permanenza") != "non disponibile" and fact["permanenza_min"].notna().any()
ok_presenze = stati.get("presenze") != "non disponibile" and fact["dt_dimissione"].notna().any()
ok_triage = stati.get("triage") != "non disponibile" and fact["triage_ingresso_livello"].notna().any()
if not (ok_attese or ok_permanenza):
    st.info("Senza gli orari di presa in carico e di dimissione questa pagina non ha dati da mostrare. Le altre "
            "analisi restano disponibili.", icon=":material/info:")
    st.stop()

par = ris.parametri
variante = ris.meta.get("triage_sistema")
p = kpi.panoramica(fact, par)
conformita = kpi.conformita_triage(fact, par) if ok_attese and ok_triage else pd.DataFrame()
presenze = kpi.presenze_medie(fact) if ok_presenze else pd.DataFrame()

# --- indicatori -----------------------------------------------------------------------------------
manca = "Dato non presente nella tabella."
valutati = float(conformita["accessi_valutati"].sum()) if not conformita.empty else 0.0
quota_entro = float(conformita["entro"].sum()) / valutati if valutati else float("nan")
presenti_medi = float(presenze["presenti_medi"].mean()) if not presenze.empty else float("nan")
componenti.riga_kpi([
    ("Attesa mediana", formati.minuti(p["attesa_mediana"]),
     manca if not ok_attese else "Dall'arrivo alla presa in carico: metà dei pazienti aspetta meno di così."),
    ("Attesa P90", formati.minuti(p["attesa_p90"]),
     manca if not ok_attese else "90° percentile: solo un paziente su dieci aspetta più di così."),
    ("Permanenza mediana", formati.minuti(p["permanenza_mediana"]),
     manca if not ok_permanenza else "Dall'arrivo alla dimissione: metà dei pazienti resta meno di così."),
    ("Permanenza P90", formati.minuti(p["permanenza_p90"]),
     manca if not ok_permanenza else "90° percentile: solo un paziente su dieci resta più di così."),
    ("Entro l'attesa massima", formati.percentuale(quota_entro),
     manca if formati.mancante(quota_entro) else
     "Quota di pazienti presi in carico entro l'attesa massima del proprio livello di triage (linee nazionali 2019)."),
    ("Presenti in media", formati.numero(presenti_medi, 1),
     manca if formati.mancante(presenti_medi) else "Pazienti presenti in PS in media, a ogni ora del periodo."),
])

# --- tempi per triage e per struttura -------------------------------------------------------------
with st.container(border=True):
    possibili = [t for t, ok in ((ATTESA, ok_attese), (PERMANENZA, ok_permanenza)) if ok]
    tempo = st.segmented_control("Tempo", possibili, default=possibili[0], required=True, key="attese_tempo",
                                 persist_state="session",
                                 help="Attesa: dall'arrivo alla presa in carico. Permanenza: dall'arrivo alla "
                                      "dimissione.")
    prefisso = "attesa" if tempo == ATTESA else "permanenza"
    in_ore = tempo == PERMANENZA
    verbo = "si aspetta" if tempo == ATTESA else "si resta in PS"
    sinistra, destra = st.columns(2)

    with sinistra:
        if not ok_triage:
            st.info("Senza il codice di triage non si possono dividere i tempi per codice.", icon=":material/info:")
        else:
            triage = kpi.per_triage(fact)
            triage = triage[triage[f"{prefisso}_mediana"].notna()]
            etichette = grafici.etichette_triage(variante)
            colori_tri = grafici.colori_triage(variante)
            triage["Triage"] = ["Non indicato" if formati.mancante(c) else etichette.get(str(c), str(c))
                                for c in triage["codice"]]
            colori = [grafici.COLORE_MANCANTE if formati.mancante(c) else colori_tri.get(str(c), grafici.COLORE_MANCANTE)
                      for c in triage["codice"]]
            rilevanti = triage[(triage["quota"] >= 0.01) & triage["codice"].notna()]
            if rilevanti.empty:
                rilevanti = triage
            top = rilevanti.loc[rilevanti[f"{prefisso}_mediana"].idxmax()]
            titolo = (f"In codice {top['Triage'].lower()} {verbo} di più: mediana "
                      f"{formati.minuti(top[f'{prefisso}_mediana'])}, uno su dieci oltre "
                      f"{formati.minuti(top[f'{prefisso}_p90'])}")
            _scheda(titolo, f"{tempo} per codice di triage all'ingresso: mediana (colore pieno) e 90° percentile "
                            "(colore chiaro).")
            opzioni = _barre_mediana_p90(triage["Triage"].tolist(), triage[f"{prefisso}_mediana"].tolist(),
                                         triage[f"{prefisso}_p90"].tolist(), colori, in_ore)
            grafici.mostra(opzioni, alt=f"{tempo} mediana e 90° percentile per codice di triage. {titolo}.")

    with destra:
        strutture = kpi.per_struttura(fact)
        strutture = strutture[strutture[f"{prefisso}_mediana"].notna()]
        nomi = filtri.nomi_strutture(ris)
        strutture["Struttura"] = ["Non indicata" if formati.mancante(c) else nomi.get(str(c), str(c))
                                  for c in strutture["codice_struttura"]]
        ordinate = strutture.sort_values(f"{prefisso}_mediana", ascending=False)
        top = ordinate.iloc[0]
        if len(ordinate) == 1:
            titolo = (f"{top['Struttura']}: mediana {formati.minuti(top[f'{prefisso}_mediana'])}, uno su dieci "
                      f"oltre {formati.minuti(top[f'{prefisso}_p90'])}")
        else:
            ultima = ordinate.iloc[-1]
            titolo = (f"In {top['Struttura']} si {'aspetta' if tempo == ATTESA else 'resta'} di più: mediana "
                      f"{formati.minuti(top[f'{prefisso}_mediana'])} contro "
                      f"{formati.minuti(ultima[f'{prefisso}_mediana'])} in {ultima['Struttura']}")
        _scheda(titolo, f"{tempo} per struttura: mediana (colore pieno) e 90° percentile (colore chiaro).")
        colore = grafici.palette("categorica")[0]
        opzioni = _barre_mediana_p90(strutture["Struttura"].tolist(), strutture[f"{prefisso}_mediana"].tolist(),
                                     strutture[f"{prefisso}_p90"].tolist(), [colore] * len(strutture), in_ore)
        grafici.mostra(opzioni, alt=f"{tempo} mediana e 90° percentile per struttura. {titolo}.")

# --- attese massime e soglie di permanenza --------------------------------------------------------
sinistra, destra = st.columns(2)
with sinistra, st.container(border=True, height="stretch"):
    valide = conformita[conformita["accessi_valutati"] > 0] if not conformita.empty else conformita
    if valide.empty:
        st.subheader("Attese entro i tempi massimi", anchor=False)
        st.info("Servono il codice di triage e l'orario di presa in carico.", icon=":material/info:")
    else:
        descrizioni = codes.tabella_codifica("triage", "numerico_5").set_index("livello")["descrizione"]
        colori_liv = _colori_livello(variante)
        categorie, barre, obiettivi = [], [], []
        for r in valide.itertuples(index=False):
            massimo = "subito" if r.attesa_massima <= 0 else f"entro {formati.minuti(r.attesa_massima)}"
            categoria = f"{r.livello} · {massimo}"
            categorie.append(categoria)
            testo = (f"Livello {r.livello} ({html.escape(str(descrizioni.get(r.livello, '')).lower())}): "
                     f"<b>{formati.percentuale(r.quota_entro)}</b> {massimo}<br/>"
                     f"Obiettivo {formati.percentuale(r.obiettivo, 0)} · "
                     f"{formati.numero(r.entro)} su {formati.numero(r.accessi_valutati)} accessi")
            barre.append({"value": round(float(r.quota_entro) * 100, 2),
                          "itemStyle": {"color": colori_liv.get(int(r.livello), GRIGIO)},
                          "label": {"show": True, "position": "top",
                                    "formatter": formati.percentuale(r.quota_entro, 0)},
                          "tooltip": {"formatter": testo}})
            obiettivi.append({"value": None if formati.mancante(r.obiettivo) else round(float(r.obiettivo) * 100, 2),
                              "tooltip": {"formatter": f"Obiettivo livello {r.livello}: "
                                                       f"<b>{formati.percentuale(r.obiettivo, 0)}</b>"}})
        esito = valide.set_index("livello")["raggiunto"]
        raggiunti = [str(liv) for liv, ok in esito.items() if not formati.mancante(ok) and bool(ok)]
        mancati = [str(liv) for liv, ok in esito.items() if not formati.mancante(ok) and not bool(ok)]
        if not mancati:
            titolo = "Tutti i livelli di triage rispettano l'obiettivo di attesa"
        elif not raggiunti:
            titolo = "Nessun livello di triage raggiunge l'obiettivo di attesa"
        else:
            titolo = (f"Obiettivo raggiunto per {'il livello' if len(raggiunti) == 1 else 'i livelli'} "
                      f"{formati.elenco(raggiunti)}, mancato per {formati.elenco(mancati)}")
        _scheda(titolo, "Quota di pazienti presi in carico entro l'attesa massima del livello (linee nazionali "
                        "sul triage del 2019). Il trattino scuro è l'obiettivo.")
        opzioni = {
            "legend": {"top": 0, "data": ["Entro l'attesa massima", "Obiettivo"]},
            "tooltip": {"trigger": "item"},
            "xAxis": {"type": "category", "data": categorie, "name": "Livello", "nameLocation": "middle",
                      "nameGap": 28},
            "yAxis": {"type": "value", "min": 0, "max": 100, "axisLabel": {"formatter": "{value}%"}},
            "series": [
                {"type": "bar", "name": "Entro l'attesa massima", "itemStyle": {"color": GRIGIO}, "data": barre,
                 "barMaxWidth": 56},
                {"type": "scatter", "name": "Obiettivo", "symbol": "rect", "symbolSize": [44, 4], "z": 5,
                 "itemStyle": {"color": _colore_testo()}, "data": obiettivi},
            ],
        }
        grafici.mostra(opzioni, alt=f"Quota di pazienti entro l'attesa massima per livello di triage, con "
                                    f"l'obiettivo. {titolo}.")
        if str(variante or "").startswith("colori"):
            st.caption(":material/info: I codici a colori sono stati convertiti in livelli (per esempio verde = 4): "
                       "il confronto con gli obiettivi a cinque livelli è indicativo.")

with destra, st.container(border=True, height="stretch"):
    if not ok_permanenza:
        st.subheader("Permanenze lunghe", anchor=False)
        st.info("Serve l'orario di dimissione.", icon=":material/info:")
    else:
        soglie = [float(h) for h in config.valore(par, "tempi.soglie_permanenza_ore", [4, 6, 8, 24])]
        righe = [{"Soglia": f"Oltre {formati.numero_auto(h)} ore",
                  "Quota": p.get(f"quota_permanenza_oltre_{h:g}h", float("nan")) * 100} for h in soglie]
        tab = pd.DataFrame(righe)
        prima, ultima = soglie[0], soglie[-1]
        titolo = (f"{_con_articolo(tab['Quota'].iloc[0] / 100, True)} dei pazienti resta in PS più di "
                  f"{formati.numero_auto(prima)} ore")
        if len(soglie) > 1:
            titolo += f", {_con_articolo(tab['Quota'].iloc[-1] / 100)} più di {formati.numero_auto(ultima)}"
        _scheda(titolo, "Quota di accessi con permanenza oltre ciascuna soglia, sugli accessi con dimissione.")
        opzioni = grafici.barre(tab, "Soglia", "Quota", etichette=True,
                                formato=lambda v: formati.percentuale(v, gia_percento=True),
                                colori=[grafici.palette("categorica")[3]])
        opzioni["yAxis"]["axisLabel"] = {"formatter": "{value}%"}
        grafici.mostra(opzioni, alt=f"Quota di accessi oltre le soglie di permanenza. {titolo}.")
        senza = p.get("accessi_senza_dimissione")
        if not formati.mancante(senza) and senza:
            st.caption(f":material/info: {formati.numero(senza)} accessi senza orario di dimissione non entrano "
                       "nel calcolo.")

# --- presenze orarie ------------------------------------------------------------------------------
with st.container(border=True):
    if presenze.empty:
        st.subheader("Presenze orarie in PS", anchor=False)
        st.info("Per contare i presenti ora per ora servono gli orari di arrivo e di dimissione.",
                icon=":material/info:")
    else:
        valore = st.segmented_control("Valore", [MEDIA, P90], default=MEDIA, required=True, key="attese_presenze",
                                      persist_state="session",
                                      help="Media: il giorno tipico. 90° percentile: un giorno affollato, superato "
                                           "solo un giorno su dieci.")
        colonna = "presenti_medi" if valore == MEDIA else "presenti_p90"
        presenze["Giorno"] = [formati.giorno_settimana(g) for g in presenze["giorno_settimana"]]
        presenze["Ora"] = [f"{h:02d}" for h in presenze["ora"]]
        picco = presenze.loc[presenze["presenti_medi"].idxmax()]
        calmo = presenze.loc[presenze["presenti_medi"].idxmin()]
        titolo = (f"Il momento più affollato è il {formati.giorno_settimana(picco['giorno_settimana'], lungo=True)} "
                  f"alle {int(picco['ora'])}: in media {formati.numero(picco['presenti_medi'], 0)} presenti, "
                  f"{formati.numero(picco['presenti_p90'], 0)} nei giorni pieni")
        _scheda(titolo, f"Pazienti presenti in PS a ogni ora piena ({'media' if valore == MEDIA else '90° percentile'}"
                        f" sui giorni del periodo). Il momento più tranquillo è il "
                        f"{formati.giorno_settimana(calmo['giorno_settimana'], lungo=True)} alle {int(calmo['ora'])}.")
        opzioni = grafici.heatmap(presenze, "Ora", "Giorno", colonna, formato="decimale",
                                  ordine_x=[f"{h:02d}" for h in range(24)], ordine_y=list(reversed(formati.GIORNI)),
                                  nome_valore=f"Presenti ({valore.lower()})")
        opzioni["xAxis"].update({"name": "Ora", "nameLocation": "middle", "nameGap": 28})
        grafici.mostra(opzioni, alt=f"Mappa di calore dei pazienti presenti per ora e giorno ({valore.lower()}). "
                                    f"{titolo}.", height=340)
        componenti.nota_metodo(
            "- A ogni ora piena (per esempio alle 10:00) si contano i pazienti **arrivati e non ancora dimessi** in "
            "quell'istante.\n"
            "- Poi si calcola, per ogni giorno della settimana e ora, la **media** su tutti i giorni di quel tipo "
            "nel periodo (per esempio tutti i lunedì) e il **90° percentile**, cioè il valore superato solo in un "
            "giorno su dieci: utile per dimensionare spazi e personale.\n"
            "- Gli accessi senza orario di dimissione o con orari in ordine sbagliato non sono contati: i presenti "
            "sono un po' sottostimati.\n"
            "- Le prime ore del periodo sono sottostimate, perché mancano i pazienti arrivati prima dell'inizio "
            "dei dati.",
            titolo="Come si contano i presenti",
        )
