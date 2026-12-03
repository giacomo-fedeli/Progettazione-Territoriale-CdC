"""Confronto con una rete: la rete proposta contro una rete di riferimento indicata dall'utente.

L'utente scrive i comuni sede (nomi o codici ISTAT, `network.risolvi_comuni`) o li sceglie da un elenco; la rete
di riferimento si valuta con le stesse regole e gli stessi parametri della proposta (`network.valuta_rete`) e
`network.confronta_reti` dà lo scarto indicatore per indicatore. Due mappe affiancate mostrano i bacini.
La valutazione parte solo dal pulsante e resta in `st.session_state["rete"]["riferimento"]` e `["confronto"]`.
"""
import re

import pandas as pd
import pydeck as pdk
import streamlit as st

from app_lib import componenti, filtri, formati, grafici, mappe, stato
from ptcdc import config, network

PAGINA_RETE = "app_pages/cdc_rete.py"
COLORI_MIGLIORE = {"Proposta": "#15803D", "Riferimento": "#C2410C", "Pari": "#64748B"}

componenti.titolo("Confronto con una rete",
                  "Una rete di riferimento (per esempio quella già programmata) valutata con le stesse regole della "
                  "rete proposta.")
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


def _mappa_bacini(valutazione: dict, chiave: str, alt: str, altezza: int = 440) -> None:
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


def _voci(testo: str | None) -> list[str]:
    """Voci scritte dall'utente: una per riga oppure separate da virgola o punto e virgola."""
    return [x.strip() for x in re.split(r"[\n;,]+", testo or "") if x.strip()]


def _formato_indicatore(nome: str):
    """Funzione di formato per il valore di un indicatore di `network.confronta_reti`."""
    if nome.startswith("quota") or nome in ("riduzione_ps", "saturazione_media"):
        return formati.percentuale
    if nome in ("km_medio", "p90_km", "km_max"):
        return _km
    if nome == "minuti_medio":
        return lambda x: formati.MANCANTE if formati.mancante(x) else f"{formati.numero(x, 1)} min"
    if nome.startswith("costo") or nome == "valore_ps_non_erogato":
        return formati.euro
    if nome == "gini_km":
        return lambda x: formati.numero(x, 2)
    return formati.numero


def _scarto(nome: str, x) -> str:
    """Scarto con il segno; le quote in punti percentuali."""
    if formati.mancante(x):
        return formati.MANCANTE
    segno = "+" if float(x) > 0 else ""
    if nome.startswith("quota") or nome in ("riduzione_ps", "saturazione_media"):
        return f"{segno}{formati.numero(float(x) * 100, 1)} punti"
    return segno + _formato_indicatore(nome)(x)


# --- requisiti -----------------------------------------------------------------------------------------------------

rete = st.session_state.get("rete") or {}
proposta = rete.get("proposta")
if proposta is None:
    st.info("Prima serve una rete proposta: calcolala nella pagina Rete delle sedi, poi torna qui.",
            title="Nessuna rete proposta", icon=":material/hub:")
    st.page_link(PAGINA_RETE, label="Vai a Rete delle sedi", icon=":material/hub:")
    st.stop()
fact, etichetta_cl, ident_cl = _fact_classificata(ris)
if fact is None or fact.empty:
    st.info("Nessun accesso classificato con i filtri scelti nella barra laterale.", icon=":material/filter_alt_off:")
    st.stop()

sovrascritture = dict(rete.get("parametri") or {})
p = stato.unisci_parametri(par, sovrascritture)
kpi_prop = proposta["kpi"]
st.caption(f"{filtri.descrizione()} · Regole CdC: {etichetta_cl}")
stato_rete = st.session_state.get("cdc_rete_stato") or {}
firma_dati = repr((v, ident_cl, st.session_state.get("filtri"),
                   (st.session_state.get("cdc_rete_matrice") or {}).get("id")))
