"""Mappatura tra le colonne del file dell'utente e i campi canonici di `schema.py`.

Strutture dati condivise (non cambiarne i nomi: le usano validate, transform, pipeline e app).
La funzione `proponi_mappatura` è implementata più sotto.

Come si propone la mappatura (vedi docs/sviluppo/architettura.md §3.4):

1. alias esatto dopo `schema.normalizza_nome` (fiducia 1,0; 0,95 se coincide solo senza i "_");
2. nome simile a un alias (`difflib`, somiglianza >= 0,85; fiducia 0,7-0,9), oppure parola chiave nel
   nome con valori compatibili (fiducia 0,7-0,75);
3. analisi dei valori su un campione per i campi ancora liberi: date, ore, date-ora, ICD-9-CM, codici
   ISTAT dei comuni, domini di triage / esito / sesso / modalità di arrivo (fiducia <= 0,75).

Ogni colonna va al massimo a un campo. Sotto `SOGLIA_CONFERMA` (0,6) il campo è proposto ma da confermare.
Le funzioni guardano solo un campione di righe e restituiscono solo conteggi: mai valori di pazienti.
"""
from __future__ import annotations

import datetime as _dt
import difflib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


@dataclass
class Suggerimento:
    campo: str
    colonna: str | None
    fiducia: float
    motivo: str


@dataclass
class Mappatura:
    colonne: dict[str, str] = field(default_factory=dict)            # campo canonico -> colonna sorgente
    valori: dict[str, dict[str, str]] = field(default_factory=dict)  # campo -> {valore sorgente -> codice}
    varianti: dict[str, str] = field(default_factory=dict)           # campo -> variante di codifica
    opzioni: dict = field(default_factory=dict)                      # es. {"data_giorno_prima": True}

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Mappatura:
        d = d or {}
        return cls(colonne=dict(d.get("colonne", {})), valori={k: dict(v) for k, v in d.get("valori", {}).items()},
                   varianti=dict(d.get("varianti", {})), opzioni=dict(d.get("opzioni", {})))

    def salva(self, path: str | Path) -> None:
        path = Path(path)
        if path.suffix.lower() in (".yaml", ".yml"):
            import yaml

            path.write_text(yaml.safe_dump(self.to_dict(), allow_unicode=True, sort_keys=False), encoding="utf-8")
        else:
            path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def carica(cls, path: str | Path) -> Mappatura:
        path = Path(path)
        txt = path.read_text(encoding="utf-8")
        if path.suffix.lower() in (".yaml", ".yml"):
            import yaml

            return cls.from_dict(yaml.safe_load(txt))
        return cls.from_dict(json.loads(txt))

    def colonna(self, campo: str) -> str | None:
        return self.colonne.get(campo)

    def ha(self, campo: str) -> bool:
        return campo in self.colonne and bool(self.colonne[campo])


# ============================================================================================
# Proposta automatica
# ============================================================================================

SOGLIA_CONFERMA = 0.6      # sotto questa fiducia il campo è proposto ma va confermato
SOGLIA_SIMILE = 0.85       # somiglianza minima tra nome della colonna e alias
FIDUCIA_MAX_VALORI = 0.75  # fiducia massima quando decidono solo i valori

# Opzioni scritte in Mappatura.opzioni (le legge transform.standardizza)
OPZIONE_GIORNO_PRIMA = "data_giorno_prima"      # True: gg/mm/aaaa; False: mm/gg/aaaa
OPZIONE_TICKET_CENTESIMI = "ticket_in_centesimi"
OPZIONE_DECIMALE = "decimale"                   # "," oppure "."

GRUPPI_ORDINE: tuple[str, ...] = ("arrivo", "presa_carico", "dimissione")

# Parole chiave nel nome (forma compatta, senza "_") e parole brevi da trovare intere.
_PAROLE_TEMPI: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "presa_carico": (("presa", "prcar", "carico", "visit", "seen", "medic", "doctor", "provider", "contatt",
                      "contact", "physician"), ("pc",)),
    "dimissione": (("dimis", "dimes", "discharg", "uscit", "exit", "depart", "chiusur", "left"),
                   ("dim", "out", "usc", "fine", "end")),
    "arrivo": (("arriv", "accett", "ingress", "admis", "admit", "registr", "entrat", "accesso"),
               ("arr", "in", "ingr", "start", "inizio")),
}
# Campo -> parole chiave (l'ordine conta: i campi più specifici prima)
_PAROLE_CAMPI: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("triage_uscita", ("triageusc", "triageout", "exittriage", "triageexit", "coloreusc", "gravitausc"), ()),
    ("triage_ingresso", ("triage", "colore", "acuity", "priorit", "urgenz"), ("esi",)),
    ("diagnosi_secondaria", ("diagnsec", "diagnosisec", "dxsec", "secondar", "diagnosi2", "icd92", "dx2"), ()),
    ("diagnosi_principale", ("diagn", "icd"), ("dx",)),
    ("esito", ("esito", "outcome", "disposiz", "disposition"), ()),
    ("sesso", ("sesso", "gender", "genere"), ("sex",)),
    ("cittadinanza", ("cittadin", "nazional", "citizen", "nationalit"), ()),
    ("comune_residenza", ("comune", "municip", "residen", "istat"), ()),
    ("modalita_arrivo", ("modalit", "mezzo", "arrivalmode", "modearr", "modarr", "transport"), ()),
    ("responsabile_invio", ("invio", "inviant", "referr", "provenien"), ()),
    ("problema_principale", ("problema", "complaint", "sintomo", "motivo"), ()),
    ("reparto_ricovero", ("reparto", "ward", "disciplin"), ()),
    ("regime_erogazione", ("regime", "erogaz", "payer"), ()),
    ("ticket", ("ticket", "copay"), ("tck",)),
    ("anno_nascita", ("annonasc", "birthyear", "yearofbirth"), ("yob",)),
    ("data_nascita", ("nascita", "birth"), ("dob",)),
    ("eta", (), ("eta", "age", "anni", "years")),
    ("valore_prestazioni", ("valore", "importo", "tariff", "charge", "costo", "amount"), ("cost", "euro")),
    ("n_prestazioni", ("prestaz", "services", "procedur"), ()),
    ("id_paziente", ("paziente", "patient", "assistit"), ("pz",)),
    ("codice_struttura", ("struttur", "istitut", "presidio", "facility", "hospital", "ospedal"), ("ps",)),
)

_RE_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_RE_DATA = r"(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2}))"
_RE_DATA_MESE = r"\d{1,2}\s*[-/ ]\s*[A-Za-zÀ-ÿ]{3,}\.?\s*[-/ ]\s*\d{2,4}"
_RE_ORA = r"\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d{1,6})?)?(?:\s*[AaPp]\.?[Mm]\.?)?"
_RE_FUSO = r"(?:\s*(?:Z|[+-]\d{2}:?\d{2}))?"
_RE_SOLO_DATA = rf"(?:{_RE_DATA}|{_RE_DATA_MESE})"
_RE_DATA_ORA = rf"(?:{_RE_DATA}|{_RE_DATA_MESE})[ T,]+{_RE_ORA}{_RE_FUSO}"
_RE_MEZZANOTTE = r"[ T,]+0{1,2}:00(?::00(?:[.,]0+)?)?(?:\s*[AaPp]\.?[Mm]\.?)?" + _RE_FUSO + r"$"
_RE_NUMERO = r"[+-]?(?:\d+(?:[.,]\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?)"
_RE_ICD9_FORMA = r"(?:\d{3}(?:\.\d{1,2})?|\d{4,5}|V\d{2}(?:\.?\d{1,2})?|E\d{3}(?:\.?\d)?)"


