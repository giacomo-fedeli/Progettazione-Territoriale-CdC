"""Sistemi di codifica dei campi codificati degli accessi (triage, esiti, arrivi, invii, ...).

Le codifiche sono in `reference/codelists.yaml`; i codici ISTAT degli Stati sono in
`reference/cittadinanza.csv`.

Tutte le funzioni sono vettoriali: lavorano sui valori distinti della colonna e poi riportano
il risultato su tutte le righe, quindi restano veloci anche con milioni di accessi.
I codici restano sempre testo (dtype "string"); i livelli sono "Int64"; i controlli "boolean".
"""
from __future__ import annotations

import copy
import re
from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache
from importlib import resources
from typing import Any

import numpy as np
import pandas as pd
import yaml

_PKG = "ptcdc.reference"

COLONNE_BASE: tuple[str, ...] = ("codice", "etichetta", "descrizione", "gruppo", "ordine")
COLONNE_INTERE: frozenset[str] = frozenset({"ordine", "livello"})

ICD9_REGEX = r"^(\d{3,5}|V\d{2,4}|E\d{3,4})$"
_ICD9_RE = re.compile(ICD9_REGEX)

NON_DECODIFICATO = "Non decodificato"
AREE_CITTADINANZA: tuple[str, ...] = ("Italia", "UE", "Europa extra UE", "Extra Europa", NON_DECODIFICATO)
CODICE_ITALIA = "100"
# Codici ISTAT degli Stati: la prima cifra indica il continente.
CONTINENTE_DA_CIFRA: dict[str, str] = {
    "1": "Europa", "2": "Europa", "3": "Asia", "4": "Africa", "5": "America", "6": "America", "7": "Oceania",
}
# Area per i codici che non sono nel file: tutti gli Stati UE sono nel file, quindi un codice
# europeo sconosciuto è "Europa extra UE"; i codici 3-7 sono fuori dall'Europa.
AREA_DA_CIFRA: dict[str, str] = {
    "2": "Europa extra UE", "3": "Extra Europa", "4": "Extra Europa", "5": "Extra Europa",
    "6": "Extra Europa", "7": "Extra Europa",
}
LIVELLI_MINORI: tuple[int, ...] = (4, 5)


# --------------------------------------------------------------------------------------------
# Lettura delle codifiche
# --------------------------------------------------------------------------------------------

def _file(nome: str):
    return resources.files(_PKG).joinpath(nome)


@lru_cache(maxsize=1)
def _cittadinanza_csv() -> pd.DataFrame:
    with _file("cittadinanza.csv").open("rb") as f:
        df = pd.read_csv(f, dtype="string", keep_default_na=False, na_values=[""], encoding="utf-8")
    df["codice"] = df["codice"].str.strip().str.zfill(3)
    return df


@lru_cache(maxsize=1)
def _codifiche() -> dict:
    with _file("codelists.yaml").open("rb") as f:
        dati = yaml.safe_load(f) or {}
    sistemi: dict[str, Any] = {}
    for nome, spec in dati.items():
        if not isinstance(spec, dict) or "varianti" not in spec:
            continue
        spec = dict(spec)
        spec["sinonimi"] = {str(k).strip().upper(): str(v) for k, v in (spec.get("sinonimi") or {}).items()}
        varianti: dict[str, dict] = {}
        for nome_var, var in (spec.get("varianti") or {}).items():
            var = dict(var or {})
            var["codici"] = {str(c): dict(attr or {}) for c, attr in (var.get("codici") or {}).items()}
            varianti[str(nome_var)] = var
        spec["varianti"] = varianti
        sistemi[str(nome)] = spec
    if "cittadinanza" in sistemi:
        cit = _cittadinanza_csv()
        codici = {
            r.codice: {"etichetta": r.paese, "descrizione": r.paese, "gruppo": r.area, "ordine": i + 1,
                       "paese": r.paese, "area": r.area, "continente": r.continente}
            for i, r in enumerate(cit.itertuples(index=False))
        }
        spec = sistemi["cittadinanza"]
        nome_var = spec.get("predefinita") or next(iter(spec["varianti"]), "istat")
        spec["varianti"].setdefault(nome_var, {"descrizione": "Codici ISTAT degli Stati"})
        spec["varianti"][nome_var]["codici"] = codici
    return sistemi


