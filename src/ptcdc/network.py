"""Rete delle Case della Comunità (CdC): domanda per comune, distanze, scelta delle sedi, valutazione.

Passi tipici:

    dom = domanda_per_comune(fact_classificata)               # una riga per comune di residenza
    cand = candidati(dom)                                      # comuni che possono ospitare una sede
    dist = matrice_distanze(dom[dom["in_territorio"]], cand)   # origine, destinazione, km, minuti
    fr = frontiera(dom, dist)                                  # k = 1..N e k consigliato
    sol = p_median(dom, dist, k=fr.attrs["k_consigliato"], distanza_max=15)
    val = valuta_rete(sol["sedi"], dom, dist, profilo_orario=profilo_domanda(fact_classificata, per_comune=True))

Le funzioni che ricevono `domanda` usano solo i comuni con `in_territorio` vero, se la colonna c'è.
Il peso di un comune è la colonna `domanda` (compatibili all'anno), altrimenti `compatibili_annui` o `peso`.
Le distanze sono km stradali stimati (linea d'aria x rete.fattore_strada) o presi da una matrice dell'utente.
I risultati contengono solo aggregati per comune o per sede: nessuna riga di paziente.
"""
from __future__ import annotations

import difflib
import math
import re
import time
from collections.abc import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import riferimenti
from .contract import CDC_CLASSI
from .queues import _giorni_periodo, _giorno_settimana, _maschera_settimana, _ora, _parametri_completi, _val
from .schema import normalizza_nome

RAGGIO_TERRA_KM = 6371.0
EPS_PESO = 1e-4                 # i comuni senza domanda vanno comunque alla sede più vicina
SLOT_SETTIMANA = 168            # 7 giorni x 24 ore
OCCORRENZE_SLOT_ANNO = 365.0 / 7
GIORNI_SETTIMANA = ("lun", "mar", "mer", "gio", "ven", "sab", "dom")
STATO_OTTIMO = "ottimo"
STATO_AMMISSIBILE = "ammissibile"
STATO_EURISTICA = "euristica"
STATO_NON_RISOLVIBILE = "non risolvibile"
MAX_VARIABILI_MILP = 100_000    # oltre questa dimensione "auto" usa l'euristica (MILP esatto ~10-30 s)
GRUPPO_TERRITORIO = "Territorio"
GRUPPO_SOTTO_SOGLIA = "Provincia di analisi sotto soglia"
GRUPPO_ALTRA_PROVINCIA = "Altra provincia"
GRUPPO_NON_RICONOSCIUTO = "Codice non riconosciuto"


# ---------------------------------------------------------------------------------------------
# Utilità
# ---------------------------------------------------------------------------------------------

def _testo(s) -> pd.Series:
    """Codici come testo pulito ("12.0" -> "12", vuoto -> NA)."""
    t = pd.Series(s).astype("string").str.strip().str.replace(r"^(\d+)\.0$", r"\1", regex=True)
    return t.mask(t.eq("").fillna(False))


def _codice_istat(s) -> pd.Series:
    """Codice ISTAT a 6 cifre: aggiunge gli zeri iniziali persi (4-5 cifre).

    La pulizia lavora sui valori distinti, quindi resta veloce anche su milioni di righe.
    """
    s = pd.Series(s)
    idx, uniq = pd.factorize(s)
    out = np.full(len(s), None, dtype=object)
    if len(uniq):
        t = _testo(pd.Series(np.asarray(uniq, dtype=object)))
        corto = t.str.fullmatch(r"\d{4,5}").fillna(False)
        norm = t.where(~corto, t.str.zfill(6)).to_numpy(dtype=object)
        sel = idx >= 0
        out[sel] = norm[idx[sel]]
    return pd.Series(pd.array(out, dtype="string"), index=s.index)


def _it(x: float, decimali: int | None = None) -> str:
    """Numero per i messaggi, con la virgola decimale: 17,3 (decimali=1) oppure 12,5 / 15 (formato g)."""
    t = f"{float(x):g}" if decimali is None else f"{float(x):.{decimali}f}"
    return t.replace(".", ",")


def _num(s) -> np.ndarray:
    return pd.to_numeric(pd.Series(s), errors="coerce").astype("float64").to_numpy()


def _colonna(df: pd.DataFrame, *nomi: str) -> str | None:
    return next((c for c in nomi if c in df.columns), None)


def _comuni_rif(comuni: pd.DataFrame | None) -> pd.DataFrame:
    rif = riferimenti.comuni() if comuni is None else comuni.copy()
    if "cod_istat" not in rif.columns:
        raise ValueError("La tabella dei comuni deve avere la colonna cod_istat.")
    rif["cod_istat"] = _codice_istat(rif["cod_istat"])
    if "pop_tot" not in rif.columns and "popolazione" in rif.columns:
        rif["pop_tot"] = rif["popolazione"]
    for c in ("comune", "sigla_prov", "provincia", "cod_prov"):
        if c not in rif.columns:
            rif[c] = pd.Series(pd.NA, index=rif.index, dtype="string")
    for c in ("lat", "lon", "pop_tot"):
        if c not in rif.columns:
            rif[c] = np.nan
    return rif.drop_duplicates("cod_istat")


