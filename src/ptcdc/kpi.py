"""Indicatori sugli accessi di Pronto Soccorso.

Le funzioni leggono solo le colonne della fact standardizzata (`contract.FACT_ACCESSI`), già filtrata
dall'app, e restituiscono DataFrame ordinati o dizionari con numeri semplici. Escono solo conteggi
aggregati: nessuna riga di paziente.

Regole comuni:
- tempi (attesa, permanenza): mediana e 90° percentile con interpolazione lineare
  (come `numpy.percentile` e PERCENTILE.INC di Excel), mai la media;
- quote: il denominatore conta solo gli accessi con il dato valorizzato; NaN se il denominatore è zero;
- periodo: giorni di calendario tra la prima e l'ultima `data_arrivo`, estremi compresi;
- fattore annuo = 365 / giorni del periodo;
- colonna facoltativa tutta vuota: il risultato è NaN o una tabella vuota, mai un errore;
- calcoli vettoriali (nessun ciclo sulle righe): devono restare veloci anche con milioni di accessi.
"""
from __future__ import annotations

import math
import re
from datetime import date

import numpy as np
import pandas as pd

NAN = float("nan")
GIORNI_ANNO = 365.0
_US_ORA = 3_600_000_000  # microsecondi in un'ora

# Gruppi di esito e di arrivo usati negli indicatori (valori di `esito_gruppo` e `modalita_arrivo_gruppo`).
GRUPPO_RICOVERO = "Ricovero"
GRUPPO_TRASFERIMENTO = "Trasferimento"
GRUPPO_ABBANDONO = "Abbandono"
GRUPPO_DECESSO = "Decesso"
ARRIVO_AUTONOMO = "Autonomo"
ARRIVO_NON_RILEVATO = "Non rilevato"

_MANCA = object()   # segnaposto: parametro non trovato


# --------------------------------------------------------------------------------------------
# Funzioni di servizio
# --------------------------------------------------------------------------------------------

def _registro_predefinito() -> dict:
    """Valori predefiniti del registro (`config/parametri.yaml`)."""
    from .config import carica_parametri  # import pigro: config.py è un modulo separato

    return carica_parametri()


def _parametri(parametri: dict | None) -> dict:
    """Parametri dati oppure quelli predefiniti del registro."""
    return _registro_predefinito() if parametri is None else parametri


def _valore(x):
    """Riduce `{valore: ...}` al solo valore."""
    while isinstance(x, dict) and "valore" in x:
        x = x["valore"]
    return x


def _cerca(nodo: object, percorso: str) -> object:
    for chiave in percorso.split("."):
        nodo = _valore(nodo)
        if not isinstance(nodo, dict) or chiave not in nodo:
            return _MANCA
        nodo = nodo[chiave]
    return _valore(nodo)


def _par(parametri: dict, percorso: str, predefinito: object = _MANCA):
    """Legge un parametro con un percorso puntato (es. "tempi.soglie_permanenza_ore").

    Se manca nei parametri dati si usa il registro predefinito; poi `predefinito`; altrimenti errore.
    """
    v = _cerca(parametri, percorso)
    if v is _MANCA:
        v = _cerca(_registro_predefinito(), percorso)
    if v is _MANCA:
        if predefinito is _MANCA:
            raise KeyError(f"Parametro mancante: {percorso}")
        return predefinito
    return v


def _per_livello(valori: dict) -> dict[int, float]:
    """Dizionario {livello: numero} con chiavi intere (nel YAML possono essere testo o numeri)."""
    return {int(k): float(_valore(v)) for k, v in valori.items()}


def _float(s: pd.Series) -> np.ndarray:
    """Valori numerici come array float64 (NaN = mancante)."""
    return pd.to_numeric(s, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)


def _percentile(s: pd.Series | np.ndarray, q: float) -> float:
    a = s if isinstance(s, np.ndarray) else _float(s)
    a = a[~np.isnan(a)]
    return float(np.percentile(a, q)) if a.size else NAN


def _mediana(s) -> float:
    return _percentile(s, 50)


def _p90(s) -> float:
    return _percentile(s, 90)


def _div(a, b) -> float:
    """a / b come float; NaN se b è zero o mancante."""
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return NAN
    if math.isnan(a) or math.isnan(b) or b == 0:
        return NAN
    return a / b


def _bool(s: pd.Series) -> np.ndarray:
    """Vero/falso/vuoto come float (1, 0, NaN): la media salta i vuoti."""
    b = s.astype("boolean")
    return np.where(b.isna().to_numpy(), np.nan, b.fillna(False).to_numpy(dtype=bool).astype("float64"))


def _in_gruppo(s: pd.Series, valori, escludi=()) -> np.ndarray:
    """1 se il valore è tra `valori`, 0 altrimenti, NaN se mancante o tra `escludi`."""
    t = s.astype("string")
    vuoto = t.isna().to_numpy()
    if escludi:
        vuoto = vuoto | t.isin(list(escludi)).to_numpy(dtype=bool)
    sel = t.isin(list(valori)).to_numpy(dtype=bool)
    return np.where(vuoto, np.nan, sel.astype("float64"))


def _media(a: np.ndarray) -> float:
    """Media che salta i NaN (per le quote fatte di 0 e 1)."""
    a = a[~np.isnan(a)]
    return float(a.mean()) if a.size else NAN


def _minore(fact: pd.DataFrame, momento: str) -> np.ndarray:
    """Codice minore (verde o bianco) come 1/0/NaN; se il flag è vuoto si usa il livello 4-5."""
    flag = fact[f"triage_{momento}_minore"]
    if flag.notna().any():
        return _bool(flag)
    liv = _float(fact[f"triage_{momento}_livello"])
    return np.where(np.isnan(liv), np.nan, np.isin(liv, (4.0, 5.0)).astype("float64"))


def _date_arrivo(fact: pd.DataFrame) -> pd.Series:
    """Data di arrivo (mezzanotte); se manca si ricava da `dt_arrivo`."""
    d = fact["data_arrivo"]
    if d.isna().any():
        d = d.where(d.notna(), fact["dt_arrivo"].dt.floor("D"))
    return d


def _ora_arrivo(fact: pd.DataFrame) -> pd.Series:
    """Ora di arrivo 0-23 (Int64); se manca si ricava da `dt_arrivo`."""
    ora = fact["ora_arrivo"].astype("Int64")
    if ora.isna().any():
        ora = ora.fillna(fact["dt_arrivo"].dt.hour.astype("Int64"))
    return ora