def carica_codifiche() -> dict:
    """Tutti i sistemi di codifica (copia modificabile; la lettura del file avviene una volta sola)."""
    return copy.deepcopy(_codifiche())


def elenco_sistemi() -> list[str]:
    """Nomi dei sistemi di codifica disponibili."""
    return list(_codifiche())


def elenco_varianti(sistema: str) -> list[str]:
    """Nomi delle varianti di un sistema (la predefinita per prima)."""
    return list(_ordine_varianti(sistema))


def _sistema(sistema: str) -> dict:
    try:
        return _codifiche()[sistema]
    except KeyError:
        raise ValueError(f"Sistema di codifica sconosciuto: {sistema!r}. Disponibili: {elenco_sistemi()}") from None


def _ordine_varianti(sistema: str) -> tuple[str, ...]:
    spec = _sistema(sistema)
    nomi = list(spec["varianti"])
    pred = spec.get("predefinita")
    if pred in nomi:
        nomi.remove(pred)
        nomi.insert(0, pred)
    return tuple(nomi)


def _variante(sistema: str, variante: str | None) -> str:
    nomi = _ordine_varianti(sistema)
    if variante is None:
        if not nomi:
            raise ValueError(f"Il sistema {sistema!r} non ha varianti")
        return nomi[0]
    if variante not in nomi:
        raise ValueError(f"Variante sconosciuta per {sistema!r}: {variante!r}. Disponibili: {list(nomi)}")
    return variante


def _codici_variante(sistema: str, variante: str) -> dict[str, dict]:
    return _sistema(sistema)["varianti"][variante]["codici"]


@lru_cache(maxsize=64)
def _insieme_codici(sistema: str, variante: str | None) -> frozenset[str]:
    if variante is not None:
        return frozenset(_codici_variante(sistema, variante))
    tutti: set[str] = set()
    for v in _ordine_varianti(sistema):
        tutti.update(_codici_variante(sistema, v))
    return frozenset(tutti)


@lru_cache(maxsize=64)
def _attributo(sistema: str, variante: str | None, attributo: str) -> dict[str, Any]:
    """{codice: valore dell'attributo}; senza variante unisce le varianti (vince la predefinita)."""
    nomi = (variante,) if variante is not None else _ordine_varianti(sistema)
    out: dict[str, Any] = {}
    for v in reversed(nomi):
        for c, attr in _codici_variante(sistema, v).items():
            if attributo in attr and attr[attributo] is not None:
                out[c] = attr[attributo]
    return out


# --------------------------------------------------------------------------------------------
# Strumenti vettoriali
# --------------------------------------------------------------------------------------------

def _serie(valori: Any) -> pd.Series:
    if isinstance(valori, pd.Series):
        return valori
    if isinstance(valori, pd.Index):
        return pd.Series(valori, index=range(len(valori)))
    return pd.Series(list(valori) if not isinstance(valori, np.ndarray) else valori, dtype=object)


def _per_valori_unici(valori: Any, funzione: Callable[[pd.Series], pd.Series]) -> pd.Series:
    """Applica `funzione` ai valori distinti e riporta il risultato su tutte le righe."""
    s = _serie(valori)
    codici, unici = pd.factorize(s, use_na_sentinel=True)
    risultato = funzione(pd.Series(np.asarray(unici, dtype=object), dtype=object))
    if len(unici) == 0:
        arr = pd.array([pd.NA] * len(s), dtype=risultato.dtype)
    else:
        arr = risultato.array.take(codici, allow_fill=True)
    return pd.Series(arr, index=s.index, name=s.name)


def _testo(x: Any) -> Any:
    """Un valore qualsiasi come testo; i numeri interi salvati come decimali perdono il '.0'."""
    if x is None or x is pd.NA or x is pd.NaT:
        return pd.NA
    if isinstance(x, str):
        return x
    if isinstance(x, (bool, np.bool_)):
        return str(x)
    if isinstance(x, (int, np.integer)):
        return str(int(x))
    if isinstance(x, (float, np.floating)):
        if np.isnan(x):
            return pd.NA
        return str(int(x)) if float(x).is_integer() else repr(float(x))
    return str(x)


def _a_testo(u: pd.Series) -> pd.Series:
    """Valori distinti come testo pulito: spazi esterni tolti, vuoti come NA."""
    s = u.map(_testo).astype("string").str.strip()
    return s.mask((s == "").fillna(False).to_numpy(dtype=bool))


