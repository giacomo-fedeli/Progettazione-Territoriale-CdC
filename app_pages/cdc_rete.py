"""Rete delle sedi: quante Case della Comunità (CdC) servono e in quali comuni metterle.

Territorio di analisi (`network.domanda_per_comune`), parametri in un modulo, frontiera k = 1..N
(`network.frontiera`) e rete per un k scelto (`network.p_median` + `network.valuta_rete`) con mappa dei bacini,
indicatori, tabella per sede e comuni peggio serviti. I calcoli partono solo dai pulsanti.

Stato:
- `st.session_state["rete"]`: risultati da esportare (parametri, frontiera, k_consigliato, soluzione, proposta;
  la pagina Confronto aggiunge riferimento e confronto);
- `st.session_state["cdc_rete_stato"]`: firme dei calcoli e avvisi (non esportati);
- `st.session_state["cdc_rete_matrice"]`: matrice dei tempi di viaggio caricata (aggregata per comune).
A schermo solo aggregati per comune o per sede.
"""
import math
import re

import pandas as pd
import pydeck as pdk
import streamlit as st

from app_lib import componenti, filtri, formati, grafici, mappe, stato
from ptcdc import config, io, network

PAGINA_DOMANDA = "app_pages/cdc_domanda.py"
STATI_OK = (network.STATO_OTTIMO, network.STATO_AMMISSIBILE, network.STATO_EURISTICA)
TESTO_STATO = {network.STATO_OTTIMO: "ottima", network.STATO_AMMISSIBILE: "valida, non provata ottima",
               network.STATO_EURISTICA: "euristica", network.STATO_NON_RISOLVIBILE: "non risolvibile"}
PRESET_COSTI = ["basso", "base", "alto"]

componenti.titolo("Rete delle sedi",
                  "Quante Case della Comunità (CdC) servono e in quali comuni metterle, partendo dalla domanda "
                  "compatibile dei comuni di residenza.")
ris = componenti.richiede_risultato(["rete_cdc"])
if ris is None:
    st.stop()

v = stato.versione_dati()
par = ris.parametri


# --- funzioni della pagina ---------------------------------------------------------------------------------------

def _fact_classificata(risultato) -> tuple[pd.DataFrame | None, str, int | None]:
    """Fact classificata in uso (pagina Domanda potenziale, altrimenti elaborazione) con i filtri globali."""
    scelta = st.session_state.get("cdc_classificazione")
    if isinstance(scelta, dict) and scelta.get("versione") == stato.versione_dati() and scelta.get("fact") is not None:
        fact_cl = scelta["fact"]
        etichetta = scelta["preset"]["etichetta"] + (" con modifiche" if scelta.get("modificato") else "")
        ident = int(scelta.get("id", 0))
    elif "cdc_classe" in risultato.fact.columns:
        fact_cl = risultato.fact
        etichetta = (risultato.fact.attrs.get("cdc") or {}).get("etichetta") or str(risultato.preset_cdc)
        ident = 0
    else:
        return None, "", None
    filtrata = filtri.fact_filtrata(risultato)
    if len(filtrata) != len(fact_cl):
        fact_cl = fact_cl.loc[filtrata.index]
    return fact_cl, etichetta, ident


def _numeri_it(testo: str) -> str:
    """Decimali con la virgola nei messaggi della libreria ("17.3 km" -> "17,3 km")."""
    return re.sub(r"(?<=\d)\.(?=\d)", ",", str(testo))


def _km(x) -> str:
    return formati.MANCANTE if formati.mancante(x) else f"{formati.numero(x, 1)} km"


def _rgba(colore: str, alfa: int) -> list[int]:
    h = colore.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)] + [int(alfa)]


def _colori_sedi(sedi: pd.DataFrame) -> dict[str, str]:
    """Un colore per sede: ogni sede evita i colori delle 4 sedi già colorate più vicine."""
    tavolozza = grafici.palette("categorica")
    tavolozza = [c for i, c in enumerate(tavolozza) if i not in (1, 4)] or tavolozza
    colori: dict[str, str] = {}
    fatte: list[tuple[str, float, float]] = []
    for cod, lat, lon in zip(sedi["cod_istat"].astype(str), sedi["lat"], sedi["lon"], strict=True):
        la = 0.0 if formati.mancante(lat) else float(lat)
        lo = 0.0 if formati.mancante(lon) else float(lon)
        vicine = sorted(fatte, key=lambda f, la=la, lo=lo: (f[1] - la) ** 2 + ((f[2] - lo) * 0.7) ** 2)[:4]
        usati = {colori[f[0]] for f in vicine}
        colori[cod] = next((c for c in tavolozza if c not in usati), tavolozza[len(fatte) % len(tavolozza)])
        fatte.append((cod, la, lo))
    return colori