if (stato_rete.get("firme") or {}).get("proposta", (None,))[0] != firma_dati:
    st.warning("La rete proposta è stata calcolata con dati o filtri diversi da quelli attuali: per un confronto "
               "corretto ricalcolala nella pagina Rete delle sedi.", icon=":material/sync_problem:")
dmax = sovrascritture.get("rete.distanza_massima_km")
st.caption(f"Rete proposta: {formati.numero(kpi_prop['n_sedi'])} sedi ({formati.numero(kpi_prop['n_hub'])} hub). "
           f"Regole comuni: copertura {formati.numero(sovrascritture.get('rete.copertura_km'))} km, "
           f"distanza massima {'nessuna' if dmax is None else formati.numero(dmax) + ' km'}, presa in carico "
           f"{formati.percentuale(sovrascritture.get('cdc.quota_base'), 0)}, costi "
           f"«{sovrascritture.get('costi.preset', 'base')}».")

# --- rete di riferimento -------------------------------------------------------------------------------------------

st.subheader("Rete di riferimento")
dom_base = network.domanda_per_comune(fact, parametri=p)
terr = dom_base[dom_base["in_territorio"].to_numpy(dtype=bool)]
opzioni = terr.sort_values("comune", kind="stable")["cod_istat"].astype(str).tolist()
nomi = {str(c): f"{n} ({s})" if not formati.mancante(s) else str(n)
        for c, n, s in zip(terr["cod_istat"], terr["comune"], terr["sigla_prov"], strict=True)}
K = {n: f"confronto_{n}_{v}" for n in ("testo", "elenco", "hub")}
ss = st.session_state
ss[K["elenco"]] = [c for c in ss.get(K["elenco"], []) if c in nomi]

col_testo, col_elenco = st.columns(2)
with col_testo:
    testo = st.text_area("Comuni sede (nomi o codici ISTAT)", key=K["testo"], persist_state="session", height=120,
                         placeholder="Un comune per riga, oppure separati da virgola o punto e virgola.",
                         help="Per i comuni con lo stesso nome aggiungi la sigla della provincia: «Nome (PV)». I "
                              "codici si possono scrivere anche senza gli zeri iniziali.")
with col_elenco:
    scelti = st.multiselect("Oppure scegli dall'elenco dei comuni del territorio", opzioni,
                            format_func=lambda c: nomi.get(c, c), key=K["elenco"], persist_state="session",
                            placeholder="Nessun comune")
trovati, non_trovati = network.risolvi_comuni(_voci(testo))
codici = list(dict.fromkeys(trovati + list(scelti)))
rif_comuni = mappe.comuni().set_index("cod_istat").reindex(pd.Index(codici, dtype="string"))
nomi_tutti = {str(c): f"{n} ({s})" if not formati.mancante(s) else str(n)
              for c, n, s in zip(codici, rif_comuni["comune"], rif_comuni["sigla_prov"], strict=True)}
if non_trovati:
    st.warning("Non riconosciuti: " + formati.elenco(non_trovati) + ". Controlla il nome o usa il codice ISTAT.",
               icon=":material/help:")
if codici:
    st.caption(f":material/check_circle: {formati.numero(len(codici))} sedi riconosciute: "
               + formati.elenco(str(nomi_tutti.get(c, c)) for c in codici) + ".")
ss[K["hub"]] = [c for c in ss.get(K["hub"], []) if c in codici]
with st.container(horizontal=True, vertical_alignment="bottom"):
    hub = st.multiselect("Sedi hub (facoltativo)", codici, format_func=lambda c: str(nomi_tutti.get(c, c)),
                         key=K["hub"], persist_state="session", placeholder="Decide il bacino",
                         help="Se lo lasci vuoto, una sede è hub quando il suo bacino ha almeno "
                              f"{formati.numero(config.valore(par, 'rete.abitanti_hub', 40000))} abitanti, come "
                              "nella proposta. Se scegli gli hub, le altre sedi sono spoke.")
    valuta = st.button("Valuta e confronta", icon=":material/compare_arrows:", type="primary",
                       disabled=not codici, key=f"confronto_valuta_{v}",
                       help="Valuta la rete di riferimento con le stesse regole della proposta.")