def _solo_cifre(s: pd.Series) -> np.ndarray:
    return s.str.fullmatch(r"\d+").fillna(False).to_numpy(dtype=bool)


def _pulisci_unici(spec: dict, u: pd.Series, mappa: Mapping | None = None) -> pd.Series:
    """Pulizia dei codici (sui valori distinti): maiuscole, '.0' tolto, sinonimi, zeri iniziali."""
    s = _a_testo(u)
    if mappa:
        diretta = {str(k).strip(): v for k, v in mappa.items()}
        maiuscola = {k.upper(): v for k, v in diretta.items()}
        su = s.str.upper()
        in_diretta = s.isin(list(diretta)).to_numpy(dtype=bool)
        in_maiuscola = su.isin(list(maiuscola)).to_numpy(dtype=bool) & ~in_diretta
        nuovi = s.astype(object).to_numpy(copy=True)
        nuovi[in_diretta] = [diretta[x] for x in s[in_diretta].tolist()]
        nuovi[in_maiuscola] = [maiuscola[x] for x in su[in_maiuscola].tolist()]
        s = _a_testo(pd.Series(nuovi, dtype=object))
    s = s.str.upper().str.replace(r"\s+", " ", regex=True)
    s = s.str.replace(r"^(\d+)[.,]0+$", r"\1", regex=True)
    sinonimi = spec.get("sinonimi") or {}
    if sinonimi:
        s = s.where(~s.isin(list(sinonimi)).to_numpy(dtype=bool), s.map(sinonimi).astype("string"))
    cifre = spec.get("cifre")
    if cifre:
        num = _solo_cifre(s)
        if num.any():
            s = s.where(~num, s.str.lstrip("0").str.zfill(int(cifre)))
    return s.astype("string")


def _canonico_sesso(spec: dict, s: pd.Series) -> pd.Series:
    mappa: dict[str, str] = {}
    for var in spec["varianti"].values():
        for c, attr in var["codici"].items():
            if attr.get("canonico"):
                mappa[c] = str(attr["canonico"])
    return s.map(mappa).astype("string")


# --------------------------------------------------------------------------------------------
# Funzioni pubbliche sui codici
# --------------------------------------------------------------------------------------------

def normalizza_codice(sistema: str, valori: pd.Series, mappa: Mapping | None = None) -> pd.Series:
    """Codici puliti: spazi tolti, maiuscole, ".0" tolto, zeri iniziali come nel sistema.

    - `problema_principale`, `reparto`: 2 cifre ("1" -> "01"); `cittadinanza`: 3 cifre.
    - sistemi a una cifra (esito, arrivo, invio, regime, triage numerico): "01" -> "1", "4.0" -> "4".
    - `sesso`: restituisce M, F oppure vuoto (1 -> M, 2 -> F, 9 -> vuoto).
    - `mappa` (facoltativa): {valore della sorgente: codice} applicata prima della pulizia.
    """
    spec = _sistema(sistema)

    def f(u: pd.Series) -> pd.Series:
        s = _pulisci_unici(spec, u, mappa)
        return _canonico_sesso(spec, s) if sistema == "sesso" else s

    return _per_valori_unici(valori, f)


def _conteggi_puliti(sistema: str, valori: pd.Series) -> pd.Series:
    """Accessi per codice pulito (indice = codice), senza i vuoti."""
    spec = _sistema(sistema)
    s = _serie(valori)
    codici, unici = pd.factorize(s, use_na_sentinel=True)
    if len(unici) == 0:
        return pd.Series(dtype="int64")
    conteggi = np.bincount(codici[codici >= 0], minlength=len(unici))
    puliti = _pulisci_unici(spec, pd.Series(np.asarray(unici, dtype=object), dtype=object))
    df = pd.DataFrame({"codice": puliti.to_numpy(dtype=object), "n": conteggi})
    df = df[puliti.notna().to_numpy(dtype=bool)]
    return df.groupby("codice", sort=False)["n"].sum()