def _mappa_bacini(valutazione: dict, chiave: str, alt: str, altezza: int = 500) -> None:
    """Comuni colorati come la loro sede (bacini) e punti delle sedi: grandi gli hub, piccoli gli spoke."""
    sedi, ass = valutazione["sedi"], valutazione["assegnazione"]
    tavolozza = grafici.palette("categorica")
    colori = _colori_sedi(sedi)
    nome_sede = dict(zip(sedi["cod_istat"].astype(str), sedi["comune"].astype(str), strict=True))
    tipo_sede = dict(zip(sedi["cod_istat"].astype(str), sedi["tipo"].astype(str), strict=True))
    righe = {str(r.comune): r for r in ass.itertuples(index=False)}
    features = []
    for reg in mappe.regioni_dei_comuni(list(righe)):
        for feat in mappe.geojson_regione(reg).get("features", []):
            cod = str(feat.get("properties", {}).get("cod_istat", ""))
            r = righe.get(cod)
            if r is None:
                continue
            sede = None if formati.mancante(r.sede) else str(r.sede)
            if sede is None:
                dettaglio, colore = "Nessuna sede raggiungibile", list(mappe.GRIGIO_SENZA_DATI)
            else:
                dettaglio = (f"Sede: {nome_sede.get(sede, sede)} ({tipo_sede.get(sede, '')}) · {_km(r.km)} · "
                             f"{formati.numero(r.domanda)} compatibili all'anno")
                colore = _rgba(colori.get(sede, tavolozza[0]), 150)
            nome = cod if formati.mancante(r.nome_comune) else str(r.nome_comune)
            features.append({"type": "Feature", "geometry": feat["geometry"],
                             "properties": {"titolo": nome, "dettaglio": dettaglio, "colore": colore}})
    strati = [pdk.Layer("GeoJsonLayer", data={"type": "FeatureCollection", "features": features},
                        id=f"{chiave}_bacini", pickable=True, stroked=True, filled=True,
                        get_fill_color="properties.colore", get_line_color=[255, 255, 255, 160],
                        line_width_min_pixels=0.5, auto_highlight=True)]
    punti = sedi.assign(dettaglio=[
        f"{t} · {formati.numero(a)} abitanti nel bacino · {formati.numero(m)} medici in servizio"
        for t, a, m in zip(sedi["tipo"], sedi["abitanti"], sedi["medici_presenti"], strict=True)])
    for tipo, colore, raggio in (("Spoke", tavolozza[1 % len(tavolozza)], 1200),
                                 ("Hub", tavolozza[4 % len(tavolozza)], 3000)):
        sel = punti[punti["tipo"].astype(str).eq(tipo).to_numpy()]
        if len(sel):
            strati.append(mappe.punti_sedi(sel, nome="comune", dettaglio="dettaglio", colore=colore, raggio_m=raggio,
                                           id=f"{chiave}_{tipo.lower()}"))
    mappe.mappa(strati, mappe.vista_comuni(list(righe)), alt=alt, height=altezza, key=f"{chiave}_mappa")


def _leggi_matrice(file) -> pd.DataFrame:
    """Matrice dei tempi di viaggio caricata: origine, destinazione (testo) e km e/o minuti (numeri)."""
    df = io.leggi_tabella(file, nome_file=getattr(file, "name", None))
    nomi = {str(c): re.sub(r"[^a-z]", "", str(c).strip().lower()) for c in df.columns}
    alias = {"origine": ("origine", "da", "from", "codorigine", "comuneorigine"),
             "destinazione": ("destinazione", "a", "to", "coddestinazione", "comunedestinazione"),
             "km": ("km", "distanza", "distanzakm"), "minuti": ("minuti", "min", "tempo", "tempomin", "minutes")}
    scelte = {}
    for campo, possibili in alias.items():
        col = next((c for c, n in nomi.items() if n in possibili), None)
        if col is not None:
            scelte[campo] = col
    if "origine" not in scelte or "destinazione" not in scelte or not ({"km", "minuti"} & set(scelte)):
        raise ValueError("Servono le colonne origine, destinazione e almeno una tra km e minuti.")
    out = pd.DataFrame({c: df[scelte[c]].astype("string").str.strip() for c in ("origine", "destinazione")})
    for c in ("km", "minuti"):
        if c in scelte:
            testo = df[scelte[c]].astype("string").str.strip().str.replace(",", ".", regex=False)
            out[c] = pd.to_numeric(testo, errors="coerce").astype("float64")
    return out.dropna(subset=["origine", "destinazione"]).reset_index(drop=True)


def _distanza_necessaria(distanze: pd.DataFrame) -> float | None:
    """Distanza massima più piccola che lascia a ogni comune almeno un candidato (km, per eccesso)."""
    if distanze.empty or distanze["km"].notna().sum() == 0:
        return None
    vicino = distanze.groupby("origine", observed=True)["km"].min()
    return float(math.ceil(float(vicino.max()) + 1e-9)) if len(vicino) else None


def _senza_candidati(domanda: pd.DataFrame, distanze: pd.DataFrame, dmax: float | None) -> list[str]:
    """Nomi dei comuni del territorio senza nessun candidato entro la distanza massima."""
    terr = domanda[domanda["in_territorio"].to_numpy(dtype=bool)]
    km = distanze["km"].to_numpy(dtype=float)
    vicini = distanze.loc[km <= (dmax if dmax is not None else math.inf) + 1e-9, "origine"].astype(str).unique()
    manca = terr[~terr["cod_istat"].astype(str).isin(vicini).to_numpy()]
    return [str(n) if not formati.mancante(n) else str(c) for c, n in zip(manca["cod_istat"], manca["comune"],
                                                                           strict=True)]


def _prepara(fact_cl: pd.DataFrame, p: dict, obbligate: list[str], matrice: pd.DataFrame | None):
    """Domanda, candidati, distanze (territorio x candidati) e profilo orario della domanda per comune."""
    dom = network.domanda_per_comune(fact_cl, parametri=p)
    cand = network.candidati(dom, parametri=p, obbligate=obbligate)
    terr = dom[dom["in_territorio"].to_numpy(dtype=bool)]
    dist = network.matrice_distanze(terr, cand, p, matrice_utente=matrice)
    prof = network.profilo_domanda(fact_cl, per_comune=True)
    return dom, cand, dist, prof


def _info_candidati(cand: pd.DataFrame) -> list[str]:
    """Spiega i candidati aggiunti nelle aree isolate (regola rete.copri_aree_isolate)."""
    iso = cand[cand["motivo"].astype("string").eq("area isolata").fillna(False).to_numpy(dtype=bool)]
    if iso.empty:
        return []
    nomi = [str(n) if not formati.mancante(n) else str(c) for c, n in zip(iso["cod_istat"], iso["comune"],
                                                                          strict=True)]
    return [f"{formati.numero(len(nomi))} comuni sono candidati anche se piccoli, perché in aree senza altri "
            f"candidati entro la distanza massima: {formati.elenco(nomi[:12])}" + (" e altri" if len(nomi) > 12
                                                                                  else "") + "."]