def _haversine(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Distanza in linea d'aria (km) tra tutti i punti 1 (righe) e tutti i punti 2 (colonne)."""
    f1, l1 = np.radians(np.asarray(lat1, float))[:, None], np.radians(np.asarray(lon1, float))[:, None]
    f2, l2 = np.radians(np.asarray(lat2, float))[None, :], np.radians(np.asarray(lon2, float))[None, :]
    h = np.sin((f2 - f1) / 2) ** 2 + np.cos(f1) * np.cos(f2) * np.sin((l2 - l1) / 2) ** 2
    return 2 * RAGGIO_TERRA_KM * np.arcsin(np.sqrt(np.clip(h, 0, 1)))


def _quantile_pesato(x: np.ndarray, w: np.ndarray, q: float) -> float:
    ok = np.isfinite(x) & np.isfinite(w) & (w > 0)
    if not ok.any():
        return math.nan
    x, w = x[ok], w[ok]
    o = np.argsort(x, kind="stable")
    cum = np.cumsum(w[o])
    return float(x[o][np.searchsorted(cum, q * cum[-1] - 1e-12)])


def _gini(x: np.ndarray, w: np.ndarray) -> float:
    """Indice di Gini pesato (0 = tutti alla stessa distanza, 1 = massima disuguaglianza)."""
    ok = np.isfinite(x) & np.isfinite(w) & (w > 0)
    if not ok.any():
        return math.nan
    x, w = x[ok], w[ok]
    o = np.argsort(x, kind="stable")
    x, w = x[o], w[o]
    tot_w, tot_wx = w.sum(), (w * x).sum()
    if tot_wx <= 0:
        return 0.0
    cw = np.cumsum(w) - w            # peso dei valori precedenti
    cwx = np.cumsum(w * x) - w * x
    somma = np.sum(w * (x * cw - cwx + (tot_wx - cwx - w * x) - x * (tot_w - cw - w)))
    return float(somma / (2 * tot_w * tot_wx))


# ---------------------------------------------------------------------------------------------
# Domanda per comune
# ---------------------------------------------------------------------------------------------

def _province_analisi(p: Mapping, rif: pd.DataFrame, accessi_per_prov: pd.Series) -> tuple[list[str], bool, list]:
    """Province dai parametri (sigla, codice o nome) oppure le più piccole che coprono la quota di accessi."""
    richieste = _val(p, "territorio", "province_analisi", predefinito=[]) or []
    if isinstance(richieste, str):
        richieste = [richieste]
    if richieste:
        mappa: dict[str, str] = {}
        prov = rif.dropna(subset=["sigla_prov"]).drop_duplicates("sigla_prov")
        for _, r in prov.iterrows():   # al massimo ~110 province
            sig = str(r["sigla_prov"])
            mappa[sig.upper()] = sig
            if pd.notna(r["cod_prov"]):
                mappa[str(r["cod_prov"]).zfill(3)] = sig
            if pd.notna(r["provincia"]):
                mappa[normalizza_nome(r["provincia"])] = sig
        scelte, non_trovate = [], []
        for x in richieste:
            s = str(x).strip()
            sig = mappa.get(s.upper()) or mappa.get(s.zfill(3)) or mappa.get(normalizza_nome(s))
            if sig:
                scelte.append(sig)
            else:
                non_trovate.append(s)
        return sorted(set(scelte)), True, non_trovate
    quota = float(_val(p, "territorio", "quota_accessi_province", predefinito=0.8))
    a = accessi_per_prov[accessi_per_prov > 0]
    if a.empty:
        return [], False, []
    a = a.sort_index().sort_values(ascending=False, kind="stable")
    cum = a.cumsum() / a.sum()
    n = int(np.searchsorted(cum.to_numpy(), quota - 1e-12)) + 1
    return sorted(a.index[:n].tolist()), False, []


def domanda_per_comune(fact_classificata: pd.DataFrame, comuni: pd.DataFrame | None = None,
                       parametri: Mapping | None = None, *, giorni: int | None = None) -> pd.DataFrame:
    """Domanda per comune di residenza: accessi, compatibili, non classificabili, valori annui, tasso, territorio.

    - valori annui = valori del periodo x 365 / giorni del periodo (dai dati, o `giorni`);
    - tasso_annuo = accessi annui / popolazione x territorio.tasso_per (1.000);
    - province di analisi = territorio.province_analisi, oppure le province più piccole in numero che
      coprono territorio.quota_accessi_province (0,8) degli accessi dei residenti;
    - in_territorio = provincia di analisi e tasso_annuo >= rete.tasso_minimo_territorio.
      Gli altri comuni sono domanda esterna (non scelgono le sedi).
    - domanda = compatibili annui (tutti gli accessi annui se la fact non è classificata).
    """
    p = _parametri_completi(parametri)
    f = fact_classificata
    if "comune_residenza" not in f.columns:
        raise ValueError("Manca la colonna comune_residenza.")
    n_giorni = int(giorni) if giorni else _giorni_periodo(f)
    fattore = 365.0 / n_giorni
    tasso_per = float(_val(p, "territorio", "tasso_per", predefinito=1000))
    soglia = float(_val(p, "rete", "tasso_minimo_territorio", predefinito=50))
    rif = _comuni_rif(comuni)

    cod = _codice_istat(f["comune_residenza"])
    valido = cod.notna().to_numpy()
    classificata = "cdc_classe" in f.columns
    if classificata:
        classe = f["cdc_classe"].astype("string")
        comp = classe.eq(CDC_CLASSI[0]).fillna(False).to_numpy(dtype=bool)
        ncl = classe.eq(CDC_CLASSI[1]).fillna(False).to_numpy(dtype=bool)
    else:
        comp = ncl = np.zeros(len(f), dtype=bool)
    if "valore_prestazioni_eur" in f.columns:
        valore = np.nan_to_num(_num(f["valore_prestazioni_eur"].to_numpy()), nan=0.0)
    else:
        valore = np.zeros(len(f))

    idx, uniq = pd.factorize(cod[valido])
    nu = len(uniq)
    agg = pd.DataFrame({
        "cod_istat": pd.array(np.asarray(uniq, dtype=object), dtype="string"),
        "accessi": np.bincount(idx, minlength=nu).astype(np.int64),
        "compatibili": np.bincount(idx, weights=comp[valido], minlength=nu).astype(np.int64),
        "non_classificabili": np.bincount(idx, weights=ncl[valido], minlength=nu).astype(np.int64),
        "valore_compatibili": np.bincount(idx, weights=np.where(comp, valore, 0.0)[valido], minlength=nu),
    })
    agg = agg.merge(rif[["cod_istat", "sigla_prov"]], on="cod_istat", how="left")
    province, da_parametri, non_trovate = _province_analisi(p, rif, agg.groupby("sigla_prov")["accessi"].sum())

    sel = rif["sigla_prov"].isin(province).fillna(False) | rif["cod_istat"].isin(agg["cod_istat"]).fillna(False)
    base_cols = [c for c in ("cod_istat", "comune", "sigla_prov", "provincia", "cod_prov", "cod_reg", "regione",
                             "lat", "lon", "pop_tot") if c in rif.columns]
    tab = rif.loc[sel, base_cols].merge(agg.drop(columns="sigla_prov"), on="cod_istat", how="outer")
    for c in ("accessi", "compatibili", "non_classificabili"):
        tab[c] = tab[c].fillna(0).astype(np.int64)
    tab["valore_compatibili"] = tab["valore_compatibili"].fillna(0.0)
    tab = tab.rename(columns={"pop_tot": "popolazione"})
    tab["popolazione"] = pd.array(_num(tab["popolazione"].to_numpy()), dtype="Float64").round().astype("Int64")

    pop = _num(tab["popolazione"].to_numpy())
    tab["accessi_annui"] = tab["accessi"] * fattore
    tab["compatibili_annui"] = tab["compatibili"] * fattore
    tab["non_classificabili_annui"] = tab["non_classificabili"] * fattore
    tab["valore_compatibili_annuo"] = tab["valore_compatibili"] * fattore
    with np.errstate(divide="ignore", invalid="ignore"):
        tab["tasso_annuo"] = np.where(pop > 0, tab["accessi_annui"].to_numpy() / pop * tasso_per, np.nan)
    riconosciuto = tab["cod_istat"].isin(rif["cod_istat"]).fillna(False).to_numpy()
    in_prov = tab["sigla_prov"].isin(province).fillna(False).to_numpy() & riconosciuto
    in_terr = in_prov & (np.nan_to_num(tab["tasso_annuo"].to_numpy(), nan=-1.0) >= soglia)
    tab["in_provincia_analisi"] = in_prov
    tab["in_territorio"] = in_terr
    tab["gruppo"] = pd.array(np.select([~riconosciuto, in_terr, in_prov],
                                       [GRUPPO_NON_RICONOSCIUTO, GRUPPO_TERRITORIO, GRUPPO_SOTTO_SOGLIA],
                                       GRUPPO_ALTRA_PROVINCIA), dtype="string")
    tab["domanda"] = tab["compatibili_annui"] if classificata else tab["accessi_annui"]
    tab = tab.drop(columns="valore_compatibili").sort_values("cod_istat", kind="stable").reset_index(drop=True)

    tab.attrs.update({
        "giorni": n_giorni, "fattore_annuo": fattore, "province_analisi": province,
        "province_da_parametri": da_parametri, "province_non_trovate": non_trovate,
        "tasso_minimo": soglia, "tasso_per": tasso_per, "classificata": classificata,
        "accessi_totali": int(len(f)), "accessi_annui_totali": float(len(f) * fattore),
        "accessi_senza_comune": int((~valido).sum()), "codici_non_riconosciuti": int((~riconosciuto).sum()),
        "quota_accessi_province": float(tab.loc[in_prov, "accessi"].sum() / max(int(tab["accessi"].sum()), 1)),
    })
    return tab


def profilo_domanda(fact_classificata: pd.DataFrame, per_comune: bool = False, *,
                    solo_compatibili: bool = True) -> pd.DataFrame:
    """Quota della domanda per giorno della settimana (1 lun .. 7 dom) x ora (0-23), da passare a `valuta_rete`.

    Con `per_comune` una riga per comune x giorno x ora con accessi > 0 (quota sul totale del comune).
    Usa solo gli accessi compatibili se la fact è classificata.
    """
    f = fact_classificata
    gs, ora = _giorno_settimana(f), _ora(f)
    sel = (gs >= 1) & (ora >= 0)
    if solo_compatibili and "cdc_classe" in f.columns:
        sel &= f["cdc_classe"].astype("string").eq(CDC_CLASSI[0]).fillna(False).to_numpy(dtype=bool)
    slot = (gs - 1) * 24 + ora
    if not per_comune:
        cnt = np.bincount(slot[sel], minlength=SLOT_SETTIMANA).astype(float)
        tot = cnt.sum()
        return pd.DataFrame({"giorno_settimana": np.repeat(np.arange(1, 8), 24), "ora": np.tile(np.arange(24), 7),
                             "accessi": cnt.astype(np.int64), "quota": cnt / tot if tot > 0 else 1 / SLOT_SETTIMANA})
    cod = _codice_istat(f["comune_residenza"])
    sel &= cod.notna().to_numpy()
    idx, uniq = pd.factorize(cod[sel])
    chiave = idx * SLOT_SETTIMANA + slot[sel]
    cnt = np.bincount(chiave, minlength=len(uniq) * SLOT_SETTIMANA)
    nz = np.flatnonzero(cnt)
    tot = np.bincount(idx, minlength=len(uniq)).astype(float)
    return pd.DataFrame({
        "cod_istat": pd.array(np.asarray(uniq, dtype=object)[nz // SLOT_SETTIMANA], dtype="string"),
        "giorno_settimana": (nz % SLOT_SETTIMANA) // 24 + 1,
        "ora": nz % 24,
        "accessi": cnt[nz].astype(np.int64),
        "quota": cnt[nz] / tot[nz // SLOT_SETTIMANA],
    })


# ---------------------------------------------------------------------------------------------
# Distanze e candidati
# ---------------------------------------------------------------------------------------------

def _punti(df: pd.DataFrame) -> pd.DataFrame:
    col = _colonna(df, "cod_istat", "codice", "sede", "origine")
    if col is None:
        raise ValueError("Serve una colonna di codici (cod_istat o codice).")
    lat, lon = _colonna(df, "lat", "latitudine"), _colonna(df, "lon", "longitudine")
    out = pd.DataFrame({
        "codice": _codice_istat(df[col]).to_numpy(),
        "lat": _num(df[lat].to_numpy()) if lat else np.nan,
        "lon": _num(df[lon].to_numpy()) if lon else np.nan,
    })
    out["codice"] = out["codice"].astype("string")
    return out.dropna(subset=["codice"]).drop_duplicates("codice").reset_index(drop=True)


def _allinea_a(valori: pd.Series, noti: pd.Index) -> pd.Series:
    v = _testo(valori)
    z = _codice_istat(v)
    return v.where(v.isin(noti).fillna(False), z)


def matrice_distanze(origini: pd.DataFrame, destinazioni: pd.DataFrame, parametri: Mapping | None = None,
                     matrice_utente: pd.DataFrame | None = None, *, distanza_max: float | None = None,
                     blocco: int = 2_000_000) -> pd.DataFrame:
    """Distanze in formato lungo: origine, destinazione, km, minuti, fonte.

    Stima: linea d'aria (haversine) x rete.fattore_strada; minuti = km / rete.velocita_kmh x 60.
    `matrice_utente` (origine, destinazione, km e/o minuti) sostituisce la stima per le coppie presenti;
    le coppie mancanti restano stimate. Se l'utente dà solo i km, i minuti si ricavano dalla velocità.
    `distanza_max` (km stimati) tiene solo le coppie vicine: utile per una regione intera. Il calcolo
    procede a blocchi di righe (`blocco` coppie alla volta), quindi la memoria resta limitata.
    """
    p = _parametri_completi(parametri)
    fattore = float(_val(p, "rete", "fattore_strada", predefinito=1.3))
    v = float(_val(p, "rete", "velocita_kmh", predefinito=45))
    o, d = _punti(origini), _punti(destinazioni)
    n, m = len(o), len(d)
    cod_o, cod_d = o["codice"].to_numpy(dtype=object), d["codice"].to_numpy(dtype=object)
    passo = max(1, int(blocco) // max(m, 1))
    pezzi_i, pezzi_j, pezzi_km = [], [], []
    for a in range(0, n, passo):
        b = min(n, a + passo)
        km_b = _haversine(o["lat"].to_numpy()[a:b], o["lon"].to_numpy()[a:b], d["lat"], d["lon"]) * fattore
        if distanza_max is None:
            ii, jj = np.divmod(np.arange(km_b.size), m)
        else:
            ii, jj = np.nonzero(km_b <= float(distanza_max) + 1e-9)
        pezzi_i.append(ii + a)
        pezzi_j.append(jj)
        pezzi_km.append(km_b[ii, jj])
    ii = np.concatenate(pezzi_i) if pezzi_i else np.array([], dtype=np.int64)
    jj = np.concatenate(pezzi_j) if pezzi_j else np.array([], dtype=np.int64)
    km = np.concatenate(pezzi_km) if pezzi_km else np.array([], dtype=float)
    out = pd.DataFrame({
        "origine": pd.array(cod_o[ii], dtype="string"),
        "destinazione": pd.array(cod_d[jj], dtype="string"),
        "km": km,
        "minuti": km / v * 60.0,
    })
    utente = np.zeros(len(out), dtype=bool)
    if matrice_utente is not None and len(matrice_utente):
        noti = pd.Index(o["codice"]).union(pd.Index(d["codice"]))
        mu = pd.DataFrame({
            "origine": _allinea_a(matrice_utente["origine"], noti).to_numpy(),
            "destinazione": _allinea_a(matrice_utente["destinazione"], noti).to_numpy(),
            "_km": _num(matrice_utente["km"].to_numpy()) if "km" in matrice_utente else np.nan,
            "_min": _num(matrice_utente["minuti"].to_numpy()) if "minuti" in matrice_utente else np.nan,
        })
        mu[["origine", "destinazione"]] = mu[["origine", "destinazione"]].astype("string")
        mu = mu.dropna(subset=["origine", "destinazione"]).drop_duplicates(["origine", "destinazione"])
        mu = mu[mu["origine"].isin(o["codice"]).to_numpy() & mu["destinazione"].isin(d["codice"]).to_numpy()]
        # outer: una coppia data dall'utente resta anche se la stima la scarterebbe (oltre distanza_max)
        out = out.merge(mu, on=["origine", "destinazione"], how="outer")
        uk, um = out["_km"].notna().to_numpy(), out["_min"].notna().to_numpy()
        km_u, min_u = out["_km"].to_numpy(dtype=float), out["_min"].to_numpy(dtype=float)
        km_s, min_s = out["km"].to_numpy(dtype=float), out["minuti"].to_numpy(dtype=float)
        out["km"] = np.where(uk, km_u, km_s)
        out["minuti"] = np.where(um, min_u, np.where(uk, km_u / v * 60.0, min_s))
        utente = uk | um
        out = out.drop(columns=["_km", "_min"])
    out["fonte"] = pd.Categorical(np.where(utente, "utente", "stima"), categories=["stima", "utente"])
    tieni = out["km"].notna().to_numpy() | out["minuti"].notna().to_numpy()
    if distanza_max is not None:
        km_f = out["km"].to_numpy(dtype=float)
        tieni &= ~(km_f > float(distanza_max) + 1e-9)   # i km mancanti (solo minuti) restano
    return out[tieni].reset_index(drop=True)


def risolvi_comuni(nomi_o_codici: Iterable | str, comuni: pd.DataFrame | None = None) -> tuple[list[str], list[str]]:
    """Codici ISTAT da codici o nomi di comuni. Restituisce (codici trovati, voci non trovate).

    Codici: anche senza zeri iniziali; i codici storici vengono tradotti nel codice attuale.
    Nomi: senza differenze di maiuscole, accenti, apostrofi; "Nome (XX)" indica la provincia per gli omonimi;
    se il nome non c'è si prova una somiglianza (difflib >= 0,85). Gli omonimi senza provincia restano non trovati.
    """
    if nomi_o_codici is None:
        return [], []
    voci = [nomi_o_codici] if isinstance(nomi_o_codici, str) else list(nomi_o_codici)
    if not voci:
        return [], []
    rif = _comuni_rif(comuni)
    codici_noti = set(rif["cod_istat"].dropna())
    st = riferimenti.codici_storici()
    storici = dict(zip(_codice_istat(st["cod_istat_storico"]), _codice_istat(st["cod_istat"]), strict=False))
    indice: dict[str, list[tuple[str, str]]] = {}
    for col in ("comune", "comune_alt"):
        if col not in rif.columns:
            continue
        sub = rif[["cod_istat", "sigla_prov", col]].dropna(subset=[col])
        for cod, sig, nome in zip(sub["cod_istat"], sub["sigla_prov"], sub[col], strict=False):
            for parte in str(nome).split("/"):
                lst = indice.setdefault(normalizza_nome(parte), [])
                if (cod, sig) not in lst:
                    lst.append((cod, None if pd.isna(sig) else str(sig)))
    trovati: list[str] = []
    non_trovati: list[str] = []
    for voce in voci:
        if voce is None or (isinstance(voce, float) and math.isnan(voce)):
            continue
        s = re.sub(r"^(\d+)\.0$", r"\1", str(voce).strip())
        if not s:
            continue
        if s.isdigit():
            c = s.zfill(6)
            c = c if c in codici_noti else storici.get(c, c)
            if c in codici_noti:
                trovati.append(c)
            else:
                non_trovati.append(s)
            continue
        m = re.match(r"^(.*?)\s*\(([A-Za-z]{2})\)\s*$", s)
        nome, sigla = (m.group(1), m.group(2).upper()) if m else (s, None)
        chiave = normalizza_nome(nome)
        cand = indice.get(chiave)
        if not cand:
            simili = difflib.get_close_matches(chiave, list(indice), n=1, cutoff=0.85)
            cand = indice[simili[0]] if simili else []
        if sigla:
            cand = [x for x in cand if x[1] == sigla]
        if len(cand) == 1:
            trovati.append(cand[0][0])
        elif len(cand) > 1:
            non_trovati.append(f"{s} (omonimi: {', '.join(sorted(str(x[1]) for x in cand))})")
        else:
            non_trovati.append(s)
    return list(dict.fromkeys(trovati)), non_trovati


def _sedi_aree_isolate(terr: pd.DataFrame, rif: pd.DataFrame, scelte: list[str], dmax: float,
                       fattore: float) -> list[str]:
    """Candidati in più per i comuni che non hanno nessun candidato entro `dmax` km stimati.

    Per ogni comune isolato (dal più popoloso) si aggiunge, tra i comuni del territorio entro `dmax`,
    quello che raggiunge più comuni isolati; a parità, il più popoloso. Così la rete resta possibile
    anche nelle aree montane o poco abitate, con il minimo di candidati in più.
    """
    cod = _codice_istat(terr["cod_istat"]).reset_index(drop=True)
    coord = rif.drop_duplicates("cod_istat").set_index("cod_istat")[["lat", "lon"]]
    coord = coord.reindex(pd.Index(cod.astype("string"), dtype="string"))
    lat, lon = _num(coord["lat"].to_numpy()), _num(coord["lon"].to_numpy())
    pop = _num(terr["popolazione"].to_numpy()) if "popolazione" in terr.columns else np.zeros(len(terr))
    pop = np.nan_to_num(pop, nan=0.0)
    ok = np.isfinite(lat) & np.isfinite(lon) & cod.notna().to_numpy()
    if not ok.any():
        return []
    idx = np.flatnonzero(ok)
    codici = cod.to_numpy()[idx]
    la, lo, po = lat[idx], lon[idx], pop[idx]
    sel = np.isin(codici, scelte)
    if sel.any():
        isolati = (_haversine(la, lo, la[sel], lo[sel]) * fattore).min(axis=1) > dmax + 1e-9
    else:
        isolati = np.ones(len(idx), dtype=bool)
    if not isolati.any():
        return []
    iso = np.flatnonzero(isolati)
    vicini = _haversine(la[iso], lo[iso], la, lo) * fattore <= dmax + 1e-9     # isolati x territorio
    aperti = np.ones(len(iso), dtype=bool)
    aggiunte: list[str] = []
    for r in np.argsort(-po[iso], kind="stable"):
        if not aperti[r]:
            continue
        possibili = np.flatnonzero(vicini[r])
        if not len(possibili):
            continue
        copre = vicini[aperti][:, possibili].sum(axis=0)
        j = possibili[np.lexsort((-po[possibili], -copre))[0]]
        aggiunte.append(str(codici[j]))
        aperti &= ~vicini[:, j]
    return aggiunte


def candidati(domanda: pd.DataFrame, comuni: pd.DataFrame | None = None, parametri: Mapping | None = None, *,
              elenco: Iterable | None = None, obbligate: Iterable | None = None) -> pd.DataFrame:
    """Comuni candidati a sede: nel territorio con popolazione >= rete.popolazione_minima_sede,
    più rete.sedi_obbligate (codici o nomi). `elenco` sostituisce la regola della popolazione.

    Se rete.copri_aree_isolate è vero (predefinito), i comuni senza candidati entro rete.distanza_massima_km
    ricevono un candidato in più (motivo "area isolata"): vedi `_sedi_aree_isolate`.
    """
    p = _parametri_completi(parametri)
    pop_min = float(_val(p, "rete", "popolazione_minima_sede", predefinito=5000))
    rif = _comuni_rif(comuni)
    non_trovati: list[str] = []
    terr = domanda
    if "in_territorio" in domanda.columns:
        terr = domanda[domanda["in_territorio"].fillna(False).astype(bool).to_numpy()]
    if elenco is not None:
        base, nt = risolvi_comuni(elenco, comuni)
        non_trovati += nt
        motivo_base = "elenco"
    else:
        pop = _num(terr["popolazione"].to_numpy()) if "popolazione" in terr.columns else np.zeros(len(terr))
        base = _codice_istat(terr["cod_istat"])[pop >= pop_min].dropna().tolist()
        motivo_base = "popolazione"
    obb_in = _val(p, "rete", "sedi_obbligate", predefinito=[]) if obbligate is None else obbligate
    obb, nt = risolvi_comuni(obb_in or [], comuni)
    non_trovati += nt
    isolate: list[str] = []
    dmax = _val(p, "rete", "distanza_massima_km", predefinito=None)
    if elenco is None and dmax is not None and bool(_val(p, "rete", "copri_aree_isolate", predefinito=True)):
        isolate = _sedi_aree_isolate(terr, rif, list(dict.fromkeys(base + obb)), float(dmax),
                                     float(_val(p, "rete", "fattore_strada", predefinito=1.3)))
    codici = list(dict.fromkeys(base + obb + isolate))
    info = rif.set_index("cod_istat")
    info = info.reindex(pd.Index(codici, dtype="string"))
    out = pd.DataFrame({
        "cod_istat": pd.array(codici, dtype="string"),
        "comune": info["comune"].astype("string").to_numpy(),
        "sigla_prov": info["sigla_prov"].astype("string").to_numpy(),
        "lat": _num(info["lat"].to_numpy()),
        "lon": _num(info["lon"].to_numpy()),
        "popolazione": pd.array(_num(info["pop_tot"].to_numpy()), dtype="Float64").round().astype("Int64"),
        "obbligata": [c in obb for c in codici],
        "motivo": pd.array([("obbligata" if c in obb else "area isolata" if c in isolate and c not in base
                             else motivo_base) for c in codici], dtype="string"),
    })
    out["comune"] = out["comune"].astype("string")
    out["sigla_prov"] = out["sigla_prov"].astype("string")
    out.attrs["non_trovati"] = non_trovati
    return out


# ---------------------------------------------------------------------------------------------
# Modelli di localizzazione
# ---------------------------------------------------------------------------------------------

def _tabella_domanda(domanda: pd.DataFrame | pd.Series) -> pd.DataFrame:
    """cod_istat, peso, popolazione, nome, lat, lon (solo territorio, codici unici)."""
    if isinstance(domanda, pd.Series):
        cod = _codice_istat(pd.Series(domanda.index.astype(str), dtype="string"))
        df = pd.DataFrame({"cod_istat": cod.to_numpy(), "peso": _num(domanda.to_numpy())})
    else:
        d = domanda
        if "in_territorio" in d.columns:
            d = d[d["in_territorio"].fillna(False).astype(bool).to_numpy()]
        col = _colonna(d, "cod_istat", "codice")
        if col is None:
            raise ValueError("La domanda deve avere la colonna cod_istat.")
        pcol = _colonna(d, "domanda", "compatibili_annui", "peso")
        df = pd.DataFrame({"cod_istat": _codice_istat(d[col]).to_numpy(),
                           "peso": _num(d[pcol].to_numpy()) if pcol else 1.0})
        for nuovo, vecchi in (("popolazione", ("popolazione", "pop_tot")), ("nome", ("comune", "nome")),
                              ("lat", ("lat",)), ("lon", ("lon",)), ("compatibili_annui", ("compatibili_annui",)),
                              ("valore_compatibili_annuo", ("valore_compatibili_annuo",))):
            c = _colonna(d, *vecchi)
            if c is not None:
                df[nuovo] = d[c].to_numpy() if nuovo == "nome" else _num(d[c].to_numpy())
    df["cod_istat"] = df["cod_istat"].astype("string")
    df["peso"] = np.nan_to_num(df["peso"].to_numpy(dtype=float), nan=0.0)
    df = df.dropna(subset=["cod_istat"]).drop_duplicates("cod_istat").reset_index(drop=True)
    for c in ("popolazione", "lat", "lon", "compatibili_annui", "valore_compatibili_annuo"):
        if c not in df.columns:
            df[c] = np.nan
    if "nome" not in df.columns:
        df["nome"] = pd.NA
    df["nome"] = df["nome"].astype("string")
    return df


def _coppie(distanze: pd.DataFrame, colonna: str) -> pd.DataFrame:
    if colonna not in distanze.columns:
        raise ValueError(f"La matrice delle distanze non ha la colonna {colonna}.")
    cols = ["origine", "destinazione"] + [c for c in ("km", "minuti") if c in distanze.columns]
    if colonna not in cols:
        cols.append(colonna)
    d = distanze[cols].copy()
    d["origine"] = _codice_istat(d["origine"])
    d["destinazione"] = _codice_istat(d["destinazione"])
    d = d.dropna(subset=["origine", "destinazione", colonna])
    return d.drop_duplicates(["origine", "destinazione"])


class _Problema:
    """Domanda e distanze già indicizzate, riusabili per più valori di k."""

    def __init__(self, domanda, distanze, colonna: str = "km", distanza_max: float | None = None):
        self.dom = _tabella_domanda(domanda)
        self.colonna = colonna
        self.distanza_max = distanza_max
        self.coppie = _coppie(distanze, colonna)
        codici = pd.Index(self.dom["cod_istat"])
        self.coppie = self.coppie[self.coppie["origine"].isin(codici).to_numpy()].reset_index(drop=True)
        self.cand = pd.Index(sorted(self.coppie["destinazione"].unique()), dtype="string")
        self.n, self.m = len(codici), len(self.cand)
        ii = codici.get_indexer(self.coppie["origine"])
        jj = self.cand.get_indexer(self.coppie["destinazione"])
        dd = self.coppie[colonna].to_numpy(dtype=float)
        amm = np.isfinite(dd)
        if distanza_max is not None:
            amm &= dd <= float(distanza_max) + 1e-9
        self.ii, self.jj, self.dd = ii[amm], jj[amm], dd[amm]
        self.w = self.dom["peso"].to_numpy(dtype=float)

    def senza_candidati(self) -> list[str]:
        ha = np.bincount(self.ii, minlength=self.n) > 0
        return self.dom["cod_istat"][~ha].tolist()

    def densa(self) -> np.ndarray:
        dmat = np.full((self.n, self.m), np.inf)
        dmat[self.ii, self.jj] = self.dd
        return dmat


def _risultato_vuoto(stato: str, messaggio: str, k: int, t0: float, metodo: str = "") -> dict:
    return {"stato": stato, "risolto": False, "messaggio": messaggio, "metodo": metodo, "k": k, "sedi": [],
            "assegnazione": pd.DataFrame({"comune": pd.Series(dtype="string"), "sede": pd.Series(dtype="string"),
                                          "km": pd.Series(dtype="float64")}),
            "obiettivo": math.nan, "secondi": time.perf_counter() - t0, "n_variabili": 0}


def _assegna_vicina(coppie: pd.DataFrame, codici: pd.Series, sedi: Sequence[str], colonna: str) -> pd.DataFrame:
    """Ogni comune alla sede scelta più vicina (a parità di distanza, il codice sede più basso)."""
    sub = coppie[coppie["destinazione"].isin(list(sedi)).to_numpy() & coppie["origine"].isin(codici).to_numpy()]
    sub = sub.sort_values(["origine", colonna, "destinazione"], kind="stable").drop_duplicates("origine")
    base = pd.DataFrame({"comune": pd.array(codici, dtype="string")})
    sub = sub.rename(columns={"origine": "comune", "destinazione": "sede"})
    keep = ["comune", "sede"] + [c for c in ("km", "minuti", "stimata") if c in sub.columns]
    if colonna not in keep:
        keep.append(colonna)
    return base.merge(sub[keep], on="comune", how="left")


def _chiudi(pb: _Problema, sedi: list[str], stato: str, metodo: str, messaggio: str, k: int, t0: float,
            n_var: int) -> dict:
    sedi = sorted(sedi)
    ass = _assegna_vicina(pb.coppie, pb.dom["cod_istat"], sedi, pb.colonna)
    ass["domanda"] = pb.w
    d = ass[pb.colonna].to_numpy(dtype=float)
    if np.isnan(d).any():
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, "Alcuni comuni non hanno distanza verso le sedi scelte.",
                                k, t0, metodo)
    return {"stato": stato, "risolto": True, "messaggio": messaggio, "metodo": metodo, "k": k, "sedi": sedi,
            "assegnazione": ass, "obiettivo": float(np.sum(pb.w * d)), "secondi": time.perf_counter() - t0,
            "n_variabili": n_var}


def _forzate(obbligate, candidati_noti: pd.Index) -> list[str]:
    """Sedi obbligate come codici: i codici dei candidati restano, gli altri valori (nomi, codici senza zeri,
    codici storici) passano da `risolvi_comuni`; le voci non trovate restano come sono e fanno fallire i controlli."""
    voci = [obbligate] if isinstance(obbligate, str) else list(obbligate or [])
    out: list[str] = []
    for v in voci:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            continue
        s = str(v).strip()
        if s in candidati_noti:
            out.append(s)
            continue
        trovati, _ = risolvi_comuni([s])
        out.append(trovati[0] if trovati else s)
    return list(dict.fromkeys(out))


def _controlli(pb: _Problema, k: int, forzate: list[str], t0: float) -> tuple[dict | None, np.ndarray]:
    if pb.n == 0:
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, "Nessun comune con domanda.", k, t0), np.array([])
    if pb.m == 0:
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, "Nessun candidato nella matrice delle distanze.", k, t0), \
            np.array([])
    if k > pb.m:
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, f"k = {k} è maggiore dei candidati ({pb.m}).", k, t0), \
            np.array([])
    fi = pb.cand.get_indexer(pd.Index(forzate, dtype="string")) if forzate else np.array([], dtype=np.int64)
    if (fi < 0).any():
        mancanti = [f for f, i in zip(forzate, fi, strict=False) if i < 0]
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, "Sedi obbligate senza distanze nella matrice: "
                                + ", ".join(mancanti) + ".", k, t0), fi
    if len(set(fi.tolist())) > k:
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, f"Le sedi obbligate ({len(set(fi.tolist()))}) sono più di k = {k}.",
                                k, t0), fi
    senza = pb.senza_candidati()
    if senza:
        lim = f" entro {_it(pb.distanza_max)} km" if pb.distanza_max is not None else ""
        esempi = ", ".join(senza[:10]) + (" ..." if len(senza) > 10 else "")
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, f"{len(senza)} comuni senza candidati{lim} ({esempi}).",
                                k, t0), fi
    return None, np.unique(fi)