@dataclass
class _Scelta:
    posizione: int
    fiducia: float
    motivo: str


# --------------------------------------------------------------------------------------------
# Nomi delle colonne
# --------------------------------------------------------------------------------------------

def _forme(nome: Any) -> tuple[str, str, str]:
    """(normalizzato, normalizzato separando le maiuscole interne, compatto senza "_")."""
    from .schema import normalizza_nome

    n1 = normalizza_nome(nome)
    n2 = normalizza_nome(_RE_CAMEL.sub("_", str(nome)))
    return n1, n2, n2.replace("_", "")


@lru_cache(maxsize=1)
def _indici() -> tuple[dict[str, str], dict[str, str], dict[str, int], tuple[tuple[str, str, str], ...]]:
    """Indici degli alias: esatto, compatto, priorità dell'alias, elenco (campo, alias, compatto)."""
    from .schema import CAMPI, indice_alias, normalizza_nome

    esatto = indice_alias()
    compatto: dict[str, str] = {}
    priorita: dict[str, int] = {}
    elenco: list[tuple[str, str, str]] = []
    for c in CAMPI:
        for i, a in enumerate((c.nome, *c.alias)):
            n = normalizza_nome(a)
            k = n.replace("_", "")
            compatto.setdefault(k, c.nome)
            priorita.setdefault(f"{c.nome}|{n}", i)
            priorita.setdefault(f"{c.nome}|{k}", i)
            elenco.append((c.nome, n, k))
    return esatto, compatto, priorita, tuple(elenco)


def _ha_parola(forme: tuple[str, str, str], lunghe: tuple[str, ...], brevi: tuple[str, ...]) -> bool:
    _, n2, k = forme
    if any(p in k for p in lunghe):
        return True
    parole = set(n2.split("_"))
    return any(p in parole for p in brevi)


def _gruppo_da_nome(forme: tuple[str, str, str]) -> str | None:
    for gruppo, (lunghe, brevi) in _PAROLE_TEMPI.items():
        if _ha_parola(forme, lunghe, brevi):
            return gruppo
    return None


# --------------------------------------------------------------------------------------------
# Profilo dei valori di una colonna (sul campione)
# --------------------------------------------------------------------------------------------

def _classe_oggetto(x: Any) -> str:
    """Classe di un valore non testuale: d (data), dt (data e ora), t (ora), n (numero), x (altro)."""
    if isinstance(x, (bool, np.bool_)):
        return "x"
    if isinstance(x, np.datetime64):
        x = pd.Timestamp(x)
    if isinstance(x, _dt.datetime):
        if x.year < 1901:                       # ore di Excel salvate come 1899-12-30 hh:mm
            return "t"
        return "dt" if (x.hour or x.minute or x.second or x.microsecond) else "d"
    if isinstance(x, _dt.date):
        return "d"
    if isinstance(x, _dt.time):
        return "t"
    if isinstance(x, (_dt.timedelta, np.timedelta64)):
        td = pd.Timedelta(x)
        return "t" if pd.Timedelta(0) <= td <= pd.Timedelta(days=1) else "x"
    if isinstance(x, (int, float, np.integer, np.floating, Decimal)):
        return "n"
    return "x"


def _classi_testo(t: pd.Series) -> np.ndarray:
    """Classe di testi già puliti: d, dt, t, n oppure s (altro testo)."""
    out = np.full(len(t), "s", dtype=object)
    if t.empty:
        return out

    def m(regex: str) -> np.ndarray:
        return t.str.fullmatch(regex).fillna(False).to_numpy(dtype=bool)

    data_ora = m(_RE_DATA_ORA)
    mezzanotte = t.str.contains(_RE_MEZZANOTTE, regex=True).fillna(False).to_numpy(dtype=bool)
    out[data_ora] = "dt"
    out[data_ora & mezzanotte] = "d"
    out[m(_RE_SOLO_DATA) & ~data_ora] = "d"
    ora = m(_RE_ORA) & (out == "s")
    if ora.any():
        ore = pd.to_numeric(t[ora].str.extract(r"^(\d{1,2})", expand=False), errors="coerce")
        ok = (ore <= 24).fillna(False).to_numpy(dtype=bool)
        idx = np.flatnonzero(ora)[ok]
        out[idx] = "t"
    out[m(_RE_NUMERO) & (out == "s")] = "n"
    return out