def _vuota(colonne: dict[str, str]) -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in colonne.items()})


def _testo(s: pd.Series) -> pd.Series:
    return s.astype("string")


# --------------------------------------------------------------------------------------------
# Periodo
# --------------------------------------------------------------------------------------------

def periodo(fact: pd.DataFrame) -> tuple[date | None, date | None]:
    """Prima e ultima data di arrivo (None se non ci sono date)."""
    d = _date_arrivo(fact).dropna()
    if d.empty:
        return None, None
    return d.min().date(), d.max().date()


def giorni_periodo(fact: pd.DataFrame) -> int:
    """Giorni di calendario tra la prima e l'ultima data di arrivo, estremi compresi (0 se vuoto)."""
    inizio, fine = periodo(fact)
    if inizio is None:
        return 0
    return (fine - inizio).days + 1


def fattore_annuo(fact: pd.DataFrame) -> float:
    """365 / giorni del periodo: porta a un anno i conteggi del periodo (NaN se vuoto)."""
    return _div(GIORNI_ANNO, giorni_periodo(fact))


def _giorni_calendario(fact: pd.DataFrame) -> pd.DatetimeIndex:
    inizio, fine = periodo(fact)
    if inizio is None:
        return pd.DatetimeIndex([], dtype="datetime64[us]")
    return pd.date_range(inizio, fine, freq="D", unit="us")


# --------------------------------------------------------------------------------------------
# Panoramica
# --------------------------------------------------------------------------------------------

def panoramica(fact: pd.DataFrame, parametri: dict | None = None) -> dict:
    """Numeri principali del periodo in un dizionario.

    Quote di esito: sugli accessi con esito valorizzato. Codici minori: livello 4-5 (verde o bianco)
    sugli accessi con triage valorizzato. Arrivi autonomi: il denominatore esclude "Non rilevato" e i vuoti.
    Permanenza oltre h ore: `permanenza_min > h*60` sugli accessi con permanenza (una chiave per soglia
    di `tempi.soglie_permanenza_ore`). Ritorni e utenti frequenti: vedi `ritorni()` e `utenti_frequenti()`.
    """
    par = _parametri(parametri)
    n = len(fact)
    giorni = giorni_periodo(fact)
    ids = fact["id_paziente"]
    pazienti = int(ids.nunique(dropna=True)) if ids.notna().any() else NAN
    esito = fact["esito_gruppo"]
    attesa = _float(fact["attesa_min"])
    permanenza = _float(fact["permanenza_min"])
    valore = _float(fact["valore_prestazioni_eur"])
    valore_noto = valore[~np.isnan(valore)]

    out: dict = {
        "accessi": n,
        "pazienti": pazienti,
        "giorni": giorni,
        "accessi_giorno": _div(n, giorni),
        "accessi_per_paziente": _div(int(ids.notna().sum()), pazienti),
        "quota_ricoveri": _media(_in_gruppo(esito, [GRUPPO_RICOVERO])),
        "quota_trasferimenti": _media(_in_gruppo(esito, [GRUPPO_TRASFERIMENTO])),
        "quota_abbandoni": _media(_in_gruppo(esito, [GRUPPO_ABBANDONO])),
        "quota_decessi": _media(_in_gruppo(esito, [GRUPPO_DECESSO])),
        "attesa_mediana": _mediana(attesa),
        "attesa_p90": _p90(attesa),
        "permanenza_mediana": _mediana(permanenza),
        "permanenza_p90": _p90(permanenza),
    }
    perm_nota = permanenza[~np.isnan(permanenza)]
    for h in _par(par, "tempi.soglie_permanenza_ore"):
        h = float(_valore(h))
        out[f"quota_permanenza_oltre_{h:g}h"] = (
            float((perm_nota > h * 60).mean()) if perm_nota.size else NAN)
    out["quota_codici_minori_ingresso"] = _media(_minore(fact, "ingresso"))
    out["quota_codici_minori_uscita"] = _media(_minore(fact, "uscita"))
    out["quota_arrivi_autonomi"] = _media(_in_gruppo(fact["modalita_arrivo_gruppo"], [ARRIVO_AUTONOMO],
                                                     escludi=[ARRIVO_NON_RILEVATO]))
    out["valore_totale"] = float(valore_noto.sum()) if valore_noto.size else NAN
    out["valore_medio"] = float(valore_noto.mean()) if valore_noto.size else NAN

    dimissione = fact["dt_dimissione"]
    if dimissione.notna().any():
        flag = fact["flag_senza_dimissione"]
        out["accessi_senza_dimissione"] = (int(flag.fillna(False).sum()) if flag.notna().any()
                                           else int(dimissione.isna().sum()))
    else:
        out["accessi_senza_dimissione"] = NAN

    ore = float(_par(par, "pazienti.ritorno_entro_ore"))
    rit = ritorni(fact, ore=ore)
    out[f"ritorni_{ore:g}h_quota"] = rit["quota"]
    out["ritorni_quota"] = rit["quota"]
    out["ritorni_ore"] = ore

    freq = utenti_frequenti(fact, soglia_anno=float(_par(par, "pazienti.utente_frequente_accessi_anno")))
    out["utenti_frequenti"] = freq["pazienti"]
    out["quota_accessi_utenti_frequenti"] = freq["quota_accessi"]
    out["soglia_utenti_frequenti"] = freq["soglia_periodo"]
    out["periodo"] = periodo(fact)
    return out


# --------------------------------------------------------------------------------------------
# Serie temporali
# --------------------------------------------------------------------------------------------

def serie_giornaliera(fact: pd.DataFrame) -> pd.DataFrame:
    """Accessi per giorno (anche i giorni senza accessi) e media mobile su 7 giorni (gli ultimi 7)."""
    colonne = {"data": "datetime64[us]", "giorno_settimana": "int64", "accessi": "int64",
               "media_mobile_7": "float64"}
    giorni = _giorni_calendario(fact)
    if giorni.empty:
        return _vuota(colonne)
    conta = _date_arrivo(fact).dropna().value_counts()
    conta.index = pd.DatetimeIndex(conta.index).as_unit("us")
    accessi = conta.reindex(giorni, fill_value=0).astype("int64")
    out = pd.DataFrame({"data": giorni, "giorno_settimana": giorni.day_of_week.astype("int64") + 1,
                        "accessi": accessi.to_numpy()})
    out["media_mobile_7"] = out["accessi"].rolling(7, min_periods=7).mean()
    return out