def _milp_pmedian(pb: _Problema, k: int, fi: np.ndarray, tempo_max_s: float):
    from scipy import sparse
    from scipy.optimize import Bounds, LinearConstraint, milp

    n, m, nx = pb.n, pb.m, len(pb.ii)
    ar = np.arange(nx)
    righe = np.concatenate([pb.ii, n + ar, n + ar, np.full(m, n + nx)])
    col = np.concatenate([ar, ar, nx + pb.jj, nx + np.arange(m)])
    val = np.concatenate([np.ones(nx), np.ones(nx), -np.ones(nx), np.ones(m)])
    a = sparse.csr_array((val, (righe, col)), shape=(n + nx + 1, nx + m))
    lb = np.concatenate([np.ones(n), np.full(nx, -np.inf), [k]])
    ub = np.concatenate([np.ones(n), np.zeros(nx), [k]])
    costo = np.concatenate([(pb.w[pb.ii] + EPS_PESO) * pb.dd, np.zeros(m)])
    lo_var = np.zeros(nx + m)
    lo_var[nx + fi] = 1.0
    integ = np.concatenate([np.zeros(nx), np.ones(m)])
    res = milp(costo, constraints=LinearConstraint(a, lb, ub), integrality=integ,
               bounds=Bounds(lo_var, np.ones(nx + m)),
               options={"time_limit": float(tempo_max_s), "mip_rel_gap": 1e-6, "disp": False})
    sedi = None if res.x is None else np.flatnonzero(res.x[nx:] > 0.5)
    return res.status, sedi, nx + m


