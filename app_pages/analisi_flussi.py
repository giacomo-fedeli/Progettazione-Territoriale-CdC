"""Flussi: quando arrivano i pazienti, che percorso fanno, chi sono e chi li invia; tabella per struttura.

Solo dati aggregati (conteggi e quote) calcolati con `ptcdc.kpi` sulla fact filtrata.
"""
from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from app_lib import componenti, filtri, formati, grafici, stato
from ptcdc import kpi

ARRIVO_ESITO = "Arrivo → esito"
TRIAGE_ESITO = "Triage → esito"
NON_INDICATO = "Non indicato"
ORDINE_AREE = ["Italia", "UE", "Europa extra UE", "Extra Europa", "Non decodificato", NON_INDICATO]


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


def _conta_e_quota(totale: float):
    """Formato "12.345 (27,1%)" per tooltip ed etichette."""
    return lambda v: f"{formati.numero(v)} ({formati.percentuale(v / totale if totale else None)})"


def _conteggi(valori: pd.Series, etichette: dict[str, str] | None = None) -> pd.DataFrame:
    """Accessi per valore (etichetta se c'è), vuoti come "Non indicato", dal più frequente."""
    testo = valori.astype("string")
    if etichette:
        testo = testo.map(lambda c: etichette.get(str(c), str(c)) if not formati.mancante(c) else c)
    conta = testo.fillna(NON_INDICATO).value_counts(dropna=False)
    return pd.DataFrame({"Voce": conta.index.astype(str), "Accessi": conta.to_numpy(dtype="int64")})


def _ritocca_sankey(opzioni: dict, totali_sorgente: dict[str, float], colori: dict[str, str] | None = None,
                    ordina: bool = False) -> dict:
    """Tooltip dei collegamenti all'italiana ("Autonomo → Domicilio: 61.234, 87% di Autonomo") e colori dei nodi."""
    serie = opzioni["series"][0]
    for link in serie["links"]:
        sorgente, destinazione = str(link["source"]), str(link["target"]).rstrip("​")
        quota = link["value"] / totali_sorgente[sorgente] if totali_sorgente.get(sorgente) else None
        link["tooltip"] = {"formatter": f"{html.escape(sorgente)} → {html.escape(destinazione)}<br/>"
                                        f"<b>{formati.numero(link['value'])}</b> accessi "
                                        f"({formati.percentuale(quota)} di {html.escape(sorgente)})"}
    if colori:
        for nodo in serie["data"]:
            colore = colori.get(str(nodo["name"]))
            if colore:
                nodo["itemStyle"] = {"color": colore}
    if ordina:
        serie["layoutIterations"] = 0      # nodi nell'ordine dato (es. triage dal rosso al bianco)
    return opzioni


componenti.titolo("Flussi", "Quando arrivano i pazienti, che percorso fanno, chi sono e chi li invia.",
                  icona=":material/alt_route:")

ris = stato.risultato()
if ris is None:
    componenti.stato_vuoto(chiave="flussi_vuoto")
    st.stop()

fact = filtri.fact_filtrata(ris)
st.caption(f":material/filter_alt: {filtri.descrizione(ris)}")
if fact.empty:
    st.warning("Nessun accesso con i filtri scelti. Allarga il periodo o togli la scelta delle strutture nella "
               "barra laterale.", icon=":material/filter_alt_off:")
    st.stop()

variante = ris.meta.get("triage_sistema")
moduli = ris.meta.get("moduli") or {}