def rileva_variante(sistema: str, valori: pd.Series) -> tuple[str | None, float]:
    """Variante che riconosce più valori e quota (0-1) dei valori non vuoti riconosciuti.

    A parità di quota vince la variante predefinita (poi l'ordine del file).
    Restituisce (None, 0.0) se non c'è nessun valore riconosciuto.
    """
    conteggi = _conteggi_puliti(sistema, valori)
    totale = int(conteggi.sum())
    if totale == 0:
        return None, 0.0
    migliore: str | None = None
    quota_migliore = 0.0
    for nome in _ordine_varianti(sistema):
        noti = _insieme_codici(sistema, nome)
        quota = float(conteggi[conteggi.index.isin(list(noti))].sum()) / totale
        if quota > quota_migliore + 1e-12:
            migliore, quota_migliore = nome, quota
    if migliore is None:
        return None, 0.0
    return migliore, quota_migliore


def codice_sconosciuto(sistema: str, valori: pd.Series, variante: str | None = None) -> pd.Series:
    """Vero se il valore non è vuoto e non è un codice del sistema (della variante, se indicata)."""
    spec = _sistema(sistema)
    noti = list(_insieme_codici(sistema, None if variante is None else _variante(sistema, variante)))

    def f(u: pd.Series) -> pd.Series:
        s = _pulisci_unici(spec, u)
        return pd.Series(s.notna().to_numpy(dtype=bool) & ~s.isin(noti).to_numpy(dtype=bool), dtype="boolean")

    return _per_valori_unici(valori, f).fillna(False).astype("boolean")


def decodifica(sistema: str, valori: pd.Series, attributo: str = "etichetta", variante: str | None = None,
               predefinito: str | None = None) -> pd.Series:
    """Attributo dei codici (etichetta, gruppo, descrizione, ...) come testo.

    I codici non vuoti ma sconosciuti ricevono `predefinito` (per esempio "Altro"); i vuoti restano vuoti.
    Senza variante si usano tutte le varianti (vince la predefinita).
    """
    spec = _sistema(sistema)
    var = None if variante is None else _variante(sistema, variante)
    tabella = {c: str(v) for c, v in _attributo(sistema, var, attributo).items()}

    def f(u: pd.Series) -> pd.Series:
        s = _pulisci_unici(spec, u)
        out = s.map(tabella).astype("string")
        if predefinito is not None:
            out = out.mask(s.notna().to_numpy(dtype=bool) & out.isna().to_numpy(dtype=bool), predefinito)
        return out.astype("string")

    return _per_valori_unici(valori, f)


@lru_cache(maxsize=64)
def _tabella(sistema: str, variante: str) -> pd.DataFrame:
    codici = _codici_variante(sistema, variante)
    righe = [{"codice": c, **attr} for c, attr in codici.items()]
    extra: list[str] = []
    for r in righe:
        for k in r:
            if k not in COLONNE_BASE and k not in extra:
                extra.append(k)
    colonne = list(COLONNE_BASE) + extra
    df = pd.DataFrame(righe, columns=colonne)
    for c in colonne:
        if c in COLONNE_INTERE:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
        else:
            df[c] = df[c].map(_testo).astype("string")
    if "livello" in df.columns:
        df["minore"] = df["livello"].isin(list(LIVELLI_MINORI)).astype("boolean").mask(df["livello"].isna())
    return df.sort_values(["ordine", "codice"], na_position="last", kind="stable").reset_index(drop=True)


def tabella_codifica(sistema: str, variante: str | None = None) -> pd.DataFrame:
    """Tabella della codifica: codice, etichetta, descrizione, gruppo, ordine e gli altri attributi.

    Per il triage ci sono anche `livello`, `colore` e `minore` (livello 4 o 5); per la cittadinanza
    `paese`, `area` e `continente`. Senza variante si usa la variante predefinita.
    """
    return _tabella(sistema, _variante(sistema, variante)).copy()


# --------------------------------------------------------------------------------------------
# Triage
# --------------------------------------------------------------------------------------------

def _mappa_livelli(mappa: Mapping | None) -> dict[str, int]:
    if not mappa:
        return {}
    if isinstance(mappa.get("triage"), Mapping):          # parametri completi
        mappa = mappa["triage"]
    if isinstance(mappa.get("livello_da_colore"), Mapping):
        mappa = mappa["livello_da_colore"]
    spec = _sistema("triage")
    chiavi = _pulisci_unici(spec, pd.Series(list(mappa.keys()), dtype=object))
    out: dict[str, int] = {}
    for k, v in zip(chiavi.tolist(), mappa.values(), strict=True):
        if k is None or k is pd.NA or v is None:
            continue
        if isinstance(v, Mapping) and "valore" in v:
            v = v["valore"]
        out[str(k)] = int(v)
    return out