def _milp_copertura_minima(pb: _Problema, fi: np.ndarray, tempo_max_s: float) -> int | None:
    """Numero minimo di sedi perché ogni comune abbia una sede entro la distanza massima (set covering)."""
    from scipy import sparse
    from scipy.optimize import Bounds, LinearConstraint, milp

    if pb.n == 0 or pb.m == 0 or pb.senza_candidati():
        return None
    a = sparse.csr_array((np.ones(len(pb.ii)), (pb.ii, pb.jj)), shape=(pb.n, pb.m))
    lo = np.zeros(pb.m)
    lo[fi] = 1.0
    res = milp(np.ones(pb.m), constraints=LinearConstraint(a, np.ones(pb.n), np.full(pb.n, np.inf)),
               integrality=np.ones(pb.m), bounds=Bounds(lo, np.ones(pb.m)),
               options={"time_limit": float(tempo_max_s), "disp": False})
    if res.x is None or res.status not in (0, 1):
        return None
    return int(round(float(np.sum(res.x > 0.5))))


def k_minimo(domanda, distanze: pd.DataFrame, distanza_max: float | None = None, obbligate: Sequence[str] = (), *,
             colonna: str = "km", tempo_max_s: float = 60.0) -> int | None:
    """Il numero più piccolo di sedi con cui ogni comune del territorio ha una sede entro `distanza_max`.

    Problema di copertura di insiemi (MILP). None se qualche comune non ha candidati entro la distanza.
    Senza `distanza_max` vale 1 (una sola sede raggiunge tutti), più le sedi obbligate.
    """
    pb = _Problema(domanda, distanze, colonna, distanza_max)
    fi = pb.cand.get_indexer(pd.Index(_forzate(obbligate, pb.cand), dtype="string"))
    fi = np.unique(fi[fi >= 0])
    return _milp_copertura_minima(pb, fi, tempo_max_s)