class _Profilo:
    """Valori di una colonna nel campione, con le misure che servono alla mappatura."""

    def __init__(self, nome: str, posizione: int, serie: pd.Series, completa: pd.Series):
        from .parsing import vuoti

        self.nome = nome
        self.posizione = posizione
        self.forme = _forme(nome)
        self.serie = serie.reset_index(drop=True)
        self.completa = completa                       # colonna intera (solo per pochi controlli)
        self.pieni = ~vuoti(self.serie)
        self.n = int(self.pieni.sum())
        self.quota_vuoti = 1.0 - self.n / len(self.serie) if len(self.serie) else 1.0
        self._sistemi: dict[str, tuple[str | None, float]] = {}

    @cached_property
    def valori(self) -> pd.Series:
        return self.serie[self.pieni]

    @cached_property
    def testo(self) -> pd.Series:
        from .parsing import a_testo

        return a_testo(self.valori).astype("string")

    @cached_property
    def distinti(self) -> int:
        return int(self.testo.nunique())

    @cached_property
    def classi(self) -> np.ndarray:
        v = self.valori
        if v.empty:
            return np.array([], dtype=object)
        if isinstance(v.dtype, pd.StringDtype):
            return _classi_testo(self.testo)
        if pd.api.types.is_datetime64_any_dtype(v.dtype):
            return np.array([_classe_oggetto(x) for x in v.tolist()], dtype=object)
        if pd.api.types.is_bool_dtype(v.dtype):
            return np.full(len(v), "x", dtype=object)
        if pd.api.types.is_numeric_dtype(v.dtype):
            return np.full(len(v), "n", dtype=object)
        codici, unici = pd.factorize(v)
        u = pd.Series(np.asarray(unici, dtype=object), dtype=object)
        cl = np.array([_classe_oggetto(x) if not isinstance(x, str) else "s" for x in u.tolist()], dtype=object)
        testi = np.flatnonzero(cl == "s")
        if len(testi):
            tt = pd.Series([str(x).strip() for x in u.iloc[testi].tolist()], dtype="string")
            cl[testi] = _classi_testo(tt)
        return cl[codici]

    def quota_classe(self, *classi: str) -> float:
        return float(np.isin(self.classi, list(classi)).mean()) if self.n else 0.0

    @cached_property
    def quota_oggetti_numerici(self) -> float:
        """Quota di valori che nel file sono numeri (non testi)."""
        v = self.valori
        if v.empty or isinstance(v.dtype, pd.StringDtype):
            return 0.0
        if pd.api.types.is_numeric_dtype(v.dtype) and not pd.api.types.is_bool_dtype(v.dtype):
            return 1.0
        return float(np.mean([isinstance(x, (int, float, np.integer, np.floating, Decimal))
                              and not isinstance(x, (bool, np.bool_)) for x in v.tolist()]))

    @cached_property
    def tipo(self) -> str:
        """vuoto, data_ora, data, ora, numero oppure testo (tipo prevalente dei valori)."""
        from .parsing import parse_datetime, parse_ora

        if self.n == 0:
            return "vuoto"
        d, dt_, t, n = (self.quota_classe(c) for c in ("d", "dt", "t", "n"))
        if d + dt_ >= 0.9:
            if parse_datetime(self.valori).notna().mean() >= 0.9:
                return "data_ora" if dt_ / (d + dt_) >= 0.05 else "data"
            return "testo"
        if t >= 0.9:
            return "ora" if parse_ora(self.valori).notna().mean() >= 0.9 else "testo"
        if n >= 0.95:
            return "numero"
        return "testo"

    @cached_property
    def numeri(self) -> np.ndarray:
        from .parsing import parse_numero

        return parse_numero(self.valori).to_numpy(dtype="float64", na_value=np.nan)

    def quota_testo(self, regex: str) -> float:
        if self.n == 0:
            return 0.0
        return float(self.testo.str.fullmatch(regex).fillna(False).mean())

    def sistema(self, nome: str) -> tuple[str | None, float]:
        """(variante, quota di valori riconosciuti) per un sistema di codifica."""
        if nome not in self._sistemi:
            from .codes import rileva_variante

            self._sistemi[nome] = rileva_variante(nome, self.valori) if self.n else (None, 0.0)
        return self._sistemi[nome]

    @cached_property
    def quota_icd9(self) -> float:
        from .codes import icd9_valido

        return float(icd9_valido(self.valori).mean()) if self.n else 0.0

    @cached_property
    def quota_comune(self) -> float:
        """Quota di valori che sono codici ISTAT di comuni (anche storici, 999 = estero) o nomi di comuni."""
        if self.n == 0:
            return 0.0
        codici, nomi = _riferimenti_comuni()
        t = self.testo
        cifre = t.str.fullmatch(r"\d{4,6}").fillna(False).to_numpy(dtype=bool)
        z = t.str.zfill(6)
        ok_cod = cifre & (z.isin(codici).fillna(False).to_numpy(dtype=bool)
                          | z.str.startswith("999").fillna(False).to_numpy(dtype=bool))
        lettere = t.str.contains(r"[A-Za-zÀ-ÿ]{2}", regex=True).fillna(False).to_numpy(dtype=bool)
        ok_nome = np.zeros(len(t), dtype=bool)
        if lettere.any():
            ok_nome[lettere] = _chiave_nome(t[lettere]).isin(nomi).fillna(False).to_numpy(dtype=bool)
        return float((ok_cod | ok_nome).mean())

    @cached_property
    def forma_comune(self) -> float:
        """Quota di valori con la forma di un comune: 4-6 cifre (anche 999xxx) oppure un nome."""
        if self.n == 0:
            return 0.0
        t = self.testo
        return float((t.str.fullmatch(r"\d{4,6}|999\w{3}") | t.str.contains(r"[A-Za-zÀ-ÿ]{2}", regex=True))
                     .fillna(False).mean())


def _chiave_nome(s: pd.Series) -> pd.Series:
    """Nome di comune come chiave di confronto: maiuscole, senza accenti, solo lettere e cifre."""
    t = s.astype("string").str.normalize("NFKD").str.replace("[\u0300-\u036f]", "", regex=True)
    return t.str.upper().str.replace(r"[^A-Z0-9]", "", regex=True)


@lru_cache(maxsize=1)
def _riferimenti_comuni() -> tuple[frozenset[str], frozenset[str]]:
    """(codici ISTAT attuali e storici, nomi normalizzati) dai dati di riferimento del pacchetto."""
    from . import riferimenti

    c = riferimenti.comuni()
    codici = set(c["cod_istat"].dropna().astype(str))
    try:
        st = riferimenti.codici_storici()
        codici |= set(st["cod_istat_storico"].dropna().astype(str))
    except (FileNotFoundError, KeyError):
        pass
    nomi = pd.concat([c["comune"], c["comune_alt"].str.split("/").explode()], ignore_index=True).dropna()
    return frozenset(codici), frozenset(_chiave_nome(nomi.str.strip()).dropna())


# --------------------------------------------------------------------------------------------
# Coerenza tra campo e valori
# --------------------------------------------------------------------------------------------

def _coerenza(campo: str, p: _Profilo) -> float | None:
    """Quota (0-1) di valori compatibili con il campo; None se non si può dire (colonna vuota, identificativi)."""
    from .schema import CAMPI_PER_NOME, DATE, DATETIME, FLOAT, INT, TIME

    if p.n == 0:
        return None
    c = CAMPI_PER_NOME[campo]
    if campo in ("diagnosi_principale", "diagnosi_secondaria"):
        return p.quota_icd9
    if campo == "comune_residenza":
        return p.forma_comune
    if c.sistema_codifica:
        return p.sistema(c.sistema_codifica)[1]
    if c.tipo in (DATETIME, DATE):
        seriali = 0.0
        if p.quota_classe("n") > 0:                    # numeri seriali di Excel (1954-2119)
            x = p.numeri
            seriali = float(np.mean(np.isfinite(x) & (x >= 20000) & (x <= 80000)))
        return max(p.quota_classe("d", "dt"), seriali)
    if c.tipo == TIME:
        frazioni = 0.0
        if p.quota_classe("n") > 0:
            x = p.numeri
            frazioni = float(np.mean(np.isfinite(x) & (x >= 0) & ((x < 1) | ((x == np.floor(x)) & (x <= 2359)))))
        return max(p.quota_classe("t", "dt"), frazioni)
    if c.tipo in (INT, FLOAT):
        return float(np.isfinite(p.numeri).mean())
    return None


# --------------------------------------------------------------------------------------------
# Stato della proposta
# --------------------------------------------------------------------------------------------

class _Stato:
    def __init__(self, df: pd.DataFrame, campione: int):
        n = len(df)
        k = max(1, int(campione))
        if n > k:                                    # righe distribuite su tutto il file
            idx = np.unique(np.linspace(0, n - 1, num=k).round().astype(np.int64))
            camp = df.iloc[idx]
        else:
            camp = df
        self.df = df
        self.nomi = [str(c) for c in df.columns]
        self.campione = camp
        self.scelte: dict[str, _Scelta] = {}
        self.occupate: set[int] = set()
        self._profili: dict[int, _Profilo] = {}
        self.giorno_prima: bool | None = None

    def profilo(self, pos: int) -> _Profilo:
        if pos not in self._profili:
            self._profili[pos] = _Profilo(self.nomi[pos], pos, self.campione.iloc[:, pos], self.df.iloc[:, pos])
        return self._profili[pos]

    def libere(self) -> list[int]:
        visti: set[str] = set()
        out = []
        for pos, nome in enumerate(self.nomi):
            if nome in visti:
                continue                              # intestazioni doppie: vale la prima
            visti.add(nome)
            if pos not in self.occupate:
                out.append(pos)
        return out

    def libero(self, campo: str) -> bool:
        return campo not in self.scelte

    def assegna(self, campo: str, pos: int, fiducia: float, motivo: str) -> bool:
        if campo in self.scelte or pos in self.occupate:
            return False
        self.scelte[campo] = _Scelta(pos, round(float(min(max(fiducia, 0.0), 1.0)), 2), motivo)
        self.occupate.add(pos)
        return True

    def togli(self, campo: str) -> _Scelta | None:
        s = self.scelte.pop(campo, None)
        if s is not None:
            self.occupate.discard(s.posizione)
        return s

    def sposta(self, da: str, a: str, nota: str) -> None:
        if da in self.scelte and a not in self.scelte:
            s = self.togli(da)
            self.assegna(a, s.posizione, s.fiducia, f"{s.motivo} {nota}")


