"""Territorio: da quali comuni arrivano i pazienti e con quale frequenza, in rapporto agli abitanti.

Solo dati aggregati per comune o provincia, calcolati con `ptcdc.kpi.territorio` e `ptcdc.kpi.concentrazione`
sulla fact filtrata. Le province di analisi seguono la regola della libreria (`ptcdc.dims.province_analisi`).
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from app_lib import componenti, filtri, formati, grafici, mappe, stato
from ptcdc import config, dims, kpi

GREZZO = "Tasso grezzo"
STANDARDIZZATO = "Tasso standardizzato per età"
AREA_PROVINCE = "Province di analisi"
AREA_REGIONI = "Regioni intere"
ABITANTI_MINIMI = 1000          # per il titolo: il comune "più alto" si sceglie tra quelli con più abitanti
PRIMI_N = 10
CHIAVE_CALCOLI = "territorio_calcoli"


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


def _nomi_area(tab_area: pd.DataFrame, sigle: list[str]) -> dict[str, str]:
    """Nome dell'area con le preposizioni: {"nella": "nella provincia di Pavia", "della": ..., "dalla": ...}."""
    if not sigle:
        return {"nella": "nell'area di analisi", "della": "dell'area di analisi", "dalla": "dall'area di analisi"}
    nomi = (tab_area.dropna(subset=["sigla_prov"]).drop_duplicates("sigla_prov")
            .set_index("sigla_prov")["provincia"].to_dict())
    elenco = [str(nomi.get(s, s)) for s in sigle]
    if len(elenco) == 1:
        return {p: f"{p} provincia di {elenco[0]}" for p in ("nella", "della", "dalla")}
    nome = f"province di {formati.elenco(elenco)}"
    return {"nella": f"nelle {nome}", "della": f"delle {nome}", "dalla": f"dalle {nome}"}


def _calcoli(ris, fact: pd.DataFrame, par: dict) -> dict:
    """Tabelle del territorio, ricalcolate solo quando cambiano dati o filtri (memoria della sessione).

    Non si usa `st.cache_data` perché è condivisa tra gli utenti: i dati caricati restano nella sessione.
    """
    firma = (stato.versione_dati(), id(ris), repr(st.session_state.get("filtri")), len(fact))
    salvati = st.session_state.get(CHIAVE_CALCOLI)
    if isinstance(salvati, dict) and salvati.get("firma") == firma:
        return salvati
    dim = ris.dimensioni.get("dim_comune")
    tab = kpi.territorio(fact, dim, par)
    sigle = dims.province_analisi(fact, par)
    area = None
    if sigle:
        # Tasso complessivo delle province di analisi: tutti i loro comuni in un solo gruppo ("regione" 0)
        base = dim if dim is not None else mappe.comuni()
        base = base[base["sigla_prov"].isin(sigle).fillna(False)].copy()
        if not base.empty:
            base["cod_reg"] = 0
            gruppi = kpi.territorio(fact, base, par, per="regione")
            riga = gruppi[gruppi["cod_reg"].eq(0).fillna(False)]
            area = riga.iloc[0].to_dict() if len(riga) else None
    salvati = {"firma": firma, "tab": tab, "sigle": sigle, "area": area,
               "concentrazione": kpi.concentrazione(fact, PRIMI_N)}
    st.session_state[CHIAVE_CALCOLI] = salvati
    return salvati


componenti.titolo("Territorio", "Da quali comuni arrivano i pazienti e con quale frequenza, in rapporto agli "
                  "abitanti.", icona=":material/map:")

ris = stato.risultato()
if ris is None:
    componenti.stato_vuoto(chiave="territorio_vuoto")
    st.stop()

fact = filtri.fact_filtrata(ris)
st.caption(f":material/filter_alt: {filtri.descrizione(ris)}")
if fact.empty:
    st.warning("Nessun accesso con i filtri scelti. Allarga il periodo o togli la scelta delle strutture nella "
               "barra laterale.", icon=":material/filter_alt_off:")
    st.stop()
if not componenti.richiede_moduli(ris, ["territorio"]):
    st.stop()

par = ris.parametri
tasso_per = float(config.valore(par, "territorio.tasso_per", 1000))
per_mille = f"per {formati.numero(tasso_per)} abitanti"
c = _calcoli(ris, fact, par)
tab: pd.DataFrame = c["tab"]
sigle: list[str] = c["sigle"]
conc: dict = c["concentrazione"]
area: dict | None = c["area"]

residenti = tab[tab["accessi"] > 0]
accessi_residenti = float(residenti["accessi"].sum())
if not accessi_residenti:
    st.info("Nessun accesso ha un comune di residenza italiano riconosciuto nel periodo scelto.",
            icon=":material/info:")
    st.stop()