# --- arrivi per ora e giorno ----------------------------------------------------------------------
with st.container(border=True):
    matrice = kpi.matrice_ora_giorno(fact)
    if matrice.empty or not matrice["accessi"].sum():
        st.info("Nessun orario di arrivo leggibile nel periodo scelto.", icon=":material/info:")
    else:
        matrice["Giorno"] = [formati.giorno_settimana(g) for g in matrice["giorno_settimana"]]
        matrice["Ora"] = [f"{h:02d}" for h in matrice["ora"]]
        picco = matrice.loc[matrice["accessi_medi"].idxmax()]
        calmo = matrice.loc[matrice["accessi_medi"].idxmin()]
        titolo = (f"Il picco di arrivi è il {formati.giorno_settimana(picco['giorno_settimana'], lungo=True)} "
                  f"tra le {int(picco['ora'])} e le {int(picco['ora']) + 1}: in media "
                  f"{formati.numero(picco['accessi_medi'], 1)} arrivi")
        _scheda(titolo, f"Arrivi medi per ora e giorno della settimana. Il momento più calmo è il "
                        f"{formati.giorno_settimana(calmo['giorno_settimana'], lungo=True)} alle "
                        f"{int(calmo['ora'])} ({formati.numero(calmo['accessi_medi'], 1)} arrivi in media).")
        opzioni = grafici.heatmap(matrice, "Ora", "Giorno", "accessi_medi", formato="decimale",
                                  ordine_x=[f"{h:02d}" for h in range(24)], ordine_y=list(reversed(formati.GIORNI)),
                                  nome_valore="Arrivi medi")
        opzioni["xAxis"].update({"name": "Ora di arrivo", "nameLocation": "middle", "nameGap": 28})
        grafici.mostra(opzioni, alt=f"Mappa di calore degli arrivi medi per ora e giorno. {titolo}.", height=340)

# --- percorsi: sankey -----------------------------------------------------------------------------
with st.container(border=True):
    if componenti.richiede_moduli(ris, ["esiti"]):
        possibili = []
        if fact["modalita_arrivo_gruppo"].notna().any():
            possibili.append(ARRIVO_ESITO)
        if moduli.get("triage") != "non disponibile" and fact["triage_ingresso"].notna().any():
            possibili.append(TRIAGE_ESITO)
        if not possibili:
            st.info("Per i percorsi servono la modalità di arrivo o il triage: la tabella non li ha.",
                    icon=":material/info:")
        else:
            scelta = st.segmented_control("Percorso", possibili, default=possibili[0], required=True,
                                          key="flussi_percorso", persist_state="session",
                                          help="Da dove parte il flusso: modalità di arrivo o codice di triage.")
            if scelta == TRIAGE_ESITO:
                etichette = grafici.etichette_triage(variante)
                codici = fact["triage_ingresso"].astype("string")
                base = pd.DataFrame({"triage": codici.map(etichette).fillna(codici),
                                     "esito_gruppo": fact["esito_gruppo"]})
                flussi = kpi.flussi(base, da="triage", a="esito_gruppo", mancante=NON_INDICATO)
                ordine_triage = {e: i for i, e in enumerate(etichette.values())}
                totali_dest = flussi.groupby("destinazione")["accessi"].sum()
                flussi = (flussi.assign(_o1=flussi["sorgente"].map(ordine_triage).fillna(99),
                                        _o2=-flussi["destinazione"].map(totali_dest))
                          .sort_values(["_o1", "_o2"], kind="mergesort").drop(columns=["_o1", "_o2"]))
                colori = grafici.colori_triage(variante, per="etichetta")
                partenza = "codici"
            else:
                flussi = kpi.flussi(fact, mancante=NON_INDICATO)
                colori = None
                partenza = "arrivi"
            totali = flussi.groupby("sorgente")["accessi"].sum()
            totale = float(totali.sum())
            ricoveri = flussi[flussi["destinazione"] == kpi.GRUPPO_RICOVERO].set_index("sorgente")["accessi"]
            quota_ric = (ricoveri / totali.reindex(ricoveri.index)).dropna()
            quota_ric = quota_ric[totali.reindex(quota_ric.index) >= 0.01 * totale]
            if scelta == TRIAGE_ESITO and len(quota_ric) >= 2:
                alto, basso = quota_ric.idxmax(), quota_ric.idxmin()
                titolo = (f"Viene ricoverato {_con_articolo(quota_ric[alto])} degli accessi in codice {alto.lower()}, "
                          f"contro {_con_articolo(quota_ric[basso])} di quelli in codice {basso.lower()}")
            else:
                top = totali.idxmax()
                titolo = f"{_con_articolo(totali[top] / totale, True)} degli accessi arriva con modalità «{top}»"
                if len(quota_ric) >= 1:
                    alto = quota_ric.idxmax()
                    titolo += f"; i ricoveri sono più frequenti per «{alto}» ({formati.percentuale(quota_ric[alto])})"
            _scheda(titolo, f"Quanti {partenza} finiscono in ciascun gruppo di esito. Passa sopra un flusso per "
                            "vedere numero e quota.")
            opzioni = grafici.sankey(flussi, formato="intero")
            opzioni = _ritocca_sankey(opzioni, totali.to_dict(), colori, ordina=scelta == TRIAGE_ESITO)
            grafici.mostra(opzioni, alt=f"Diagramma dei flussi {scelta.lower()}. {titolo}.", height=440)