if valuta and codici:
    try:
        with st.spinner("Valuto la rete di riferimento…"):
            dom = network.domanda_per_comune(fact, parametri=p)
            obbligate = list(sovrascritture.get("rete.sedi_obbligate") or [])
            cand = network.candidati(dom, parametri=p, obbligate=obbligate)
            matrice = (ss.get("cdc_rete_matrice") or {}).get("dati")
            dist = network.matrice_distanze(dom[dom["in_territorio"].to_numpy(dtype=bool)], cand, p,
                                            matrice_utente=matrice)
            prof = network.profilo_domanda(fact, per_comune=True)
            tipi = {c: ("Hub" if c in hub else "Spoke") for c in codici} if hub else None
            val_rif = network.valuta_rete(codici, dom, dist, p, prof, quota=sovrascritture.get("cdc.quota_base"),
                                          preset_costi=sovrascritture.get("costi.preset"), tipi=tipi)
            if matrice is None:      # senza matrice caricata tutte le distanze sono stime: la nota non serve
                val_rif["note"] = [n for n in val_rif["note"] if "stimata dalle coordinate" not in n]
            confronto = network.confronta_reti(proposta, val_rif)
    except (ValueError, RuntimeError) as errore:
        st.error(f"La rete di riferimento non si può valutare: {_numeri_it(errore)}", icon=":material/error:")
    else:
        rete = dict(rete)
        rete["riferimento"] = val_rif
        rete["confronto"] = confronto
        ss["rete"] = rete

rif = rete.get("riferimento")
confronto = rete.get("confronto")
if rif is None or confronto is None:
    st.info("Indica i comuni sede della rete di riferimento e premi «Valuta e confronta».",
            icon=":material/compare_arrows:")
    st.stop()

# --- confronto -----------------------------------------------------------------------------------------------------

st.subheader("Proposta e riferimento a confronto")
kpi_rif = rif["kpi"]
if sorted(kpi_rif.get("sedi", [])) != sorted(codici) and codici:
    st.caption(":material/info: Le sedi qui sopra sono cambiate dopo l'ultima valutazione: premi di nuovo "
               "«Valuta e confronta».")
migliore = confronto["migliore"].astype("string")
componenti.riga_kpi([
    ("Meglio la proposta", formati.numero(migliore.eq("proposta").sum()),
     "Indicatori in cui la rete proposta fa meglio."),
    ("Meglio il riferimento", formati.numero(migliore.eq("riferimento").sum()),
     "Indicatori in cui la rete di riferimento fa meglio."),
    ("Pari", formati.numero(migliore.eq("pari").sum()), "Indicatori con lo stesso valore."),
    ("Sedi del riferimento", formati.numero(kpi_rif["n_sedi"]),
     f"{formati.numero(kpi_rif['n_hub'])} hub e {formati.numero(kpi_rif['n_spoke'])} spoke."),
])
righe = []
for r in confronto.itertuples(index=False):
    fmt = _formato_indicatore(str(r.indicatore))
    righe.append({
        "Indicatore": str(r.descrizione),
        "Proposta": fmt(r.proposta),
        "Riferimento": fmt(r.riferimento),
        "Scarto": _scarto(str(r.indicatore), r.scarto),
        "Meglio se": "più basso" if str(r.meglio_se) == "basso" else "più alto",
        "Migliore": [] if formati.mancante(r.migliore) else [str(r.migliore).capitalize()],
    })
tabella = pd.DataFrame(righe)
st.dataframe(tabella, hide_index=True, alt="Indicatori della rete proposta e della rete di riferimento con lo scarto",
             column_config={
                 "Indicatore": st.column_config.TextColumn(width="large"),
                 "Proposta": st.column_config.TextColumn(alignment="right"),
                 "Riferimento": st.column_config.TextColumn(alignment="right"),
                 "Scarto": st.column_config.TextColumn(alignment="right", help="Proposta meno riferimento."),
                 "Meglio se": st.column_config.TextColumn(help="Verso in cui l'indicatore migliora."),
                 "Migliore": st.column_config.MultiselectColumn(
                     "Migliore", options=list(COLORI_MIGLIORE), color=list(COLORI_MIGLIORE.values()),
                     help="Verde: fa meglio la proposta; arancione: fa meglio il riferimento; grigio: pari."),
             })