BUDGET_EURISTICA = 5e7   # n x m x k x ripartenze: limita le ripartenze casuali sui modelli grandi


def _euristica_pmedian(dmat: np.ndarray, w: np.ndarray, k: int, fi: np.ndarray, max_passi: int = 50,
                       ripartenze: int | None = None, seme: int = 0):
    """Greedy (aggiunta) + scambi di Teitz-Bart, più alcune ripartenze casuali (riproducibili).

    Restituisce gli indici delle sedi o None se nessuna soluzione trovata serve tutti i comuni.
    """
    n, m = dmat.shape
    finito = np.isfinite(dmat)
    grande = (float(dmat[finito].max()) if finito.any() else 1.0) * 1e3 + 1e3
    dp = np.where(finito, dmat, grande)
    wq = w + EPS_PESO
    fisse = [int(j) for j in dict.fromkeys(int(x) for x in fi)]
    scelte = list(fisse)
    cur = dp[:, scelte].min(axis=1) if scelte else np.full(n, grande * 10)
    while len(scelte) < k:
        tot = wq @ np.minimum(cur[:, None], dp)
        tot[scelte] = np.inf
        j = int(np.argmin(tot))
        scelte.append(j)
        cur = np.minimum(cur, dp[:, j])
    migliori, costo_min = _scambi(dp, wq, scelte, set(fisse), max_passi, grande)
    if ripartenze is None:
        ripartenze = int(np.clip(BUDGET_EURISTICA // max(n * m * k, 1), 0, 10))
    libere = np.setdiff1d(np.arange(m), fisse)
    rng = np.random.default_rng(seme)
    for _ in range(ripartenze if len(libere) > k - len(fisse) else 0):
        inizio = fisse + rng.choice(libere, k - len(fisse), replace=False).tolist()
        s, c = _scambi(dp, wq, inizio, set(fisse), max_passi, grande)
        if c < costo_min - 1e-9 * max(1.0, abs(costo_min)):
            migliori, costo_min = s, c
    if dp[:, migliori].min(axis=1).max() >= grande:
        return None
    return np.array(sorted(migliori))


def _scambi(dp: np.ndarray, wq: np.ndarray, scelte: list[int], fisse: set[int], max_passi: int,
            grande: float) -> tuple[list[int], float]:
    """Ricerca locale di Teitz-Bart: per ogni sede, il miglior scambio con un candidato non scelto."""
    n = dp.shape[0]
    scelte = list(scelte)
    costo = float(wq @ dp[:, scelte].min(axis=1))
    for _ in range(max_passi):
        migliorato = False
        for pos in range(len(scelte)):
            if scelte[pos] in fisse:
                continue
            sub = dp[:, scelte]
            i1 = np.argmin(sub, axis=1)
            d1 = sub[np.arange(n), i1]
            d2 = np.partition(sub, 1, axis=1)[:, 1] if len(scelte) > 1 else np.full(n, grande * 10)
            base = np.where(i1 == pos, d2, d1)
            tot = wq @ np.minimum(base[:, None], dp)
            tot[scelte] = np.inf
            j = int(np.argmin(tot))
            if tot[j] < costo - 1e-9 * max(1.0, abs(costo)):
                scelte[pos] = j
                costo = float(tot[j])
                migliorato = True
        if not migliorato:
            break
    return scelte, costo


def _risolvi_pmedian(pb: _Problema, k: int, obbligate, metodo: str, tempo_max_s: float,
                     max_variabili: int) -> dict:
    t0 = time.perf_counter()
    k = int(k)
    if k < 1:
        raise ValueError("k deve essere almeno 1.")
    forzate = _forzate(obbligate, pb.cand)
    errore, fi = _controlli(pb, k, forzate, t0)
    if errore is not None:
        return errore
    n_var = len(pb.ii) + pb.m
    usa_milp = metodo == "esatto" or (metodo == "auto" and n_var <= max_variabili)
    nota = ""
    if usa_milp:
        stato, sedi, n_var = _milp_pmedian(pb, k, fi, tempo_max_s)
        if stato == 0 and sedi is not None:
            return _chiudi(pb, pb.cand[sedi].tolist(), STATO_OTTIMO, "milp", "Soluzione ottima (MILP).", k, t0, n_var)
        if stato == 1 and sedi is not None and len(sedi) == k:
            return _chiudi(pb, pb.cand[sedi].tolist(), STATO_AMMISSIBILE, "milp",
                           f"Limite di tempo ({_it(tempo_max_s)} s): soluzione valida ma non provata ottima.",
                           k, t0, n_var)
        if stato == 2:
            lim = f" entro {_it(pb.distanza_max)} km" if pb.distanza_max is not None else ""
            return _risultato_vuoto(STATO_NON_RISOLVIBILE, f"Nessuna rete con {k} sedi serve tutti i comuni{lim}.",
                                    k, t0, "milp")
        nota = "Il MILP non ha trovato una soluzione nel tempo massimo: si usa l'euristica. "
    else:
        nota = (f"Modello troppo grande per il MILP ({n_var} variabili > {max_variabili}): "
                if metodo == "auto" else "")
    sedi = _euristica_pmedian(pb.densa(), pb.w, k, fi)
    if sedi is None:
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, nota + "L'euristica non trova una rete che serva tutti i "
                                "comuni entro la distanza massima.", k, t0, "euristica")
    return _chiudi(pb, pb.cand[sedi].tolist(), STATO_EURISTICA, "euristica",
                   nota + "Soluzione euristica (greedy + scambi): buona ma non provata ottima.", k, t0, n_var)


def p_median(domanda, distanze: pd.DataFrame, k: int, obbligate: Sequence[str] = (),
             distanza_max: float | None = None, *, colonna: str = "km", metodo: str = "auto",
             tempo_max_s: float = 120.0, max_variabili: int = MAX_VARIABILI_MILP) -> dict:
    """p-median esatto (MILP, scipy.optimize.milp / HiGHS): k sedi che minimizzano la distanza pesata.

    min somma (w_i + 1e-4) d_ij x_ij; somma_j x_ij = 1; x_ij <= y_j; somma y_j = k; y_j = 1 per le obbligate;
    le coppie oltre `distanza_max` sono escluse. I candidati sono le destinazioni della matrice `distanze`.
    `metodo`: "auto" (MILP, oppure euristica se il modello supera `max_variabili`), "esatto", "euristica".
    Restituisce: stato ("ottimo", "ammissibile", "euristica", "non risolvibile"), risolto, messaggio, metodo,
    sedi, assegnazione (comune, sede, km, minuti, domanda), obiettivo (somma w x d), secondi, n_variabili.
    """
    pb = _Problema(domanda, distanze, colonna, distanza_max)
    return _risolvi_pmedian(pb, k, obbligate, metodo, tempo_max_s, max_variabili)


def copertura_massima(domanda, distanze: pd.DataFrame, k: int, raggio: float, obbligate: Sequence[str] = (), *,
                      colonna: str = "km", tempo_max_s: float = 120.0) -> dict:
    """Massima copertura (MCLP): k sedi che coprono la massima domanda entro `raggio`.

    max somma w_i z_i; z_i <= somma_{j: d_ij <= raggio} y_j; somma y_j = k. Ogni comune va poi alla sede più vicina.
    Restituisce: stato, risolto, messaggio, metodo, sedi, domanda_coperta, quota_coperta, assegnazione, secondi.
    """
    t0 = time.perf_counter()
    k = int(k)
    if k < 1:
        raise ValueError("k deve essere almeno 1.")
    pb = _Problema(domanda, distanze, colonna, raggio)
    forzate = _forzate(obbligate, pb.cand)
    if pb.n == 0 or pb.m == 0 or k > pb.m:
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, "Comuni o candidati insufficienti per k sedi.", k, t0)
    fi = pb.cand.get_indexer(pd.Index(forzate, dtype="string")) if forzate else np.array([], dtype=np.int64)
    if (fi < 0).any() or len(set(fi.tolist())) > k:
        return _risultato_vuoto(STATO_NON_RISOLVIBILE, "Sedi obbligate non valide per questa matrice o per k.", k, t0)
    from scipy import sparse
    from scipy.optimize import Bounds, LinearConstraint, milp

    n, m, nc = pb.n, pb.m, len(pb.ii)
    righe = np.concatenate([np.arange(n), pb.ii, np.full(m, n)])
    col = np.concatenate([m + np.arange(n), pb.jj, np.arange(m)])
    val = np.concatenate([np.ones(n), -np.ones(nc), np.ones(m)])
    a = sparse.csr_array((val, (righe, col)), shape=(n + 1, m + n))
    lb = np.concatenate([np.full(n, -np.inf), [k]])
    ub = np.concatenate([np.zeros(n), [k]])
    lo = np.zeros(m + n)
    lo[np.unique(fi)] = 1.0
    costo = np.concatenate([np.zeros(m), -(pb.w + EPS_PESO)])
    res = milp(costo, constraints=LinearConstraint(a, lb, ub), integrality=np.concatenate([np.ones(m), np.zeros(n)]),
               bounds=Bounds(lo, np.ones(m + n)), options={"time_limit": float(tempo_max_s), "disp": False})
    if res.x is not None:
        sedi_idx = np.flatnonzero(res.x[:m] > 0.5)
        stato, metodo, msg = ((STATO_OTTIMO, "milp", "Soluzione ottima (MILP).") if res.status == 0 else
                              (STATO_AMMISSIBILE, "milp", "Limite di tempo: soluzione non provata ottima."))
    else:   # greedy di riserva
        cop = np.zeros((n, m), dtype=bool)
        cop[pb.ii, pb.jj] = True
        scelte = list(np.unique(fi))
        coperto = cop[:, scelte].any(axis=1) if scelte else np.zeros(n, dtype=bool)
        while len(scelte) < k:
            guad = (pb.w + EPS_PESO) @ (cop & ~coperto[:, None])
            guad[scelte] = -1
            j = int(np.argmax(guad))
            scelte.append(j)
            coperto |= cop[:, j]
        sedi_idx = np.array(sorted(scelte))
        stato, metodo, msg = STATO_EURISTICA, "euristica", "Soluzione euristica (greedy): non provata ottima."
    sedi = sorted(pb.cand[sedi_idx].tolist())
    ass = _assegna_vicina(pb.coppie, pb.dom["cod_istat"], sedi, colonna)
    ass["domanda"] = pb.w
    d = ass[colonna].to_numpy(dtype=float)
    entro = np.nan_to_num(d, nan=np.inf) <= raggio + 1e-9
    tot = float(pb.w.sum())
    coperta = float(pb.w[entro].sum())
    return {"stato": stato, "risolto": True, "messaggio": msg, "metodo": metodo, "k": k, "sedi": sedi,
            "domanda_coperta": coperta, "quota_coperta": coperta / tot if tot > 0 else math.nan,
            "assegnazione": ass, "secondi": time.perf_counter() - t0}