def _assegna_avidamente(stato: _Stato, candidati: list[tuple[float, int, str, str]]) -> None:
    """Assegna i candidati (fiducia, posizione, campo, motivo) dal più sicuro al meno sicuro."""
    for fiducia, pos, campo, motivo in sorted(candidati, key=lambda c: (-c[0], c[1])):
        stato.assegna(campo, pos, fiducia, motivo)


# --------------------------------------------------------------------------------------------
# Passo 1 e 2: nomi
# --------------------------------------------------------------------------------------------

def _per_alias(stato: _Stato) -> None:
    esatto, compatto, priorita, _ = _indici()
    candidati: list[tuple[int, int, float, str, str]] = []
    for pos in stato.libere():
        n1, n2, k = _forme(stato.nomi[pos])
        campo = esatto.get(n1) or esatto.get(n2)
        if campo:
            chiave = n1 if esatto.get(n1) == campo else n2
            candidati.append((priorita.get(f"{campo}|{chiave}", 99), pos, 1.0, campo, "alias esatto"))
        elif k and k in compatto:
            campo = compatto[k]
            candidati.append((priorita.get(f"{campo}|{k}", 99), pos, 0.95, campo, "alias esatto (senza separatori)"))
    for _, pos, fiducia, campo, motivo in sorted(candidati, key=lambda c: (-c[2], c[0], c[1])):
        stato.assegna(campo, pos, fiducia, motivo)


def _per_somiglianza(stato: _Stato) -> None:
    _, _, _, elenco = _indici()
    candidati: list[tuple[float, int, str, str]] = []
    sm = difflib.SequenceMatcher(autojunk=False)
    smk = difflib.SequenceMatcher(autojunk=False)
    for pos in stato.libere():
        _, n2, k = _forme(stato.nomi[pos])
        if len(k) < 4:
            continue
        sm.set_seq2(n2)
        smk.set_seq2(k)
        migliori: dict[str, float] = {}
        for campo, alias, alias_k in elenco:
            if not stato.libero(campo):
                continue
            r = 0.0
            for m, a in ((sm, alias), (smk, alias_k)):
                m.set_seq1(a)
                if m.real_quick_ratio() >= SOGLIA_SIMILE and m.quick_ratio() >= SOGLIA_SIMILE:
                    r = max(r, m.ratio())
            if r >= SOGLIA_SIMILE and r > migliori.get(campo, 0.0):
                migliori[campo] = r
        for campo, r in migliori.items():
            fiducia = 0.7 + 0.2 * (r - SOGLIA_SIMILE) / (1.0 - SOGLIA_SIMILE)
            candidati.append((min(fiducia, 0.9), pos, campo, f"nome simile a un alias ({r:.0%})"))
    _assegna_avidamente(stato, candidati)


def _per_parole_chiave(stato: _Stato) -> None:
    """Parola chiave nel nome e valori compatibili (campi non temporali)."""
    candidati: list[tuple[float, int, str, str]] = []
    for pos in stato.libere():
        p = stato.profilo(pos)
        for ordine, (campo, lunghe, brevi) in enumerate(_PAROLE_CAMPI):
            if not stato.libero(campo) or not _ha_parola(p.forme, lunghe, brevi):
                continue
            coerenza = _coerenza(campo, p)
            if campo == "id_paziente":
                coerenza = float(p.tipo in ("testo", "numero") and p.distinti >= 0.2 * p.n) if p.n else None
            elif campo == "codice_struttura":
                coerenza = float(p.tipo in ("testo", "numero") and p.distinti <= 50) if p.n else None
            if coerenza is not None and coerenza >= 0.8:
                candidati.append((0.75 - 0.001 * ordine, pos, campo, "parola chiave nel nome e valori compatibili"))
                break
    _assegna_avidamente(stato, candidati)


def _controlla_valori(stato: _Stato) -> None:
    """Abbassa la fiducia dei campi trovati per nome quando i valori non sono compatibili."""
    for campo, s in stato.scelte.items():
        coerenza = _coerenza(campo, stato.profilo(s.posizione))
        if coerenza is not None and coerenza < 0.5 and s.fiducia > 0.55:
            s.fiducia = 0.55
            s.motivo = f"{s.motivo}, ma solo il {coerenza:.0%} dei valori è compatibile"


# --------------------------------------------------------------------------------------------
# Tempi: date, ore e date-ora
# --------------------------------------------------------------------------------------------

def _evidenza_giorno(t: pd.Series) -> tuple[int, int, int]:
    """(testi gg/mm o mm/gg, prove del giorno prima, prove del mese prima)."""
    e = t.str.extract(r"^(\d{1,2})[-/.](\d{1,2})[-/.]\d{2,4}")
    a = pd.to_numeric(e[0], errors="coerce")
    b = pd.to_numeric(e[1], errors="coerce")
    return int(a.notna().sum()), int((a > 12).sum()), int((b > 12).sum())


def _rileva_giorno_prima(profili: list[_Profilo]) -> bool | None:
    totale = giorno = mese = 0
    for p in profili:
        if p.n and p.quota_classe("d", "dt") > 0:
            testi = p.testo[np.isin(p.classi, ["d", "dt"])]
            n, g, m = _evidenza_giorno(testi)
            totale, giorno, mese = totale + n, giorno + g, mese + m
    if totale == 0:
        return None
    if mese > giorno:
        return False
    return True


@dataclass
class _Evento:
    gruppo: str | None
    colonne: tuple[int, ...]        # (data_ora,) | (data, ora) | (data,)
    tipo: str                       # data_ora | coppia | data
    valori: np.ndarray              # datetime64[us] sulle righe del campione


def _valori_evento(stato: _Stato, tipo: str, colonne: tuple[int, ...]) -> np.ndarray:
    from .parsing import combina_data_ora, parse_data, parse_datetime

    gp = stato.giorno_prima
    s = [stato.profilo(c).serie for c in colonne]
    if tipo == "data_ora":
        v = parse_datetime(s[0], gp)
    elif tipo == "coppia":
        v = combina_data_ora(s[0], s[1], gp)
    else:
        v = parse_data(s[0], gp)
    return v.to_numpy(dtype="datetime64[us]")


def _prima(a: np.ndarray, b: np.ndarray) -> float | None:
    ok = ~np.isnat(a) & ~np.isnat(b)
    if not ok.any():
        return None
    return float((a[ok] <= b[ok]).mean())