# --- chi sono: età e sesso, cittadinanza ----------------------------------------------------------
sinistra, destra = st.columns(2)
with sinistra, st.container(border=True, height="stretch"):
    if componenti.richiede_moduli(ris, ["demografia"]):
        piramide = kpi.piramide(fact)
        if not piramide.empty:
            totale = float(piramide["accessi"].sum())
            donne = float(piramide.loc[piramide["sesso"] == "F", "accessi"].sum())
            fasce = piramide.groupby("fascia_eta", sort=False)["accessi"].sum()
            top = fasce.idxmax()
            titolo = (f"Le donne sono {_con_articolo(donne / totale)} degli accessi; la fascia più numerosa è "
                      f"{top} anni ({formati.percentuale(fasce[top] / totale)})")
            _scheda(titolo, "Accessi per fascia d'età e sesso: maschi a sinistra, femmine a destra.")
            grafici.mostra(grafici.piramide(piramide, formato="intero"),
                           alt=f"Piramide degli accessi per età e sesso. {titolo}.", height=380)
        elif fact["fascia_eta"].notna().any():
            fasce = _conteggi(fact["fascia_eta"]).rename(columns={"Voce": "Fascia"})
            fasce = fasce[fasce["Fascia"] != NON_INDICATO]
            fasce = fasce.sort_values("Fascia", key=lambda s: s.str.extract(r"(\d+)")[0].astype(float))
            totale = float(fasce["Accessi"].sum())
            top = fasce.loc[fasce["Accessi"].idxmax()]
            titolo = (f"La fascia più numerosa è {top['Fascia']} anni: {_con_articolo(top['Accessi'] / totale)} "
                      "degli accessi")
            _scheda(titolo, "Accessi per fascia d'età (il sesso non è disponibile).")
            grafici.mostra(grafici.barre(fasce, "Fascia", "Accessi", formato=_conta_e_quota(totale)),
                           alt=f"Accessi per fascia d'età. {titolo}.")
        else:
            st.info("Nessuna età leggibile negli accessi del periodo scelto.", icon=":material/info:")

with destra, st.container(border=True, height="stretch"):
    if not fact["cittadinanza_area"].notna().any():
        st.subheader("Cittadinanza", anchor=False)
        st.info("La tabella non ha la cittadinanza dei pazienti.", icon=":material/info:")
    else:
        aree = _conteggi(fact["cittadinanza_area"]).rename(columns={"Voce": "Area"})
        aree["_o"] = [ORDINE_AREE.index(a) if a in ORDINE_AREE else 50 for a in aree["Area"]]
        aree = aree.sort_values(["_o", "Accessi"], ascending=[True, False]).drop(columns="_o")
        totale = float(aree["Accessi"].sum())
        quote = (aree.set_index("Area")["Accessi"] / totale).to_dict()
        if "Italia" in quote:
            titolo = f"{_con_articolo(quote['Italia'], True)} degli accessi riguarda cittadini italiani"
            stranieri = {a: q for a, q in quote.items() if a not in ("Italia", NON_INDICATO, "Non decodificato")}
            if stranieri:
                prima = max(stranieri, key=stranieri.get)
                titolo += f"; tra gli stranieri prevale l'area «{prima}» ({formati.percentuale(stranieri[prima])})"
        else:
            prima = aree.iloc[0]["Area"]
            titolo = f"{_con_articolo(quote[prima], True)} degli accessi viene dall'area «{prima}»"
        _scheda(titolo, "Accessi per area di cittadinanza.")
        grafici.mostra(grafici.barre(aree, "Area", "Accessi", orizzontale=True, etichette=True,
                                     formato=_conta_e_quota(totale)),
                       alt=f"Accessi per area di cittadinanza. {titolo}.", height=300)