def _usa_distanza(chiave: str, km: float) -> None:
    st.session_state[chiave] = int(km)


def _togli_matrice() -> None:
    """Dimentica la matrice caricata e svuota il caricamento (nuova chiave del widget)."""
    st.session_state.pop("cdc_rete_matrice", None)
    pagina = st.session_state.setdefault("cdc_rete_stato", {})
    pagina["versione_file"] = int(pagina.get("versione_file", 0)) + 1


# --- dati e territorio --------------------------------------------------------------------------------------------

fact, etichetta_cl, ident_cl = _fact_classificata(ris)
if fact is None:
    st.warning("Gli accessi non sono classificati: la rete ha bisogno degli accessi compatibili con la CdC. "
               "Scegli le regole nella pagina Domanda potenziale.", icon=":material/rule:")
    st.page_link(PAGINA_DOMANDA, label="Vai a Domanda potenziale", icon=":material/home_health:")
    st.stop()
st.caption(f"{filtri.descrizione()} · Regole CdC: {etichetta_cl}")
if fact.empty:
    st.info("Nessun accesso con i filtri scelti nella barra laterale.", icon=":material/filter_alt_off:")
    st.stop()

dom_base = network.domanda_per_comune(fact, parametri=par)
terr_base = dom_base[dom_base["in_territorio"].to_numpy(dtype=bool)]
if terr_base.empty:
    st.warning("Nessun comune entra nel territorio di analisi: mancano i comuni di residenza riconosciuti oppure "
               "nessun comune supera il tasso minimo di accesso.", icon=":material/map:")
    st.stop()

st.subheader("Territorio di analisi")
attr = dom_base.attrs
esterna = float(dom_base.loc[~dom_base["in_territorio"].to_numpy(dtype=bool), "domanda"].sum())
pop_terr = float(pd.to_numeric(terr_base["popolazione"], errors="coerce").sum())
componenti.riga_kpi([
    ("Comuni nel territorio", formati.numero(len(terr_base)),
     f"Comuni delle province di analisi con almeno {formati.numero(attr.get('tasso_minimo'))} accessi all'anno ogni "
     f"{formati.numero(attr.get('tasso_per'))} abitanti."),
    ("Popolazione", formati.numero(pop_terr), "Residenti dei comuni del territorio (ISTAT)."),
    ("Domanda compatibile all'anno", formati.numero(terr_base["domanda"].sum()),
     "Accessi compatibili con la CdC dei residenti nel territorio, riportati a un anno."),
    ("Domanda esterna all'anno", formati.numero(esterna),
     "Compatibili di residenti fuori dal territorio: contano nei totali ma non scelgono le sedi."),
])
province = formati.elenco(attr.get("province_analisi") or []) or formati.MANCANTE
origine_prov = ("indicate nei parametri" if attr.get("province_da_parametri") else
                f"scelte dai dati: coprono il {formati.percentuale(attr.get('quota_accessi_province'), 0)} degli "
                "accessi dei residenti")
st.caption(f"Province di analisi: {province} ({origine_prov}). Accessi senza comune di residenza: "
           f"{formati.numero(attr.get('accessi_senza_comune'))}. Valori annui = valori del periodo × 365 / "
           f"{formati.numero(attr.get('giorni'))} giorni.")
componenti.nota_metodo(
    "Il territorio è fatto dai comuni delle province da cui arriva la gran parte degli accessi, purché abbiano un "
    "tasso di accesso al PS non troppo basso. La **domanda** di un comune è il numero di accessi compatibili con la "
    "CdC in un anno. I comuni fuori dal territorio sono **domanda esterna**: restano nei totali, ma le sedi si "
    "scelgono pensando ai residenti del territorio.\n\n"
    "**Ipotesi:** soglia del tasso e quota di accessi delle province vengono dal registro dei parametri "
    "(rete.tasso_minimo_territorio, territorio.quota_accessi_province); si possono cambiare nella pagina Parametri.",
    titolo="Come si sceglie il territorio")

# --- parametri ---------------------------------------------------------------------------------------------------

ss = st.session_state
K = {n: f"rete_{n}_{v}" for n in ("k_max", "dmax", "cop_km", "cop_quota", "pop_min", "obbligate", "costi", "quota",
                                  "k", "file")}
opzioni_sedi = terr_base.sort_values("comune", kind="stable")["cod_istat"].astype(str).tolist()
nomi_comuni = {str(c): f"{n} ({s})" if not formati.mancante(s) else str(n)
               for c, n, s in zip(terr_base["cod_istat"], terr_base["comune"], terr_base["sigla_prov"], strict=True)}
quota_iniziale = ss.get("cdc_quota", config.valore(par, "cdc.quota_base", 0.5))
k_max_par = int(config.valore(par, "rete.numero_massimo_sedi", 10) or 10)
ss.setdefault(K["k_max"], min(30, max(1, k_max_par)))
ss.setdefault(K["dmax"], int(round(float(config.valore(par, "rete.distanza_massima_km", 15) or 0))))
ss.setdefault(K["cop_km"], max(1, int(round(float(config.valore(par, "rete.copertura_km", 10))))))
ss.setdefault(K["cop_quota"], int(round(100 * float(config.valore(par, "rete.copertura_quota_obiettivo", 0.9)))))
ss.setdefault(K["pop_min"], int(config.valore(par, "rete.popolazione_minima_sede", 5000)))
ss.setdefault(K["costi"], str(config.valore(par, "costi.preset", "base")))
ss.setdefault(K["quota"], int(round(100 * float(quota_iniziale))))
if K["obbligate"] not in ss:
    ss[K["obbligate"]] = [c for c in network.risolvi_comuni(config.valore(par, "rete.sedi_obbligate", []) or [])[0]
                          if c in nomi_comuni]
else:
    ss[K["obbligate"]] = [c for c in ss[K["obbligate"]] if c in nomi_comuni]