def _misure_distanza(ass: pd.DataFrame, w: np.ndarray, soglia_km: float) -> dict:
    km = ass["km"].to_numpy(dtype=float) if "km" in ass.columns else np.full(len(ass), np.nan)
    tot = float(np.sum(w))
    ok = np.isfinite(km)
    out = {
        "km_medio": float(np.sum(w[ok] * km[ok]) / np.sum(w[ok])) if np.sum(w[ok]) > 0 else math.nan,
        "p90_km": _quantile_pesato(km, w, 0.9),
        "quota_entro_copertura": float(np.sum(w[ok & (km <= soglia_km + 1e-9)]) / tot) if tot > 0 else math.nan,
        "km_max": float(np.nanmax(km)) if ok.any() else math.nan,
    }
    if "minuti" in ass.columns:
        mi = ass["minuti"].to_numpy(dtype=float)
        okm = np.isfinite(mi)
        out["minuti_medio"] = float(np.sum(w[okm] * mi[okm]) / np.sum(w[okm])) if np.sum(w[okm]) > 0 else math.nan
    return out


def _obbligate_da_parametri(p: Mapping, comuni: pd.DataFrame | None) -> list[str]:
    lista = _val(p, "rete", "sedi_obbligate", predefinito=[]) or []
    return risolvi_comuni(lista, comuni)[0] if lista else []


def frontiera(domanda, distanze: pd.DataFrame, k_max: int | None = None, parametri: Mapping | None = None, *,
              obbligate: Sequence[str] | None = None, profilo_orario: pd.DataFrame | None = None,
              colonna: str = "km", comuni: pd.DataFrame | None = None, valuta: bool = True,
              metodo: str = "auto", tempo_max_s: float = 120.0,
              max_variabili: int = MAX_VARIABILI_MILP) -> pd.DataFrame:
    """p-median per k = 1..k_max (rete.numero_massimo_sedi) con distanza massima rete.distanza_massima_km.

    Se servono più sedi di k_max per stare entro la distanza massima (vedi `k_minimo`), la frontiera va da
    k_minimo a k_minimo + 5 e attrs["k_esteso"] è vero: così mostra sempre reti possibili.

    Colonne: k, stato, messaggio (perché un k non è risolvibile), sedi, km_medio, minuti_medio, p90_km,
    quota_entro_copertura (entro rete.copertura_km), km_max, obiettivo, secondi e, se `valuta`, n_hub, gestite,
    costo_annuo, costo_per_visita (vuote quando il k non è risolvibile).
    `consigliato` (e attrs["k_consigliato"]) = il k più piccolo con quota_entro_copertura >=
    rete.copertura_quota_obiettivo.
    """
    p = _parametri_completi(parametri)
    k_max = int(k_max or _val(p, "rete", "numero_massimo_sedi", predefinito=10))
    dmax = _val(p, "rete", "distanza_massima_km", predefinito=None)
    soglia = float(_val(p, "rete", "copertura_km", predefinito=10))
    obiettivo = float(_val(p, "rete", "copertura_quota_obiettivo", predefinito=0.9))
    obb = _obbligate_da_parametri(p, comuni) if obbligate is None else list(obbligate)
    pb = _Problema(domanda, distanze, colonna, None if dmax is None else float(dmax))
    fi = pb.cand.get_indexer(pd.Index(_forzate(obb, pb.cand), dtype="string"))
    k_min = _milp_copertura_minima(pb, np.unique(fi[fi >= 0]), min(tempo_max_s, 60.0)) if dmax is not None else 1
    esteso = k_min is not None and k_min > k_max
    valori_k = range(k_min, k_min + 6) if esteso else range(1, k_max + 1)
    righe, messaggi = [], []
    for k in valori_k:
        sol = _risolvi_pmedian(pb, k, obb, metodo, tempo_max_s, max_variabili)
        messaggi.append(sol["messaggio"])
        r = {"k": k, "stato": sol["stato"], "metodo": sol["metodo"], "sedi": ", ".join(sol["sedi"]),
             "km_medio": math.nan, "minuti_medio": math.nan, "p90_km": math.nan, "quota_entro_copertura": math.nan,
             "km_max": math.nan, "obiettivo": sol["obiettivo"], "secondi": sol["secondi"]}
        if sol["risolto"]:
            r.update(_misure_distanza(sol["assegnazione"], pb.w, soglia))
            if valuta:
                kv = valuta_rete(sol["sedi"], domanda, distanze, p, profilo_orario, colonna=colonna)["kpi"]
                r.update({c: kv[c] for c in ("n_hub", "gestite", "costo_annuo", "costo_per_visita")})
        righe.append(r)
    fr = pd.DataFrame(righe)
    if valuta:
        for c in ("n_hub", "gestite", "costo_annuo", "costo_per_visita"):
            if c not in fr.columns:
                fr[c] = math.nan
    fr["messaggio"] = pd.array(messaggi, dtype="string")
    fr["stato"] = fr["stato"].astype("string")
    fr["sedi"] = fr["sedi"].astype("string")
    ok = fr["stato"].isin([STATO_OTTIMO, STATO_AMMISSIBILE, STATO_EURISTICA]).to_numpy() & \
        (fr["quota_entro_copertura"].to_numpy(dtype=float) >= obiettivo - 1e-12)
    k_cons = int(fr.loc[ok, "k"].min()) if ok.any() else None
    fr["consigliato"] = fr["k"] == k_cons if k_cons is not None else False
    fr.attrs.update({"k_consigliato": k_cons, "copertura_km": soglia, "quota_obiettivo": obiettivo,
                     "distanza_max": dmax, "k_minimo": k_min, "k_esteso": esteso, "k_max": k_max})
    return fr


# ---------------------------------------------------------------------------------------------
# Valutazione di una rete (proposta o di riferimento)
# ---------------------------------------------------------------------------------------------

def _sedi_input(sedi) -> tuple[list[str], dict[str, str]]:
    tipi: dict[str, str] = {}
    if isinstance(sedi, Mapping) and "sedi" in sedi:
        sedi = sedi["sedi"]
    if isinstance(sedi, pd.DataFrame):
        col = _colonna(sedi, "cod_istat", "sede", "codice")
        if col is None:
            raise ValueError("La tabella delle sedi deve avere la colonna cod_istat (o sede).")
        cod = _codice_istat(sedi[col])
        if "tipo" in sedi.columns:
            for c, t in zip(cod, sedi["tipo"], strict=False):
                if pd.notna(c) and pd.notna(t):
                    tipi[str(c)] = _tipo(t)
        codici = cod.dropna().tolist()
    else:
        if isinstance(sedi, str):
            sedi = [sedi]
        codici = _codice_istat(pd.Series(list(sedi), dtype="string")).dropna().tolist()
    return list(dict.fromkeys(codici)), tipi


def _tipo(t) -> str:
    return "Hub" if str(t).strip().lower() == "hub" else "Spoke"


def _etichetta_orario(orario: Mapping) -> str:
    giorni = sorted(int(g) for g in orario.get("giorni", range(1, 8)))
    ini, fin = int(orario.get("inizio", 0)), int(orario.get("fine", 24))
    if giorni and giorni == list(range(giorni[0], giorni[-1] + 1)):
        g = GIORNI_SETTIMANA[giorni[0] - 1] + ("-" + GIORNI_SETTIMANA[giorni[-1] - 1] if len(giorni) > 1 else "")
    else:
        g = ",".join(GIORNI_SETTIMANA[x - 1] for x in giorni)
    return f"{g} {ini}-{fin}"


def _quote_orarie(profilo: pd.DataFrame | None, codici: pd.Series) -> np.ndarray:
    """Matrice n x 168 con la quota della domanda di ogni comune per giorno x ora (righe a somma 1)."""
    n = len(codici)
    uniforme = np.full(SLOT_SETTIMANA, 1.0 / SLOT_SETTIMANA)
    if profilo is None or len(profilo) == 0:
        return np.tile(uniforme, (n, 1))
    pr = profilo
    vcol = _colonna(pr, "accessi", "quota", "compatibili", "valore")
    if vcol is None:
        raise ValueError("Il profilo orario deve avere la colonna accessi o quota.")
    g = _num(pr["giorno_settimana"].to_numpy())
    h = _num(pr["ora"].to_numpy())
    v = np.nan_to_num(_num(pr[vcol].to_numpy()), nan=0.0)
    ok = (g >= 1) & (g <= 7) & (h >= 0) & (h <= 23)
    slot = ((g[ok] - 1) * 24 + h[ok]).astype(np.int64)
    v = v[ok]
    glob = np.bincount(slot, weights=v, minlength=SLOT_SETTIMANA)
    glob = glob / glob.sum() if glob.sum() > 0 else uniforme
    if "cod_istat" not in pr.columns:
        return np.tile(glob, (n, 1))
    cod = _codice_istat(pr["cod_istat"]).to_numpy()[ok]
    ri = pd.Index(codici).get_indexer(cod)
    sel = ri >= 0
    q = np.zeros((n, SLOT_SETTIMANA))
    np.add.at(q, (ri[sel], slot[sel]), v[sel])
    tot = q.sum(axis=1)
    vuoti = tot <= 0
    q[~vuoti] = q[~vuoti] / tot[~vuoti, None]
    q[vuoti] = glob
    return q