tipi = fact["residenza_tipo"].astype("string").fillna("Mancante").value_counts()
totale = float(len(fact))
estero = float(tipi.get("Estero", 0))
non_riconosciuti = float(tipi.get("Non valido", 0) + tipi.get("Mancante", 0))
tab_area = tab[tab["sigla_prov"].isin(sigle).fillna(False)] if sigle else tab.iloc[0:0]
accessi_area = float(tab_area["accessi"].sum())
fuori = (accessi_residenti - accessi_area) / accessi_residenti if sigle else float("nan")
area_nomi = _nomi_area(tab_area, sigle)

if config.valore(par, "territorio.province_analisi", []):
    regola_province = "Le province di analisi sono quelle scelte nei parametri (territorio.province_analisi)."
else:
    quota_prov = float(config.valore(par, "territorio.quota_accessi_province", 0.8))
    regola_province = (f"Le province di analisi sono il gruppo più piccolo di province che copre almeno "
                       f"{_con_articolo(quota_prov).replace(',0%', '%')} degli accessi dei residenti (parametro "
                       "territorio.quota_accessi_province).")

stati = ris.meta.get("moduli") or {}
ok_std = stati.get("tassi_standardizzati") != "non disponibile" and bool(tab["tasso_std"].notna().any())
anno_pop = None
dim_comune = ris.dimensioni.get("dim_comune")
if dim_comune is not None and "anno_popolazione" in dim_comune.columns and dim_comune["anno_popolazione"].notna().any():
    anno_pop = int(pd.to_numeric(dim_comune["anno_popolazione"], errors="coerce").max())

# --- indicatori -----------------------------------------------------------------------------------
componenti.riga_kpi([
    ("Accessi di residenti in Italia", formati.numero(accessi_residenti),
     f"Accessi con un comune di residenza italiano riconosciuto: {formati.percentuale(accessi_residenti / totale)} "
     "del totale. Solo questi entrano nei tassi."),
    (f"Accessi {per_mille}", formati.numero(area["tasso_grezzo"], 1) if area else formati.MANCANTE,
     f"Accessi in un anno ogni {formati.numero(tasso_per)} abitanti {area_nomi['della']} (tasso grezzo)."
     if area else "Province di analisi non disponibili."),
    ("Comuni di provenienza", formati.numero(conc["comuni_con_accessi"]),
     "Comuni italiani con almeno un accesso di un loro residente."),
    (f"Primi {PRIMI_N} comuni", formati.percentuale(conc["quota_primi_n"]),
     f"Quota degli accessi dei residenti in Italia che arriva dai {PRIMI_N} comuni con più accessi."),
    ("Fuori dalle province di analisi", formati.percentuale(fuori),
     f"Accessi di residenti in altre province italiane, sugli accessi dei residenti in Italia. Province di analisi: "
     f"{formati.elenco(sigle) or 'nessuna'}."),
    ("Residenti all'estero", formati.numero(estero),
     f"Accessi di persone residenti all'estero: {formati.percentuale(estero / totale)} del totale. Non entrano "
     "nei tassi."),
])