if K["k"] not in ss:
    abitanti_hub = float(config.valore(par, "rete.abitanti_hub", 40000) or 40000)
    ss[K["k"]] = int(min(ss[K["k_max"]], max(1, math.ceil(pop_terr / abitanti_hub))))
if ss.get(K["costi"]) not in PRESET_COSTI:
    ss[K["costi"]] = "base"
stato_pagina = ss.setdefault("cdc_rete_stato", {})
if "k_nuovo" in stato_pagina:                       # k consigliato dall'ultima frontiera
    ss[K["k"]] = int(stato_pagina.pop("k_nuovo"))

st.subheader("Parametri della rete")
with st.expander("Tempi di viaggio da file (facoltativo)", icon=":material/route:"):
    st.caption("Un file CSV o Excel con le colonne **origine** e **destinazione** (codici ISTAT dei comuni) e **km** "
               "e/o **minuti**, per esempio una matrice ISTAT delle distanze. Le coppie che mancano restano stimate.")
    file = st.file_uploader("Matrice dei tempi di viaggio", type=["csv", "txt", "gz", "xlsx", "parquet"],
                            key=f"{K['file']}_{stato_pagina.get('versione_file', 0)}")
    if file is not None and (ss.get("cdc_rete_matrice") or {}).get("id") != file.file_id:
        try:
            ss["cdc_rete_matrice"] = {"id": file.file_id, "nome": file.name, "dati": _leggi_matrice(file)}
        except (ValueError, OSError) as errore:
            st.error(f"Il file non si può usare: {errore}", icon=":material/error:")
    matrice_info = ss.get("cdc_rete_matrice")
    if matrice_info:
        st.caption(f":material/check_circle: In uso: {matrice_info['nome']} "
                   f"({formati.numero(len(matrice_info['dati']))} coppie).")
        st.button("Usa solo le distanze stimate", icon=":material/close:", key=f"rete_togli_matrice_{v}",
                  on_click=_togli_matrice)
matrice = matrice_info["dati"] if matrice_info else None

with st.form(f"rete_form_{v}"):
    c1, c2, c3 = st.columns(3)
    k_max = c1.number_input("Numero massimo di sedi", min_value=1, max_value=30, step=1, key=K["k_max"],
                            persist_state="session",
                            help="La frontiera prova tutte le reti da 1 sede fino a questo numero.")
    dmax_in = c2.number_input("Distanza massima (km)", min_value=0, max_value=300, step=1, key=K["dmax"],
                              persist_state="session",
                              help="Nessun comune va assegnato a una sede più lontana di così. 0 = nessun limite.")
    pop_min = c3.number_input("Abitanti minimi di un comune sede", min_value=0, max_value=1_000_000, step=500,
                              key=K["pop_min"], persist_state="session",
                              help="Solo i comuni del territorio con almeno questi abitanti possono ospitare una "
                                   "sede (più le sedi obbligate).")
    cop_km = c1.number_input("Distanza di copertura (km)", min_value=1, max_value=100, step=1, key=K["cop_km"],
                             persist_state="session",
                             help="Distanza entro cui una sede si considera vicina.")
    cop_quota = c2.slider("Quota della domanda entro la copertura", min_value=50, max_value=100, step=5,
                          format="%d%%", key=K["cop_quota"], persist_state="session",
                          help="Obiettivo: il numero di sedi consigliato è il più piccolo che lo raggiunge.")
    quota_pct = c3.slider("Quota di presa in carico", min_value=0, max_value=100, step=5, format="%d%%",
                          key=K["quota"], persist_state="session",
                          help="Parte dei compatibili negli orari di apertura che va davvero alla CdC. Parte dal "
                               "valore scelto in Domanda potenziale.")
    obbligate = st.multiselect("Sedi obbligate", opzioni_sedi, format_func=lambda c: nomi_comuni.get(c, c),
                               key=K["obbligate"], persist_state="session", placeholder="Nessuna",
                               help="Comuni che devono avere una sede (per esempio dove una struttura esiste già).")
    with st.container(horizontal=True, vertical_alignment="bottom"):
        costi = st.segmented_control("Costi", PRESET_COSTI, required=True, key=K["costi"], persist_state="session",
                                     format_func=str.capitalize,
                                     help="Preset dei costi (medici, infermieri, amministrativi, sede): basso, "
                                          "base o alto.")
        k = st.number_input("Sedi della rete da calcolare", min_value=1, max_value=60, step=1, key=K["k"],
                            persist_state="session", width=220,
                            help="Dopo la frontiera qui c'è il numero di sedi consigliato.")
        premuto_frontiera = st.form_submit_button("Calcola la frontiera", icon=":material/show_chart:",
                                                  key=f"rete_frontiera_{v}",
                                                  help=f"Reti da 1 a {k_max} sedi: distanza e copertura per ognuna.")
        premuto_rete = st.form_submit_button("Calcola la rete", icon=":material/hub:", type="primary",
                                             key=f"rete_calcola_{v}",
                                             help="Sceglie le sedi per il numero indicato e valuta la rete.")

dmax = float(dmax_in) if dmax_in else None
quota = quota_pct / 100
sovrascritture = {
    "rete.numero_massimo_sedi": int(k_max), "rete.distanza_massima_km": dmax, "rete.copertura_km": float(cop_km),
    "rete.copertura_quota_obiettivo": cop_quota / 100, "rete.popolazione_minima_sede": int(pop_min),
    "rete.sedi_obbligate": list(obbligate), "costi.preset": costi, "cdc.quota_base": quota,
}
p = stato.unisci_parametri(par, sovrascritture)
firma_dati = repr((v, ident_cl, ss.get("filtri"), (matrice_info or {}).get("id")))
firma_par = repr(sorted((k_, repr(x)) for k_, x in sovrascritture.items() if k_ != "rete.numero_massimo_sedi"))
firme = stato_pagina.setdefault("firme", {})
avvisi = stato_pagina.setdefault("avvisi", {})
st.caption(f":material/info: **Ipotesi.** Distanze stradali = linea d'aria × "
           f"{formati.numero_auto(config.valore(par, 'rete.fattore_strada', 1.3))}, velocità media "
           f"{formati.numero(config.valore(par, 'rete.velocita_kmh', 45))} km/h"
           + (" (dove la matrice caricata non dà il valore)" if matrice is not None else "")
           + f". Una sede è hub con almeno {formati.numero(config.valore(par, 'rete.abitanti_hub', 40000))} abitanti "
           "nel bacino (DM 77/2022).")