def serie_mensile(fact: pd.DataFrame) -> pd.DataFrame:
    """Per mese (`anno_mese` "AAAA-MM", anche su più anni): accessi, giorni nel periodo, accessi al giorno,
    pazienti distinti, attesa e permanenza mediane. I mesi senza accessi dentro il periodo restano con 0."""
    colonne = {"anno_mese": "string", "anno": "int64", "mese": "int64", "giorni": "int64", "accessi": "int64",
               "accessi_giorno": "float64", "pazienti": "float64", "attesa_mediana": "float64",
               "permanenza_mediana": "float64"}
    giorni = _giorni_calendario(fact)
    if giorni.empty:
        return _vuota(colonne)
    d = _date_arrivo(fact)
    chiave = (d.dt.year * 100 + d.dt.month).astype("Int64")
    df = pd.DataFrame({"chiave": chiave, "id_paziente": fact["id_paziente"],
                       "attesa": _float(fact["attesa_min"]), "permanenza": _float(fact["permanenza_min"])})
    df = df[df["chiave"].notna()]
    g = df.groupby("chiave")
    agg = pd.DataFrame({"accessi": g.size(), "pazienti": g["id_paziente"].nunique().astype("float64"),
                        "attesa_mediana": g["attesa"].median(), "permanenza_mediana": g["permanenza"].median()})
    if fact["id_paziente"].isna().all():
        agg["pazienti"] = NAN
    giorni_mese = pd.Series(1, index=giorni.year * 100 + giorni.month).groupby(level=0).sum()
    agg.index = agg.index.astype("int64")
    out = agg.reindex(giorni_mese.index)
    out["accessi"] = out["accessi"].fillna(0).astype("int64")
    if fact["id_paziente"].notna().any():
        out["pazienti"] = out["pazienti"].fillna(0.0)
    out["giorni"] = giorni_mese.astype("int64")
    out = out.rename_axis("chiave").reset_index()
    out["anno"] = (out["chiave"] // 100).astype("int64")
    out["mese"] = (out["chiave"] % 100).astype("int64")
    out["anno_mese"] = pd.Series([f"{a:04d}-{m:02d}" for a, m in zip(out["anno"], out["mese"], strict=True)],
                                 dtype="string")
    out["accessi_giorno"] = out["accessi"] / out["giorni"]
    return out[list(colonne)].astype(colonne)


def matrice_ora_giorno(fact: pd.DataFrame) -> pd.DataFrame:
    """Arrivi medi per giorno della settimana (1 = lunedì) e ora: accessi / numero di quei giorni nel periodo."""
    colonne = {"giorno_settimana": "int64", "ora": "int64", "accessi": "int64", "giorni": "int64",
               "accessi_medi": "float64"}
    giorni = _giorni_calendario(fact)
    if giorni.empty:
        return _vuota(colonne)
    gs = (_date_arrivo(fact).dt.day_of_week + 1).astype("Int64")
    ora = _ora_arrivo(fact)
    ok = (gs.notna() & ora.between(0, 23).fillna(False)).to_numpy(dtype=bool)
    idx = (gs[ok].to_numpy(dtype="int64") - 1) * 24 + ora[ok].to_numpy(dtype="int64")
    conta = np.bincount(idx, minlength=7 * 24)[: 7 * 24]
    n_giorni = np.bincount(giorni.day_of_week, minlength=7)
    out = pd.DataFrame({"giorno_settimana": np.repeat(np.arange(1, 8), 24), "ora": np.tile(np.arange(24), 7),
                        "accessi": conta.astype("int64")})
    out["giorni"] = n_giorni[out["giorno_settimana"].to_numpy() - 1].astype("int64")
    out["accessi_medi"] = np.where(out["giorni"] > 0, out["accessi"] / out["giorni"].where(out["giorni"] > 0, 1),
                                   np.nan)
    return out.astype(colonne)


# --------------------------------------------------------------------------------------------
# Tabelle per gruppo
# --------------------------------------------------------------------------------------------

def _base(fact: pd.DataFrame) -> pd.DataFrame:
    """Colonne di lavoro per le tabelle di gruppo (tempi e quote come 1/0/NaN)."""
    esito = fact["esito_gruppo"]
    return pd.DataFrame({
        "id_paziente": fact["id_paziente"],
        "attesa": _float(fact["attesa_min"]),
        "permanenza": _float(fact["permanenza_min"]),
        "ricovero": _in_gruppo(esito, [GRUPPO_RICOVERO]),
        "abbandono": _in_gruppo(esito, [GRUPPO_ABBANDONO]),
        "minore_ingresso": _minore(fact, "ingresso"),
        "minore_uscita": _minore(fact, "uscita"),
    }, index=fact.index)


def _ordine_livello(liv: pd.Series) -> pd.Series:
    """Ordine dei livelli: 1..5, poi 0 (deceduto), poi i vuoti."""
    v = liv.astype("Float64")
    return v.mask((v == 0).fillna(False), 6).fillna(7)


def per_triage(fact: pd.DataFrame, momento: str = "ingresso") -> pd.DataFrame:
    """Per codice di triage (`momento` "ingresso" o "uscita"): accessi, quota sul totale, attesa e permanenza
    (mediana e P90), quota di ricoveri. I triage mancanti formano una riga con codice vuoto."""
    if momento not in ("ingresso", "uscita"):
        raise ValueError("momento deve essere 'ingresso' o 'uscita'")
    colonne = {"codice": "string", "livello": "Int64", "accessi": "int64", "quota": "float64",
               "attesa_mediana": "float64", "attesa_p90": "float64", "permanenza_mediana": "float64",
               "permanenza_p90": "float64", "quota_ricoveri": "float64"}
    if fact.empty:
        return _vuota(colonne)
    df = _base(fact)
    df["codice"] = _testo(fact[f"triage_{momento}"])
    df["livello"] = fact[f"triage_{momento}_livello"].astype("Int64")
    g = df.groupby(["codice", "livello"], dropna=False)
    out = pd.DataFrame({
        "accessi": g.size(),
        "attesa_mediana": g["attesa"].median(), "attesa_p90": g["attesa"].quantile(0.9),
        "permanenza_mediana": g["permanenza"].median(), "permanenza_p90": g["permanenza"].quantile(0.9),
        "quota_ricoveri": g["ricovero"].mean(),
    }).reset_index()
    out["quota"] = out["accessi"] / len(fact)
    out["_o"] = _ordine_livello(out["livello"])
    out = out.sort_values(["_o", "codice"], na_position="last", kind="mergesort").reset_index(drop=True)
    return out[list(colonne)].astype(colonne)


def per_struttura(fact: pd.DataFrame) -> pd.DataFrame:
    """Per struttura: accessi, quota, pazienti, quote di codici minori (ingresso e uscita), attesa e permanenza
    (mediana e P90), quota di ricoveri e di abbandoni. Ordinata per accessi decrescenti."""
    colonne = {"codice_struttura": "string", "accessi": "int64", "quota": "float64", "pazienti": "float64",
               "quota_minori_ingresso": "float64", "quota_minori_uscita": "float64",
               "attesa_mediana": "float64", "attesa_p90": "float64", "permanenza_mediana": "float64",
               "permanenza_p90": "float64", "quota_ricoveri": "float64", "quota_abbandoni": "float64"}
    if fact.empty:
        return _vuota(colonne)
    df = _base(fact)
    df["codice_struttura"] = _testo(fact["codice_struttura"])
    g = df.groupby("codice_struttura", dropna=False)
    out = pd.DataFrame({
        "accessi": g.size(),
        "pazienti": g["id_paziente"].nunique().astype("float64"),
        "quota_minori_ingresso": g["minore_ingresso"].mean(), "quota_minori_uscita": g["minore_uscita"].mean(),
        "attesa_mediana": g["attesa"].median(), "attesa_p90": g["attesa"].quantile(0.9),
        "permanenza_mediana": g["permanenza"].median(), "permanenza_p90": g["permanenza"].quantile(0.9),
        "quota_ricoveri": g["ricovero"].mean(), "quota_abbandoni": g["abbandono"].mean(),
    }).reset_index()
    if fact["id_paziente"].isna().all():
        out["pazienti"] = NAN
    out["quota"] = out["accessi"] / len(fact)
    out = out.sort_values(["accessi", "codice_struttura"], ascending=[False, True], na_position="last",
                          kind="mergesort").reset_index(drop=True)
    return out[list(colonne)].astype(colonne)


def per_esito(fact: pd.DataFrame) -> pd.DataFrame:
    """Per codice di esito: gruppo, accessi, quota sul totale, permanenza mediana e P90."""
    colonne = {"esito": "string", "esito_gruppo": "string", "accessi": "int64", "quota": "float64",
               "permanenza_mediana": "float64", "permanenza_p90": "float64"}
    if fact.empty:
        return _vuota(colonne)
    df = pd.DataFrame({"esito": _testo(fact["esito"]), "esito_gruppo": _testo(fact["esito_gruppo"]),
                       "permanenza": _float(fact["permanenza_min"])})
    g = df.groupby(["esito", "esito_gruppo"], dropna=False)
    out = pd.DataFrame({"accessi": g.size(), "permanenza_mediana": g["permanenza"].median(),
                        "permanenza_p90": g["permanenza"].quantile(0.9)}).reset_index()
    out["quota"] = out["accessi"] / len(fact)
    out = out.sort_values(["accessi", "esito"], ascending=[False, True], na_position="last",
                          kind="mergesort").reset_index(drop=True)
    return out[list(colonne)].astype(colonne)


def flussi(fact: pd.DataFrame, da: str = "modalita_arrivo_gruppo", a: str = "esito_gruppo",
           mancante: str = "Non rilevato") -> pd.DataFrame:
    """Coppie sorgente → destinazione con il numero di accessi (per il diagramma di Sankey).
    I valori vuoti diventano `mancante`, così ogni accesso resta nei totali."""
    colonne = {"sorgente": "string", "destinazione": "string", "accessi": "int64"}
    for c in (da, a):
        if c not in fact.columns:
            raise ValueError(f"Colonna non presente nella fact: {c}")
    if fact.empty:
        return _vuota(colonne)
    df = pd.DataFrame({"sorgente": _testo(fact[da]).fillna(mancante),
                       "destinazione": _testo(fact[a]).fillna(mancante)})
    out = df.groupby(["sorgente", "destinazione"]).size().rename("accessi").reset_index()
    out = out.sort_values(["accessi", "sorgente", "destinazione"], ascending=[False, True, True],
                          kind="mergesort").reset_index(drop=True)
    return out.astype(colonne)


def _inizio_fascia(etichetta: str) -> float:
    m = re.match(r"\s*(\d+)", str(etichetta))
    return float(m.group(1)) if m else math.inf


def piramide(fact: pd.DataFrame) -> pd.DataFrame:
    """Accessi per fascia d'età e sesso (solo M e F), con tutte le combinazioni (anche a zero).
    Le fasce sono ordinate per età iniziale (es. "0-14", "15-44", ..., "85+")."""
    colonne = {"fascia_eta": "string", "sesso": "string", "accessi": "int64"}
    fascia = _testo(fact["fascia_eta"])
    sesso = _testo(fact["sesso"])
    ok = (fascia.notna() & sesso.isin(["M", "F"])).to_numpy(dtype=bool)
    if not ok.any():
        return _vuota(colonne)
    conta = pd.DataFrame({"fascia_eta": fascia[ok], "sesso": sesso[ok]}).groupby(["fascia_eta", "sesso"]).size()
    fasce = sorted(fascia[ok].unique(), key=lambda f: (_inizio_fascia(f), f))
    griglia = pd.MultiIndex.from_product([pd.Index(fasce, dtype="string"), pd.Index(["M", "F"], dtype="string")],
                                         names=["fascia_eta", "sesso"])
    out = conta.reindex(griglia, fill_value=0).rename("accessi").reset_index()
    return out.astype(colonne)


def diagnosi_frequenti(fact: pd.DataFrame, n: int = 20, per: str = "codice") -> pd.DataFrame:
    """Diagnosi principali più frequenti (`per="codice"`) o capitoli ICD-9-CM (`per="capitolo"`).
    Le diagnosi vuote vengono escluse PRIMA della classifica; la quota è sul totale degli accessi."""
    if per not in ("codice", "capitolo"):
        raise ValueError("per deve essere 'codice' o 'capitolo'")
    chiavi = ["diagnosi_principale", "diagnosi_capitolo"] if per == "codice" else ["diagnosi_capitolo"]
    colonne = {c: "string" for c in chiavi} | {"accessi": "int64", "quota": "float64"}
    df = pd.DataFrame({c: _testo(fact[c]) for c in chiavi})
    df = df[df[chiavi[0]].notna()]
    if df.empty:
        return _vuota(colonne)
    out = df.groupby(chiavi, dropna=False).size().rename("accessi").reset_index()
    out = out.sort_values(["accessi", chiavi[0]], ascending=[False, True], kind="mergesort").head(int(n))
    out["quota"] = out["accessi"] / len(fact)
    return out.reset_index(drop=True)[list(colonne)].astype(colonne)


# --------------------------------------------------------------------------------------------
# Presenze in PS
# --------------------------------------------------------------------------------------------

_FINE_PRESENZA = {"dimissione": "dt_dimissione", "presa_carico": "dt_presa_carico"}


def _conta_presenti(arrivi: np.ndarray, uscite: np.ndarray, istanti: np.ndarray, modo: str) -> np.ndarray:
    """Metodo degli eventi (+1 all'arrivo, -1 all'uscita) con `searchsorted` su tempi ordinati."""
    arrivi = np.sort(arrivi)
    uscite = np.sort(uscite)
    usciti = np.searchsorted(uscite, istanti, side="right")           # uscita <= t
    if modo == "istante":                                              # arrivo <= t < uscita
        return np.searchsorted(arrivi, istanti, side="right") - usciti
    return np.searchsorted(arrivi, istanti + _US_ORA, side="left") - usciti   # presente durante [t, t+1h)


def presenze_orarie(fact: pd.DataFrame, fine: str = "dimissione", modo: str = "istante",
                    per_struttura: bool = False) -> pd.DataFrame:
    """Pazienti presenti a ogni ora piena (HH:00) del periodo, dal primo giorno alle 00:00 all'ultimo alle 23:00.

    - `fine="dimissione"`: presenti in PS (arrivo → dimissione); `fine="presa_carico"`: in attesa della
      presa in carico (arrivo → presa in carico).
    - `modo="istante"`: presenti all'istante HH:00 (arrivo <= t < uscita);
      `modo="ora"`: presenti in qualche momento dell'ora [HH:00, HH+1:00).
    - Esclusi gli accessi senza uscita o con durata negativa (leggera sottostima).
    - Le prime ore del periodo sono sottostimate: mancano i pazienti arrivati prima dell'inizio dei dati.
    """
    if fine not in _FINE_PRESENZA:
        raise ValueError(f"fine deve essere uno tra {sorted(_FINE_PRESENZA)}")
    if modo not in ("istante", "ora"):
        raise ValueError("modo deve essere 'istante' o 'ora'")
    colonne = ({"codice_struttura": "string"} if per_struttura else {}) | {
        "istante": "datetime64[us]", "data": "datetime64[us]", "giorno_settimana": "int64", "ora": "int64",
        "presenti": "int64"}
    giorni = _giorni_calendario(fact)
    arrivo = fact["dt_arrivo"]
    uscita = fact[_FINE_PRESENZA[fine]]
    ok = (arrivo.notna() & uscita.notna()).to_numpy(dtype=bool)
    if giorni.empty or not ok.any():
        return _vuota(colonne)
    a = arrivo[ok].to_numpy(dtype="datetime64[us]").view("int64")
    u = uscita[ok].to_numpy(dtype="datetime64[us]").view("int64")
    valida = u >= a
    a, u = a[valida], u[valida]
    griglia = pd.date_range(giorni[0], giorni[-1] + pd.Timedelta(hours=23), freq="h", unit="us")
    t = griglia.to_numpy(dtype="datetime64[us]").view("int64")
    tempo = pd.DataFrame({"istante": griglia, "data": griglia.floor("D"),
                          "giorno_settimana": griglia.day_of_week.astype("int64") + 1,
                          "ora": griglia.hour.astype("int64")})
    if not per_struttura:
        tempo["presenti"] = _conta_presenti(a, u, t, modo).astype("int64")
        return tempo.astype(colonne)
    strutture = _testo(fact["codice_struttura"])[ok][valida]
    codici, nomi = pd.factorize(strutture, use_na_sentinel=False)
    parti = []
    for i, nome in enumerate(nomi):                     # un giro per struttura, non per accesso
        sel = codici == i
        parte = tempo.copy()
        parte.insert(0, "codice_struttura", nome)
        parte["presenti"] = _conta_presenti(a[sel], u[sel], t, modo).astype("int64")
        parti.append(parte)
    out = pd.concat(parti, ignore_index=True)
    out["codice_struttura"] = out["codice_struttura"].astype("string")
    return out.sort_values(["codice_struttura", "istante"], kind="mergesort").reset_index(drop=True).astype(colonne)


def presenze_medie(fact: pd.DataFrame, fine: str = "dimissione", modo: str = "istante",
                   per_struttura: bool = False) -> pd.DataFrame:
    """Presenti medi e P90 per giorno della settimana (1 = lunedì) e ora, sui giorni del periodo.
    Opzioni come `presenze_orarie()`. `giorni` = numero di giorni di quel tipo nel periodo."""
    chiavi = (["codice_struttura"] if per_struttura else []) + ["giorno_settimana", "ora"]
    colonne = ({"codice_struttura": "string"} if per_struttura else {}) | {
        "giorno_settimana": "int64", "ora": "int64", "presenti_medi": "float64", "presenti_p90": "float64",
        "giorni": "int64"}
    p = presenze_orarie(fact, fine=fine, modo=modo, per_struttura=per_struttura)
    if p.empty:
        return _vuota(colonne)
    g = p.groupby(chiavi)["presenti"]
    out = pd.DataFrame({"presenti_medi": g.mean(), "presenti_p90": g.quantile(0.9), "giorni": g.size()})
    return out.reset_index().astype(colonne)


# --------------------------------------------------------------------------------------------
# Triage: attese entro i tempi massimi
# --------------------------------------------------------------------------------------------

def conformita_triage(fact: pd.DataFrame, parametri: dict | None = None,
                      tolleranza_immediato_min: float | None = None) -> pd.DataFrame:
    """Per livello armonizzato (1-5) di triage in ingresso: quota di accessi con `attesa_min` entro l'attesa
    massima (`triage.attesa_massima_min`) e confronto con l'obiettivo (`triage.quota_obiettivo_entro_attesa`).

    - Denominatore: accessi del livello con attesa valorizzata.
    - Entro = `attesa_min <= attesa_massima`. Per un livello "immediato" (attesa massima 0, il livello 1)
      vale `attesa_min < tolleranza_immediato_min`: se non indicata si legge
      `triage.tolleranza_immediato_min`, altrimenti 1 minuto (presa in carico nello stesso minuto
      dell'arrivo, perché i tempi sono di solito registrati al minuto).
    - Con i vecchi codici a colori il livello viene dalla tabella `triage.livello_da_colore`: il confronto
      con gli obiettivi del 2019 è solo indicativo.
    """
    par = _parametri(parametri)
    massimi = _per_livello(_par(par, "triage.attesa_massima_min"))
    obiettivi = _per_livello(_par(par, "triage.quota_obiettivo_entro_attesa"))
    if tolleranza_immediato_min is None:
        tolleranza_immediato_min = float(_par(par, "triage.tolleranza_immediato_min", 1.0))
    livello = _float(fact["triage_ingresso_livello"])
    attesa = _float(fact["attesa_min"])
    righe = []
    for liv in sorted(massimi):                         # un giro per livello (5), non per accesso
        sel = livello == liv
        valori = attesa[sel]
        valori = valori[~np.isnan(valori)]
        massimo = massimi[liv]
        entro = int((valori < tolleranza_immediato_min).sum() if massimo <= 0 else (valori <= massimo).sum())
        quota = entro / valori.size if valori.size else NAN
        obiettivo = obiettivi.get(liv, NAN)
        righe.append({"livello": liv, "attesa_massima": massimo, "accessi": int(sel.sum()),
                      "accessi_valutati": int(valori.size), "entro": entro, "quota_entro": quota,
                      "obiettivo": obiettivo, "scarto": quota - obiettivo,
                      "raggiunto": pd.NA if math.isnan(quota) or math.isnan(obiettivo) else bool(quota >= obiettivo),
                      "attesa_mediana": _mediana(valori), "attesa_p90": _p90(valori)})
    colonne = {"livello": "int64", "attesa_massima": "float64", "accessi": "int64", "accessi_valutati": "int64",
               "entro": "int64", "quota_entro": "float64", "obiettivo": "float64", "scarto": "float64",
               "raggiunto": "boolean", "attesa_mediana": "float64", "attesa_p90": "float64"}
    if not righe:
        return _vuota(colonne)
    return pd.DataFrame(righe)[list(colonne)].astype(colonne)


# --------------------------------------------------------------------------------------------
# Pazienti: ritorni e utenti frequenti
# --------------------------------------------------------------------------------------------

def ritorni(fact: pd.DataFrame, ore: float = 72) -> dict:
    """Ritorni in PS entro `ore` ore.

    Un ritorno è l'accesso successivo dello stesso paziente (in qualsiasi struttura) con arrivo più tardi
    dell'arrivo precedente ed entro `ore` ore dalla dimissione precedente (dall'arrivo se la dimissione
    manca o è prima dell'arrivo). Un accesso che inizia prima della fine del precedente (accessi
    sovrapposti, es. trasferimenti) non è un ritorno ed è contato a parte.

    Restituisce: accessi valutati (con paziente e arrivo), accessi seguiti da un ritorno, quota,
    pazienti con almeno un ritorno, ritorni conclusi con ricovero e loro quota, ritorni "ad alto rischio"
    (conclusi con ricovero o decesso), accessi sovrapposti.
    Gli accessi vicini alla fine del periodo hanno meno tempo per un ritorno osservato (leggera sottostima).
    """
    ore = float(_valore(ore))
    out = {"ore": ore, "accessi_valutati": 0, "accessi_con_ritorno": 0, "quota": NAN, "pazienti_con_ritorno": 0,
           "ritorni_con_ricovero": 0, "quota_ritorni_con_ricovero": NAN, "ritorni_alto_rischio": 0,
           "quota_ritorni_alto_rischio": NAN, "accessi_sovrapposti": 0}
    ok = (fact["id_paziente"].notna() & fact["dt_arrivo"].notna()).to_numpy(dtype=bool)
    if not ok.any():
        return out
    codici = pd.factorize(fact["id_paziente"][ok])[0]
    arrivo = fact["dt_arrivo"][ok].to_numpy(dtype="datetime64[us]").view("int64")
    dim = fact["dt_dimissione"][ok]
    t_dim = dim.to_numpy(dtype="datetime64[us]").view("int64")
    fine = np.where(dim.notna().to_numpy(dtype=bool) & (t_dim >= arrivo), t_dim, arrivo)
    esito = fact["esito_gruppo"][ok]
    ricovero = _in_gruppo(esito, [GRUPPO_RICOVERO]) == 1
    grave = _in_gruppo(esito, [GRUPPO_RICOVERO, GRUPPO_DECESSO]) == 1
    ordine = np.lexsort((arrivo, codici))               # per paziente, poi per arrivo
    c, a, f = codici[ordine], arrivo[ordine], fine[ordine]
    stesso = c[1:] == c[:-1]
    delta = a[1:] - f[:-1]
    ritorno = stesso & (a[1:] > a[:-1]) & (delta >= 0) & (delta <= ore * _US_ORA)
    n_rit = int(ritorno.sum())
    n_ric = int((ritorno & ricovero[ordine][1:]).sum())
    n_grave = int((ritorno & grave[ordine][1:]).sum())
    out.update({
        "accessi_valutati": int(ok.sum()),
        "accessi_con_ritorno": n_rit,
        "quota": n_rit / int(ok.sum()),
        "pazienti_con_ritorno": int(np.unique(c[:-1][ritorno]).size),
        "ritorni_con_ricovero": n_ric,
        "quota_ritorni_con_ricovero": n_ric / n_rit if n_rit else NAN,
        "ritorni_alto_rischio": n_grave,
        "quota_ritorni_alto_rischio": n_grave / n_rit if n_rit else NAN,
        "accessi_sovrapposti": int((stesso & (delta < 0)).sum()),
    })
    return out


def soglia_frequenti(soglia_anno: float, giorni: int) -> int:
    """Soglia di accessi nel periodo per l'utente frequente.

    Regola: soglia annua × giorni del periodo / 365, arrotondata all'intero più vicino, mai sotto 2
    (un solo accesso non è mai "frequente"). Esempi con soglia 4: un anno → 4, sei mesi → 2, due anni → 8.
    """
    soglia_anno = float(_valore(soglia_anno))
    if giorni <= 0:
        return max(2, int(math.floor(soglia_anno + 0.5)))
    return max(2, int(math.floor(soglia_anno * giorni / GIORNI_ANNO + 0.5)))


def utenti_frequenti(fact: pd.DataFrame, soglia_anno: float = 4) -> dict:
    """Pazienti con almeno `soglia_periodo` accessi nel periodo (soglia annua riportata al periodo,
    vedi `soglia_frequenti()`) e quota dei loro accessi sugli accessi con paziente noto.

    Per confronto si riportano anche i pazienti con almeno `soglia_anno` accessi nel periodo, senza
    riportare la soglia (`pazienti_soglia_anno`, `quota_accessi_soglia_anno`): con meno di un anno di dati
    è un criterio più severo, con più anni più largo.
    """
    giorni = giorni_periodo(fact)
    soglia = soglia_frequenti(soglia_anno, giorni)
    out = {"soglia_anno": float(_valore(soglia_anno)), "giorni": giorni, "soglia_periodo": soglia,
           "pazienti": NAN, "pazienti_totali": NAN, "quota_pazienti": NAN, "accessi": NAN, "quota_accessi": NAN,
           "pazienti_soglia_anno": NAN, "quota_accessi_soglia_anno": NAN}
    ids = fact["id_paziente"].dropna()
    if ids.empty:
        return out
    conteggi = np.bincount(pd.factorize(ids)[0])
    totale = conteggi.sum()
    frequenti = conteggi >= soglia
    fissa = conteggi >= out["soglia_anno"]
    out.update({"pazienti": int(frequenti.sum()), "pazienti_totali": int(conteggi.size),
                "quota_pazienti": float(frequenti.mean()), "accessi": int(conteggi[frequenti].sum()),
                "quota_accessi": float(conteggi[frequenti].sum() / totale),
                "pazienti_soglia_anno": int(fissa.sum()),
                "quota_accessi_soglia_anno": float(conteggi[fissa].sum() / totale)})
    return out


# --------------------------------------------------------------------------------------------
# Territorio
# --------------------------------------------------------------------------------------------

def _residenti_italia(fact: pd.DataFrame) -> np.ndarray:
    """Accessi con comune di residenza italiano valorizzato."""
    cod = _testo(fact["comune_residenza"])
    ok = cod.notna().to_numpy(dtype=bool)
    tipo = _testo(fact["residenza_tipo"])
    if tipo.notna().any():
        ok = ok & tipo.eq("Italia").fillna(False).to_numpy(dtype=bool)
    else:
        ok = ok & ~cod.str.startswith("999").fillna(False).to_numpy(dtype=bool)
    return ok


def concentrazione(fact: pd.DataFrame, n: int = 10) -> dict:
    """Quota degli accessi che viene dai primi `n` comuni di residenza per numero di accessi.

    `quota_primi_n` è sugli accessi dei residenti in Italia; `quota_primi_n_su_totale` su tutti gli accessi.
    """
    cod = _testo(fact["comune_residenza"])[_residenti_italia(fact)]
    out = {"n": int(n), "comuni_con_accessi": 0, "accessi_residenti": 0, "accessi_primi_n": 0,
           "quota_primi_n": NAN, "quota_primi_n_su_totale": NAN, "comuni_primi_n": []}
    if cod.empty:
        return out
    conta = cod.value_counts().rename("accessi").rename_axis("cod").reset_index()
    conta = conta.sort_values(["accessi", "cod"], ascending=[False, True], kind="mergesort")
    primi = conta.head(int(n))
    accessi_primi = int(primi["accessi"].sum())
    out.update({"comuni_con_accessi": len(conta), "accessi_residenti": int(conta["accessi"].sum()),
                "accessi_primi_n": accessi_primi,
                "quota_primi_n": accessi_primi / int(conta["accessi"].sum()),
                "quota_primi_n_su_totale": accessi_primi / len(fact),
                "comuni_primi_n": [str(x) for x in primi["cod"]]})
    return out


def _limiti_fasce(fasce: tuple[str, ...]) -> np.ndarray:
    """Età iniziale di ogni fascia pop_* (es. pop_05_09 → 5, pop_85_plus → 85)."""
    return np.array([int(re.match(r"pop_(\d+)", f).group(1)) for f in fasce], dtype="float64")


def _limiti_poisson(d: np.ndarray, alfa: float) -> tuple[np.ndarray, np.ndarray]:
    """Limiti esatti di Poisson (Garwood) per conteggi d, anche non interi."""
    from scipy.special import gammaincinv

    d = np.asarray(d, dtype="float64")
    positivo = d > 0
    basso = np.where(positivo, gammaincinv(np.where(positivo, d, 1.0), alfa / 2), 0.0)
    alto = gammaincinv(np.where(np.isnan(d), 1.0, d) + 1.0, 1 - alfa / 2)
    alto = np.where(np.isnan(d), np.nan, alto)
    basso = np.where(np.isnan(d), np.nan, basso)
    return basso, alto


_CHIAVI_TERRITORIO = {"comune": "cod_istat", "provincia": "cod_prov", "regione": "cod_reg"}
_DESCRIZIONI = {"comune": ["comune", "cod_prov", "sigla_prov", "provincia", "cod_reg", "regione", "lat", "lon"],
                "provincia": ["sigla_prov", "provincia", "cod_reg", "regione"],
                "regione": ["regione"]}


def territorio(fact: pd.DataFrame, dim_comune: pd.DataFrame | None = None, parametri: dict | None = None,
               per: str = "comune", confidenza: float = 0.95) -> pd.DataFrame:
    """Accessi e tassi annui per 1.000 abitanti (`territorio.tasso_per`) dei residenti in Italia.

    - Una riga per comune di `dim_comune` (anche con zero accessi) più i comuni con accessi che non vi
      compaiono (popolazione e tassi vuoti). Con `per="provincia"` o `"regione"` i comuni vengono sommati.
    - Anni-persona = popolazione (`pop_tot`) × giorni del periodo / 365.
    - Tasso grezzo con intervallo esatto di Poisson (Garwood).
    - Tasso standardizzato diretto con la popolazione standard (`territorio.popolazione_standard`, ESP 2013)
      sulle fasce quinquennali `pop_*`; intervallo di Dobson (1991). Gli accessi senza età vengono ripartiti
      tra le fasce in proporzione a quelli con età nota dello stesso comune; le fasce con popolazione zero
      vengono escluse con il loro peso. Con zero accessi il limite superiore standardizzato resta vuoto.
    - Se `dim_comune` è None si usano i comuni di riferimento delle province dei residenti.
    """
    from .riferimenti import FASCE_POP, comuni, popolazione_standard

    if per not in _CHIAVI_TERRITORIO:
        raise ValueError(f"per deve essere uno tra {sorted(_CHIAVI_TERRITORIO)}")
    par = _parametri(parametri)
    tasso_per = float(_par(par, "territorio.tasso_per"))
    pesi = popolazione_standard(str(_par(par, "territorio.popolazione_standard"))).reindex(list(FASCE_POP))
    pesi = pesi.to_numpy(dtype="float64")
    alfa = 1.0 - float(confidenza)
    anni = giorni_periodo(fact) / GIORNI_ANNO
    chiave = _CHIAVI_TERRITORIO[per]

    # conteggi per comune e fascia d'età (vettoriale: factorize + bincount)
    res = _residenti_italia(fact)
    cod = _testo(fact["comune_residenza"])[res]
    eta = _float(fact["eta"])[res]
    limiti = _limiti_fasce(FASCE_POP)
    nf = len(FASCE_POP)
    banda = np.where(np.isnan(eta) | (eta < 0), -1, np.searchsorted(limiti, np.nan_to_num(eta), side="right") - 1)
    ci, codici = pd.factorize(cod)
    totali = np.bincount(ci, minlength=len(codici)).astype("float64")
    nota = banda >= 0
    per_fascia = np.bincount(ci[nota] * nf + banda[nota], minlength=len(codici) * nf).reshape(len(codici), nf)
    colonne_acc = [f"acc_{f}" for f in FASCE_POP]
    conta = pd.DataFrame(per_fascia.astype("float64"), columns=colonne_acc)
    conta.insert(0, "cod_istat", pd.Series(np.asarray(codici, dtype=object), dtype="string"))
    conta["accessi"] = totali

    if dim_comune is None:
        rif = comuni()
        province = set(conta["cod_istat"].str[:3].dropna())
        dim_comune = rif[rif["cod_istat"].str[:3].isin(province)]
    dim = dim_comune.copy()
    dim["cod_istat"] = _testo(dim["cod_istat"])
    tab = dim.merge(conta, on="cod_istat", how="outer")
    tab["in_riferimento"] = tab["cod_istat"].isin(dim["cod_istat"])
    for c in colonne_acc + ["accessi"]:
        tab[c] = tab[c].fillna(0.0)
    if "cod_prov" not in tab.columns:
        tab["cod_prov"] = tab["cod_istat"].str[:3]
    else:
        tab["cod_prov"] = _testo(tab["cod_prov"]).fillna(tab["cod_istat"].str[:3])
    if chiave not in tab.columns:
        tab[chiave] = pd.NA
    for c in ["pop_tot", *FASCE_POP]:
        tab[c] = _float(tab[c]) if c in tab.columns else np.nan

    descrizioni = [c for c in _DESCRIZIONI[per] if c in tab.columns and c != chiave]
    if per != "comune":
        g = tab.groupby(chiave, dropna=False)
        somme = g[["accessi", *colonne_acc]].sum()
        pop = g[["pop_tot", *FASCE_POP]].sum(min_count=1)
        tab = pd.concat([g[descrizioni].first(), pop, somme, g["cod_istat"].size().rename("comuni")],
                        axis=1).reset_index()

    d = tab["accessi"].to_numpy(dtype="float64")
    anni_persona = tab["pop_tot"].to_numpy(dtype="float64") * anni
    ap_ok = anni_persona > 0
    den = np.where(ap_ok, anni_persona, 1.0)
    grezzo = np.where(ap_ok, d / den * tasso_per, np.nan)
    basso, alto = _limiti_poisson(d, alfa)
    grezzo_inf = np.where(ap_ok, basso / den * tasso_per, np.nan)
    grezzo_sup = np.where(ap_ok, alto / den * tasso_per, np.nan)

    acc = tab[colonne_acc].to_numpy(dtype="float64")
    pop_f = tab[list(FASCE_POP)].to_numpy(dtype="float64") * anni
    eta_nota = acc.sum(axis=1)
    fattore = np.where(eta_nota > 0, d / np.where(eta_nota > 0, eta_nota, 1.0), np.nan)
    acc_adj = acc * fattore[:, None]
    valida = np.nan_to_num(pop_f, nan=0.0) > 0
    n_ok = np.where(valida, pop_f, 1.0)
    w = np.where(valida, pesi[None, :], 0.0)
    somma_w = w.sum(axis=1)
    w_ok = np.where(somma_w > 0, somma_w, 1.0)
    tasso_f = np.where(valida, np.nan_to_num(acc_adj) / n_ok, 0.0)
    std = (w * tasso_f).sum(axis=1) / w_ok * tasso_per
    var = (w ** 2 * np.where(valida, np.nan_to_num(acc_adj) / n_ok ** 2, 0.0)).sum(axis=1) / w_ok ** 2 * tasso_per ** 2
    dd = (np.nan_to_num(acc_adj) * valida).sum(axis=1)
    d_inf, d_sup = _limiti_poisson(dd, alfa)
    scala = np.sqrt(np.where(dd > 0, var / np.where(dd > 0, dd, 1.0), 0.0))
    std_inf = std + scala * (d_inf - dd)
    std_sup = np.where(dd > 0, std + scala * (d_sup - dd), np.nan)
    calcolabile = (somma_w > 0) & ((d == 0) | (eta_nota > 0))
    std = np.where(calcolabile, np.where(d == 0, 0.0, std), np.nan)
    std_inf = np.where(calcolabile, np.where(d == 0, 0.0, np.maximum(std_inf, 0.0)), np.nan)
    std_sup = np.where(calcolabile, std_sup, np.nan)

    out = tab[[chiave, *descrizioni]].copy()
    if per == "comune":
        out["in_riferimento"] = tab["in_riferimento"].astype("boolean")
    else:
        out["comuni"] = tab["comuni"].astype("int64")
    out["pop_tot"] = tab["pop_tot"].to_numpy(dtype="float64")
    out["accessi"] = d.astype("int64")
    out["accessi_eta_nota"] = eta_nota.astype("int64")
    out["anni_persona"] = anni_persona
    out["tasso_grezzo"] = grezzo
    out["tasso_grezzo_inf"] = grezzo_inf
    out["tasso_grezzo_sup"] = grezzo_sup
    out["tasso_std"] = std
    out["tasso_std_inf"] = std_inf
    out["tasso_std_sup"] = std_sup
    totale = d.sum()
    out["quota_accessi"] = d / totale if totale > 0 else np.nan
    out[chiave] = (pd.to_numeric(out[chiave], errors="coerce").astype("Int64") if per == "regione"
                   else _testo(out[chiave]))
    for c in descrizioni:
        if c in ("lat", "lon"):
            out[c] = _float(out[c])
        elif c == "cod_reg":
            out[c] = pd.to_numeric(out[c], errors="coerce").astype("Int64")
        else:
            out[c] = _testo(out[c])
    out = out.sort_values(["accessi", chiave], ascending=[False, True], na_position="last", kind="mergesort")
    return out.reset_index(drop=True)