def _coordinate(codici: Sequence[str], domanda) -> pd.DataFrame:
    """cod_istat, lat, lon, nome: dalla domanda se possibile, altrimenti dai comuni di riferimento."""
    cod = pd.Index(list(codici), dtype="string")
    lat = np.full(len(cod), np.nan)
    lon = np.full(len(cod), np.nan)
    nome = pd.Series(pd.NA, index=range(len(cod)), dtype="string")
    if isinstance(domanda, pd.DataFrame) and {"cod_istat", "lat", "lon"} <= set(domanda.columns):
        d = domanda.assign(_c=_codice_istat(domanda["cod_istat"])).drop_duplicates("_c").set_index("_c")
        d = d.reindex(cod)
        lat, lon = _num(d["lat"].to_numpy()), _num(d["lon"].to_numpy())
        if "comune" in d.columns:
            nome = pd.Series(d["comune"].astype("string").to_numpy(), dtype="string")
    if np.isnan(lat).any() or nome.isna().any():
        rif = _comuni_rif(None).set_index("cod_istat").reindex(cod)
        lat = np.where(np.isnan(lat), _num(rif["lat"].to_numpy()), lat)
        lon = np.where(np.isnan(lon), _num(rif["lon"].to_numpy()), lon)
        nome = nome.fillna(pd.Series(rif["comune"].astype("string").to_numpy(), dtype="string"))
    out = pd.DataFrame({"cod_istat": pd.array(cod, dtype="string"), "lat": lat, "lon": lon,
                        "nome": nome.to_numpy()})
    out["nome"] = out["nome"].astype("string")
    return out


def _coppie_rete(distanze: pd.DataFrame | None, codici: pd.Series, sedi: Sequence[str], domanda, p: Mapping,
                 colonna: str) -> pd.DataFrame:
    """Coppie comune -> sede per la valutazione: quelle date e, per le coppie che mancano, la stima
    dalle coordinate (linea d'aria x fattore strada). La colonna `stimata` dice da dove viene la coppia."""
    date = None
    if distanze is not None:
        date = _coppie(distanze, colonna)
        date = date[date["origine"].isin(codici).to_numpy() & date["destinazione"].isin(list(sedi)).to_numpy()]
        date = date.assign(stimata=False)
    attese = len(codici) * len(sedi)
    if date is not None and len(date) >= attese:
        return date.reset_index(drop=True)
    stima = _coppie(matrice_distanze(_coordinate(codici.tolist(), domanda), _coordinate(list(sedi), domanda), p),
                    colonna).assign(stimata=True)
    if date is None:
        return stima
    chiave = ["origine", "destinazione"]
    nuove = stima.merge(date[chiave], on=chiave, how="left", indicator=True)
    nuove = nuove[nuove["_merge"].eq("left_only").to_numpy()].drop(columns="_merge")
    return pd.concat([date, nuove], ignore_index=True)


def _accessi_annui_totali(domanda, valore: float | None) -> float:
    if valore is not None:
        return float(valore)
    if isinstance(domanda, pd.DataFrame):
        if "accessi_annui_totali" in domanda.attrs:
            return float(domanda.attrs["accessi_annui_totali"])
        if "accessi_annui" in domanda.columns:
            return float(np.nansum(_num(domanda["accessi_annui"].to_numpy())))
    return math.nan