# --- calcoli (solo dopo i pulsanti) ------------------------------------------------------------------------------

if premuto_frontiera or premuto_rete:
    rete = dict(ss.get("rete") or {})
    with st.spinner("Preparo domanda, candidati e distanze…"):
        dom, cand, dist, prof = _prepara(fact, p, list(obbligate), matrice)
    if cand.empty:
        st.error(f"Nessun comune del territorio ha almeno {formati.numero(pop_min)} abitanti: abbassa gli abitanti "
                 "minimi o indica delle sedi obbligate.", icon=":material/error:")
    elif premuto_frontiera:
        k_fino = int(min(k_max, len(cand)))
        try:
            with st.spinner(f"Calcolo le reti da 1 a {k_fino} sedi (di solito pochi secondi)…"):
                fr = network.frontiera(dom, dist, k_fino, p, obbligate=list(obbligate), profilo_orario=prof,
                                       tempo_max_s=30)
        except (ValueError, RuntimeError) as errore:
            st.error(f"La frontiera non si può calcolare: {_numeri_it(errore)}", icon=":material/error:")
        else:
            nomi_cand = dict(zip(cand["cod_istat"].astype(str), cand["comune"].astype(str), strict=True))
            fr["nomi_sedi"] = pd.array([", ".join(nomi_cand.get(c.strip(), c.strip()) for c in str(s).split(",")
                                                  if c.strip()) for s in fr["sedi"].fillna("")], dtype="string")
            k_cons = fr.attrs.get("k_consigliato")
            rete.update({"parametri": sovrascritture, "frontiera": fr, "k_consigliato": k_cons})
            messaggi = []
            info = _info_candidati(cand)
            if fr.attrs.get("k_esteso"):
                k_min = int(fr.attrs["k_minimo"])
                info.append(f"Con {formati.numero(k_fino)} sedi non si servono tutti i comuni entro "
                            f"{formati.numero(dmax)} km: ne servono almeno {formati.numero(k_min)}. La frontiera "
                            f"mostra quindi le reti da {formati.numero(k_min)} a {formati.numero(k_min + 5)} sedi.")
            avvisi["frontiera_info"] = info
            if k_fino < k_max:
                messaggi.append(f"Ci sono solo {k_fino} comuni candidati: la frontiera si ferma a {k_fino} sedi.")
            if not fr["stato"].isin(STATI_OK).any():
                senza = _senza_candidati(dom, dist, dmax)
                if senza:
                    messaggi.append(f"{formati.numero(len(senza))} comuni non hanno nessun candidato entro "
                                    f"{formati.numero(dmax)} km: {formati.elenco(senza[:12])}"
                                    + (" e altri" if len(senza) > 12 else "") + ".")
                else:
                    messaggi.append(f"Con al massimo {k_fino} sedi non si servono tutti i comuni entro "
                                    f"{formati.numero(dmax)} km: aumenta il numero massimo di sedi o la distanza "
                                    "massima.")
            stato_pagina["distanza_necessaria"] = _distanza_necessaria(dist)
            avvisi["frontiera"] = messaggi
            firme["frontiera"] = (firma_dati, firma_par)
            ss["rete"] = rete
            if k_cons is not None and int(k_cons) != int(k):
                stato_pagina["k_nuovo"] = int(k_cons)
                st.rerun()
    else:
        try:
            with st.spinner(f"Scelgo le {int(k)} sedi migliori e valuto la rete…"):
                sol = network.p_median(dom, dist, int(k), obbligate=list(obbligate), distanza_max=dmax,
                                       tempo_max_s=60)
                val = None
                if sol["risolto"]:
                    val = network.valuta_rete(sol["sedi"], dom, dist, p, prof, quota=quota, preset_costi=costi)
        except (ValueError, RuntimeError) as errore:
            st.error(f"La rete non si può calcolare: {_numeri_it(errore)}", icon=":material/error:")
        else:
            rete["parametri"] = sovrascritture
            rete["soluzione"] = {"stato": sol["stato"], "messaggio": _numeri_it(sol["messaggio"]),
                                 "metodo": sol["metodo"], "k": int(k), "secondi": float(sol["secondi"])}
            for vecchia in ("proposta", "riferimento", "confronto"):
                rete.pop(vecchia, None)
            messaggi = []
            if val is not None:
                rete["proposta"] = val
            elif "senza candidati" in str(sol["messaggio"]):
                senza = _senza_candidati(dom, dist, dmax)
                messaggi.append(f"{formati.numero(len(senza))} comuni non hanno nessun candidato entro "
                                f"{formati.numero(dmax)} km: {formati.elenco(senza[:12])}"
                                + (" e altri" if len(senza) > 12 else "") + ".")
            stato_pagina["distanza_necessaria"] = _distanza_necessaria(dist)
            avvisi["rete"] = messaggi
            firme["proposta"] = (firma_dati, firma_par)
            ss["rete"] = rete

rete = ss.get("rete") or {}

# --- frontiera ---------------------------------------------------------------------------------------------------

st.subheader("Frontiera: quante sedi servono")
fr = rete.get("frontiera")
if fr is None:
    st.info("Premi «Calcola la frontiera» per vedere come cambiano distanza e copertura con 1, 2, 3… sedi.",
            icon=":material/show_chart:")