def _ordina_eventi(eventi: list[_Evento]) -> list[_Evento]:
    """Dal più precoce al più tardivo (quota di righe in cui viene prima degli altri)."""
    def punteggio(e: _Evento) -> float:
        q = [_prima(e.valori, f.valori) for f in eventi if f is not e]
        q = [x for x in q if x is not None]
        return float(np.mean(q)) if q else 0.5

    return sorted(eventi, key=lambda e: (-punteggio(e), e.colonne[0]))


def _scarto_mediano_min(a: np.ndarray, b: np.ndarray) -> float | None:
    ok = ~np.isnat(a) & ~np.isnat(b)
    if not ok.any():
        return None
    return float(np.median((b[ok] - a[ok]).astype("timedelta64[s]").astype("float64")) / 60.0)


def _campi_gruppo(gruppo: str) -> tuple[str, str, str]:
    from .schema import GRUPPI_TEMPO

    return GRUPPI_TEMPO[gruppo]


def _gruppo_soddisfatto(stato: _Stato, gruppo: str) -> bool:
    return any(not stato.libero(c) for c in _campi_gruppo(gruppo))


def _assegna_evento(stato: _Stato, e: _Evento, gruppo: str, fiducia: float, motivo: str) -> None:
    dt_, data, ora = _campi_gruppo(gruppo)
    if e.tipo == "data_ora":
        stato.assegna(dt_, e.colonne[0], fiducia, motivo)
    elif e.tipo == "coppia":
        stato.assegna(data, e.colonne[0], fiducia, motivo)
        stato.assegna(ora, e.colonne[1], fiducia, motivo)
    else:
        stato.assegna(data, e.colonne[0], fiducia, motivo)


def _correggi_data_ora(stato: _Stato) -> None:
    """Data con anche l'ora -> data_ora; data_ora con sola data e ora separata -> data."""
    for gruppo in GRUPPI_ORDINE:
        dt_, data, ora = _campi_gruppo(gruppo)
        if data in stato.scelte and ora not in stato.scelte and dt_ not in stato.scelte:
            if stato.profilo(stato.scelte[data].posizione).tipo == "data_ora":
                stato.sposta(data, dt_, "(la colonna contiene anche l'ora)")
        if dt_ in stato.scelte and data not in stato.scelte:
            if stato.profilo(stato.scelte[dt_].posizione).tipo == "data":
                stato.sposta(dt_, data, "(la colonna contiene solo la data)")


def _tempi_per_valori(stato: _Stato) -> None:
    """Date, ore e date-ora non ancora mappate: per parola chiave nel nome, poi per ordine nel tempo."""
    from .schema import CAMPI_PER_NOME

    libere = [p for p in (stato.profilo(i) for i in stato.libere()) if p.tipo in ("data", "data_ora", "ora")]
    if not libere:
        return
    # data di nascita: date sparse su molti anni
    for p in [p for p in libere if p.tipo == "data"]:
        anni = pd.Series(_valori_evento(stato, "data", (p.posizione,))).dt.year.dropna()
        if len(anni) and anni.max() - anni.min() >= 10 and stato.libero("data_nascita"):
            nome_ok = _ha_parola(p.forme, ("nascita", "birth"), ("dob",))
            stato.assegna("data_nascita", p.posizione, 0.75 if nome_ok else 0.6,
                          "date sparse su molti anni (data di nascita)")
            libere.remove(p)
    # parola chiave nel nome
    campo_per_tipo = {"data_ora": 0, "data": 1, "ora": 2}
    for p in list(libere):
        gruppo = _gruppo_da_nome(p.forme)
        if gruppo is None:
            continue
        campo = _campi_gruppo(gruppo)[campo_per_tipo[p.tipo]]
        if stato.libero(campo) and stato.assegna(campo, p.posizione, FIDUCIA_MAX_VALORI,
                                                 "parola chiave nel nome e valori di " + CAMPI_PER_NOME[campo].tipo):
            libere.remove(p)
    # data mappata senza ora: l'ora libera più vicina
    for gruppo in GRUPPI_ORDINE:
        dt_, data, ora = _campi_gruppo(gruppo)
        if data in stato.scelte and stato.libero(ora) and stato.libero(dt_):
            pos_data = stato.scelte[data].posizione
            ore = [p for p in libere if p.tipo == "ora" and abs(p.posizione - pos_data) <= 2]
            if ore:
                p = min(ore, key=lambda q: (abs(q.posizione - pos_data), q.posizione < pos_data))
                stato.assegna(ora, p.posizione, 0.55, "ora vicina alla colonna della data")
                libere.remove(p)
    # eventi già mappati (ancore) ed eventi nuovi
    ancore: list[_Evento] = []
    for gruppo in GRUPPI_ORDINE:
        dt_, data, ora = _campi_gruppo(gruppo)
        if dt_ in stato.scelte:
            cols, tipo = (stato.scelte[dt_].posizione,), "data_ora"
        elif data in stato.scelte and ora in stato.scelte:
            cols, tipo = (stato.scelte[data].posizione, stato.scelte[ora].posizione), "coppia"
        elif data in stato.scelte:
            cols, tipo = (stato.scelte[data].posizione,), "data"
        else:
            continue
        ancore.append(_Evento(gruppo, cols, tipo, _valori_evento(stato, tipo, cols)))
    nuovi: list[_Evento] = []
    ore = [p for p in libere if p.tipo == "ora"]
    for p in sorted([p for p in libere if p.tipo in ("data", "data_ora")], key=lambda q: q.posizione):
        if p.tipo == "data_ora":
            nuovi.append(_Evento(None, (p.posizione,), "data_ora", _valori_evento(stato, "data_ora", (p.posizione,))))
            continue
        vicine = [q for q in ore if 0 < abs(q.posizione - p.posizione) <= 2]
        if vicine:
            q = min(vicine, key=lambda r: (abs(r.posizione - p.posizione), r.posizione < p.posizione))
            ore.remove(q)
            cols = (p.posizione, q.posizione)
            nuovi.append(_Evento(None, cols, "coppia", _valori_evento(stato, "coppia", cols)))
        else:
            nuovi.append(_Evento(None, (p.posizione,), "data", _valori_evento(stato, "data", (p.posizione,))))
    mancanti = [g for g in GRUPPI_ORDINE if not _gruppo_soddisfatto(stato, g)]
    if not nuovi or not mancanti:
        return
    ordinati = _ordina_eventi(ancore + nuovi)
    nuovi_ordinati = [e for e in ordinati if e.gruppo is None]
    arrivo = next((e for e in ancore if e.gruppo == "arrivo"), None)

    def coerente(e: _Evento) -> bool:
        altri = [f for f in ancore + nuovi if f is not e]
        return all((_prima(e.valori, f.valori) or 0.0) >= 0.9 or (_prima(f.valori, e.valori) or 0.0) >= 0.9
                   for f in altri)

    restanti = list(nuovi_ordinati)
    if "arrivo" in mancanti and restanti:
        e = restanti[0]
        if all((_prima(e.valori, a.valori) or 0.5) >= 0.5 for a in ancore):
            restanti.pop(0)
            _assegna_evento(stato, e, "arrivo", 0.6 if coerente(e) else 0.5, "valori di data e ora: i più precoci")
            arrivo = e
    altri_gruppi = [g for g in ("presa_carico", "dimissione") if g in mancanti]
    if not restanti or not altri_gruppi:
        return
    if len(restanti) >= len(altri_gruppi):
        scelti = [restanti[0], restanti[-1]] if len(altri_gruppi) == 2 else None
        if scelti is None:
            # un solo gruppo da riempire: presa in carico = il primo dopo l'arrivo, dimissione = l'ultimo
            scelti = [restanti[0] if altri_gruppi[0] == "presa_carico" else restanti[-1]]
        for e, gruppo in zip(scelti, altri_gruppi, strict=True):
            _assegna_evento(stato, e, gruppo, 0.55 if coerente(e) else 0.45,
                            "valori di data e ora: ordine nel tempo")
        return
    # meno eventi che gruppi: decide lo scarto mediano dall'arrivo
    e = restanti[0]
    scarto = _scarto_mediano_min(arrivo.valori, e.valori) if arrivo is not None else None
    gruppo = "presa_carico" if scarto is not None and scarto < 90 else "dimissione"
    _assegna_evento(stato, e, gruppo, 0.45, "valori di data e ora: scarto dall'arrivo")