# --- chi li invia ---------------------------------------------------------------------------------
with st.container(border=True):
    if not fact["responsabile_invio"].notna().any():
        st.subheader("Responsabile dell'invio", anchor=False)
        st.info("La tabella non ha il responsabile dell'invio.", icon=":material/info:")
    else:
        dim = ris.dimensioni.get("dim_responsabile_invio")
        etichette = ({} if dim is None or dim.empty else
                     dict(zip(dim["codice"].astype(str), dim["etichetta"].astype(str), strict=True)))
        invii = _conteggi(fact["responsabile_invio"], etichette).rename(columns={"Voce": "Inviato da"})
        totale = float(invii["Accessi"].sum())
        top = invii.iloc[0]
        titolo = f"{_con_articolo(top['Accessi'] / totale, True)} degli accessi arriva per «{top['Inviato da']}»"
        if len(invii) > 1:
            secondo = invii.iloc[1]
            titolo += (f"; segue «{secondo['Inviato da']}» con "
                       f"{_con_articolo(secondo['Accessi'] / totale)}")
        _scheda(titolo, "Chi ha mandato il paziente in Pronto Soccorso (responsabile dell'invio).")
        grafici.mostra(grafici.barre(invii, "Inviato da", "Accessi", orizzontale=True, etichette=True,
                                     formato=_conta_e_quota(totale)),
                       alt=f"Accessi per responsabile dell'invio. {titolo}.", height=max(240, 34 * len(invii) + 60))

# --- per struttura --------------------------------------------------------------------------------
with st.container(border=True):
    tab = kpi.per_struttura(fact)
    nomi = filtri.nomi_strutture(ris)
    tab["Struttura"] = [NON_INDICATO if formati.mancante(c) else filtri.etichetta_struttura(c, nomi)
                        for c in tab["codice_struttura"]]
    top = tab.iloc[0]
    if len(tab) == 1:
        titolo = f"Una sola struttura nel periodo scelto: {top['Struttura']}"
    else:
        titolo = f"{top['Struttura']} riceve {_con_articolo(top['quota'])} degli accessi"
    _scheda(titolo, "Indicatori principali per struttura. Tempi in mediana; quote sugli accessi con il dato.")
    colonne = {"Struttura": "testo", "accessi": "intero", "quota": "percentuale", "pazienti": "intero",
               "quota_minori_ingresso": "percentuale", "attesa_mediana": "minuti", "permanenza_mediana": "minuti",
               "quota_ricoveri": "percentuale", "quota_abbandoni": "percentuale"}
    nomi_colonne = {"accessi": "Accessi", "quota": "Quota", "pazienti": "Pazienti",
                    "quota_minori_ingresso": "Codici minori", "attesa_mediana": "Attesa mediana",
                    "permanenza_mediana": "Permanenza mediana", "quota_ricoveri": "Ricoveri",
                    "quota_abbandoni": "Abbandoni"}
    vista = formati.tabella(tab[list(colonne)], colonne, nomi_colonne)
    destra_num = st.column_config.TextColumn
    st.dataframe(
        vista, hide_index=True, alt=f"Indicatori per struttura. {titolo}.",
        column_config={
            "Struttura": st.column_config.TextColumn(pinned=True),
            "Accessi": destra_num(alignment="right"),
            "Quota": destra_num(alignment="right", help="Quota sugli accessi del periodo scelto"),
            "Pazienti": destra_num(alignment="right", help="Persone distinte"),
            "Codici minori": destra_num(alignment="right", help="Triage verde o bianco all'ingresso"),
            "Attesa mediana": destra_num(alignment="right", help="Dall'arrivo alla presa in carico"),
            "Permanenza mediana": destra_num(alignment="right", help="Dall'arrivo alla dimissione"),
            "Ricoveri": destra_num(alignment="right", help="Accessi conclusi con un ricovero"),
            "Abbandoni": destra_num(alignment="right", help="Accessi abbandonati prima della fine"),
        },
    )