else:
    if firme.get("frontiera") != (firma_dati, firma_par):
        st.warning("La frontiera è stata calcolata con dati, filtri o parametri diversi da quelli attuali: premi di "
                   "nuovo «Calcola la frontiera».", icon=":material/sync_problem:")
    par_fr = rete.get("parametri") or {}
    soglia_fr = float(par_fr.get("rete.copertura_km") or fr.attrs.get("copertura_km") or 10)
    obiettivo_fr = float(par_fr.get("rete.copertura_quota_obiettivo") or fr.attrs.get("quota_obiettivo") or 0.9)
    k_cons = rete.get("k_consigliato")
    ok = fr["stato"].isin(STATI_OK).to_numpy()
    for messaggio in avvisi.get("frontiera_info", []):
        st.info(messaggio, icon=":material/info:")
    for messaggio in avvisi.get("frontiera", []):
        st.warning(messaggio, icon=":material/warning:")
    necessaria = stato_pagina.get("distanza_necessaria")
    dmax_fr = par_fr.get("rete.distanza_massima_km")
    if not ok.any() and necessaria and dmax_fr is not None and necessaria > dmax_fr:
        st.button(f"Porta la distanza massima a {formati.numero(necessaria)} km", icon=":material/straighten:",
                  key=f"rete_usa_distanza_fr_{v}", on_click=_usa_distanza, args=(K["dmax"], necessaria),
                  help="È la distanza più piccola che lascia a ogni comune almeno un candidato. Poi ricalcola.")
    if ok.any():
        if k_cons is not None:
            st.success(f"Numero di sedi consigliato: **{k_cons}**. È il più piccolo che porta almeno il "
                       f"{formati.percentuale(obiettivo_fr, 0)} della domanda entro {formati.numero(soglia_fr)} km.",
                       icon=":material/recommend:")
        else:
            migliore = fr.loc[ok].sort_values("quota_entro_copertura", ascending=False).iloc[0]
            st.warning(f"Nessuna rete fino a {formati.numero(fr['k'].max())} sedi porta il "
                       f"{formati.percentuale(obiettivo_fr, 0)} della domanda entro {formati.numero(soglia_fr)} km. "
                       f"Il valore più alto è {formati.percentuale(migliore['quota_entro_copertura'])} con "
                       f"{formati.numero(migliore['k'])} sedi: aumenta il numero massimo di sedi o la distanza di "
                       "copertura, oppure abbassa l'obiettivo.", icon=":material/warning:")
        dati_fr = pd.DataFrame({
            "Sedi": fr["k"].astype(int).astype(str),
            "Distanza media": fr["km_medio"].astype(float),
            "Distanza P90": fr["p90_km"].astype(float),
            f"Entro {formati.numero(soglia_fr)} km": fr["quota_entro_copertura"].astype(float),
            "Obiettivo": obiettivo_fr,
        })
        col_km, col_quota = st.columns(2)
        with col_km:
            st.markdown("**Distanza dalla sede più vicina**")
            grafici.mostra(grafici.linee(dati_fr, "Sedi", ["Distanza media", "Distanza P90"], zoom=False,
                                         formato=_km, tratteggiate=["Distanza P90"], titolo_valori="km"),
                           alt="Distanza media e P90 per numero di sedi: scende aggiungendo sedi", height=320,
                           key="rete_grafico_km")
        with col_quota:
            st.markdown(f"**Domanda entro {formati.numero(soglia_fr)} km**")
            colonna_q = f"Entro {formati.numero(soglia_fr)} km"
            grafici.mostra(grafici.linee(dati_fr, "Sedi", [colonna_q, "Obiettivo"], zoom=False, formato="percentuale",
                                         tratteggiate=["Obiettivo"]),
                           alt=f"Quota della domanda entro {formati.numero(soglia_fr)} km per numero di sedi"
                               + (f": obiettivo raggiunto con {k_cons} sedi" if k_cons
                                  else ": obiettivo non raggiunto"),
                           height=320, key="rete_grafico_quota")
    tab_fr = fr.reindex(columns=["k", "stato", "km_medio", "p90_km", "km_max", "quota_entro_copertura", "n_hub",
                                 "gestite", "costo_annuo", "costo_per_visita", "consigliato", "nomi_sedi"])
    tab_fr = tab_fr.assign(stato=[TESTO_STATO.get(str(s), str(s)) for s in tab_fr["stato"]],
                           consigliato=["sì" if not formati.mancante(c) and bool(c) else ""
                                        for c in tab_fr["consigliato"]])
    tab_fr = formati.tabella(
        tab_fr, {"k": "intero", "km_medio": _km, "p90_km": _km, "km_max": _km, "quota_entro_copertura": "percentuale",
                 "n_hub": "intero", "gestite": "intero", "costo_annuo": "euro", "costo_per_visita": "euro"},
        {"k": "Sedi", "stato": "Soluzione", "km_medio": "Distanza media", "p90_km": "Distanza P90",
         "km_max": "Distanza massima", "quota_entro_copertura": f"Entro {formati.numero(soglia_fr)} km",
         "n_hub": "Hub", "gestite": "Visite gestite all'anno", "costo_annuo": "Costo annuo",
         "costo_per_visita": "Costo per visita", "consigliato": "Consigliato", "nomi_sedi": "Comuni sede"})
    destra = ["Sedi", "Distanza media", "Distanza P90", "Distanza massima", f"Entro {formati.numero(soglia_fr)} km",
              "Hub", "Visite gestite all'anno", "Costo annuo", "Costo per visita"]
    st.dataframe(tab_fr, hide_index=True, alt="Frontiera: indicatori della rete migliore per ogni numero di sedi",
                 column_config={**{c: st.column_config.TextColumn(alignment="right") for c in destra},
                                "Comuni sede": st.column_config.TextColumn(width="large")})