# --------------------------------------------------------------------------------------------
# Passo 3: altri campi dai valori
# --------------------------------------------------------------------------------------------

def _quote(t: pd.Series) -> dict[str, float]:
    """Quote dei valori (codici numerici senza zeri iniziali)."""
    d = t.str.replace(r"^0+(\d)", r"\1", regex=True)
    return {str(k): float(v) for k, v in d.value_counts(normalize=True).items()}


def _candidati_valori(stato: _Stato, p: _Profilo) -> list[tuple[float, int, str, str]]:
    out: list[tuple[float, int, str, str]] = []
    if p.n == 0 or p.tipo in ("data", "data_ora", "ora", "vuoto"):
        return out
    pos = p.posizione
    t = p.testo
    numeri_veri = p.quota_oggetti_numerici >= 0.5
    zeri = p.quota_testo(r"0\d+")

    def aggiungi(fiducia: float, campo: str, motivo: str) -> None:
        out.append((min(fiducia, FIDUCIA_MAX_VALORI), pos, campo, motivo))

    # ICD-9-CM
    if not numeri_veri and p.distinti >= min(5, p.n):
        tu = t.str.upper()
        forma = float(tu.str.fullmatch(_RE_ICD9_FORMA).fillna(False).mean())
        lettere = float(tu.str.match(r"[VE]\d").fillna(False).mean())
        punto = float(tu.str.fullmatch(r"\d{3}\.\d{1,2}").fillna(False).mean())
        anni = p.quota_testo(r"(?:18|19|20)\d{2}")
        if forma >= 0.9 and (lettere > 0 or punto >= 0.3 or zeri > 0) and anni < 0.9:
            base = 0.75 if lettere > 0 else 0.65
            out.append((base - 0.1 * p.quota_vuoti, pos, "diagnosi_principale", "valori nel formato ICD-9-CM"))
            out.append((base - 0.1 - 0.1 * (1 - p.quota_vuoti), pos, "diagnosi_secondaria",
                        "valori nel formato ICD-9-CM"))
    # comune di residenza
    if p.distinti >= min(20, max(3, p.n // 4)) and p.forma_comune >= 0.8:
        q = p.quota_comune
        if q >= 0.8:
            aggiungi(0.75 if q >= 0.95 else 0.65, "comune_residenza",
                     f"il {q:.0%} dei valori è un comune italiano (codice ISTAT o nome)")
    # triage a lettere, sesso
    var_t, q_t = p.sistema("triage")
    lettere_sole = p.quota_testo(r"[A-Za-zÀ-ÿ]+")
    if var_t in ("colori_4", "lettere_5") and q_t >= 0.9 and lettere_sole >= 0.9 and p.distinti >= 2:
        out.append((0.75, pos, "triage_ingresso", f"codici di triage a colori ({var_t})"))
        out.append((0.7, pos, "triage_uscita", f"codici di triage a colori ({var_t})"))
    var_s, q_s = p.sistema("sesso")
    quote = _quote(t)
    if var_s == "lettere" and q_s >= 0.9 and p.distinti >= 2:
        from .codes import normalizza_codice

        sessi = set(normalizza_codice("sesso", p.valori).dropna())
        if {"M", "F"} <= sessi:
            aggiungi(0.75, "sesso", "valori M/F")
    if (p.quota_testo(r"\d") >= 0.95 and set(quote) <= {"0", "1", "2", "9"}
            and quote.get("1", 0) >= 0.2 and quote.get("2", 0) >= 0.2):
        aggiungi(0.55, "sesso", "valori 1/2 in proporzioni simili")
    # codici numerici a una cifra (esito, arrivo, invio, regime, triage 1-5)
    if p.quota_testo(r"\d{1,2}") >= 0.95 and p.distinti <= 12 and quote:
        moda = max(quote, key=quote.get)

        def nel_sistema(sistema: str) -> bool:
            return set(quote) <= _codici_sistema(sistema)

        if (nel_sistema("triage") and set(quote) <= set("12345") and len(quote) >= 3
                and moda in ("3", "4") and quote.get("1", 0) < 0.05):
            aggiungi(0.5, "triage_ingresso", "valori 1-5 come i livelli di triage")
            aggiungi(0.45, "triage_uscita", "valori 1-5 come i livelli di triage")
        if nel_sistema("esito") and moda == "1" and quote["1"] >= 0.5 and quote.get("2", 0) >= 0.05:
            aggiungi(0.5, "esito", "valori come i codici di esito (1 domicilio, 2 ricovero, ...)")
        if nel_sistema("modalita_arrivo") and moda == "3" and quote.get("1", 0) >= 0.05:
            aggiungi(0.5, "modalita_arrivo", "valori come i codici di arrivo (3 mezzi propri, 1 ambulanza, ...)")
        if nel_sistema("responsabile_invio") and moda == "6":
            aggiungi(0.5, "responsabile_invio", "valori come i codici di invio (6 decisione propria, ...)")
        if (nel_sistema("regime_erogazione") and set(quote) <= {"1", "2", "3", "9"} and quote.get("1", 0) >= 0.85
                and quote.get("2", 0) < 0.05):
            aggiungi(0.45, "regime_erogazione", "valori come i codici di regime di erogazione")
    # codici a due cifre: problema principale e reparto
    if p.quota_testo(r"\d{2}") >= 0.9 and p.distinti >= min(4, p.n):
        _, q_pp = p.sistema("problema_principale")
        _, q_rep = p.sistema("reparto")
        if q_pp >= 0.9 and zeri > 0:
            aggiungi(0.6 if p.quota_vuoti < 0.5 else 0.45, "problema_principale",
                     "codici a due cifre come il problema principale")
        if q_rep >= 0.9:
            aggiungi(0.55 if p.quota_vuoti >= 0.5 else 0.4, "reparto_ricovero",
                     "codici a due cifre come le discipline di ricovero")
    # cittadinanza
    if p.quota_testo(r"\d{3}") >= 0.9:
        _, q_c = p.sistema("cittadinanza")
        if q_c >= 0.9 and quote.get("100", 0) >= 0.3:
            aggiungi(0.65, "cittadinanza", "codici ISTAT degli Stati (100 = Italia)")
    # ticket in centesimi a 7 cifre
    if p.quota_testo(r"\d{7}") >= 0.9 and zeri >= 0.5:
        aggiungi(0.7, "ticket", "importi a 7 cifre con zeri iniziali (centesimi)")
    # numeri: anno di nascita, età, prestazioni, valore
    if p.tipo == "numero" and zeri <= 0.05:
        x = p.numeri[np.isfinite(p.numeri)]
        if len(x):
            intero = x == np.floor(x)
            anno_max = _dt.date.today().year + 1
            if (np.mean(intero & (x >= 1880) & (x <= anno_max)) >= 0.95 and p.distinti >= min(3, p.n)):
                aggiungi(0.7, "anno_nascita", "numeri interi come anni di nascita")
            elif (np.mean(intero & (x >= 0) & (x <= 120)) >= 0.98 and 10 <= np.median(x) <= 80
                  and p.distinti >= min(5, p.n)):
                aggiungi(0.55, "eta", "numeri interi da 0 a 120 come età")
            elif np.all(intero) and x.min() >= 0 and x.max() <= 1000 and np.median(x) <= 15 and p.distinti >= 3:
                aggiungi(0.4, "n_prestazioni", "piccoli numeri interi come conteggi di prestazioni")
            if np.mean(~intero) >= 0.2 and x.min() >= 0:
                aggiungi(0.5, "valore_prestazioni", "importi con decimali")
    # identificativi
    lunghi = p.quota_testo(r"\w{4,}")
    misti = float((t.str.contains(r"[A-Za-z]", regex=True) & t.str.contains(r"\d", regex=True)
                   & t.str.fullmatch(r"\w+")).fillna(False).mean())
    if (p.n >= 2 and p.distinti / p.n >= 0.5 and lunghi >= 0.9
            and (misti >= 0.8 or (p.quota_testo(r"\d{6,}") >= 0.9 and not numeri_veri))):
        doppi = bool(p.completa.duplicated().any())
        if doppi:
            aggiungi(0.5, "id_paziente", "identificativi che si ripetono (pazienti)")
        else:
            aggiungi(0.45, "id_accesso", "identificativi tutti diversi (accessi)")
    # struttura: pochi codici distinti
    if (p.distinti <= max(1, min(50, p.n // 3)) and p.quota_testo(r"[A-Za-z0-9_\-]{3,}") >= 0.9
            and not numeri_veri):
        aggiungi(0.4, "codice_struttura", "pochi codici distinti (strutture)")
    return out


@lru_cache(maxsize=32)
def _codici_sistema(sistema: str) -> frozenset[str]:
    """Tutti i codici di un sistema (tutte le varianti)."""
    from .codes import elenco_varianti, tabella_codifica

    codici: set[str] = set()
    for v in elenco_varianti(sistema):
        codici |= set(tabella_codifica(sistema, v)["codice"].dropna())
    return frozenset(codici)


def _per_valori(stato: _Stato) -> None:
    candidati: list[tuple[float, int, str, str]] = []
    for pos in stato.libere():
        candidati += [c for c in _candidati_valori(stato, stato.profilo(pos)) if stato.libero(c[2])]
    _assegna_avidamente(stato, candidati)


# --------------------------------------------------------------------------------------------
# Varianti e opzioni
# --------------------------------------------------------------------------------------------

def _varianti(stato: _Stato) -> dict[str, str]:
    from .schema import CAMPI

    out: dict[str, str] = {}
    for c in CAMPI:
        if c.sistema_codifica and c.nome in stato.scelte:
            variante, quota = stato.profilo(stato.scelte[c.nome].posizione).sistema(c.sistema_codifica)
            if variante is not None and quota > 0:
                out[c.nome] = variante
    return out


def _decimale(stato: _Stato) -> str | None:
    from .schema import CAMPI_PER_NOME, FLOAT

    virgola = punto = 0
    for campo, s in stato.scelte.items():
        if CAMPI_PER_NOME[campo].tipo != FLOAT:
            continue
        p = stato.profilo(s.posizione)
        if p.n == 0 or p.quota_oggetti_numerici >= 0.5:
            continue
        t = p.testo.str.replace(r"[\s€]", "", regex=True)
        virgola += int(t.str.fullmatch(r"[+-]?\d+,\d{1,2}|[+-]?\d+,\d{4,}|[+-]?\d{1,3}(?:\.\d{3})+,\d+").sum())
        punto += int(t.str.fullmatch(r"[+-]?\d+\.\d{1,2}|[+-]?\d+\.\d{4,}|[+-]?\d{1,3}(?:,\d{3})+\.\d+").sum())
    if virgola > punto:
        return ","
    if punto > virgola:
        return "."
    return None


def _opzioni(stato: _Stato) -> dict:
    opzioni: dict[str, Any] = {}
    if stato.giorno_prima is not None:
        opzioni[OPZIONE_GIORNO_PRIMA] = stato.giorno_prima
    if "ticket" in stato.scelte:
        p = stato.profilo(stato.scelte["ticket"].posizione)
        if p.n:
            opzioni[OPZIONE_TICKET_CENTESIMI] = bool(p.quota_oggetti_numerici < 0.5 and p.quota_testo(r"\d{7}") >= 0.9)
    decimale = _decimale(stato)
    if decimale is not None:
        opzioni[OPZIONE_DECIMALE] = decimale
    return opzioni


# --------------------------------------------------------------------------------------------
# Suggerimenti
# --------------------------------------------------------------------------------------------

def _motivo_assente(stato: _Stato, campo: str) -> str:
    from .schema import GRUPPI_TEMPO, GRUPPO_ETA

    for gruppo, (dt_, data, ora) in GRUPPI_TEMPO.items():
        nome = gruppo.replace("_", " ")
        if campo == dt_ and data in stato.scelte:
            return f"non serve: {nome} in colonne separate di data e ora"
        if campo in (data, ora) and dt_ in stato.scelte:
            return f"non serve: {nome} in una sola colonna di data e ora"
        if campo == ora and data in stato.scelte:
            return f"nessuna colonna dell'ora: per {nome} si userà solo la data"
    if campo in GRUPPO_ETA:
        trovati = [c for c in GRUPPO_ETA if c in stato.scelte]
        if trovati:
            return f"non serve: l'età si ricava da {trovati[0].replace('_', ' ')}"
    return "nessuna colonna riconosciuta"


def _suggerimenti(stato: _Stato) -> list[Suggerimento]:
    from .schema import CAMPI

    out = []
    for c in CAMPI:
        s = stato.scelte.get(c.nome)
        if s is None:
            out.append(Suggerimento(c.nome, None, 0.0, _motivo_assente(stato, c.nome)))
        else:
            motivo = s.motivo if s.fiducia >= SOGLIA_CONFERMA else f"{s.motivo} (da confermare)"
            out.append(Suggerimento(c.nome, stato.nomi[s.posizione], s.fiducia, motivo))
    return out


# --------------------------------------------------------------------------------------------
# Funzioni pubbliche
# --------------------------------------------------------------------------------------------

def proponi_mappatura(df: pd.DataFrame, campione: int = 5000) -> tuple[Mappatura, list[Suggerimento]]:
    """Propone la mappatura colonne -> campi canonici. Vedi docs/sviluppo/architettura.md §3.4.

    - `campione`: righe esaminate (distribuite su tutto il file) per analizzare i valori.

    Restituisce la `Mappatura` (colonne, varianti di codifica, opzioni di lettura) e un `Suggerimento`
    per ogni campo di `schema.CAMPI`, nello stesso ordine: colonna (o None), fiducia 0-1 e motivo.
    I campi con fiducia sotto `SOGLIA_CONFERMA` sono proposti ma da confermare.
    """
    from .schema import CAMPI

    stato = _Stato(df, campione)
    _per_alias(stato)
    _per_somiglianza(stato)
    _per_parole_chiave(stato)
    _controlla_valori(stato)
    stato.giorno_prima = _rileva_giorno_prima(
        [stato.profilo(i) for i in range(len(stato.nomi)) if stato.profilo(i).tipo in ("data", "data_ora")])
    _correggi_data_ora(stato)
    _tempi_per_valori(stato)
    _per_valori(stato)
    _correggi_data_ora(stato)
    colonne = {c.nome: stato.nomi[stato.scelte[c.nome].posizione] for c in CAMPI if c.nome in stato.scelte}
    mappatura = Mappatura(colonne=colonne, varianti=_varianti(stato), opzioni=_opzioni(stato))
    return mappatura, _suggerimenti(stato)


def campi_da_confermare(suggerimenti: list[Suggerimento], soglia: float = SOGLIA_CONFERMA) -> list[str]:
    """Campi proposti con una colonna ma con fiducia sotto la soglia."""
    return [s.campo for s in suggerimenti if s.colonna and s.fiducia < soglia]


def colonne_non_mappate(df: pd.DataFrame, mappatura: Mappatura) -> list[str]:
    """Colonne del file che non sono collegate a nessun campo (nell'ordine del file)."""
    usate = {str(c) for c in mappatura.colonne.values() if c}
    return [str(c) for c in df.columns if str(c) not in usate]


def _chiave_testo(x: Any) -> str:
    s = unicodedata.normalize("NFKD", str(x)).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]+", " ", s).strip()


def _proposte_codici(sistema: str, variante: str | None, valori: list[str]) -> list[str | None]:
    """Codice più simile (per etichetta, descrizione o codice) a ogni valore non riconosciuto."""
    from .codes import elenco_varianti, tabella_codifica

    varianti = [variante] if variante else []
    varianti += [v for v in elenco_varianti(sistema) if v not in varianti]
    chiavi: dict[str, str] = {}
    for v in varianti:
        tab = tabella_codifica(sistema, v)
        for col in ("codice", "etichetta", "descrizione"):
            if col in tab.columns:
                for k, cod in zip(tab[col].tolist(), tab["codice"].tolist(), strict=True):
                    if k is not pd.NA and k is not None and cod is not pd.NA:
                        chiavi.setdefault(_chiave_testo(k), str(cod))
    elenco = list(chiavi)
    out: list[str | None] = []
    for x in valori:
        simili = difflib.get_close_matches(_chiave_testo(x), elenco, n=1, cutoff=0.75)
        out.append(chiavi[simili[0]] if simili else None)
    return out


def suggerimenti_valori(df: pd.DataFrame, mappatura: Mappatura, campo: str, massimo: int = 50) -> pd.DataFrame:
    """Valori della colonna di `campo` che la codifica non riconosce, con il numero di accessi.

    Colonne: valore, accessi, quota (sui valori non vuoti), proposta (codice simile oppure vuoto).
    Vale per i campi codificati (triage, esito, sesso, ...), per le diagnosi ICD-9-CM e per il comune
    di residenza. I valori già presenti in `mappatura.valori[campo]` contano come riconosciuti.
    Solo conteggi aggregati: nessuna riga del file.
    """
    from .codes import codice_sconosciuto, icd9_valido
    from .parsing import a_testo
    from .schema import CAMPI_PER_NOME

    vuota = pd.DataFrame({"valore": pd.Series(dtype="string"), "accessi": pd.Series(dtype="int64"),
                          "quota": pd.Series(dtype="float64"), "proposta": pd.Series(dtype="string")})
    if campo not in CAMPI_PER_NOME:
        raise ValueError(f"Campo sconosciuto: {campo!r}")
    c = CAMPI_PER_NOME[campo]
    diagnosi = campo in ("diagnosi_principale", "diagnosi_secondaria")
    if not (c.sistema_codifica or diagnosi or campo == "comune_residenza"):
        raise ValueError(f"Il campo {campo!r} non ha una codifica da controllare.")
    colonna = mappatura.colonna(campo)
    if not colonna or colonna not in df.columns:
        return vuota
    s = df[colonna]
    codici, unici = pd.factorize(s, use_na_sentinel=True)
    if len(unici) == 0:
        return vuota
    conteggi = np.bincount(codici[codici >= 0], minlength=len(unici))
    testo = a_testo(pd.Series(np.asarray(unici, dtype=object), dtype=object))
    tab = pd.DataFrame({"valore": testo.to_numpy(dtype=object), "accessi": conteggi})
    tab = tab[testo.notna().to_numpy(dtype=bool)]
    tab = tab.groupby("valore", sort=False, as_index=False)["accessi"].sum()
    totale = int(tab["accessi"].sum())
    valori = pd.Series(tab["valore"].to_numpy(dtype=object), dtype="string")
    utente = {str(k).strip() for k in (mappatura.valori.get(campo) or {})}
    gia = valori.isin(list(utente)).to_numpy(dtype=bool)
    if diagnosi:
        ignoto = ~icd9_valido(valori).to_numpy(dtype=bool)
    elif campo == "comune_residenza":
        codici_rif, nomi = _riferimenti_comuni()
        cifre = valori.str.fullmatch(r"\d{4,6}").fillna(False).to_numpy(dtype=bool)
        z = valori.str.zfill(6)
        ok = cifre & (z.isin(codici_rif).fillna(False).to_numpy(dtype=bool)
                      | z.str.startswith("999").fillna(False).to_numpy(dtype=bool))
        ok |= _chiave_nome(valori).isin(nomi).fillna(False).to_numpy(dtype=bool)
        ignoto = ~ok
    else:
        ignoto = codice_sconosciuto(c.sistema_codifica, valori).to_numpy(dtype=bool)
    tab = tab[ignoto & ~gia]
    tab = tab.sort_values(["accessi", "valore"], ascending=[False, True], kind="stable").head(int(massimo))
    if tab.empty:
        return vuota
    if c.sistema_codifica:
        proposte = _proposte_codici(c.sistema_codifica, mappatura.varianti.get(campo), tab["valore"].tolist())
    elif diagnosi:
        pulite = pd.Series(tab["valore"].tolist(), dtype="string").str.upper().str.replace(r"[\s,;:_\-]", "",
                                                                                            regex=True)
        proposte = [x if ok else None for x, ok in
                    zip(pulite.tolist(), icd9_valido(pulite).tolist(), strict=True)]
    else:
        proposte = [None] * len(tab)
    return pd.DataFrame({
        "valore": pd.array(tab["valore"].tolist(), dtype="string"),
        "accessi": tab["accessi"].to_numpy(dtype="int64"),
        "quota": tab["accessi"].to_numpy(dtype="float64") / totale if totale else np.nan,
        "proposta": pd.array(proposte, dtype="string"),
    })