# --- mappa dei tassi ------------------------------------------------------------------------------
with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="bottom"):
        tassi = [GREZZO, STANDARDIZZATO] if ok_std else [GREZZO]
        tipo = st.segmented_control(
            "Tasso", tassi, default=GREZZO, required=True, key="territorio_tasso", persist_state="session",
            help="Grezzo: accessi divisi per gli abitanti. Standardizzato: come se ogni comune avesse la stessa "
                 "struttura per età (popolazione standard europea 2013), per confrontare comuni giovani e anziani.")
        ambito = st.segmented_control(
            "Area della mappa", [AREA_PROVINCE, AREA_REGIONI], default=AREA_PROVINCE, required=True,
            key="territorio_area", persist_state="session",
            help="Province di analisi: le province da cui arriva la maggior parte dei residenti. Regioni intere: "
                 "tutti i comuni delle regioni di quelle province (mappa più pesante).")
    tipo = tipo if tipo in tassi else GREZZO
    ambito = ambito or AREA_PROVINCE
    colonna = "tasso_std" if tipo == STANDARDIZZATO else "tasso_grezzo"
    if not ok_std:
        st.caption(":material/info: Il tasso standardizzato per età non è disponibile: serve l'età dei pazienti.")

    regioni = sorted(int(r) for r in tab_area["cod_reg"].dropna().unique()) if len(tab_area) else []
    if not regioni:
        st.info("Non ci sono province di analisi con popolazione nota: la mappa non si può disegnare.",
                icon=":material/info:")
    else:
        da_mappa = tab_area if ambito == AREA_PROVINCE else tab[tab["cod_reg"].isin(regioni).fillna(False)]
        da_mappa = da_mappa[da_mappa[colonna].notna()]
        media = area.get(colonna) if area else None
        grandi = tab_area[(tab_area["pop_tot"] >= ABITANTI_MINIMI) & tab_area[colonna].notna()]
        if grandi.empty:
            grandi = tab_area[tab_area[colonna].notna()]
        nella = area_nomi["nella"]
        titolo = (f"{nella[:1].upper()}{nella[1:]} {formati.numero(media, 0)} accessi l'anno ogni "
                  f"{formati.numero(tasso_per)} abitanti")
        if not grandi.empty:
            top = grandi.loc[grandi[colonna].idxmax()]
            titolo += f"; il valore più alto è a {top['comune']} ({formati.numero(top[colonna], 0)})"
        _scheda(titolo, f"{tipo} di accesso al PS per comune di residenza, {per_mille} all'anno. Il comune con il "
                        f"valore più alto è scelto tra quelli con almeno {formati.numero(ABITANTI_MINIMI)} abitanti, "
                        "per non farsi ingannare dai numeri piccoli.")
        strati = [mappe.coropleta_comuni(da_mappa, valore=colonna, regioni=regioni, etichetta=f"{tipo} {per_mille}",
                                         formato="decimale", solo_con_valore=ambito == AREA_PROVINCE)]
        sedi = ris.dimensioni.get("dim_struttura")
        con_sedi = sedi is not None and {"lat", "lon"} <= set(sedi.columns) and bool(sedi["lat"].notna().any())
        if con_sedi:
            dettagli = ([f"Pronto Soccorso · {formati.numero(a)} accessi in tutto il periodo" for a in sedi["accessi"]]
                        if "accessi" in sedi.columns else ["Pronto Soccorso"] * len(sedi))
            sedi = sedi.assign(titolo_sede=[filtri.etichetta_struttura(s) for s in sedi["codice_struttura"]],
                               dettaglio_sede=dettagli)
            strati.append(mappe.punti_sedi(sedi, nome="titolo_sede", dettaglio="dettaglio_sede",
                                           colore=grafici.palette("categorica")[4]))
        mappe.mappa(strati, vista=mappe.vista_comuni(tab_area["cod_istat"]),
                    alt=f"Mappa dei comuni colorati per {tipo.lower()} di accesso al PS. {titolo}.",
                    key="territorio_mappa")
        legenda = mappe.legenda(da_mappa[colonna], formato="decimale")
        st.caption(legenda + (" I punti sono le sedi dei Pronto Soccorso." if con_sedi else ""))

# --- tabella per comune ---------------------------------------------------------------------------
with st.container(border=True):
    inf, sup = f"{colonna}_inf", f"{colonna}_sup"
    comuni_area = tab_area if len(tab_area) else residenti
    elenco = comuni_area[(comuni_area["accessi"] > 0) & comuni_area[colonna].notna()]
    elenco = elenco.sort_values([colonna, "accessi"], ascending=[False, False], kind="mergesort")
    if elenco.empty:
        st.subheader("Tassi per comune", anchor=False)
        st.info("Nessun comune con popolazione nota.", icon=":material/info:")
    else:
        top = elenco.iloc[0]
        titolo = (f"{formati.numero(len(elenco))} comuni {area_nomi['della']} con accessi: il tasso va da "
                  f"{formati.numero(elenco[colonna].min(), 0)} a {formati.numero(top[colonna], 0)} ({top['comune']})")
        _scheda(titolo, f"{tipo} {per_mille} all'anno con l'intervallo di confidenza al 95%: più è largo, meno è "
                        "preciso il tasso (succede nei comuni piccoli). Tabella ordinata dal tasso più alto.")
        vista = pd.DataFrame({
            "Comune": elenco["comune"].astype("string").fillna(elenco["cod_istat"]),
            "Provincia": elenco["sigla_prov"].astype("string"),
            "Accessi": elenco["accessi"],
            "Abitanti": elenco["pop_tot"],
            "Tasso": elenco[colonna],
            "IC 95%": [f"{formati.numero(a, 1)} – {formati.numero(b, 1)}"
                       for a, b in zip(elenco[inf], elenco[sup], strict=True)],
        })
        testo = formati.tabella(vista, {"Accessi": "intero", "Abitanti": "intero", "Tasso": "decimale"})
        destra = st.column_config.TextColumn
        fonte_pop = f"Popolazione residente (ISTAT, {anno_pop})" if anno_pop else "Popolazione residente (ISTAT)"
        st.dataframe(
            testo, hide_index=True, height=420, key="territorio_tabella",
            alt=f"Tabella dei comuni con accessi, ordinata per {tipo.lower()}. {titolo}.",
            column_config={
                "Comune": st.column_config.TextColumn(pinned=True),
                "Provincia": st.column_config.TextColumn(width="small"),
                "Accessi": destra(alignment="right", help="Accessi dei residenti nel periodo scelto"),
                "Abitanti": destra(alignment="right", help=fonte_pop),
                "Tasso": destra(alignment="right", help=f"{tipo} {per_mille} all'anno"),
                "IC 95%": destra(alignment="right", help="Intervallo di confidenza al 95% del tasso"),
            },
        )
        scarica = vista.drop(columns="IC 95%").rename(columns={"Tasso": f"{tipo} {per_mille}"})
        scarica["IC 95% inferiore"] = elenco[inf].to_numpy()
        scarica["IC 95% superiore"] = elenco[sup].to_numpy()
        componenti.scarica_csv(scarica, "tassi_per_comune.csv", key="territorio_scarica")