st.caption("Scarto = proposta − riferimento. Per le quote lo scarto è in punti percentuali. Le due reti usano la "
           "stessa domanda, le stesse distanze e gli stessi costi.")
if not kpi_rif.get("ammissibile", True):
    st.warning("La rete di riferimento non rispetta tutti i requisiti: "
               + "; ".join(_numeri_it(m) for m in kpi_rif.get("motivi_non_ammissibile", [])) + ".",
               icon=":material/warning:")
for nota in rif.get("note", []):
    st.caption(f":material/info: {_numeri_it(nota)}")

col_prop, col_rif = st.columns(2)
with col_prop:
    st.markdown(f"**Rete proposta** · {formati.numero(kpi_prop['n_sedi'])} sedi")
    _mappa_bacini(proposta, "confronto_proposta",
                  alt=f"Bacini della rete proposta con {kpi_prop['n_sedi']} sedi")
with col_rif:
    st.markdown(f"**Rete di riferimento** · {formati.numero(kpi_rif['n_sedi'])} sedi")
    _mappa_bacini(rif, "confronto_riferimento",
                  alt=f"Bacini della rete di riferimento con {kpi_rif['n_sedi']} sedi")
st.caption("Ogni comune ha il colore della sua sede. I punti grandi sono gli hub, quelli piccoli gli spoke.")

st.markdown("**Sedi della rete di riferimento**")
tab_rif = (rif["sedi"].sort_values(["tipo", "abitanti"], ascending=[True, False], kind="stable")
           .reset_index(drop=True))
tab_rif = formati.tabella(
    tab_rif[["comune", "tipo", "comuni", "abitanti", "domanda_teorica", "gestite", "medici_presenti", "saturazione",
             "costo_totale", "km_medio_bacino"]],
    {"comuni": "intero", "abitanti": "intero", "domanda_teorica": "intero", "gestite": "intero",
     "medici_presenti": "intero", "saturazione": "percentuale", "costo_totale": "euro", "km_medio_bacino": _km},
    {"comune": "Comune sede", "tipo": "Tipo", "comuni": "Comuni", "abitanti": "Abitanti",
     "domanda_teorica": "Domanda all'anno", "gestite": "Visite gestite", "medici_presenti": "Medici in servizio",
     "saturazione": "Saturazione", "costo_totale": "Costo annuo", "km_medio_bacino": "Distanza media"})
st.dataframe(tab_rif, hide_index=True, alt="Indicatori per sede della rete di riferimento",
             column_config={c: st.column_config.TextColumn(alignment="right")
                            for c in ("Comuni", "Abitanti", "Domanda all'anno", "Visite gestite",
                                      "Medici in servizio", "Saturazione", "Costo annuo", "Distanza media")})
componenti.scarica_csv(confronto, "confronto_reti.csv", "Scarica il confronto (CSV)", key=f"confronto_scarica_{v}")

componenti.nota_metodo(
    "La rete di riferimento si valuta con **le stesse regole** della proposta: stessa domanda per comune, stesse "
    "distanze, ogni comune va alla sede più vicina, stessi orari, stessa quota di presa in carico, stessa capacità "
    "per medico e stesso preset dei costi. Così le differenze dipendono solo da dove stanno le sedi.\n\n"
    "Lo **scarto** è proposta meno riferimento; la colonna «Meglio se» dice se per quell'indicatore è meglio un "
    "valore più basso (distanze, costi) o più alto (visite gestite, copertura).\n\n"
    "**Ipotesi:** una sede di riferimento fuori dal territorio usa le coordinate del suo comune; il tipo hub/spoke "
    "si ricava dal bacino se non lo indichi tu.",
    titolo="Come si confrontano le reti")
