"""Pulizia e conversione della tabella grezza nella fact standardizzata (`contract.FACT_ACCESSI`).

Struttura dati condivisa `Passo` (non cambiarne i nomi).

`standardizza()` restituisce sempre tutte le colonne del contratto, nello stesso ordine e con i tipi giusti.
Nessuna riga viene cancellata: le anomalie diventano colonne `flag_*`.
Un flag è vuoto (NA) quando il campo che serve per calcolarlo non c'è nella tabella.
Tutto è vettoriale (si lavora sui valori distinti delle colonne), quindi resta veloce anche con milioni di righe.

Le funzioni di aiuto pubbliche (`Sorgente`, `tempo_evento`, `calcola_eta`, `risolvi_residenza`, ...)
servono anche a `validate.rapporto_compatibilita`, così il rapporto usa le stesse regole della trasformazione.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import numpy as np
import pandas as pd

from . import codes, parsing
from .contract import COLONNE_FACT, DTYPE_FACT, verifica_fact
from .mapping import Mappatura
from .schema import CAMPI, GRUPPI_TEMPO

DT = "datetime64[us]"
_NAT = np.datetime64("NaT", "us")

# Tipo di residenza (colonna residenza_tipo)
RES_ITALIA = "Italia"
RES_ESTERO = "Estero"
RES_NON_VALIDA = "Non valido"
RES_MANCANTE = "Mancante"
TIPI_RESIDENZA: tuple[str, ...] = (RES_ITALIA, RES_ESTERO, RES_NON_VALIDA, RES_MANCANTE)
PREFISSO_ESTERO = "999"                       # 999 + codice dello Stato = residente all'estero
_RE_BELFIORE_ESTERO = r"^Z\d{3}$"             # codici catastali degli Stati esteri (Z + 3 cifre)
_MARCATORI_ESTERO = frozenset({
    "estero", "estera", "statoestero", "paeseestero", "residenteallestero", "residenteestero", "ee",
    "foreign", "abroad", "foreigncountry",
})

# Classi d'età (le stesse etichette di dims.CLASSI_ETA): (età minima, etichetta)
CLASSI_ETA: tuple[tuple[int, str], ...] = ((0, "Pediatrico (0-14)"), (15, "Adulto (15-64)"), (65, "Anziano (65+)"))

# Campi codificati: campo canonico -> sistema di codifica (da schema.py)
SISTEMA_CAMPO: dict[str, str] = {c.nome: c.sistema_codifica for c in CAMPI if c.sistema_codifica}
CAMPI_TRIAGE: tuple[str, ...] = ("triage_ingresso", "triage_uscita")
GRUPPO_ALTRO = "Altro"

# Valori predefiniti se i parametri non li indicano
_PREDEFINITI: dict[str, Any] = {
    "generale.struttura_predefinita": "PS1",
    "generale.pseudonimizza_pazienti": False,
    "tempi.permanenza_plausibile_max_ore": 72,
    "tempi.attesa_plausibile_max_ore": 24,
    "eta.fasce": [0, 15, 45, 65, 75, 85],
    "eta.eta_massima_plausibile": 110,
}


@dataclass
class Passo:
    nome: str
    descrizione: str
    righe_interessate: int = 0


# --------------------------------------------------------------------------------------------
# Parametri e opzioni
# --------------------------------------------------------------------------------------------

def _parametri(parametri: Mapping | None) -> dict:
    """Parametri predefiniti uniti a quelli indicati (bastano anche solo le voci da cambiare)."""
    from .config import carica_parametri

    return carica_parametri(dict(parametri) if parametri is not None else None)


def livelli_da_colore(parametri: Mapping | None) -> dict | None:
    """Tabella {codice colore: livello} dei parametri (`triage.livello_da_colore`)."""
    mappa = valore_parametro(parametri, "triage.livello_da_colore")
    return dict(mappa) if isinstance(mappa, Mapping) else None


def valore_parametro(parametri: Mapping | None, percorso: str) -> Any:
    """Valore di un parametro (percorso puntato) con il predefinito di questo modulo se manca."""
    from .config import valore

    return valore(parametri or {}, percorso, _PREDEFINITI.get(percorso))


def giorno_prima(opzioni: Mapping | None) -> bool | None:
    """Ordine giorno/mese delle date scritte come testo, dalle opzioni della mappatura (None = rileva)."""
    opzioni = opzioni or {}
    for chiave in ("data_giorno_prima", "giorno_prima", "dayfirst"):
        if opzioni.get(chiave) is not None:
            return bool(opzioni[chiave])
    formato = str(opzioni.get("formato_data") or "").strip().lower().replace(" ", "")
    if formato in ("dayfirst", "giorno_prima", "giorno", "gg/mm/aaaa", "dd/mm/yyyy", "gg/mm", "dd/mm"):
        return True
    if formato in ("monthfirst", "mese_prima", "mese", "mm/gg/aaaa", "mm/dd/yyyy", "mm/gg", "mm/dd"):
        return False
    return None


def separatore_decimale(opzioni: Mapping | None) -> str | None:
    """Separatore decimale dei numeri scritti come testo, dalle opzioni della mappatura (None = rileva)."""
    opzioni = opzioni or {}
    for chiave in ("decimale", "separatore_decimale"):
        v = opzioni.get(chiave)
        if v in (",", "."):
            return str(v)
    return None


# --------------------------------------------------------------------------------------------
# Colonne della sorgente
# --------------------------------------------------------------------------------------------

def applica_valori(serie: pd.Series, mappa: Mapping | None) -> tuple[pd.Series, int]:
    """Sostituisce i valori indicati in `mappa` ({valore sorgente: codice}). Restituisce colonna e righe cambiate.

    Il confronto è sul testo senza spazi esterni: prima esatto, poi senza distinguere maiuscole e minuscole.
    Un codice vuoto (o None) rende il valore mancante. Gli altri valori restano come sono, tipo compreso.
    """
    if not mappa or len(serie) == 0:
        return serie, 0
    diretta: dict[str, Any] = {}
    for k, v in mappa.items():
        chiave = parsing._testo_valore(k)
        if chiave is pd.NA:
            continue
        nuovo = parsing._testo_valore(v)
        diretta[str(chiave).strip()] = pd.NA if nuovo is pd.NA or str(nuovo).strip() == "" else str(nuovo).strip()
    if not diretta:
        return serie, 0
    maiuscola = {k.upper(): v for k, v in diretta.items()}
    codici, unici = pd.factorize(serie, use_na_sentinel=True)
    if len(unici) == 0:
        return serie, 0
    u = pd.Series(np.asarray(unici, dtype=object), dtype=object)
    testo = parsing.a_testo(u)
    in_diretta = testo.isin(list(diretta)).fillna(False).to_numpy(dtype=bool)
    in_maiuscola = testo.str.upper().isin(list(maiuscola)).fillna(False).to_numpy(dtype=bool) & ~in_diretta
    cambia = in_diretta | in_maiuscola
    if not cambia.any():
        return serie, 0
    nuovi = u.to_numpy(dtype=object, copy=True)
    nuovi[in_diretta] = [diretta[x] for x in testo[in_diretta].tolist()]
    nuovi[in_maiuscola] = [maiuscola[x] for x in testo.str.upper()[in_maiuscola].tolist()]
    valori = np.append(nuovi, [pd.NA]).astype(object)
    arr = valori[np.where(codici < 0, len(nuovi), codici)]
    righe = int(np.bincount(codici[codici >= 0], minlength=len(nuovi))[cambia].sum())
    return pd.Series(arr, index=serie.index, name=serie.name, dtype=object), righe


class Sorgente:
    """Colonne della tabella grezza per campo canonico, con le mappature dei valori già applicate.

    Le colonne indicate nella mappatura ma assenti dalla tabella sono in `non_trovate`.
    L'indice delle colonne restituite è sempre 0..n-1.
    """

    def __init__(self, df: pd.DataFrame, mappatura: Mappatura):
        self.df = df
        self.mappatura = mappatura
        colonne = dict(mappatura.colonne or {})
        presenti = set(map(str, df.columns))
        self.colonne: dict[str, str] = {c: s for c, s in colonne.items() if s and str(s) in presenti}
        self.non_trovate: dict[str, str] = {c: s for c, s in colonne.items() if s and str(s) not in presenti}
        self.cambiati: dict[str, int] = {}
        self.n = len(df)
        self._cache: dict[str, pd.Series] = {}

    def ha(self, campo: str) -> bool:
        return campo in self.colonne

    def colonna(self, campo: str) -> pd.Series | None:
        if campo not in self.colonne:
            return None
        if campo not in self._cache:
            nome = self.colonne[campo]
            s = self.df[nome] if nome in self.df.columns else self.df[[c for c in self.df.columns if str(c) == nome][0]]
            if isinstance(s, pd.DataFrame):            # intestazioni ripetute: si usa la prima colonna
                s = s.iloc[:, 0]
            s = s.reset_index(drop=True)
            mappa = (self.mappatura.valori or {}).get(campo)
            if mappa:
                s, righe = applica_valori(s, mappa)
                self.cambiati[campo] = righe
            self._cache[campo] = s
        return self._cache[campo]


# --------------------------------------------------------------------------------------------
# Colonne vuote e tipi
# --------------------------------------------------------------------------------------------

def colonna_vuota(n: int, dtype: str) -> pd.Series:
    """Colonna di n valori mancanti con il tipo indicato."""
    indice = pd.RangeIndex(n)
    if dtype == DT:
        return pd.Series(np.full(n, _NAT, dtype=DT), index=indice)
    if dtype == "float64":
        return pd.Series(np.full(n, np.nan), index=indice)
    return pd.Series(pd.NA, index=indice, dtype=dtype)


def _come_tipo(valori: Any, dtype: str, n: int) -> pd.Series:
    if valori is None:
        return colonna_vuota(n, dtype)
    s = valori if isinstance(valori, pd.Series) else pd.Series(valori)
    s = s.reset_index(drop=True)
    if dtype == "float64":
        return pd.Series(pd.to_numeric(s, errors="coerce").to_numpy(dtype="float64", na_value=np.nan))
    if dtype == "Int64":
        x = pd.to_numeric(s, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)
        return pd.Series(pd.array(np.where(np.isfinite(x), np.round(x), np.nan), dtype="Float64")).astype("Int64")
    if dtype == "boolean":
        return s.astype("boolean")
    if dtype == DT:
        return s.astype(DT)
    if dtype == "string" and not isinstance(s.dtype, pd.StringDtype):
        return parsing.a_testo(s)
    return s.astype(dtype)


def _booleana(valori: np.ndarray | pd.Series, attiva: bool = True) -> pd.Series:
    """Flag booleano; tutto vuoto (NA) se `attiva` è falso (campo assente dalla tabella)."""
    if not attiva:
        return colonna_vuota(len(valori), "boolean")
    arr = np.asarray(valori, dtype=bool)
    return pd.Series(pd.arrays.BooleanArray(arr, np.zeros(len(arr), dtype=bool)))


def _conta(maschera: Any) -> int:
    return int(np.asarray(pd.Series(maschera).fillna(False), dtype=bool).sum())


# --------------------------------------------------------------------------------------------
# Tempi
# --------------------------------------------------------------------------------------------

@dataclass
class Evento:
    """Istanti di un evento (arrivo, presa in carico, dimissione) ricostruiti dalle colonne mappate."""
    dt: pd.Series            # datetime64[us]: data e ora (per l'arrivo senza ora: la mezzanotte)
    data: pd.Series          # datetime64[us] a mezzanotte, anche quando l'ora manca
    ora_nota: np.ndarray     # vero dove l'ora è nota
    mappato: bool            # almeno una colonna del gruppo è mappata
    con_orario: bool         # c'è un'informazione sull'ora (data-ora oppure colonna dell'ora)
    data_dedotta: int = 0    # righe con la data presa dall'evento precedente (c'è solo l'ora)
    solo_data: int = 0       # righe con la data ma senza l'ora


def _ha_ore(dt: pd.Series) -> bool:
    """Vero se almeno una data-ora valida non è a mezzanotte (la colonna contiene davvero delle ore)."""
    v = dt.dropna()
    return bool(len(v)) and bool((v != v.dt.normalize()).any())


def tempo_evento(sorgente: Sorgente, gruppo: str, giorno_prima: bool | None = None,
                 riferimento: pd.Series | None = None) -> Evento:
    """Data e ora di un evento dalle colonne del gruppo (`schema.GRUPPI_TEMPO`).

    - una colonna data-ora, oppure data + ora (l'ora vince sulla data-ora quando ci sono tutte e due);
    - con la sola ora, la data viene dal `riferimento` (evento precedente), con il giorno dopo se l'ora
      viene prima di quella del riferimento;
    - con la sola data: per l'arrivo vale la mezzanotte (ora sconosciuta), per gli altri eventi l'istante
      resta vuoto ma la data rimane in `data`.
    """
    c_dt, c_data, c_ora = GRUPPI_TEMPO[gruppo]
    n = sorgente.n
    vuota = colonna_vuota(n, DT)
    dt_col = parsing.parse_datetime(sorgente.colonna(c_dt), giorno_prima) if sorgente.ha(c_dt) else vuota
    dt_col = dt_col.reset_index(drop=True)
    dt_con_ora = sorgente.ha(c_dt) and _ha_ore(dt_col)
    if sorgente.ha(c_data):
        data_col = parsing.parse_data(sorgente.colonna(c_data), giorno_prima).reset_index(drop=True)
        data_col = data_col.fillna(dt_col.dt.normalize())
    else:
        data_col = dt_col.dt.normalize()
    dedotta = 0
    if sorgente.ha(c_ora):
        ora = parsing.parse_ora(sorgente.colonna(c_ora)).reset_index(drop=True)
        if not sorgente.ha(c_data) and not sorgente.ha(c_dt) and riferimento is not None:
            rif = pd.Series(riferimento).reset_index(drop=True).astype(DT)
            comb = rif.dt.normalize() + ora
            prima = (comb < rif).fillna(False).to_numpy(dtype=bool)
            comb = comb + pd.to_timedelta(prima.astype("int64"), unit="D")
            dedotta = int(comb.notna().sum())
        else:
            comb = data_col + ora
        valida = comb.notna().to_numpy(dtype=bool)
        alternativa = dt_col if dt_con_ora else vuota
        dt = comb.where(valida, alternativa)
        ora_nota = valida | (dt_con_ora & dt_col.notna().to_numpy(dtype=bool))
    elif dt_con_ora:
        dt = dt_col
        ora_nota = dt_col.notna().to_numpy(dtype=bool)
    else:
        dt = vuota.copy()
        ora_nota = np.zeros(n, dtype=bool)
    data = dt.dt.normalize().fillna(data_col)
    solo_data = int((data.notna().to_numpy(dtype=bool) & ~ora_nota).sum())
    if gruppo == "arrivo":
        dt = dt.fillna(data)
    mappato = any(sorgente.ha(c) for c in (c_dt, c_data, c_ora))
    con_orario = bool(sorgente.ha(c_ora) or dt_con_ora)
    return Evento(dt=dt.astype(DT), data=data.astype(DT), ora_nota=ora_nota, mappato=mappato,
                  con_orario=con_orario, data_dedotta=dedotta, solo_data=solo_data)


def durata_minuti(fine: pd.Series, inizio: pd.Series, valide: np.ndarray) -> np.ndarray:
    """Minuti tra due istanti (float, NaN se manca un estremo o l'ora non è nota). Può essere negativa."""
    d = (fine.reset_index(drop=True) - inizio.reset_index(drop=True)).dt.total_seconds() / 60.0
    out = d.to_numpy(dtype="float64", na_value=np.nan)
    return np.where(np.asarray(valide, dtype=bool), out, np.nan)


def _ora_numero(x: Any) -> float:
    """Ora dai parametri: 7, 7.5, "07", "07:30" -> numero di ore."""
    if isinstance(x, str):
        t = x.strip()
        if ":" in t:
            h, m = t.split(":")[:2]
            return int(h) + int(m) / 60
        return float(t)
    return float(x)


def turni_da_parametri(parametri: Mapping | None) -> list[tuple[str, float, float]]:
    """Turni (codice, ora di inizio, ora di fine) da `tempi.turni`; un turno con fine < inizio passa la mezzanotte."""
    out: list[tuple[str, float, float]] = []
    for t in valore_parametro(parametri, "tempi.turni") or []:
        if not isinstance(t, Mapping) or t.get("inizio") is None or t.get("fine") is None:
            continue
        codice = str(t.get("codice") or t.get("nome") or len(out) + 1)
        out.append((codice, _ora_numero(t["inizio"]), _ora_numero(t["fine"])))
    return out


def turno_da_ora(ore: np.ndarray, turni: Sequence[tuple[str, float, float]]) -> pd.Series:
    """Codice del turno per ore del giorno con decimali (9.5 = 9:30). Vuoto se l'ora manca o nessun turno la copre."""
    ore = np.asarray(ore, dtype="float64")
    indice = np.full(len(ore), -1, dtype="int64")
    nota = np.isfinite(ore)
    for i, (_, a, b) in enumerate(turni):
        if a == b or (a == 0 and b >= 24):
            dentro = nota.copy()
        elif a < b:
            dentro = nota & (ore >= a) & (ore < b)
        else:
            dentro = nota & ((ore >= a) | (ore < b))
        dentro &= indice < 0
        indice[dentro] = i
    etichette = pd.array([t[0] for t in turni] or [""], dtype="string")
    return pd.Series(etichette.take(indice, allow_fill=True))


# --------------------------------------------------------------------------------------------
# Età
# --------------------------------------------------------------------------------------------

def _anni(x: pd.Series) -> np.ndarray:
    return x.dt.year.to_numpy(dtype="float64", na_value=np.nan)


def calcola_eta(sorgente: Sorgente, data_arrivo: pd.Series, giorno_prima: bool | None = None,
                decimale: str | None = None) -> tuple[np.ndarray, dict[str, int]]:
    """Età in anni (float, senza limiti di plausibilità) e righe calcolate da ogni fonte.

    Ordine delle fonti: età scritta, data di nascita (anni compiuti all'arrivo), anno(arrivo) - anno di nascita.
    """
    n = sorgente.n
    eta = np.full(n, np.nan)
    fonti: dict[str, int] = {}
    data_arrivo = data_arrivo.reset_index(drop=True)
    if sorgente.ha("eta"):
        x = np.floor(parsing.parse_numero(sorgente.colonna("eta"), decimale).to_numpy(dtype="float64"))
        usa = np.isnan(eta) & np.isfinite(x)
        eta[usa] = x[usa]
        fonti["eta"] = int(usa.sum())
    if sorgente.ha("data_nascita"):
        nascita = parsing.parse_data(sorgente.colonna("data_nascita"), giorno_prima).reset_index(drop=True)
        anni = _anni(data_arrivo) - _anni(nascita)
        m_a, g_a = data_arrivo.dt.month.to_numpy("float64", na_value=np.nan), data_arrivo.dt.day.to_numpy(
            "float64", na_value=np.nan)
        m_n, g_n = nascita.dt.month.to_numpy("float64", na_value=np.nan), nascita.dt.day.to_numpy(
            "float64", na_value=np.nan)
        prima = (m_a < m_n) | ((m_a == m_n) & (g_a < g_n))
        x = anni - prima.astype("float64")
        usa = np.isnan(eta) & np.isfinite(x)
        eta[usa] = x[usa]
        fonti["data_nascita"] = int(usa.sum())
    if sorgente.ha("anno_nascita"):
        grezzo = sorgente.colonna("anno_nascita")
        anno = parsing.parse_numero(grezzo, decimale).to_numpy(dtype="float64")
        anno = np.where(np.isfinite(anno) & (np.floor(anno) == anno), anno, np.nan)
        da_date = np.isnan(anno) & ~parsing.vuoti(grezzo)
        if da_date.any():                    # anno scritto come data (es. 01/01/1978)
            d = parsing.parse_datetime(grezzo[da_date].reset_index(drop=True), giorno_prima)
            anno[da_date] = _anni(d)
        x = _anni(data_arrivo) - anno
        usa = np.isnan(eta) & np.isfinite(x)
        eta[usa] = x[usa]
        fonti["anno_nascita"] = int(usa.sum())
    return eta, fonti


def etichette_fasce(limiti: Sequence[int]) -> list[str]:
    """Etichette delle fasce d'età dai limiti inferiori: [0, 15, 45] -> ["0-14", "15-44", "45+"]."""
    lim = [int(x) for x in limiti]
    out = [f"{a}-{b - 1}" for a, b in zip(lim[:-1], lim[1:], strict=True)]
    return out + ([f"{lim[-1]}+"] if lim else [])


def fascia_eta(eta: np.ndarray, limiti: Sequence[int]) -> pd.Series:
    """Fascia d'età per ogni età (vuota se l'età manca o è sotto il primo limite)."""
    lim = np.asarray(sorted(int(x) for x in limiti), dtype="float64")
    eta = np.asarray(eta, dtype="float64")
    if len(lim) == 0:
        return colonna_vuota(len(eta), "string")
    idx = np.searchsorted(lim, eta, side="right") - 1
    idx = np.where(np.isfinite(eta) & (idx >= 0), idx, -1)
    return pd.Series(pd.array(etichette_fasce(lim.astype(int).tolist()), dtype="string").take(idx, allow_fill=True))


def classe_eta(eta: np.ndarray) -> pd.Series:
    """Pediatrico (0-14), Adulto (15-64), Anziano (65+)."""
    soglie = np.asarray([s for s, _ in CLASSI_ETA], dtype="float64")
    eta = np.asarray(eta, dtype="float64")
    idx = np.searchsorted(soglie, eta, side="right") - 1
    idx = np.where(np.isfinite(eta) & (idx >= 0), idx, -1)
    return pd.Series(pd.array([e for _, e in CLASSI_ETA], dtype="string").take(idx, allow_fill=True))


# --------------------------------------------------------------------------------------------
# Comuni di residenza
# --------------------------------------------------------------------------------------------

def chiave_nome(testo: Any) -> str:
    """Nome normalizzato per il confronto: minuscole, senza accenti, solo lettere e cifre."""
    s = unicodedata.normalize("NFKD", str(testo)).encode("ascii", "ignore").decode()
    return re.sub(r"[^0-9a-z]+", "", s.lower())


@lru_cache(maxsize=1)
def _tabelle_comuni() -> tuple[frozenset[str], dict[str, str], dict[str, tuple[str, ...]], dict[str, str], frozenset[str]]:
    """Codici attuali, codici storici -> attuali, nome normalizzato -> codici, codice -> sigla, nomi di Stati."""
    from . import riferimenti

    rif = riferimenti.comuni()
    codici = [str(x) for x in rif["cod_istat"].tolist()]
    attuali = frozenset(codici)
    storici = riferimenti.codici_storici()
    da_storico = {str(a): str(b) for a, b in zip(storici["cod_istat_storico"].tolist(), storici["cod_istat"].tolist(),
                                                strict=True) if a is not pd.NA and b is not pd.NA}
    nomi: dict[str, list[str]] = {}
    for colonna in ("comune", "comune_alt"):
        if colonna not in rif.columns:
            continue
        for nome, cod in zip(rif[colonna].tolist(), codici, strict=True):
            if nome is None or nome is pd.NA:
                continue
            for parte in {str(nome), *str(nome).split("/")}:
                k = chiave_nome(parte)
                if k and cod not in nomi.setdefault(k, []):
                    nomi[k].append(cod)
    sigle = {c: str(s) for c, s in zip(codici, rif["sigla_prov"].tolist(), strict=True) if s is not pd.NA}
    paesi: set[str] = set()
    try:
        cit = codes.tabella_cittadinanza()
        for codice, paese in zip(cit["codice"].tolist(), cit["paese"].tolist(), strict=True):
            if paese is not pd.NA and str(codice) != codes.CODICE_ITALIA:
                paesi.add(chiave_nome(paese))
    except (ValueError, KeyError):
        pass
    paesi -= set(nomi)
    return attuali, da_storico, {k: tuple(sorted(v)) for k, v in nomi.items()}, sigle, frozenset(paesi)


def risolvi_residenza(valori: pd.Series) -> pd.DataFrame:
    """Comune di residenza: codice ISTAT attuale, tipo (Italia, Estero, Non valido, Mancante) e metodo.

    - codici numerici di 4-5 cifre: zeri iniziali aggiunti fino a 6 cifre;
    - codici storici tradotti nel codice attuale (cambi di codice e fusioni);
    - `999xxx`, codici catastali `Zxxx`, "Estero" e nomi di Stati = residenti all'estero;
    - nomi di comuni (anche con la sigla della provincia tra parentesi, es. "Nome (XX)"); per i nomi
      di più comuni vince la provincia con più residenti riconosciuti dal codice, poi il codice più piccolo.
    Restituisce un DataFrame con colonne `codice`, `tipo`, `metodo` (tipo "string") e lo stesso indice.
    """
    s = valori if isinstance(valori, pd.Series) else pd.Series(valori)
    codici, unici = pd.factorize(s, use_na_sentinel=True)
    k = len(unici)
    if k == 0:
        vuoto = colonna_vuota(len(s), "string").set_axis(s.index)
        return pd.DataFrame({"codice": vuoto, "tipo": pd.Series(RES_MANCANTE, index=s.index, dtype="string"),
                             "metodo": pd.Series("mancante", index=s.index, dtype="string")})
    attuali, da_storico, nomi, sigle, paesi = _tabelle_comuni()
    t = parsing.a_testo(pd.Series(np.asarray(unici, dtype=object), dtype=object)).str.upper()
    t = t.str.replace(r"^(\d+)[.,]0+$", r"\1", regex=True)
    presente = t.notna().to_numpy(dtype=bool)
    cifre = t.str.fullmatch(r"\d+").fillna(False).to_numpy(dtype=bool)
    lung = t.str.len().fillna(0).to_numpy(dtype="int64")
    zeri = cifre & ((lung == 4) | (lung == 5))
    cod = t.where(~zeri, t.str.zfill(6))
    codice = np.full(k, None, dtype=object)
    tipo = np.where(presente, RES_NON_VALIDA, RES_MANCANTE).astype(object)
    metodo = np.where(presente, "non riconosciuto", "mancante").astype(object)
    sei = cifre & ((lung == 6) | zeri)
    estero = sei & cod.str.startswith(PREFISSO_ESTERO).fillna(False).to_numpy(dtype=bool)
    tipo[estero], metodo[estero] = RES_ESTERO, "estero"
    cod_l = cod.tolist()
    for i in np.flatnonzero(sei & ~estero):
        c = cod_l[i]
        nuovo = c if c in attuali else da_storico.get(c)
        if nuovo is not None and nuovo in attuali:
            codice[i], tipo[i] = nuovo, RES_ITALIA
            metodo[i] = "codice" if c == nuovo and not zeri[i] else ("zeri aggiunti" if c == nuovo else "codice storico")
    # province dei residenti riconosciuti dal codice (per scegliere tra comuni con lo stesso nome)
    righe = np.bincount(codici[codici >= 0], minlength=k)
    per_prov: dict[str, int] = {}
    for i in np.flatnonzero(tipo == RES_ITALIA):
        per_prov[codice[i][:3]] = per_prov.get(codice[i][:3], 0) + int(righe[i])
    t_l = t.tolist()
    for i in np.flatnonzero(presente & ~cifre):
        v = str(t_l[i])
        if re.fullmatch(_RE_BELFIORE_ESTERO, v):
            tipo[i], metodo[i] = RES_ESTERO, "estero"
            continue
        sigla = None
        m = re.fullmatch(r"(.*?)\s*\(([A-Z]{2})\)\s*", v)
        if m:
            v, sigla = m.group(1), m.group(2)
        chiave = chiave_nome(v)
        candidati = list(nomi.get(chiave, ()))
        if candidati:
            if sigla:
                candidati = [c for c in candidati if sigle.get(c) == sigla] or candidati
            if len(candidati) > 1:
                candidati.sort(key=lambda c: (-per_prov.get(c[:3], 0), c))
            codice[i], tipo[i], metodo[i] = candidati[0], RES_ITALIA, "nome"
        elif chiave in _MARCATORI_ESTERO or chiave in paesi:
            tipo[i], metodo[i] = RES_ESTERO, "estero"
    posizioni = np.where(codici < 0, k, codici)

    def riporta(a: np.ndarray, vuoto: str | None) -> Any:
        return pd.array(np.append(a, [vuoto]).tolist(), dtype="string").take(posizioni)

    return pd.DataFrame({"codice": riporta(codice, None), "tipo": riporta(tipo, RES_MANCANTE),
                         "metodo": riporta(metodo, "mancante")}, index=s.index)


def _province_regioni(codici_italia: pd.Series) -> tuple[list[dict], list[dict]]:
    """Accessi dei residenti per provincia e per regione (ordinati per accessi)."""
    from . import riferimenti

    conta = codici_italia.dropna().value_counts()
    if conta.empty:
        return [], []
    rif = riferimenti.comuni().set_index("cod_istat")
    tab = pd.DataFrame({"accessi": conta.to_numpy(dtype="int64")}, index=conta.index.astype(str))
    tab = tab.join(rif[["cod_prov", "sigla_prov", "provincia", "regione"]], how="left")
    prov = (tab.groupby(["cod_prov", "sigla_prov", "provincia"], dropna=False)["accessi"].sum()
            .reset_index().sort_values(["accessi", "cod_prov"], ascending=[False, True], kind="mergesort"))
    reg = tab.groupby("regione", dropna=False)["accessi"].sum().reset_index()
    reg = reg.sort_values(["accessi", "regione"], ascending=[False, True], kind="mergesort")
    province = [{"cod_prov": str(r.cod_prov), "sigla": str(r.sigla_prov), "provincia": str(r.provincia),
                 "accessi": int(r.accessi)} for r in prov.itertuples(index=False)]
    regioni = [{"regione": str(r.regione), "accessi": int(r.accessi)} for r in reg.itertuples(index=False)]
    return province, regioni


# --------------------------------------------------------------------------------------------
# Codifiche
# --------------------------------------------------------------------------------------------

def variante_campo(campo: str, valori: pd.Series | None, mappatura: Mappatura | None) -> tuple[str | None, float]:
    """Variante di codifica del campo: quella della mappatura (per campo o per sistema) o quella rilevata."""
    sistema = SISTEMA_CAMPO[campo]
    disponibili = codes.elenco_varianti(sistema)
    scelte = (mappatura.varianti or {}) if mappatura is not None else {}
    for chiave in (campo, sistema):
        v = scelte.get(chiave)
        if v in disponibili:
            if valori is None:
                return v, 0.0
            _, quota = codes.rileva_variante(sistema, valori)
            noti = codes.codice_sconosciuto(sistema, valori, v)
            pieni = int((~parsing.vuoti(valori)).sum())
            return v, (1.0 - _conta(noti) / pieni) if pieni else quota
    if valori is None:
        return None, 0.0
    return codes.rileva_variante(sistema, valori)


def _numeri_nella_colonna(valori: pd.Series) -> int:
    """Righe con un numero (non un testo): possibile perdita degli zeri iniziali nei codici."""
    codici, unici = pd.factorize(valori, use_na_sentinel=True)
    if len(unici) == 0:
        return 0
    numerico = np.array([isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, bool)
                         for x in np.asarray(unici, dtype=object)], dtype=bool)
    return int(np.bincount(codici[codici >= 0], minlength=len(unici))[numerico].sum())


def sembra_centesimi(valori: pd.Series) -> bool:
    """Vero se tutti i valori non vuoti sono interi di 7 cifre con zeri iniziali (es. "0002500" = 25,00 €)."""
    codici, unici = pd.factorize(valori, use_na_sentinel=True)
    if len(unici) == 0:
        return False
    t = parsing.a_testo(pd.Series(np.asarray(unici, dtype=object), dtype=object)).dropna()
    return bool(len(t)) and bool(t.str.fullmatch(r"\d{7}").all())


def _id_generati(n: int, arrivo: pd.Series, struttura: pd.Series) -> pd.Series:
    """Identificativi "A0000001", ... in ordine di arrivo (ordinamento stabile: arrivo, struttura, riga)."""
    if n == 0:
        return colonna_vuota(0, "string")
    tempo = arrivo.reset_index(drop=True).to_numpy(dtype=DT).astype("int64")
    tempo = np.where(arrivo.isna().to_numpy(dtype=bool), np.iinfo("int64").max, tempo)
    cod_s, _ = pd.factorize(struttura.reset_index(drop=True), sort=True, use_na_sentinel=True)
    cod_s = np.where(cod_s < 0, np.iinfo("int64").max, cod_s)
    ordine = np.lexsort((np.arange(n), cod_s, tempo))
    numero = np.empty(n, dtype="int64")
    numero[ordine] = np.arange(1, n + 1)
    larghezza = max(7, len(str(n)))
    testo = pd.Series(numero).astype("string").str.zfill(larghezza)
    return ("A" + testo).astype("string")


def _rendi_unici(ids: pd.Series) -> tuple[pd.Series, int]:
    """Aggiunge "#2", "#3", ... agli identificativi ripetuti (il primo resta com'è)."""
    pieni = ids.notna()
    rip = ids.duplicated(keep="first").to_numpy(dtype=bool) & pieni.to_numpy(dtype=bool)
    if not rip.any():
        return ids, 0
    progressivo = ids.fillna("").groupby(ids.fillna(""), sort=False).cumcount().to_numpy(dtype="int64") + 1
    nuovi = ids.copy()
    nuovi[rip] = ids[rip] + "#" + pd.Series(progressivo[rip], index=ids.index[rip]).astype("string")
    return nuovi.astype("string"), int(rip.sum())


# --------------------------------------------------------------------------------------------
# Standardizzazione
# --------------------------------------------------------------------------------------------

def standardizza(df: pd.DataFrame, mappatura: Mappatura, parametri: dict | None = None,
                 segreto: bytes | None = None) -> tuple[pd.DataFrame, list[Passo], dict]:
    """Tabella grezza -> fact del contratto, elenco dei passi (solo conteggi) e meta.

    `fact` rispetta sempre `contract.verifica_fact()` e ha una riga per ogni riga di `df`, nello stesso ordine.
    `meta`: periodo, giorni, anni, varianti, regioni, province, strutture, triage_sistema,
    quota_residenti_riconosciuti e altri conteggi aggregati.
    """
    par = _parametri(parametri)
    src = Sorgente(df, mappatura)
    opzioni = dict(mappatura.opzioni or {})
    gp = giorno_prima(opzioni)
    dec = separatore_decimale(opzioni)
    n = src.n
    passi: list[Passo] = []
    col: dict[str, Any] = {}
    meta: dict[str, Any] = {"righe": n}

    # --- colonne e valori ----------------------------------------------------------------------
    testo = f"Campi mappati: {len(src.colonne)}"
    if src.non_trovate:
        testo += f"; colonne indicate ma assenti dalla tabella: {', '.join(sorted(map(str, src.non_trovate.values())))}"
    passi.append(Passo("colonne", testo, n))
    meta["campi_mappati"] = sorted(src.colonne)

    # --- tempi -----------------------------------------------------------------------------------
    arr = tempo_evento(src, "arrivo", gp)
    rif_pc = arr.dt.where(arr.ora_nota)
    pc = tempo_evento(src, "presa_carico", gp, riferimento=rif_pc)
    rif_dim = pc.dt.where(pc.ora_nota).fillna(rif_pc)
    dim = tempo_evento(src, "dimissione", gp, riferimento=rif_dim)
    senza_arrivo = int(arr.data.isna().sum())
    passi.append(Passo("arrivo", f"Data di arrivo leggibile in {n - senza_arrivo} righe su {n}; "
                       f"senza ora {arr.solo_data}", senza_arrivo + arr.solo_data))
    for nome, ev in (("presa_carico", pc), ("dimissione", dim)):
        if not ev.mappato:
            passi.append(Passo(nome, "Campo assente: tempi non calcolati", 0))
            continue
        mancanti = int((ev.dt.isna() & ev.data.isna()).sum())
        testo = f"Istante leggibile in {int(ev.dt.notna().sum())} righe; mancante in {mancanti}"
        if ev.data_dedotta:
            testo += f"; data presa dall'evento precedente in {ev.data_dedotta}"
        if not ev.con_orario:
            testo += "; manca l'ora: durate non calcolate"
        passi.append(Passo(nome, testo, mancanti))
    col["dt_arrivo"] = arr.dt.where(arr.data.notna())
    col["dt_presa_carico"] = pc.dt
    col["dt_dimissione"] = dim.dt
    col["data_arrivo"] = arr.data
    minuti = (arr.dt.dt.hour * 60 + arr.dt.dt.minute + arr.dt.dt.second / 60).to_numpy("float64", na_value=np.nan)
    minuti = np.where(arr.ora_nota, minuti, np.nan)
    col["ora_arrivo"] = np.floor(minuti / 60)
    col["turno_arrivo"] = turno_da_ora(minuti / 60, turni_da_parametri(par))

    attesa = durata_minuti(pc.dt, arr.dt, arr.ora_nota & pc.ora_nota)
    permanenza = durata_minuti(dim.dt, arr.dt, arr.ora_nota & dim.ora_nota)
    trattamento = durata_minuti(dim.dt, pc.dt, pc.ora_nota & dim.ora_nota)
    negative = (attesa < 0) | (permanenza < 0) | (trattamento < 0)
    for d in (attesa, permanenza, trattamento):
        d[d < 0] = np.nan
    soglia_perm = float(valore_parametro(par, "tempi.permanenza_plausibile_max_ore")) * 60
    soglia_att = float(valore_parametro(par, "tempi.attesa_plausibile_max_ore")) * 60
    lunga = permanenza > soglia_perm
    passi.append(Passo("durate", f"Durate negative (tempi in ordine sbagliato): {int(negative.sum())}; "
                       f"permanenze oltre {soglia_perm / 60:g} ore: {int(lunga.sum())}; "
                       f"attese oltre {soglia_att / 60:g} ore: {int((attesa > soglia_att).sum())}",
                       int(negative.sum())))
    col["attesa_min"], col["permanenza_min"], col["trattamento_min"] = attesa, permanenza, trattamento
    col["flag_senza_presa_carico"] = _booleana((pc.dt.isna() & pc.data.isna()).to_numpy(dtype=bool), pc.mappato)
    col["flag_senza_dimissione"] = _booleana((dim.dt.isna() & dim.data.isna()).to_numpy(dtype=bool), dim.mappato)
    col["flag_ordine_tempi"] = _booleana(negative)
    col["flag_permanenza_lunga"] = _booleana(lunga, dim.con_orario and arr.con_orario)

    # --- struttura e identificativi --------------------------------------------------------------
    if src.ha("codice_struttura"):
        struttura = parsing.a_testo(src.colonna("codice_struttura"))
        vuote = int(struttura.isna().sum())
        passi.append(Passo("struttura", f"Strutture distinte: {int(struttura.nunique())}; codice mancante in {vuote}",
                           vuote))
    else:
        predefinita = str(valore_parametro(par, "generale.struttura_predefinita"))
        struttura = pd.Series(predefinita, index=pd.RangeIndex(n), dtype="string")
        passi.append(Passo("struttura", f"Campo assente: tutti gli accessi alla struttura «{predefinita}»", n))
    col["codice_struttura"] = struttura

    id_grezzo = parsing.a_testo(src.colonna("id_paziente")) if src.ha("id_paziente") else None
    pseudo = bool(valore_parametro(par, "generale.pseudonimizza_pazienti")) and bool(segreto)
    if id_grezzo is None:
        col["id_paziente"] = None
        passi.append(Passo("pazienti", "Campo assente: niente ritorni né utenti frequenti", 0))
    else:
        if pseudo:
            from .privacy import pseudonimizza

            col["id_paziente"] = pseudonimizza(id_grezzo, segreto)
        else:
            col["id_paziente"] = id_grezzo
        testo = f"Pazienti distinti: {int(id_grezzo.nunique())}; identificativo mancante in {int(id_grezzo.isna().sum())}"
        testo += "; pseudonimizzati (HMAC-SHA256)" if pseudo else "; non pseudonimizzati"
        passi.append(Passo("pazienti", testo, int(id_grezzo.isna().sum())))
    meta["pseudonimizzato"] = pseudo and id_grezzo is not None

    generati = n
    if src.ha("id_accesso"):
        ids = parsing.a_testo(src.colonna("id_accesso"))
        mancano = ids.isna().to_numpy(dtype=bool)
        ids, ripetuti = _rendi_unici(ids)
        if mancano.any():
            ids = ids.where(~mancano, _id_generati(n, arr.dt, struttura))
        generati = int(mancano.sum())
        passi.append(Passo("id_accesso", f"Identificativi dalla tabella; generati per {generati} righe; "
                           f"resi unici {ripetuti} ripetuti", generati + ripetuti))
    else:
        ids = _id_generati(n, arr.dt, struttura)
        passi.append(Passo("id_accesso", "Identificativi generati in ordine di arrivo", n))
    col["id_accesso"] = ids
    meta["id_accesso_generati"] = generati

    # --- età e sesso -----------------------------------------------------------------------------
    eta_max = float(valore_parametro(par, "eta.eta_massima_plausibile"))
    eta, fonti = calcola_eta(src, arr.data, gp, dec)
    eta_ok = np.isfinite(eta) & (eta >= 0) & (eta <= eta_max)
    fuori = int((np.isfinite(eta) & ~eta_ok).sum())
    eta = np.where(eta_ok, eta, np.nan)
    ha_eta = any(src.ha(c) for c in ("eta", "data_nascita", "anno_nascita"))
    if ha_eta:
        dettagli = ", ".join(f"{k} {v}" for k, v in fonti.items())
        passi.append(Passo("eta", f"Età calcolata ({dettagli}); fuori intervallo 0-{eta_max:g}: {fuori}; "
                           f"mancante: {int((~eta_ok).sum()) - fuori}", int((~eta_ok).sum())))
    else:
        passi.append(Passo("eta", "Campo assente: età non calcolata", 0))
    meta["eta_fonti"] = fonti
    col["eta"] = eta
    col["fascia_eta"] = fascia_eta(eta, valore_parametro(par, "eta.fasce") or [])
    col["classe_eta"] = classe_eta(eta)
    col["flag_eta_non_valida"] = _booleana(~eta_ok, ha_eta)

    # --- campi codificati ------------------------------------------------------------------------
    varianti: dict[str, str] = {}
    sconosciuti = np.zeros(n, dtype=bool)
    triage_grezzi = [src.colonna(c) for c in CAMPI_TRIAGE if src.ha(c)]
    variante_triage = None
    if triage_grezzi:
        insieme = pd.concat(triage_grezzi, ignore_index=True)
        variante_triage, _ = variante_campo("triage_ingresso", insieme, mappatura)
    for campo, sistema in SISTEMA_CAMPO.items():
        grezzo = src.colonna(campo)
        if grezzo is None:
            col[campo] = None
            continue
        if campo in CAMPI_TRIAGE:
            scelta = (mappatura.varianti or {}).get(campo)
            variante = scelta if scelta in codes.elenco_varianti(sistema) else variante_triage
        else:
            variante, _ = variante_campo(campo, grezzo, mappatura)
        if variante:
            varianti[campo] = variante
        ignoto = codes.codice_sconosciuto(sistema, grezzo).to_numpy(dtype=bool)
        sconosciuti |= ignoto
        col[campo] = codes.normalizza_codice(sistema, grezzo)
        vuoti = int(col[campo].isna().sum())
        passi.append(Passo(f"codifica_{campo}", f"Variante {variante or 'non riconosciuta'}; codici fuori codifica "
                           f"{int(ignoto.sum())}; vuoti {vuoti}", int(ignoto.sum())))
    meta["varianti"] = varianti
    meta["triage_sistema"] = varianti.get("triage_ingresso") or varianti.get("triage_uscita")
    for campo in CAMPI_TRIAGE:
        if col.get(campo) is None:
            col[f"{campo}_livello"] = None
            col[f"{campo}_minore"] = None
            continue
        livello = codes.livello_triage(col[campo], varianti.get(campo), livelli_da_colore(par))
        col[f"{campo}_livello"] = livello
        col[f"{campo}_minore"] = codes.triage_minore(livello)
    col["flag_triage_mancante"] = _booleana(
        col["triage_ingresso"].isna().to_numpy(dtype=bool) if col.get("triage_ingresso") is not None
        else np.zeros(n, dtype=bool), col.get("triage_ingresso") is not None)
    col["esito_gruppo"] = (codes.decodifica("esito", col["esito"], "gruppo", predefinito=GRUPPO_ALTRO)
                           if col.get("esito") is not None else None)
    col["flag_esito_mancante"] = _booleana(
        col["esito"].isna().to_numpy(dtype=bool) if col.get("esito") is not None else np.zeros(n, dtype=bool),
        col.get("esito") is not None)
    col["modalita_arrivo_gruppo"] = (
        codes.decodifica("modalita_arrivo", col["modalita_arrivo"], "gruppo", predefinito=GRUPPO_ALTRO)
        if col.get("modalita_arrivo") is not None else None)
    col["cittadinanza_area"] = (codes.area_cittadinanza(col["cittadinanza"])
                                if col.get("cittadinanza") is not None else None)
    col["flag_codice_sconosciuto"] = _booleana(sconosciuti)

    # sesso incoerente per paziente (sui valori originali, prima della pseudonimizzazione)
    if id_grezzo is not None and col.get("sesso") is not None:
        cod_p, _ = pd.factorize(id_grezzo, use_na_sentinel=True)
        cod_s, _ = pd.factorize(col["sesso"], use_na_sentinel=True)
        ok = (cod_p >= 0) & (cod_s >= 0)
        coppie = np.unique(cod_p[ok].astype("int64") * 4 + cod_s[ok])
        n_sessi = np.bincount(coppie // 4, minlength=int(cod_p.max()) + 1 if n else 1)
        incoerente = (cod_p >= 0) & (n_sessi[np.clip(cod_p, 0, None)] > 1)
        col["flag_sesso_incoerente"] = _booleana(incoerente)
        passi.append(Passo("sesso", f"Pazienti con sesso diverso tra gli accessi: {int((n_sessi > 1).sum())} "
                           f"({int(incoerente.sum())} accessi)", int(incoerente.sum())))
    else:
        col["flag_sesso_incoerente"] = None

    # duplicati: stessa struttura, stesso paziente, stesso istante di arrivo
    if id_grezzo is not None:
        chiave = pd.DataFrame({
            "s": pd.factorize(struttura, use_na_sentinel=True)[0],
            "p": pd.factorize(id_grezzo, use_na_sentinel=True)[0],
            "t": np.where(arr.ora_nota, arr.dt.to_numpy(dtype=DT).astype("int64"), -1),
        })
        valida = (chiave["p"] >= 0).to_numpy() & arr.ora_nota
        doppio = chiave.duplicated(keep="first").to_numpy(dtype=bool) & valida
        col["flag_duplicato"] = _booleana(doppio)
        passi.append(Passo("duplicati", f"Accessi ripetuti (stessa struttura, paziente e istante di arrivo): "
                           f"{int(doppio.sum())}", int(doppio.sum())))
    else:
        col["flag_duplicato"] = None

    # --- residenza -------------------------------------------------------------------------------
    if src.ha("comune_residenza"):
        res = risolvi_residenza(src.colonna("comune_residenza"))
        col["comune_residenza"] = res["codice"].reset_index(drop=True)
        col["residenza_tipo"] = res["tipo"].reset_index(drop=True)
        tipi = res["tipo"].value_counts().to_dict()
        conteggi = {t: int(tipi.get(t, 0)) for t in TIPI_RESIDENZA}
        metodi = {str(k): int(v) for k, v in res["metodo"].value_counts().items()}
        non_vuoti = n - conteggi[RES_MANCANTE]
        italiani = conteggi[RES_ITALIA] + conteggi[RES_NON_VALIDA]
        meta["residenza"] = {**conteggi, "metodi": metodi}
        meta["quota_residenti_riconosciuti"] = ((conteggi[RES_ITALIA] + conteggi[RES_ESTERO]) / non_vuoti
                                                if non_vuoti else None)
        meta["quota_italiani_riconosciuti"] = conteggi[RES_ITALIA] / italiani if italiani else None
        province, regioni = _province_regioni(col["comune_residenza"])
        meta["province"] = [p["cod_prov"] for p in province]
        meta["regioni"] = [r["regione"] for r in regioni]
        meta["province_accessi"] = province[:20]
        meta["regioni_accessi"] = regioni
        col["flag_residenza_non_valida"] = _booleana(
            res["tipo"].isin([RES_NON_VALIDA, RES_MANCANTE]).to_numpy(dtype=bool))
        dettagli = "; ".join(f"{k} {v}" for k, v in metodi.items())
        passi.append(Passo("residenza", f"Italia {conteggi[RES_ITALIA]}, estero {conteggi[RES_ESTERO]}, "
                           f"non riconosciuti {conteggi[RES_NON_VALIDA]}, mancanti {conteggi[RES_MANCANTE]} "
                           f"({dettagli})", conteggi[RES_NON_VALIDA] + conteggi[RES_MANCANTE]))
    else:
        col["comune_residenza"] = None
        col["residenza_tipo"] = None
        col["flag_residenza_non_valida"] = None
        meta.update({"residenza": None, "quota_residenti_riconosciuti": None, "quota_italiani_riconosciuti": None,
                     "province": [], "regioni": [], "province_accessi": [], "regioni_accessi": []})
        passi.append(Passo("residenza", "Campo assente: niente analisi territoriali", 0))

    # --- diagnosi --------------------------------------------------------------------------------
    for campo in ("diagnosi_principale", "diagnosi_secondaria"):
        grezzo = src.colonna(campo)
        if grezzo is None:
            col[campo] = None
            continue
        norm = codes.normalizza_icd9(grezzo)
        col[campo] = norm
        pieni = norm.notna().to_numpy(dtype=bool)
        valido = codes.icd9_valido(norm).to_numpy(dtype=bool)
        numeri = _numeri_nella_colonna(grezzo)
        testo = f"Codici con formato ICD-9-CM: {int(valido.sum())}; formato non valido {int((pieni & ~valido).sum())}; " \
                f"vuoti {int((~pieni).sum())}"
        if numeri:
            testo += f"; {numeri} scritti come numero (possibile perdita degli zeri iniziali)"
        passi.append(Passo(campo, testo, int((pieni & ~valido).sum())))
        if campo == "diagnosi_principale":
            col["diagnosi_capitolo"] = codes.capitolo_icd9(norm)
            col["flag_diagnosi_non_valida"] = _booleana(~valido)
    col.setdefault("diagnosi_capitolo", None)
    col.setdefault("flag_diagnosi_non_valida", None)

    # --- numeri ----------------------------------------------------------------------------------
    meta["ticket_in_centesimi"] = None
    if src.ha("ticket"):
        grezzo = src.colonna("ticket")
        centesimi = opzioni.get("ticket_in_centesimi")
        automatico = centesimi is None
        centesimi = sembra_centesimi(grezzo) if automatico else bool(centesimi)
        ticket = parsing.parse_numero(grezzo, None if centesimi else dec).to_numpy(dtype="float64")
        if centesimi:
            ticket = ticket / 100.0
        col["ticket_eur"] = ticket
        meta["ticket_in_centesimi"] = centesimi
        passi.append(Passo("ticket", ("Importi in centesimi divisi per 100" if centesimi else "Importi in euro")
                           + (" (rilevato dai valori)" if automatico and centesimi else "")
                           + f"; non leggibili {_conta(np.isnan(ticket) & ~parsing.vuoti(grezzo))}",
                           _conta(np.isnan(ticket) & ~parsing.vuoti(grezzo))))
    for campo, nome in (("n_prestazioni", "n_prestazioni"), ("valore_prestazioni", "valore_prestazioni_eur")):
        grezzo = src.colonna(campo)
        if grezzo is None:
            col[nome] = None
            continue
        x = parsing.parse_numero(grezzo, dec).to_numpy(dtype="float64")
        col[nome] = x
        illeggibili = _conta(np.isnan(x) & ~parsing.vuoti(grezzo))
        passi.append(Passo(campo, f"Valori letti {int(np.isfinite(x).sum())}; non leggibili {illeggibili}; "
                           f"negativi {int((x < 0).sum())}", illeggibili))

    if src.cambiati:
        righe = sum(src.cambiati.values())
        dettagli = ", ".join(f"{k} {v}" for k, v in src.cambiati.items())
        passi.insert(1, Passo("valori", f"Valori sostituiti con la mappatura dei valori ({dettagli})", righe))

    # --- fact del contratto ----------------------------------------------------------------------
    fact = pd.DataFrame({c: _come_tipo(col.get(c), DTYPE_FACT[c], n) for c in COLONNE_FACT}, index=pd.RangeIndex(n))
    problemi = verifica_fact(fact)
    if problemi:                         # non dovrebbe succedere: errore di programmazione
        raise AssertionError("; ".join(problemi))
    flag = {c: int(fact[c].fillna(False).sum()) for c in fact.columns if c.startswith("flag_")}
    passi.append(Passo("flag", "Anomalie segnalate: " + ", ".join(f"{k[5:]} {v}" for k, v in flag.items() if v),
                       int(fact[[c for c in flag]].fillna(False).any(axis=1).sum())))
    meta["flag"] = flag

    # --- meta ------------------------------------------------------------------------------------
    date = fact["data_arrivo"].dropna()
    if len(date):
        inizio, fine = date.min(), date.max()
        meta["periodo"] = (inizio.date(), fine.date())
        meta["giorni"] = int((fine - inizio).days) + 1
        meta["anni"] = sorted(int(a) for a in date.dt.year.unique())
    else:
        meta["periodo"], meta["giorni"], meta["anni"] = None, 0, []
    meta["strutture"] = sorted(str(s) for s in fact["codice_struttura"].dropna().unique())
    meta["accessi_per_struttura"] = {str(k): int(v) for k, v in fact["codice_struttura"].value_counts().items()}
    return fact, passi, meta
