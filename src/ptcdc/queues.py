"""Modelli di coda per il Pronto Soccorso: M/M/c (Erlang C), medici per turno e per ora, priorità.

Unità: tassi in pazienti all'ora, tempi restituiti in minuti.
Le tabelle partono dalla fact standardizzata (`contract.FACT_ACCESSI`) e contengono solo aggregati
per struttura, turno, giorno della settimana e ora: nessuna riga di paziente.

Il modello è stazionario: ogni cella (struttura x turno, oppure giorno x ora) è trattata come una coda
in equilibrio. È un indicatore di capacità, non una previsione delle attese osservate.
"""
from __future__ import annotations

import copy
import math
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from .contract import CDC_CLASSI

CLASSE_COMPATIBILE = CDC_CLASSI[0]
STRUTTURA_NON_INDICATA = "Non indicata"
STATO_INSTABILE = "Instabile"
STATO_CRITICO = "Critico"
STATO_OK = "Ok"
STATO_SENZA_PERSONALE = "Personale non indicato"

# ---------------------------------------------------------------------------------------------
# Parametri (condivisi con network.py)
# ---------------------------------------------------------------------------------------------

_CHIAVI_META = {"valore", "min", "max", "unita", "stato", "fonte", "nota"}


def _riduci(x):
    """Toglie i metadati: {valore: 5, unita: ...} -> 5 (anche in profondità)."""
    if isinstance(x, Mapping):
        if "valore" in x and set(x) <= _CHIAVI_META:
            return _riduci(x["valore"])
        return {k: _riduci(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_riduci(v) for v in x]
    return x


@lru_cache(maxsize=1)
def _predefiniti() -> dict:
    """Parametri predefiniti: da `config.carica_parametri()`, altrimenti dal file YAML del pacchetto."""
    try:
        from .config import carica_parametri  # import pigro: config.py è un modulo separato
    except ImportError:
        carica_parametri = None
    if carica_parametri is not None:
        try:
            return _riduci(carica_parametri())
        except NotImplementedError:
            pass
    import yaml

    percorso = Path(__file__).with_name("config") / "parametri.yaml"
    with percorso.open(encoding="utf-8") as fh:
        return _riduci(yaml.safe_load(fh) or {})


def _unisci(base: dict, sopra: Mapping | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (sopra or {}).items():
        v = _riduci(v)
        if isinstance(v, Mapping) and isinstance(out.get(k), dict):
            out[k] = _unisci(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _parametri_completi(parametri: Mapping | None = None) -> dict:
    """Parametri predefiniti sovrascritti da quelli passati (anche parziali)."""
    return _unisci(_predefiniti(), parametri)


def _val(p: Mapping, *percorso: str, predefinito=None):
    x = p
    for k in percorso:
        if not isinstance(x, Mapping) or k not in x:
            return predefinito
        x = x[k]
    x = _riduci(x)
    return predefinito if x is None else x


# ---------------------------------------------------------------------------------------------
# Lettura della fact (vettoriale)
# ---------------------------------------------------------------------------------------------

def _date_arrivo(fact: pd.DataFrame) -> pd.Series | None:
    for col in ("data_arrivo", "dt_arrivo"):
        if col in fact.columns:
            s = pd.to_datetime(fact[col], errors="coerce")
            if s.notna().any():
                return s.dt.normalize()
    return None


def _giorni_periodo(fact: pd.DataFrame) -> int:
    """Giorni del periodo coperto dalla fact (dalla prima all'ultima data di arrivo, estremi compresi)."""
    d = _date_arrivo(fact)
    if d is None:
        raise ValueError("Periodo non leggibile: servono data_arrivo o dt_arrivo.")
    return int((d.max() - d.min()).days) + 1


def _occorrenze_giorni(fact: pd.DataFrame) -> np.ndarray:
    """Quante volte ogni giorno della settimana (1 lun .. 7 dom) compare nel periodo: vettore di 7."""
    d = _date_arrivo(fact)
    if d is None:
        raise ValueError("Periodo non leggibile: servono data_arrivo o dt_arrivo.")
    cal = pd.date_range(d.min(), d.max(), freq="D")
    return np.bincount(np.asarray(cal.day_of_week), minlength=7).astype(float)


def _giorno_settimana(fact: pd.DataFrame) -> np.ndarray:
    """1 = lunedì .. 7 = domenica; 0 se la data manca."""
    d = _date_arrivo(fact)
    if d is None:
        return np.zeros(len(fact), dtype=np.int64)
    g = d.dt.day_of_week
    return (g.fillna(-1).to_numpy(dtype=np.int64) + 1).clip(min=0)


def _ora(fact: pd.DataFrame) -> np.ndarray:
    """Ora di arrivo 0-23; -1 se manca."""
    ora = None
    if "ora_arrivo" in fact.columns:
        ora = pd.to_numeric(fact["ora_arrivo"], errors="coerce")
    if (ora is None or ora.isna().all()) and "dt_arrivo" in fact.columns:
        ora = pd.to_datetime(fact["dt_arrivo"], errors="coerce").dt.hour
    if ora is None:
        return np.full(len(fact), -1, dtype=np.int64)
    out = ora.astype("float64").fillna(-1).to_numpy(dtype=np.int64)
    out[(out < 0) | (out > 23)] = -1
    return out


def _strutture(fact: pd.DataFrame) -> pd.Series:
    if "codice_struttura" not in fact.columns:
        return pd.Series(STRUTTURA_NON_INDICATA, index=fact.index, dtype="string")
    s = fact["codice_struttura"].astype("string").str.strip()
    return s.mask(s.eq("").fillna(False)).fillna(STRUTTURA_NON_INDICATA)


def _compatibili(fact: pd.DataFrame) -> np.ndarray | None:
    if "cdc_classe" not in fact.columns:
        return None
    return fact["cdc_classe"].astype("string").eq(CLASSE_COMPATIBILE).fillna(False).to_numpy(dtype=bool)


def _turni(p: Mapping) -> list[dict]:
    """Turni dai parametri (`tempi.turni`), con le ore coperte; i turni notturni (es. 21-7) sono gestiti."""
    out = []
    for t in _val(p, "tempi", "turni", predefinito=[]) or []:
        ini, fin = int(t["inizio"]), int(t["fine"])
        ore = (fin - ini) % 24 or 24
        out.append({"codice": str(t["codice"]), "nome": str(t.get("nome", t["codice"])), "inizio": ini,
                    "fine": fin, "ore": ore, "ore_coperte": [(ini + h) % 24 for h in range(ore)]})
    if not out:
        raise ValueError("Nessun turno nei parametri (tempi.turni).")
    return out


def _mappa_turni(turni: list[dict]) -> np.ndarray:
    """Vettore di 24 elementi: indice del turno per ogni ora (-1 se l'ora non è coperta)."""
    mappa = np.full(24, -1, dtype=np.int64)
    for i, t in enumerate(turni):
        for h in t["ore_coperte"]:
            if mappa[h] < 0:
                mappa[h] = i
    return mappa


def _maschera_settimana(orario: Mapping) -> np.ndarray:
    """Matrice 7 x 24 (giorno 1..7 x ora 0..23): vero se la sede è aperta. Gestisce orari oltre mezzanotte."""
    giorni = [int(g) for g in orario.get("giorni", range(1, 8))]
    ini, fin = int(orario.get("inizio", 0)), int(orario.get("fine", 24))
    ore = (fin - ini) % 24 or 24
    m = np.zeros((7, 24), dtype=bool)
    ore_aperte = [(ini + h) % 24 for h in range(ore)]
    for g in giorni:
        if 1 <= g <= 7:
            m[g - 1, ore_aperte] = True
    return m


def _allinea_codici(valori: pd.Series, noti: Sequence[str]) -> pd.Series:
    """Allinea codici scritti in modo diverso (es. zeri iniziali persi) ai codici noti."""
    v = valori.astype("string").str.strip().str.replace(r"^(\d+)\.0$", r"\1", regex=True)
    noti_s = pd.Series(list(noti), dtype="string").dropna().drop_duplicates()
    if noti_s.empty:
        return v
    mappa = pd.Series(noti_s.to_numpy(), index=noti_s.str.lstrip("0").to_numpy())
    mappa = mappa[~mappa.index.duplicated(keep=False)]
    trovato = v.isin(noti_s).fillna(False)
    alt = v.str.lstrip("0").map(mappa).astype("string")
    return v.where(trovato, alt).fillna(v)


# ---------------------------------------------------------------------------------------------
# Formule
# ---------------------------------------------------------------------------------------------

def erlang_b(c: int, a: float) -> float:
    """Probabilità di blocco Erlang B (M/M/c/c), con la ricorsione stabile B(k) = aB/(k + aB)."""
    c = int(c)
    if c < 0:
        raise ValueError("c deve essere >= 0")
    if a <= 0:
        return 0.0 if c > 0 else 1.0
    b = 1.0
    for k in range(1, c + 1):
        b = a * b / (k + a * b)
    return b


def erlang_c(c: int, a: float) -> float:
    """Probabilità di attesa Erlang C per M/M/c con carico offerto a = lambda/mu.

    Calcolo stabile: Erlang B per ricorsione, poi C = B / (1 - rho (1 - B)). Restituisce 1 se a >= c.
    """
    c = int(c)
    if a <= 0:
        return 0.0
    if c <= 0 or a >= c:
        return 1.0
    b = erlang_b(c, a)
    rho = a / c
    return b / (1.0 - rho * (1.0 - b))


def metriche_mmc(lam: float, mu: float, c: int) -> dict:
    """Indicatori della coda M/M/c (lam e mu in pazienti all'ora).

    Restituisce: a, rho, p_attesa, Lq, Wq_min, W_min, L, stabile. Se rho >= 1 la coda è instabile
    e le grandezze di attesa sono NaN.
    """
    if mu <= 0:
        raise ValueError("mu deve essere > 0")
    if lam < 0:
        raise ValueError("lam deve essere >= 0")
    c = int(c)
    a = lam / mu
    rho = a / c if c > 0 else math.inf
    if c <= 0 or rho >= 1:
        return {"a": a, "rho": rho, "p_attesa": 1.0, "Lq": math.nan, "Wq_min": math.nan, "W_min": math.nan,
                "L": math.nan, "stabile": False}
    p = erlang_c(c, a)
    wq_h = p / (c * mu - lam)
    w_h = wq_h + 1.0 / mu
    return {"a": a, "rho": rho, "p_attesa": p, "Lq": lam * wq_h, "Wq_min": wq_h * 60.0, "W_min": w_h * 60.0,
            "L": lam * w_h, "stabile": True}


def medici_minimi(lam: float, mu: float, attesa_obiettivo_min: float, c_max: int = 15) -> int | None:
    """Numero minimo di medici con coda stabile e attesa media <= obiettivo; None se oltre c_max."""
    if lam <= 0:
        return 1
    a = lam / mu
    for c in range(max(1, math.floor(a) + 1), int(c_max) + 1):
        m = metriche_mmc(lam, mu, c)
        if m["stabile"] and m["Wq_min"] <= attesa_obiettivo_min + 1e-12:
            return c
    return None


def attese_per_priorita(lams_by_class: Mapping | Sequence[float], mu: float, c: int) -> pd.DataFrame:
    """Attese per classe di priorità in M/M/c non preemptive con lo stesso mu (formula di Cobham).

    `lams_by_class`: dizionario {classe: lambda} o lista, dalla priorità più alta alla più bassa.
    Wq_k = C(c, a) / (c mu (1 - sigma_{k-1}) (1 - sigma_k)), sigma_k = somma dei lambda fino a k / (c mu).
    Le classi con sigma_k >= 1 sono instabili (attesa NaN).
    """
    if isinstance(lams_by_class, Mapping):
        classi = list(lams_by_class.keys())
        lams = np.array([float(v) for v in lams_by_class.values()])
    else:
        lams = np.array([float(v) for v in lams_by_class])
        classi = list(range(1, len(lams) + 1))
    if mu <= 0 or int(c) <= 0:
        raise ValueError("mu e c devono essere > 0")
    c = int(c)
    cmu = c * mu
    a = lams.sum() / mu
    p = erlang_c(c, a)
    sigma = np.cumsum(lams) / cmu
    sigma_prec = np.concatenate([[0.0], sigma[:-1]])
    stabile = sigma < 1
    with np.errstate(divide="ignore", invalid="ignore"):
        wq = np.where(stabile, p / (cmu * (1 - sigma_prec) * (1 - sigma)) * 60.0, np.nan)
    out = pd.DataFrame({"classe": classi, "priorita": np.arange(1, len(lams) + 1), "lambda_h": lams,
                        "sigma": sigma, "wq_min": wq, "stabile": stabile})
    fcfs = metriche_mmc(float(lams.sum()), mu, c)
    out.attrs["wq_fcfs_min"] = fcfs["Wq_min"]
    out.attrs["p_attesa"] = p
    return out


# versioni vettoriali (una cella = un elemento), usate dalle tabelle

def _erlang_c_array(c: np.ndarray, a: np.ndarray) -> np.ndarray:
    c, a = np.broadcast_arrays(np.asarray(c, dtype=float), np.asarray(a, dtype=float))
    c = np.floor(c + 1e-9)
    out = np.full(c.shape, np.nan)
    ok = np.isfinite(c) & np.isfinite(a)
    out[ok] = 1.0
    out[ok & (a <= 0)] = 0.0
    calc = ok & (a > 0) & (c >= 1) & (a < c)
    if calc.any():
        cc = c[calc].astype(np.int64)
        aa = a[calc]
        b = np.ones_like(aa)
        for k in range(1, int(cc.max()) + 1):
            b = np.where(k <= cc, aa * b / (k + aa * b), b)
        rho = aa / cc
        out[calc] = b / (1.0 - rho * (1.0 - b))
    return out


def _mmc_array(lam: np.ndarray, mu: float, c: np.ndarray) -> dict[str, np.ndarray]:
    lam, c = np.broadcast_arrays(np.asarray(lam, dtype=float), np.asarray(c, dtype=float))
    a = lam / mu
    with np.errstate(divide="ignore", invalid="ignore"):
        rho = np.where(c > 0, a / c, np.where(np.isnan(c), np.nan, np.inf))
        p = _erlang_c_array(c, a)
        stabile = np.isfinite(c) & (c >= 1) & (rho < 1)
        wq_h = np.where(stabile, p / (c * mu - lam), np.nan)
    return {"a": a, "rho": rho, "p_attesa": p, "wq_min": wq_h * 60.0, "lq": lam * wq_h, "stabile": stabile}


def _medici_minimi_array(lam: np.ndarray, mu: float, obiettivo_min: float, c_max: int) -> np.ndarray:
    lam = np.asarray(lam, dtype=float)
    out = np.full(lam.shape, np.nan)
    out[np.isfinite(lam) & (lam <= 0)] = 1
    for c in range(1, int(c_max) + 1):
        da_fare = np.isnan(out) & np.isfinite(lam)
        if not da_fare.any():
            break
        m = _mmc_array(lam[da_fare], mu, np.full(int(da_fare.sum()), c, dtype=float))
        ok = m["stabile"] & (m["wq_min"] <= obiettivo_min + 1e-12)
        idx = np.flatnonzero(da_fare)[ok]
        out[idx] = c
    return out


def _stato(rho: np.ndarray, wq: np.ndarray, c: np.ndarray, obiettivo: float) -> np.ndarray:
    return np.select([~np.isfinite(c), rho >= 1, wq > obiettivo], [STATO_SENZA_PERSONALE, STATO_INSTABILE,
                                                                     STATO_CRITICO], STATO_OK)


def _parametri_coda(p: Mapping) -> tuple[float, float, int]:
    t_visita = float(_val(p, "code", "tempo_visita_min", predefinito=20))
    if t_visita <= 0:
        raise ValueError("code.tempo_visita_min deve essere > 0")
    obiettivo = float(_val(p, "code", "attesa_obiettivo_min", predefinito=15))
    c_max = int(_val(p, "code", "medici_massimi_ricerca", predefinito=15))
    return 60.0 / t_visita, obiettivo, c_max


def _medici_personale(personale: pd.DataFrame | None, strutture: pd.Index, turni: list[dict]) -> np.ndarray:
    """Medici presenti per (struttura, turno) in un vettore piatto; NaN dove non indicati."""
    nt = len(turni)
    out = np.full(len(strutture) * nt, np.nan)
    if personale is None or len(personale) == 0:
        return out
    if "codice_struttura" not in personale.columns or "medici" not in personale.columns:
        raise ValueError("Il personale deve avere le colonne codice_struttura e medici (turno facoltativo).")
    cs = _allinea_codici(personale["codice_struttura"], list(strutture))
    si = strutture.get_indexer(cs)
    med = pd.to_numeric(personale["medici"], errors="coerce").to_numpy(dtype=float)
    if "turno" in personale.columns:
        codici = {t["codice"].upper(): i for i, t in enumerate(turni)}
        codici.update({t["nome"].upper(): i for i, t in enumerate(turni)})
        ti = personale["turno"].astype("string").str.strip().str.upper().map(codici)
        ti = ti.fillna(-1).to_numpy(dtype=np.int64)
        ok = (si >= 0) & (ti >= 0)
        out[si[ok] * nt + ti[ok]] = med[ok]
    else:
        for i in range(nt):
            ok = si >= 0
            out[si[ok] * nt + i] = med[ok]
    return out


def _intero(x: np.ndarray) -> pd.array:
    return pd.array(np.where(np.isfinite(x), x, np.nan), dtype="Float64").astype("Int64")


# ---------------------------------------------------------------------------------------------
# Tabelle
# ---------------------------------------------------------------------------------------------

def tabella_turni(fact: pd.DataFrame, personale: pd.DataFrame | None = None, parametri: Mapping | None = None, *,
                  giorni: int | None = None, medici_extra: int = 0, quota: float | None = None) -> pd.DataFrame:
    """M/M/c per struttura x turno di arrivo.

    lambda = arrivi nel turno / (giorni del periodo x ore del turno); mu = 60 / code.tempo_visita_min;
    c = medici presenti (da `personale`: codice_struttura, turno, medici; senza `turno` vale per tutti i turni)
    più `medici_extra`. Stato: "Instabile" se rho >= 1, "Critico" se Wq > code.attesa_obiettivo_min, "Ok".
    Se la fact ha `cdc_classe`, scenario CdC: si tolgono quota_base x compatibili arrivati negli orari spoke.
    """
    p = _parametri_completi(parametri)
    turni = _turni(p)
    nt = len(turni)
    mu, obiettivo, c_max = _parametri_coda(p)
    n_giorni = int(giorni) if giorni else _giorni_periodo(fact)
    q = float(quota if quota is not None else _val(p, "cdc", "quota_base", predefinito=0.5))

    ora = _ora(fact)
    t_idx = np.where(ora >= 0, _mappa_turni(turni)[np.clip(ora, 0, 23)], -1)
    valido = t_idx >= 0
    s_cod, s_uniq = pd.factorize(_strutture(fact), sort=True)
    strutture = pd.Index(pd.array(np.asarray(s_uniq, dtype=object), dtype="string"))
    n_celle = len(strutture) * nt
    cella = s_cod * nt + t_idx
    accessi = np.bincount(cella[valido], minlength=n_celle).astype(float)

    ore_turno = np.tile(np.array([t["ore"] for t in turni], dtype=float), len(strutture))
    lam = accessi / (n_giorni * ore_turno)
    medici = _medici_personale(personale, strutture, turni) + float(medici_extra)
    m = _mmc_array(lam, mu, medici)
    minimi = _medici_minimi_array(lam, mu, obiettivo, c_max)

    out = pd.DataFrame({
        "codice_struttura": pd.array(np.repeat(np.asarray(strutture, dtype=object), nt), dtype="string"),
        "turno": pd.array([t["codice"] for t in turni] * len(strutture), dtype="string"),
        "turno_nome": pd.array([t["nome"] for t in turni] * len(strutture), dtype="string"),
        "ore_turno": ore_turno,
        "giorni": n_giorni,
        "accessi": accessi.astype(np.int64),
        "lambda_h": lam,
        "mu_h": mu,
        "medici": _intero(medici),
        "a": m["a"],
        "rho": m["rho"],
        "p_attesa": m["p_attesa"],
        "wq_min": m["wq_min"],
        "lq": m["lq"],
        "stato": pd.array(_stato(m["rho"], m["wq_min"], medici, obiettivo), dtype="string"),
        "medici_minimi": _intero(minimi),
        "medici_mancanti": _intero(np.where(np.isfinite(medici) & np.isfinite(minimi),
                                            np.maximum(0, minimi - medici), np.nan)),
    })
    if "attesa_min" in fact.columns:
        att = pd.to_numeric(fact["attesa_min"], errors="coerce").to_numpy(dtype=float)
        sel = valido & np.isfinite(att)
        med_oss = pd.Series(att[sel]).groupby(cella[sel]).median()
        out["attesa_osservata_mediana_min"] = med_oss.reindex(range(n_celle)).to_numpy()

    comp = _compatibili(fact)
    if comp is not None:
        orario = _val(p, "cdc", "orario_spoke", predefinito={"giorni": [1, 2, 3, 4, 5, 6], "inizio": 8, "fine": 20})
        maschera = _maschera_settimana(orario)
        gs = _giorno_settimana(fact)
        in_spoke = (gs >= 1) & (ora >= 0) & maschera[np.clip(gs - 1, 0, 6), np.clip(ora, 0, 23)]
        n_spoke = np.bincount(cella[valido & comp & in_spoke], minlength=n_celle).astype(float)
        deviati = q * n_spoke
        lam2 = np.maximum(accessi - deviati, 0) / (n_giorni * ore_turno)
        m2 = _mmc_array(lam2, mu, medici)
        out["accessi_compatibili_orario_spoke"] = n_spoke.astype(np.int64)
        out["accessi_deviati"] = deviati
        out["lambda_cdc"] = lam2
        out["rho_cdc"] = m2["rho"]
        out["wq_cdc_min"] = m2["wq_min"]
        out["stato_cdc"] = pd.array(_stato(m2["rho"], m2["wq_min"], medici, obiettivo), dtype="string")
        out["medici_minimi_cdc"] = _intero(_medici_minimi_array(lam2, mu, obiettivo, c_max))
        out.attrs["quota_cdc"] = q
    out.attrs.update({"accessi_senza_turno": int((~valido).sum()), "tempo_visita_min": 60.0 / mu,
                      "attesa_obiettivo_min": obiettivo, "giorni": n_giorni})
    return out


def riepilogo_turni(tabella: pd.DataFrame) -> dict:
    """Conteggi semplici da `tabella_turni`: celle critiche, instabili, medici in organico, minimi, mancanti.

    Senza personale indicato, medici_in_organico e medici_mancanti sono None (non 0)."""
    def _conta(col: str) -> dict:
        s = tabella[col].astype("string")
        return {"critici_o_instabili": int(s.isin([STATO_CRITICO, STATO_INSTABILE]).sum()),
                "instabili": int(s.eq(STATO_INSTABILE).sum())}

    senza_organico = bool(tabella["medici"].isna().all())     # personale non indicato: niente da confrontare
    out = {"celle": int(len(tabella)), **_conta("stato"),
           "medici_in_organico": None if senza_organico else int(tabella["medici"].sum()),
           "medici_minimi": int(tabella["medici_minimi"].sum()),
           "medici_mancanti": None if senza_organico else int(tabella["medici_mancanti"].sum())}
    if "stato_cdc" in tabella.columns:
        c = _conta("stato_cdc")
        out.update({"critici_o_instabili_cdc": c["critici_o_instabili"], "instabili_cdc": c["instabili"],
                    "medici_minimi_cdc": int(tabella["medici_minimi_cdc"].sum())})
    return out


def profilo_orario(fact: pd.DataFrame, parametri: Mapping | None = None, *, personale: pd.DataFrame | None = None,
                   per_struttura: bool = True, quota: float | None = None) -> pd.DataFrame:
    """Arrivi medi per giorno della settimana x ora e medici necessari ora per ora.

    lambda(g, h) = arrivi nel giorno g all'ora h / numero di giorni g nel periodo. I medici necessari sono il
    minimo con attesa media <= obiettivo (approssimazione stazionaria punto per punto). Con `personale` si
    confrontano con i medici del turno che contiene l'ora. Con `cdc_classe` si aggiunge lo scenario CdC.
    """
    p = _parametri_completi(parametri)
    turni = _turni(p)
    mappa = _mappa_turni(turni)
    mu, obiettivo, c_max = _parametri_coda(p)
    q = float(quota if quota is not None else _val(p, "cdc", "quota_base", predefinito=0.5))
    occ = _occorrenze_giorni(fact)

    gs = _giorno_settimana(fact)
    ora = _ora(fact)
    valido = (gs >= 1) & (ora >= 0)
    if per_struttura:
        s_cod, s_uniq = pd.factorize(_strutture(fact), sort=True)
        strutture = pd.Index(pd.array(np.asarray(s_uniq, dtype=object), dtype="string"))
    else:
        s_cod = np.zeros(len(fact), dtype=np.int64)
        strutture = pd.Index(pd.array(["Tutte"], dtype="string"))
    ns = len(strutture)
    chiave = s_cod * 168 + (gs - 1) * 24 + ora
    accessi = np.bincount(chiave[valido], minlength=ns * 168).astype(float)
    g_col = np.tile(np.repeat(np.arange(1, 8), 24), ns)
    h_col = np.tile(np.tile(np.arange(24), 7), ns)
    occ_col = occ[g_col - 1]
    with np.errstate(divide="ignore", invalid="ignore"):
        lam = np.where(occ_col > 0, accessi / occ_col, np.nan)
    t_idx = mappa[h_col]
    out = pd.DataFrame({
        "giorno_settimana": g_col,
        "ora": h_col,
        "turno": pd.array([turni[i]["codice"] if i >= 0 else None for i in t_idx], dtype="string"),
        "accessi": accessi.astype(np.int64),
        "occorrenze": occ_col.astype(np.int64),
        "lambda_h": lam,
        "a": lam / mu,
        "medici_necessari": _intero(_medici_minimi_array(lam, mu, obiettivo, c_max)),
    })
    if per_struttura:
        out.insert(0, "codice_struttura", pd.array(np.repeat(np.asarray(strutture, dtype=object), 168),
                                                   dtype="string"))
    if personale is not None and per_struttura:
        per_turno = _medici_personale(personale, strutture, turni)
        s_col = np.repeat(np.arange(ns), 168)
        medici = np.where(t_idx >= 0, per_turno[s_col * len(turni) + np.clip(t_idx, 0, None)], np.nan)
        m = _mmc_array(lam, mu, medici)
        out["medici"] = _intero(medici)
        out["rho"] = m["rho"]
        out["wq_min"] = m["wq_min"]
        out["stato"] = pd.array(_stato(m["rho"], m["wq_min"], medici, obiettivo), dtype="string")
    comp = _compatibili(fact)
    if comp is not None:
        orario = _val(p, "cdc", "orario_spoke", predefinito={"giorni": [1, 2, 3, 4, 5, 6], "inizio": 8, "fine": 20})
        maschera = _maschera_settimana(orario)
        in_spoke = valido & maschera[np.clip(gs - 1, 0, 6), np.clip(ora, 0, 23)]
        dev = q * np.bincount(chiave[valido & comp & in_spoke], minlength=ns * 168)
        with np.errstate(divide="ignore", invalid="ignore"):
            lam2 = np.where(occ_col > 0, np.maximum(accessi - dev, 0) / occ_col, np.nan)
        out["accessi_deviati"] = dev
        out["lambda_cdc"] = lam2
        out["medici_necessari_cdc"] = _intero(_medici_minimi_array(lam2, mu, obiettivo, c_max))
    out.attrs.update({"tempo_visita_min": 60.0 / mu, "attesa_obiettivo_min": obiettivo})
    return out