componenti.nota_metodo(
    "Per ogni numero di sedi **k** il programma sceglie i comuni sede che rendono più piccola la distanza media "
    "dei residenti, pesata con la domanda compatibile (modello **p-median**, risolto in modo esatto con la "
    "programmazione lineare intera; sui territori molto grandi con un metodo euristico). Ogni comune va alla sede "
    "più vicina e nessuno può stare oltre la distanza massima.\n\n"
    "La **frontiera** mostra quanto migliora la distanza aggiungendo sedi: all'inizio molto, poi sempre meno. Il "
    "numero consigliato è il più piccolo che porta la quota obiettivo della domanda entro la distanza di "
    "copertura.\n\n"
    "**Ipotesi:** distanze stimate dalla linea d'aria (o prese dal file caricato), comuni rappresentati dal loro "
    "centro, nessun vincolo di capacità nella scelta delle sedi.",
    titolo="Come si scelgono le sedi")

# --- rete ----------------------------------------------------------------------------------------------------------

st.subheader("Rete proposta")
sol = rete.get("soluzione")
val = rete.get("proposta")
if sol is None:
    st.info("Premi «Calcola la rete» per scegliere le sedi con il numero indicato nei parametri.",
            icon=":material/hub:")
    st.stop()
if firme.get("proposta") != (firma_dati, firma_par):
    st.warning("La rete è stata calcolata con dati, filtri o parametri diversi da quelli attuali: premi di nuovo "
               "«Calcola la rete».", icon=":material/sync_problem:")
if val is None:
    st.error(f"Nessuna rete con {sol['k']} sedi: {sol['messaggio']}", icon=":material/block:")
    for messaggio in avvisi.get("rete", []):
        st.warning(messaggio, icon=":material/warning:")
    necessaria = stato_pagina.get("distanza_necessaria")
    dmax_rete = (rete.get("parametri") or {}).get("rete.distanza_massima_km")
    if necessaria and dmax_rete is not None and necessaria > dmax_rete:
        st.button(f"Porta la distanza massima a {formati.numero(necessaria)} km", icon=":material/straighten:",
                  key=f"rete_usa_distanza_{v}", on_click=_usa_distanza, args=(K["dmax"], necessaria),
                  help="È la distanza più piccola che lascia a ogni comune almeno un candidato. Poi ricalcola.")
    st.caption("Si può anche aumentare il numero di sedi, abbassare gli abitanti minimi di un comune sede oppure "
               "aggiungere una sede obbligata vicino ai comuni scoperti.")
    st.stop()

kpi = val["kpi"]
par_rete = rete.get("parametri") or {}
soglia = float(par_rete.get("rete.copertura_km") or 10)
with st.container(horizontal=True, vertical_alignment="center", gap="small"):
    colore_badge = "green" if sol["stato"] == network.STATO_OTTIMO else "orange"
    st.badge(f"Soluzione {TESTO_STATO.get(sol['stato'], sol['stato'])}", color=colore_badge,
             icon=":material/check_circle:" if colore_badge == "green" else ":material/info:")
    st.caption(f"{sol['messaggio']} Calcolo in {formati.numero(sol['secondi'], 1)} secondi.")
componenti.riga_kpi([
    ("Sedi", formati.numero(kpi["n_sedi"]),
     f"{formati.numero(kpi['n_hub'])} hub e {formati.numero(kpi['n_spoke'])} spoke. Riferimento DM 77/2022: circa "
     f"{formati.numero(kpi.get('hub_riferimento_dm77'))} hub per questi abitanti (uno ogni 40.000-50.000)."),
    ("Hub", formati.numero(kpi["n_hub"]),
     f"Sedi con un bacino di almeno {formati.numero(config.valore(par, 'rete.abitanti_hub', 40000))} abitanti: "
     "aperte 24 ore su 7 giorni."),
    ("Distanza media", _km(kpi["km_medio"]),
     f"Dal comune di residenza alla sede, pesata con la domanda. Il 90% della domanda sta entro {_km(kpi['p90_km'])}; "
     f"il comune più lontano è a {_km(kpi['km_max'])}."),
    (f"Domanda entro {formati.numero(soglia)} km", formati.percentuale(kpi["quota_entro_copertura"]),
     f"Abitanti entro {formati.numero(soglia)} km: {formati.percentuale(kpi['quota_popolazione_entro_copertura'])}."),
])
componenti.riga_kpi([
    ("Visite gestite all'anno", formati.numero(kpi["gestite"]),
     f"Quota di presa in carico ({formati.percentuale(kpi['quota_presa_in_carico'], 0)}) della domanda negli orari "
     f"di apertura, entro la capacità delle sedi. Domanda fuori orario: "
     f"{formati.numero(kpi['domanda_fuori_orario'])}."),
    ("Riduzione accessi PS", formati.percentuale(kpi["riduzione_ps"]),
     f"Visite gestite sul totale degli accessi all'anno ({formati.numero(kpi['accessi_annui_totali'])})."),
    ("Costo annuo", formati.euro(kpi["costo_annuo"]),
     f"Preset dei costi «{kpi['preset_costi']}»: medici a ore, infermieri e amministrativi a tempo pieno, costo "
     f"delle sedi. Costo per abitante: {formati.euro(kpi['costo_per_abitante'], 2)}."),
    ("Costo per visita", formati.euro(kpi["costo_per_visita"]),
     f"Costo annuo diviso le visite gestite. Valore tariffario delle visite non più in PS: "
     f"{formati.euro(kpi['valore_ps_non_erogato'])}."),
])
if not kpi.get("ammissibile", True):
    st.warning("La rete non rispetta tutti i requisiti: " + "; ".join(_numeri_it(m) for m in
                                                                        kpi.get("motivi_non_ammissibile", [])) + ".",
               icon=":material/warning:")
for nota in val.get("note", []):
    st.caption(f":material/info: {_numeri_it(nota)}")