def livello_triage(valori: pd.Series, variante: str | None = None, mappa: Mapping | None = None) -> pd.Series:
    """Livello armonizzato 1-5 (0 = deceduto) come "Int64".

    Si usano i livelli della variante indicata (o rilevata), poi quelli delle altre varianti per i
    codici rimasti. `mappa` (per esempio `parametri["triage"]["livello_da_colore"]`, oppure tutti i
    parametri) ha la precedenza: {codice: livello}.
    """
    spec = _sistema("triage")
    if variante is None:
        variante, _ = rileva_variante("triage", valori)
    else:
        variante = _variante("triage", variante)
    livelli: dict[str, int] = {c: int(v) for c, v in _attributo("triage", None, "livello").items()}
    if variante is not None:
        livelli.update({c: int(v) for c, v in _attributo("triage", variante, "livello").items()})
    livelli.update(_mappa_livelli(mappa))

    def f(u: pd.Series) -> pd.Series:
        s = _pulisci_unici(spec, u).astype(object)
        return pd.to_numeric(s.map(livelli), errors="coerce").astype("Int64")

    return _per_valori_unici(valori, f)


def triage_minore(livelli: pd.Series) -> pd.Series:
    """Vero se il livello è 4 o 5 (verde o bianco); vuoto se il livello manca."""
    s = pd.Series(livelli).astype("Int64")
    return s.isin(list(LIVELLI_MINORI)).astype("boolean").mask(s.isna())


# --------------------------------------------------------------------------------------------
# Diagnosi ICD-9-CM
# --------------------------------------------------------------------------------------------

def _icd9_unici(u: pd.Series) -> pd.Series:
    s = _a_testo(u).str.upper().str.replace(r"[.\s]", "", regex=True)
    return s.mask((s == "").fillna(False).to_numpy(dtype=bool)).astype("string")


def normalizza_icd9(valori: pd.Series) -> pd.Series:
    """Codici ICD-9-CM in maiuscolo, senza punto e senza spazi ("465.9" -> "4659", "v70.0" -> "V700")."""
    return _per_valori_unici(valori, _icd9_unici)


def _valido_unici(s: pd.Series) -> np.ndarray:
    return s.str.fullmatch(ICD9_REGEX).fillna(False).to_numpy(dtype=bool)


def icd9_valido(valori: pd.Series) -> pd.Series:
    """Vero se il codice (dopo la normalizzazione) ha il formato ICD-9-CM; falso se vuoto o non valido."""

    def f(u: pd.Series) -> pd.Series:
        return pd.Series(_valido_unici(_icd9_unici(u)), dtype="boolean")

    return _per_valori_unici(valori, f).fillna(False).astype("boolean")


@lru_cache(maxsize=1)
def _capitoli() -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, str]]:
    tab = _tabella("icd9_capitoli", _variante("icd9_capitoli", None))
    num = tab[tab["da"].notna()] if "da" in tab.columns else tab.iloc[0:0]
    num = num.assign(_da=num["da"].astype(int), _a=num["a"].astype(int)).sort_values("_da")
    prefissi: dict[str, str] = {}
    if "prefisso" in tab.columns:
        for p, e in zip(tab["prefisso"], tab["etichetta"], strict=True):
            if p is not pd.NA and p:
                prefissi[str(p).upper()] = str(e)
    return (num["_da"].to_numpy(dtype=np.int64), num["_a"].to_numpy(dtype=np.int64),
            num["etichetta"].to_numpy(dtype=object), prefissi)


def _capitolo_unici(u: pd.Series) -> pd.Series:
    s = _icd9_unici(u)
    valido = _valido_unici(s)
    out = np.full(len(s), None, dtype=object)
    da, a, etichette, prefissi = _capitoli()
    primo = s.str[0].fillna("").to_numpy(dtype=object)
    numerico = valido & np.isin(primo, list("0123456789"))
    if numerico.any() and len(da):
        tre = s[numerico].str[:3].astype(int).to_numpy(dtype=np.int64)
        idx = np.searchsorted(da, tre, side="right") - 1
        ok = (idx >= 0) & (tre <= a[np.clip(idx, 0, None)])
        valori = np.full(len(tre), None, dtype=object)
        valori[ok] = etichette[idx[ok]]
        out[numerico] = valori
    for p, etichetta in prefissi.items():
        out[valido & (primo == p)] = etichetta
    return pd.Series(pd.array(out.tolist(), dtype="string"))