def valuta_rete(sedi, domanda, distanze: pd.DataFrame | None = None, parametri: Mapping | None = None,
                profilo_orario: pd.DataFrame | None = None, *, quota: float | None = None,
                preset_costi: str | None = None, tipi: Mapping[str, str] | None = None,
                assegnazione: pd.DataFrame | None = None, accessi_annui_totali: float | None = None,
                colonna: str = "km") -> dict:
    """Valuta una rete di sedi (proposta o di riferimento) con le stesse regole.

    Ogni comune del territorio va alla sede più vicina (o come da `assegnazione`: comune, sede).
    Per sede: bacino (abitanti), Hub se >= rete.abitanti_hub altrimenti Spoke (o `tipi`), orario da
    cdc.orario_hub / cdc.orario_spoke, domanda teorica e in orario (dal `profilo_orario`, uniforme se manca),
    presa in carico (x cdc.quota_base), medici = max(1, ceil(picco orario / (visite_ora_medico x
    utilizzo_massimo))), capacità, gestite = min(domanda, capacità), saturazione e costo annuo (preset
    costi.preset). Se `distanze` manca o non contiene una sede, le distanze si stimano dalle coordinate.
    Restituisce dict: kpi (totali), sedi (tabella per sede), assegnazione (per comune), peggiori (10 comuni
    più lontani), note.
    """
    p = _parametri_completi(parametri)
    rete, cap = p.get("rete", {}), p.get("capacita", {})
    q = float(quota if quota is not None else _val(p, "cdc", "quota_base", predefinito=0.5))
    soglia_hub = float(_val(rete, "abitanti_hub", predefinito=40000))
    soglia_km = float(_val(rete, "copertura_km", predefinito=10))
    dmax = _val(rete, "distanza_massima_km", predefinito=None)
    quota_obj = float(_val(rete, "copertura_quota_obiettivo", predefinito=0.9))
    vis = float(_val(cap, "visite_ora_medico", predefinito=3))
    util = float(_val(cap, "utilizzo_massimo", predefinito=0.85))
    settimane = float(_val(cap, "settimane_anno", predefinito=52))
    nome_preset = preset_costi or _val(p, "costi", "preset", predefinito="base")
    costi = _val(p, "costi", nome_preset, predefinito=None)
    if not isinstance(costi, Mapping):
        raise ValueError(f"Preset dei costi non trovato: {nome_preset}")
    orari = {"Hub": _val(p, "cdc", "orario_hub", predefinito={"giorni": list(range(1, 8)), "inizio": 0, "fine": 24}),
             "Spoke": _val(p, "cdc", "orario_spoke", predefinito={"giorni": list(range(1, 7)), "inizio": 8,
                                                                    "fine": 20})}
    note: list[str] = []

    codici_sedi, tipi_dati = _sedi_input(sedi)
    if tipi:
        tipi_dati.update({str(c): _tipo(t) for c, t in tipi.items()})
    if not codici_sedi:
        raise ValueError("Nessuna sede da valutare (la soluzione è 'non risolvibile'?).")
    dom = _tabella_domanda(domanda)
    codici = dom["cod_istat"]

    coppie = _coppie_rete(distanze, codici, codici_sedi, domanda, p, colonna)

    if assegnazione is not None:
        a = pd.DataFrame({"comune": _codice_istat(assegnazione["comune"]).to_numpy(),
                          "sede": _codice_istat(assegnazione["sede"]).to_numpy()}).astype("string")
        a = a.drop_duplicates("comune")
        ass = pd.DataFrame({"comune": pd.array(codici, dtype="string")}).merge(a, on="comune", how="left")
        extra = coppie.rename(columns={"origine": "comune", "destinazione": "sede"})
        ass = ass.merge(extra, on=["comune", "sede"], how="left")
        nuove = sorted(set(ass["sede"].dropna()) - set(codici_sedi))
        codici_sedi += nuove
    else:
        ass = _assegna_vicina(coppie, codici, codici_sedi, colonna)
    da_utente = distanze is not None and ("fonte" not in distanze.columns
                                          or distanze["fonte"].astype("string").eq("utente").any())
    if da_utente and "stimata" in ass.columns:
        n_stime = int(ass["stimata"].astype("boolean").fillna(False).sum())
        if n_stime:
            note.append(f"{n_stime} comuni hanno la distanza dalla sede stimata dalle coordinate "
                        "(coppia assente dalla matrice).")
    if "km" not in ass.columns:
        ass["km"] = np.nan
    if "minuti" not in ass.columns:
        v = float(_val(rete, "velocita_kmh", predefinito=45))
        ass["minuti"] = ass["km"] / v * 60.0

    sedi_idx = pd.Index(codici_sedi, dtype="string")
    ns = len(sedi_idx)
    si = sedi_idx.get_indexer(ass["sede"].astype("string"))
    assegnato = si >= 0
    w = dom["peso"].to_numpy(dtype=float)
    pop = np.nan_to_num(dom["popolazione"].to_numpy(dtype=float), nan=0.0)

    qmat = _quote_orarie(profilo_orario, codici)
    slot_dom = np.zeros((ns, SLOT_SETTIMANA))
    np.add.at(slot_dom, si[assegnato], w[assegnato, None] * qmat[assegnato])
    n_comuni = np.bincount(si[assegnato], minlength=ns)
    abitanti = np.bincount(si[assegnato], weights=pop[assegnato], minlength=ns)
    teorica = np.bincount(si[assegnato], weights=w[assegnato], minlength=ns)
    tipo = np.array([tipi_dati.get(c, "Hub" if ab >= soglia_hub else "Spoke") for c, ab in zip(sedi_idx, abitanti,
                                                                                                strict=False)])
    maschere = {t: _maschera_settimana(o).ravel() for t, o in orari.items()}
    ore_sett = {t: float(m.sum()) for t, m in maschere.items()}
    mask = np.vstack([maschere[t] for t in tipo])
    in_orario = (slot_dom * mask).sum(axis=1)
    presa = in_orario * q
    picco = (slot_dom * mask).max(axis=1) * q / OCCORRENZE_SLOT_ANNO
    medici = np.maximum(1, np.ceil(picco / (vis * util) - 1e-9))
    ore = np.array([ore_sett[t] for t in tipo]) * settimane
    capacita = ore * medici * vis * util
    gestite = np.minimum(presa, capacita)
    with np.errstate(divide="ignore", invalid="ignore"):
        saturazione = np.where(capacita > 0, presa / capacita, np.nan)

    euro_ora = float(_val(costi, "euro_ora_medico", predefinito=0))
    costo_inf_fte = float(_val(costi, "costo_fte_infermiere", predefinito=0))
    costo_amm_fte = float(_val(costi, "costo_fte_amministrativo", predefinito=costo_inf_fte))
    ore_fte = float(_val(costi, "ore_fte", predefinito=1500))
    inf_per_medico = float(_val(costi, "infermieri_per_medico", predefinito=1))
    ore_medico = ore * medici
    medici_fte = ore_medico / ore_fte
    inf_fte = medici_fte * inf_per_medico
    amm = np.array([float(_val(costi, f"amministrativi_{t.lower()}", predefinito=0)) for t in tipo])
    costo_sede = np.array([float(_val(costi, f"costo_sede_{t.lower()}", predefinito=0)) for t in tipo])
    costo_medici = ore_medico * euro_ora
    costo_inf = inf_fte * costo_inf_fte
    costo_amm = amm * costo_amm_fte
    costo_tot = costo_medici + costo_inf + costo_amm + costo_sede
    with np.errstate(divide="ignore", invalid="ignore"):
        costo_visita = np.where(gestite > 0, costo_tot / gestite, np.nan)

    info_sedi = _coordinate(codici_sedi, domanda)
    km_arr = ass["km"].to_numpy(dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        km_bacino = np.bincount(si[assegnato], weights=(w * np.nan_to_num(km_arr))[assegnato], minlength=ns) / teorica
    tab_sedi = pd.DataFrame({
        "cod_istat": pd.array(codici_sedi, dtype="string"),
        "comune": info_sedi["nome"].to_numpy(),
        "tipo": pd.array(tipo, dtype="string"),
        "orario": pd.array([_etichetta_orario(orari[t]) for t in tipo], dtype="string"),
        "comuni": n_comuni.astype(np.int64),
        "abitanti": abitanti,
        "domanda_teorica": teorica,
        "domanda_in_orario": in_orario,
        "presa_in_carico": presa,
        "picco_visite_ora": picco,
        "medici_presenti": medici.astype(np.int64),
        "ore_apertura": ore,
        "ore_medico": ore_medico,
        "medici_fte": medici_fte,
        "infermieri_fte": inf_fte,
        "amministrativi_fte": amm,
        "capacita": capacita,
        "gestite": gestite,
        "saturazione": saturazione,
        "costo_medici": costo_medici,
        "costo_infermieri": costo_inf,
        "costo_amministrativi": costo_amm,
        "costo_sede": costo_sede,
        "costo_totale": costo_tot,
        "costo_per_visita": costo_visita,
        "km_medio_bacino": km_bacino,
        "lat": info_sedi["lat"].to_numpy(dtype=float),
        "lon": info_sedi["lon"].to_numpy(dtype=float),
    })
    tab_sedi["comune"] = tab_sedi["comune"].astype("string")

    # assegnazione per comune
    nomi_sedi = dict(zip(tab_sedi["cod_istat"], tab_sedi["comune"], strict=False))
    tipi_sedi = dict(zip(tab_sedi["cod_istat"], tab_sedi["tipo"], strict=False))
    lim = sorted({soglia_km / 2, soglia_km} | ({float(dmax)} if dmax is not None and float(dmax) > soglia_km else set()))
    etich = [f"0-{_it(lim[0])} km"] + [f"{_it(a)}-{_it(b)} km" for a, b in zip(lim[:-1], lim[1:], strict=False)] + \
        [f"oltre {_it(lim[-1])} km"]
    fascia = pd.cut(pd.Series(km_arr), bins=[-np.inf, *lim, np.inf], labels=etich, right=True)
    tab_ass = pd.DataFrame({
        "comune": pd.array(codici, dtype="string"),
        "nome_comune": dom["nome"].to_numpy(),
        "sede": ass["sede"].astype("string").to_numpy(),
        "nome_sede": pd.array([nomi_sedi.get(s) if pd.notna(s) else None for s in ass["sede"]], dtype="string"),
        "tipo_sede": pd.array([tipi_sedi.get(s) if pd.notna(s) else None for s in ass["sede"]], dtype="string"),
        "km": km_arr,
        "minuti": ass["minuti"].to_numpy(dtype=float),
        "fascia_km": fascia.astype("string").to_numpy(),
        "domanda": w,
        "popolazione": dom["popolazione"].to_numpy(dtype=float),
    })
    for c in ("nome_comune", "sede", "fascia_km"):
        tab_ass[c] = tab_ass[c].astype("string")

    # indicatori di rete
    misure = _misure_distanza(tab_ass, w, soglia_km)
    tot_w = float(w.sum())
    entro = np.nan_to_num(km_arr, nan=np.inf) <= soglia_km + 1e-9
    tot_pop = float(pop.sum())
    acc_tot = _accessi_annui_totali(domanda, accessi_annui_totali)
    comp = dom["compatibili_annui"].to_numpy(dtype=float)
    val = dom["valore_compatibili_annuo"].to_numpy(dtype=float)
    valore_medio = (float(np.nansum(val)) / float(np.nansum(comp))
                    if np.isfinite(val).any() and np.nansum(comp) > 0 else math.nan)
    gest_tot = float(gestite.sum())
    costo_annuo = float(costo_tot.sum())
    kpi = {
        "n_sedi": ns, "n_hub": int((tipo == "Hub").sum()), "n_spoke": int((tipo == "Spoke").sum()),
        "sedi": list(codici_sedi),
        "comuni": int(len(codici)), "comuni_non_assegnati": int((~assegnato).sum()),
        "abitanti": tot_pop, "abitanti_per_sede": tot_pop / ns,
        "hub_riferimento_dm77": int(math.ceil(tot_pop / soglia_hub)) if soglia_hub > 0 else None,
        "domanda_teorica": tot_w, "domanda_in_orario": float(in_orario.sum()),
        "domanda_fuori_orario": float(teorica.sum() - in_orario.sum()),
        "presa_in_carico": float(presa.sum()), "capacita": float(capacita.sum()), "gestite": gest_tot,
        "saturazione_media": float(presa.sum() / capacita.sum()) if capacita.sum() > 0 else math.nan,
        "riduzione_ps": gest_tot / acc_tot if acc_tot and acc_tot > 0 else math.nan,
        "accessi_annui_totali": acc_tot,
        "km_medio": misure["km_medio"], "minuti_medio": misure.get("minuti_medio", math.nan),
        "p90_km": misure["p90_km"], "km_max": misure["km_max"],
        "quota_entro_copertura": misure["quota_entro_copertura"],
        "quota_popolazione_entro_copertura": float(pop[entro].sum() / tot_pop) if tot_pop > 0 else math.nan,
        "abitanti_oltre_copertura": float(pop[~entro].sum()),
        "gini_km": _gini(km_arr, w),
        "medici_presenti": int(medici.sum()), "medici_fte": float(medici_fte.sum()),
        "infermieri_fte": float(inf_fte.sum()), "amministrativi_fte": float(amm.sum()),
        "costo_annuo": costo_annuo, "costo_per_visita": costo_annuo / gest_tot if gest_tot > 0 else math.nan,
        "costo_per_abitante": costo_annuo / tot_pop if tot_pop > 0 else math.nan,
        "valore_ps_non_erogato": gest_tot * valore_medio, "quota_presa_in_carico": q, "preset_costi": nome_preset,
    }
    motivi = []
    if kpi["comuni_non_assegnati"]:
        motivi.append(f"{kpi['comuni_non_assegnati']} comuni senza sede raggiungibile")
    if dmax is not None and np.isfinite(kpi["km_max"]) and kpi["km_max"] > float(dmax) + 1e-9:
        motivi.append(f"distanza massima {_it(kpi['km_max'], 1)} km oltre {_it(dmax)} km")
    if not (kpi["quota_entro_copertura"] >= quota_obj - 1e-12):
        motivi.append(f"quota entro {_it(soglia_km)} km sotto {_it(round(quota_obj * 100, 1))}%")
    kpi["ammissibile"] = not motivi
    kpi["motivi_non_ammissibile"] = motivi
    peggiori = tab_ass.sort_values(["km", "domanda"], ascending=[False, False], na_position="first",
                                   kind="stable").head(10).reset_index(drop=True)
    return {"kpi": kpi, "sedi": tab_sedi, "assegnazione": tab_ass, "peggiori": peggiori, "note": note}


# ---------------------------------------------------------------------------------------------
# Confronto tra reti
# ---------------------------------------------------------------------------------------------

_INDICATORI: tuple[tuple[str, str, str], ...] = (
    ("n_sedi", "Numero di sedi", "basso"),
    ("domanda_in_orario", "Domanda compatibile negli orari di apertura (anno)", "alto"),
    ("gestite", "Visite gestite all'anno", "alto"),
    ("riduzione_ps", "Riduzione degli accessi in PS", "alto"),
    ("saturazione_media", "Saturazione media delle sedi", "alto"),
    ("km_medio", "Distanza media pesata (km)", "basso"),
    ("minuti_medio", "Tempo medio pesato (minuti)", "basso"),
    ("p90_km", "Distanza entro cui sta il 90% della domanda (km)", "basso"),
    ("km_max", "Distanza massima (km)", "basso"),
    ("quota_entro_copertura", "Quota della domanda entro la distanza di copertura", "alto"),
    ("quota_popolazione_entro_copertura", "Quota degli abitanti entro la distanza di copertura", "alto"),
    ("gini_km", "Disuguaglianza delle distanze (Gini)", "basso"),
    ("costo_annuo", "Costo annuo (euro)", "basso"),
    ("costo_per_visita", "Costo per visita gestita (euro)", "basso"),
    ("costo_per_abitante", "Costo per abitante (euro)", "basso"),
    ("valore_ps_non_erogato", "Valore tariffario delle visite non più in PS (euro)", "alto"),
)


def confronta_reti(proposta: Mapping, riferimento: Mapping) -> pd.DataFrame:
    """Confronto tra due reti valutate con `valuta_rete` (o i loro kpi): scarto = proposta - riferimento.

    Colonne: indicatore, descrizione, proposta, riferimento, scarto, meglio_se ("basso"/"alto"), migliore.
    """
    a = proposta.get("kpi", proposta)
    b = riferimento.get("kpi", riferimento)
    righe = []
    for chiave, descr, verso in _INDICATORI:
        if chiave not in a and chiave not in b:
            continue
        x, y = a.get(chiave, math.nan), b.get(chiave, math.nan)
        x = math.nan if x is None else float(x)
        y = math.nan if y is None else float(y)
        scarto = x - y
        if not (math.isfinite(x) and math.isfinite(y)):
            migliore = None
        elif abs(scarto) <= 1e-9 * max(1.0, abs(x), abs(y)):
            migliore = "pari"
        else:
            migliore = "proposta" if (scarto < 0) == (verso == "basso") else "riferimento"
        righe.append({"indicatore": chiave, "descrizione": descr, "proposta": x, "riferimento": y,
                      "scarto": scarto, "meglio_se": verso, "migliore": migliore})
    out = pd.DataFrame(righe)
    for c in ("indicatore", "descrizione", "meglio_se", "migliore"):
        out[c] = out[c].astype("string")
    return out