sedi = val["sedi"]
_mappa_bacini(val, "rete_proposta",
              alt=f"Mappa dei bacini: {kpi['n_sedi']} sedi, ogni comune ha il colore della sede più vicina")
st.caption("Ogni comune ha il colore della sua sede (i colori si ripetono tra sedi lontane). I punti grandi sono gli "
           "hub, quelli piccoli gli spoke. Passa sopra un comune per vedere sede e distanza.")

st.markdown("**Sedi**")
tab_sedi = (sedi.sort_values(["tipo", "abitanti"], ascending=[True, False], kind="stable")
            .reset_index(drop=True))
tab_sedi = formati.tabella(
    tab_sedi[["comune", "tipo", "orario", "comuni", "abitanti", "domanda_teorica", "domanda_in_orario",
              "presa_in_carico", "medici_presenti", "capacita", "gestite", "saturazione", "costo_totale",
              "costo_per_visita", "km_medio_bacino"]],
    {"comuni": "intero", "abitanti": "intero", "domanda_teorica": "intero", "domanda_in_orario": "intero",
     "presa_in_carico": "intero", "medici_presenti": "intero", "capacita": "intero", "gestite": "intero",
     "saturazione": "percentuale", "costo_totale": "euro", "costo_per_visita": "euro", "km_medio_bacino": _km},
    {"comune": "Comune sede", "tipo": "Tipo", "orario": "Orario", "comuni": "Comuni", "abitanti": "Abitanti",
     "domanda_teorica": "Domanda all'anno", "domanda_in_orario": "In orario", "presa_in_carico": "Presa in carico",
     "medici_presenti": "Medici in servizio", "capacita": "Capacità", "gestite": "Visite gestite",
     "saturazione": "Saturazione", "costo_totale": "Costo annuo", "costo_per_visita": "Costo per visita",
     "km_medio_bacino": "Distanza media"})
numeriche = ["Comuni", "Abitanti", "Domanda all'anno", "In orario", "Presa in carico", "Medici in servizio",
             "Capacità", "Visite gestite", "Saturazione", "Costo annuo", "Costo per visita", "Distanza media"]
st.dataframe(tab_sedi, hide_index=True, alt="Indicatori per sede: bacino, domanda, medici, capacità e costi",
             column_config={c: st.column_config.TextColumn(alignment="right") for c in numeriche})
componenti.scarica_csv(sedi.drop(columns=["lat", "lon"]), "rete_sedi.csv", "Scarica le sedi (CSV)",
                       key=f"rete_scarica_sedi_{v}")

st.markdown("**Comuni peggio serviti**")
peggiori = formati.tabella(
    val["peggiori"][["nome_comune", "nome_sede", "tipo_sede", "km", "minuti", "domanda", "popolazione"]],
    {"km": _km, "minuti": "minuti", "domanda": "intero", "popolazione": "intero"},
    {"nome_comune": "Comune", "nome_sede": "Sede", "tipo_sede": "Tipo sede", "km": "Distanza", "minuti": "Tempo",
     "domanda": "Domanda all'anno", "popolazione": "Abitanti"})
st.dataframe(peggiori, hide_index=True, alt="I dieci comuni più lontani dalla loro sede",
             column_config={c: st.column_config.TextColumn(alignment="right")
                            for c in ("Distanza", "Tempo", "Domanda all'anno", "Abitanti")})
dettaglio = st.expander("Tutti i comuni e la loro sede", icon=":material/list:", on_change="rerun",
                        key=f"rete_espandi_comuni_{v}")
if dettaglio.open:
    with dettaglio:
        ass = (val["assegnazione"].sort_values(["nome_sede", "km"], kind="stable")
               .reset_index(drop=True))
        st.dataframe(formati.tabella(
            ass[["nome_comune", "nome_sede", "tipo_sede", "km", "minuti", "fascia_km", "domanda", "popolazione"]],
            {"km": _km, "minuti": "minuti", "domanda": "intero", "popolazione": "intero"},
            {"nome_comune": "Comune", "nome_sede": "Sede", "tipo_sede": "Tipo sede", "km": "Distanza",
             "minuti": "Tempo", "fascia_km": "Fascia", "domanda": "Domanda all'anno", "popolazione": "Abitanti"}),
            hide_index=True, alt="Comune di residenza, sede assegnata e distanza",
            column_config={c: st.column_config.TextColumn(alignment="right")
                           for c in ("Distanza", "Tempo", "Domanda all'anno", "Abitanti")})
        componenti.scarica_csv(val["assegnazione"], "rete_comuni.csv", "Scarica i comuni (CSV)",
                               key=f"rete_scarica_comuni_{v}")

componenti.nota_metodo(
    "Una sede è **hub** se il suo bacino ha almeno 40.000 abitanti (DM 77/2022), altrimenti **spoke**. Gli hub sono "
    "aperti 24 ore su 7 giorni, gli spoke dal lunedì al sabato dalle 8 alle 20.\n\n"
    "Le **visite prese in carico** sono la quota scelta della domanda che arriva negli orari di apertura (la "
    "distribuzione per giorno e ora viene dagli accessi compatibili di ogni comune). I **medici in servizio** sono "
    "quelli che servono nell'ora di punta; la **capacità** è ore di apertura × medici × visite all'ora × utilizzo "
    "massimo, e le visite gestite non la superano.\n\n"
    "I **costi** sommano ore dei medici, infermieri e amministrativi a tempo pieno e costo della sede, con il preset "
    "scelto.\n\n"
    f"**Ipotesi:** {formati.numero(config.valore(par, 'capacita.visite_ora_medico', 3))} visite all'ora per medico, "
    f"utilizzo massimo {formati.percentuale(config.valore(par, 'capacita.utilizzo_massimo', 0.85), 0)}, "
    f"{formati.numero(config.valore(par, 'capacita.settimane_anno', 52))} settimane all'anno; costi delle sedi senza "
    "fonte, da sostituire con i dati dell'ente.",
    titolo="Come si calcolano capacità e costi")