def capitolo_icd9(codici: pd.Series) -> pd.Series:
    """Capitolo ICD-9-CM con prefisso d'ordine ("08 Apparato respiratorio", "18 Codici V", ...).

    Vuoto se il codice manca o non ha il formato ICD-9-CM.
    """
    return _per_valori_unici(codici, _capitolo_unici)


def categoria_icd9(codici: pd.Series) -> pd.Series:
    """Categoria a tre caratteri (V e due cifre, E e tre cifre): "4659" -> "465", "V700" -> "V70"."""

    def f(u: pd.Series) -> pd.Series:
        s = _icd9_unici(u)
        valido = _valido_unici(s)
        codice_e = s.str.startswith("E").fillna(False).to_numpy(dtype=bool)
        cat = s.str[:3].where(~codice_e, s.str[:4])
        return cat.where(valido).astype("string")

    return _per_valori_unici(codici, f)


def icd9_puntato(codici: pd.Series) -> pd.Series:
    """Codice con il punto: "4659" -> "465.9", "V700" -> "V70.0", "E8889" -> "E888.9", "465" -> "465"."""

    def f(u: pd.Series) -> pd.Series:
        s = _icd9_unici(u)
        valido = _valido_unici(s)
        lungo = s.str.startswith("E").fillna(False).to_numpy(dtype=bool)
        n = np.where(lungo, 4, 3)
        testo = s.fillna("").tolist()
        out = [
            (t[:k] + "." + t[k:] if len(t) > k else t) if ok else None
            for t, k, ok in zip(testo, n.tolist(), valido.tolist(), strict=True)
        ]
        return pd.Series(pd.array(out, dtype="string"))

    return _per_valori_unici(codici, f)


# --------------------------------------------------------------------------------------------
# Cittadinanza
# --------------------------------------------------------------------------------------------

def _cittadinanza_unici(u: pd.Series) -> pd.DataFrame:
    spec = _sistema("cittadinanza")
    s = _pulisci_unici(spec, u)
    cit = _cittadinanza_csv().set_index("codice")
    paese = s.map(cit["paese"]).astype("string")
    area = s.map(cit["area"]).astype("string")
    continente = s.map(cit["continente"]).astype("string")
    tre = s.str.fullmatch(r"\d{3}").fillna(False).to_numpy(dtype=bool)
    primo = s.str[0].where(tre)
    ignoto = s.notna().to_numpy(dtype=bool) & paese.isna().to_numpy(dtype=bool)
    area = area.mask(ignoto, primo.map(AREA_DA_CIFRA).fillna(NON_DECODIFICATO).astype("string"))
    continente = continente.mask(ignoto, primo.map(CONTINENTE_DA_CIFRA).fillna(NON_DECODIFICATO).astype("string"))
    paese = paese.mask(ignoto, NON_DECODIFICATO)
    return pd.DataFrame({"codice": s, "paese": paese, "area": area, "continente": continente})


def area_cittadinanza(valori: pd.Series) -> pd.Series:
    """Area della cittadinanza: Italia, UE, Europa extra UE, Extra Europa, Non decodificato.

    I codici non presenti nel file sono classificati con la prima cifra (2 = Europa extra UE,
    3-7 = Extra Europa, altro = Non decodificato). I valori vuoti restano vuoti.
    """
    return _per_valori_unici(valori, lambda u: _cittadinanza_unici(u)["area"])


def tabella_cittadinanza(codici: Iterable | pd.Series | None = None) -> pd.DataFrame:
    """Tabella codice, paese, area, continente.

    Senza argomenti: tutti i codici del file. Con un elenco di codici: una riga per codice distinto
    (normalizzato a 3 cifre), anche se non è nel file (paese "Non decodificato", area dalla prima cifra).
    """
    if codici is None:
        return _cittadinanza_csv()[["codice", "paese", "area", "continente"]].copy()
    s = _serie(codici)
    unici = pd.Series(pd.unique(s.dropna().to_numpy(dtype=object)), dtype=object)
    df = _cittadinanza_unici(unici)
    df = df[df["codice"].notna()].drop_duplicates("codice")
    return df.sort_values("codice").reset_index(drop=True)