# --- concentrazione e provenienza -----------------------------------------------------------------
sinistra, destra_col = st.columns(2)
with sinistra, st.container(border=True, height="stretch"):
    primi = tab.set_index("cod_istat").reindex(conc["comuni_primi_n"])
    primi = pd.DataFrame({"Comune": [str(c) if formati.mancante(n) else str(n)
                                     for c, n in zip(primi.index, primi["comune"], strict=True)],
                          "Accessi": primi["accessi"].to_numpy()})
    titolo = (f"I primi {len(primi)} comuni fanno {_con_articolo(conc['quota_primi_n'])} degli accessi dei "
              "residenti in Italia")
    _scheda(titolo, f"Comuni con più accessi; tra parentesi la quota sugli accessi dei residenti in Italia "
                    f"({formati.numero(accessi_residenti)}).")
    grafici.mostra(grafici.barre(primi, "Comune", "Accessi", orizzontale=True, etichette=True,
                                 formato=_conta_e_quota(accessi_residenti)),
                   alt=f"Accessi dei primi {len(primi)} comuni di residenza. {titolo}.",
                   height=max(260, 32 * len(primi) + 60))

with destra_col, st.container(border=True, height="stretch"):
    righe = []
    for s in sigle:
        della_prov = tab_area[tab_area["sigla_prov"] == s]
        nome = della_prov["provincia"].dropna()
        righe.append({"Provenienza": f"Provincia di {nome.iloc[0] if len(nome) else s}",
                      "Accessi": float(della_prov["accessi"].sum())})
    righe.append({"Provenienza": "Altre province italiane", "Accessi": accessi_residenti - accessi_area})
    righe.append({"Provenienza": "Estero", "Accessi": estero})
    righe.append({"Provenienza": "Residenza non riconosciuta", "Accessi": non_riconosciuti})
    provenienza = pd.DataFrame(righe)
    provenienza = provenienza[provenienza["Accessi"] > 0]
    titolo = f"{_con_articolo(accessi_area / totale, True)} degli accessi viene {area_nomi['dalla']}"
    if estero:
        titolo += f"; {_con_articolo(estero / totale)} da residenti all'estero"
    _scheda(titolo, f"Accessi per provenienza, su tutti gli accessi del periodo. {regola_province}")
    grafici.mostra(grafici.barre(provenienza, "Provenienza", "Accessi", orizzontale=True, etichette=True,
                                 formato=_conta_e_quota(totale)),
                   alt=f"Accessi per provenienza. {titolo}.", height=max(260, 40 * len(provenienza) + 60))

# --- metodo ---------------------------------------------------------------------------------------
componenti.nota_metodo(
    f"- **Tasso grezzo**: accessi dei residenti del comune divisi per gli abitanti e per gli anni del periodo, "
    f"moltiplicati per {formati.numero(tasso_per)}. Con un periodo di sei mesi gli accessi contano il doppio, così "
    "il tasso è sempre annuo.\n"
    "- **Tasso standardizzato per età**: media dei tassi per fascia d'età di cinque anni, pesata con la popolazione "
    "standard europea 2013. Toglie l'effetto di comuni più anziani o più giovani.\n"
    "- **Intervallo di confidenza al 95%**: metodo esatto di Poisson per il tasso grezzo, metodo di Dobson per "
    "quello standardizzato. Nei comuni piccoli è largo: pochi accessi in più o in meno cambiano molto il tasso.\n"
    f"- **Popolazione**: residenti ISTAT{f' al {anno_pop}' if anno_pop else ''}. I residenti all'estero e le "
    "residenze non riconosciute restano nei totali ma non nei tassi.\n"
    f"- **Province di analisi**: {regola_province}\n"
    f"- **Concentrazione**: quota degli accessi dei residenti in Italia che arriva dai {PRIMI_N} comuni con più "
    "accessi."
)
