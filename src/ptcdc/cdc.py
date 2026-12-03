"""Domanda potenziale per le Case della Comunità (CdC): motore di regole, imbuto, scenari.

Ogni criterio attivo di un preset produce una colonna `cdc_<id>` (vero, falso, vuoto = non valutabile).
Classe dell'accesso (etichette da `contract.CDC_CLASSI`):

- "Non compatibile" se almeno un criterio è falso;
- altrimenti "Non classificabile" se almeno un criterio è vuoto;
- altrimenti "Compatibile".

`cdc_motivo` è l'etichetta del primo criterio falso (nell'ordine del preset), altrimenti del primo vuoto.
Un criterio il cui campo è vuoto in tutta la tabella viene saltato e annotato in `fact.attrs["cdc"]`.

I preset sono file YAML in `config/cdc/` (vedi `elenco_preset()`); si possono passare anche come dizionario.
Tipi di criterio: `in_insieme`, `non_in_insieme`, `massimo`, `minimo`, `regole_icd9`, `orario`.
Opzioni comuni: `se_mancante` (non_classificabile | vero | falso | ignora), `valori_non_classificabili`,
`attivo`, `etichetta`, `facoltativo`, `nota`.

Le funzioni di rapporto restituiscono solo conteggi aggregati, mai righe di singoli accessi.
"""
from __future__ import annotations

import copy
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from .contract import CDC_CLASSI

COMPATIBILE, NON_CLASSIFICABILE, NON_COMPATIBILE = CDC_CLASSI

TIPI_CRITERIO: tuple[str, ...] = ("in_insieme", "non_in_insieme", "massimo", "minimo", "regole_icd9", "orario")
SE_MANCANTE: tuple[str, ...] = ("non_classificabile", "vero", "falso", "ignora")
SE_NON_VALIDO: tuple[str, ...] = ("non_classificabile", "vero", "falso", "predefinito")

MOTIVO_NESSUN_CRITERIO = "Nessun criterio valutabile"
MOTIVO_SENZA_REGOLA = "Nessuna regola: valore predefinito"
MOTIVO_CODICE_NON_VALIDO = "Codice ICD-9-CM non valido"

GIORNI_NOMI = ("Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica")

_RE_ID = re.compile(r"^[a-z][a-z0-9_]*$")
_RE_ICD9 = r"\d{3,5}|V\d{2,4}|E\d{3,4}"
_ID_RISERVATI = frozenset({"classe", "motivo"})
_CHIAVI_META = frozenset({"valore", "min", "max", "unita", "stato", "fonte", "nota"})
_ESTENSIONI_YAML = (".yaml", ".yml")


# ---------------------------------------------------------------------------------------------------------------
# Parametri
# ---------------------------------------------------------------------------------------------------------------

def _riduci(v: Any) -> Any:
    """Riduce i parametri scritti come {valore: ..., fonte: ...} al solo valore."""
    if isinstance(v, dict):
        if "valore" in v and set(v) <= _CHIAVI_META:
            return _riduci(v["valore"])
        return {k: _riduci(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_riduci(x) for x in v]
    return v


def _unisci(base: dict, sopra: dict) -> dict:
    """Unione ricorsiva di dizionari: i valori di `sopra` prevalgono."""
    out = dict(base)
    for k, v in sopra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _unisci(out[k], v)
        else:
            out[k] = v
    return out


@lru_cache(maxsize=1)
def _parametri_pacchetto() -> dict:
    """Parametri predefiniti letti direttamente dal file YAML del pacchetto (ripiego)."""
    testo = resources.files("ptcdc").joinpath("config").joinpath("parametri.yaml").read_text(encoding="utf-8")
    return _riduci(yaml.safe_load(testo) or {})


def _carica_da_config():
    """`config.carica_parametri` se il modulo è disponibile, altrimenti None."""
    try:
        from .config import carica_parametri
    except ImportError:
        return None
    return carica_parametri if callable(carica_parametri) else None


def _parametri(parametri: dict | str | Path | None) -> dict:
    """Parametri predefiniti con le eventuali sovrascritture dell'utente (solo valori)."""
    carica = _carica_da_config()
    if carica is not None:
        valori = carica(parametri)
        if isinstance(valori, dict):
            return _riduci(valori)
    base = copy.deepcopy(_parametri_pacchetto())
    if parametri is None:
        return base
    if isinstance(parametri, (str, Path)):
        parametri = yaml.safe_load(Path(parametri).read_text(encoding="utf-8")) or {}
    if not isinstance(parametri, dict):
        raise ValueError("I parametri devono essere un dizionario o il percorso di un file YAML.")
    return _unisci(base, _riduci(parametri))


def _leggi_percorso(d: dict, percorso: str) -> Any:
    """Legge un valore annidato con un percorso puntato (es. "cdc.orario_spoke")."""
    cur: Any = d
    for parte in percorso.split("."):
        if not isinstance(cur, dict) or parte not in cur:
            raise ValueError(f"Parametro non trovato: {percorso}")
        cur = cur[parte]
    return cur


def _cdc(parametri: dict) -> dict:
    return parametri.get("cdc") or {}


# ---------------------------------------------------------------------------------------------------------------
# Preset
# ---------------------------------------------------------------------------------------------------------------

def _cartella_preset():
    return resources.files("ptcdc").joinpath("config").joinpath("cdc")


def _normalizza_criterio(c: Any, pos: int) -> dict:
    """Controlla un criterio e completa i valori predefiniti."""
    if not isinstance(c, dict):
        raise ValueError(f"Criterio {pos}: deve essere un dizionario.")
    c = copy.deepcopy(c)
    id_ = str(c.get("id") or "").strip()
    if not _RE_ID.match(id_) or id_ in _ID_RISERVATI:
        raise ValueError(f"Criterio {pos}: id non valido ({id_!r}); usare lettere minuscole, cifre e '_'.")
    c["id"] = id_
    tipo = c.get("tipo")
    if tipo not in TIPI_CRITERIO:
        raise ValueError(f"Criterio {id_}: tipo {tipo!r} non previsto ({', '.join(TIPI_CRITERIO)}).")
    if not c.get("campo"):
        if tipo != "orario":
            raise ValueError(f"Criterio {id_}: manca il campo.")
        c["campo"] = "dt_arrivo"
    c["campo"] = str(c["campo"])
    c["etichetta"] = str(c.get("etichetta") or id_)
    c["se_mancante"] = c.get("se_mancante") or "non_classificabile"
    if c["se_mancante"] not in SE_MANCANTE:
        raise ValueError(f"Criterio {id_}: se_mancante {c['se_mancante']!r} non previsto ({', '.join(SE_MANCANTE)}).")
    c["attivo"] = bool(c.get("attivo", True))
    c["facoltativo"] = bool(c.get("facoltativo", False))
    nc = c.get("valori_non_classificabili") or []
    if not isinstance(nc, (list, tuple)):
        nc = [nc]
    c["valori_non_classificabili"] = list(nc)

    if tipo in ("in_insieme", "non_in_insieme"):
        valori = c.get("valori")
        if not isinstance(valori, (list, tuple)) or len(valori) == 0:
            raise ValueError(f"Criterio {id_}: servono i valori (elenco non vuoto).")
        c["valori"] = list(valori)
    elif tipo in ("massimo", "minimo"):
        soglia = c.get("soglia", c.get("valore"))
        try:
            c["soglia"] = float(soglia)
        except (TypeError, ValueError):
            raise ValueError(f"Criterio {id_}: serve una soglia numerica.") from None
        c.pop("valore", None)
    elif tipo == "regole_icd9":
        pred = c.get("predefinito", True)
        if pred is not None and not isinstance(pred, bool):
            raise ValueError(f"Criterio {id_}: predefinito deve essere true, false o null.")
        c["predefinito"] = pred
        c["se_non_valido"] = c.get("se_non_valido") or "non_classificabile"
        if c["se_non_valido"] not in SE_NON_VALIDO:
            raise ValueError(f"Criterio {id_}: se_non_valido {c['se_non_valido']!r} non previsto.")
    elif tipo == "orario":
        if not c.get("parametro"):
            giorni = c.get("giorni", [1, 2, 3, 4, 5, 6, 7])
            if not isinstance(giorni, (list, tuple)) or not giorni or any(int(g) not in range(1, 8) for g in giorni):
                raise ValueError(f"Criterio {id_}: i giorni vanno da 1 (lunedì) a 7 (domenica).")
            for chiave, predef in (("inizio", 0), ("fine", 24)):
                v = float(c.get(chiave, predef))
                if not 0 <= v <= 24:
                    raise ValueError(f"Criterio {id_}: {chiave} deve essere tra 0 e 24.")
    return c


def _normalizza_preset(d: Any, nome: str | None = None) -> dict:
    if not isinstance(d, dict):
        raise ValueError("Il preset CdC deve essere un dizionario con la chiave 'criteri'.")
    criteri = d.get("criteri")
    if not isinstance(criteri, (list, tuple)) or not criteri:
        raise ValueError("Il preset CdC deve avere almeno un criterio.")
    out = {k: copy.deepcopy(v) for k, v in d.items() if k != "criteri"}
    out["nome"] = str(d.get("nome") or nome or "personalizzato")
    out["etichetta"] = str(d.get("etichetta") or out["nome"])
    out["descrizione"] = str(d.get("descrizione") or "").strip()
    out["criteri"] = [_normalizza_criterio(c, i + 1) for i, c in enumerate(criteri)]
    ids = [c["id"] for c in out["criteri"]]
    doppi = sorted({i for i in ids if ids.count(i) > 1})
    if doppi:
        raise ValueError(f"Id dei criteri ripetuti: {', '.join(doppi)}")
    return out


def _leggi_yaml_preset(testo: str, nome: str) -> dict:
    return _normalizza_preset(yaml.safe_load(testo), nome=nome)


def elenco_preset() -> list[dict]:
    """Preset CdC inclusi nel pacchetto: nome, etichetta, descrizione, numero di criteri attivi."""
    out = []
    for f in _cartella_preset().iterdir():
        if not f.name.lower().endswith(_ESTENSIONI_YAML):
            continue
        p = _leggi_yaml_preset(f.read_text(encoding="utf-8"), Path(f.name).stem)
        out.append({"nome": p["nome"], "etichetta": p["etichetta"], "descrizione": p["descrizione"],
                    "criteri": sum(c["attivo"] for c in p["criteri"]), "ordine": p.get("ordine", 99)})
    out.sort(key=lambda r: (r["ordine"], r["nome"]))
    for r in out:
        r.pop("ordine")
    return out


def carica_preset(nome_o_dict: str | Path | dict) -> dict:
    """Carica un preset: nome di un preset del pacchetto, percorso di un file YAML o dizionario.

    Restituisce una copia controllata e completa dei valori predefiniti (si può modificare).
    """
    if isinstance(nome_o_dict, dict):
        return _normalizza_preset(nome_o_dict)
    if not isinstance(nome_o_dict, (str, Path)):
        raise ValueError("Il preset CdC deve essere un nome, un percorso o un dizionario.")
    testo_nome = str(nome_o_dict)
    percorso = Path(testo_nome)
    if testo_nome.lower().endswith(_ESTENSIONI_YAML) and percorso.is_file():
        return _leggi_yaml_preset(percorso.read_text(encoding="utf-8"), percorso.stem)
    cartella = _cartella_preset()
    for est in _ESTENSIONI_YAML:
        f = cartella.joinpath(f"{testo_nome}{est}")
        if f.is_file():
            return _leggi_yaml_preset(f.read_text(encoding="utf-8"), testo_nome)
    disponibili = ", ".join(p["nome"] for p in elenco_preset())
    raise ValueError(f"Preset CdC non trovato: {testo_nome}. Disponibili: {disponibili}.")


def modifica_criterio(preset: str | Path | dict, id_criterio: str, **modifiche: Any) -> dict:
    """Copia del preset con un criterio modificato (es. `attivo=False`, `soglia=240`)."""
    p = carica_preset(preset)
    for i, c in enumerate(p["criteri"]):
        if c["id"] == id_criterio:
            nuovo = {**c, **modifiche}
            if "valore" in modifiche and c["tipo"] in ("massimo", "minimo"):
                nuovo["soglia"] = modifiche["valore"]
            p["criteri"][i] = _normalizza_criterio(nuovo, i + 1)
            return p
    raise ValueError(f"Criterio non trovato nel preset {p['nome']}: {id_criterio}")


def _testo_valori(valori: Iterable[Any]) -> str:
    return ", ".join(str(v) for v in valori)


def tabella_criteri(preset: str | Path | dict = "originale") -> pd.DataFrame:
    """Descrizione leggibile dei criteri di un preset (una riga per criterio)."""
    p = carica_preset(preset)
    righe = []
    for i, c in enumerate(p["criteri"], start=1):
        tipo = c["tipo"]
        if tipo == "in_insieme":
            regola = f"valore tra: {_testo_valori(c['valori'])}"
        elif tipo == "non_in_insieme":
            regola = f"valore diverso da: {_testo_valori(c['valori'])}"
        elif tipo == "massimo":
            regola = f"al massimo {c['soglia']:g}".replace(".", ",")
        elif tipo == "minimo":
            regola = f"almeno {c['soglia']:g}".replace(".", ",")
        elif tipo == "regole_icd9":
            pred = {True: "vero", False: "falso", None: "non valutabile"}[c["predefinito"]]
            regola = f"regole ICD-9-CM per prefisso più lungo (senza regola: {pred})"
        else:
            if c.get("parametro"):
                regola = f"orario dal parametro {c['parametro']}"
            else:
                regola = (f"giorni {_testo_valori(c.get('giorni', range(1, 8)))}, "
                          f"ore {float(c.get('inizio', 0)):g}-{float(c.get('fine', 24)):g}")
        if c["valori_non_classificabili"]:
            regola += f"; non classificabili: {_testo_valori(c['valori_non_classificabili'])}"
        righe.append({"ordine": i, "id": c["id"], "etichetta": c["etichetta"], "campo": c["campo"],
                      "tipo": tipo, "regola": regola, "se_mancante": c["se_mancante"],
                      "attivo": c["attivo"], "facoltativo": c["facoltativo"], "nota": str(c.get("nota") or "")})
    df = pd.DataFrame(righe)
    for col in ("id", "etichetta", "campo", "tipo", "regola", "se_mancante", "nota"):
        df[col] = df[col].astype("string")
    return df


# ---------------------------------------------------------------------------------------------------------------
# Regole ICD-9-CM
# ---------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _MappeRegole:
    indice: dict[str, int]          # prefisso -> posizione della regola
    compatibile: np.ndarray         # object: True / False / None
    motivo: np.ndarray              # object: testo
    lunghezze: tuple[int, ...]      # lunghezze dei prefissi, dalla più lunga


def _bool_regola(v: Any) -> bool | None:
    if v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v)):
        return None
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    t = str(v).strip().lower()
    if t in ("vero", "true", "si", "sì", "1", "v", "t", "s"):
        return True
    if t in ("falso", "false", "no", "0", "f", "n"):
        return False
    return None


def _normalizza_icd9(s: pd.Series) -> pd.Series:
    return s.astype("string").str.strip().str.upper().str.replace(".", "", regex=False)


def _tabella_regole(regole: Any) -> pd.DataFrame:
    """Regole come DataFrame (prefisso, compatibile, motivo)."""
    if regole is None:
        from .riferimenti import regole_icd9_cdc

        return regole_icd9_cdc()
    if isinstance(regole, (str, Path)):
        df = pd.read_csv(regole, dtype="string", keep_default_na=False, na_values=[""])
    elif isinstance(regole, pd.DataFrame):
        df = regole.copy()
    elif isinstance(regole, (list, tuple)):
        df = pd.DataFrame(list(regole))
    else:
        raise ValueError("Regole ICD-9-CM: servono un DataFrame, un elenco di dizionari o un file CSV.")
    if "prefisso" not in df.columns or "compatibile" not in df.columns:
        raise ValueError("Regole ICD-9-CM: servono le colonne 'prefisso' e 'compatibile'.")
    if "motivo" not in df.columns:
        df["motivo"] = pd.NA
    return df


def _costruisci_mappe(df: pd.DataFrame) -> _MappeRegole:
    pref = _normalizza_icd9(df["prefisso"])
    ok = pref.notna() & (pref.str.len() > 0)
    pref = pref[ok].to_numpy(dtype=object)
    comp = [_bool_regola(v) for v in df.loc[ok, "compatibile"].tolist()]
    mot = df.loc[ok, "motivo"].astype("string")
    motivi = [m if m is not pd.NA else f"Regola {p}" for p, m in zip(pref, mot.tolist(), strict=True)]
    indice: dict[str, int] = {}
    for i, p in enumerate(pref):
        indice[p] = i  # a parità di prefisso vale l'ultima riga
    lunghezze = tuple(sorted({len(p) for p in indice}, reverse=True))
    return _MappeRegole(indice, np.array(comp, dtype=object), np.array(motivi, dtype=object), lunghezze)


@lru_cache(maxsize=1)
def _mappe_predefinite() -> _MappeRegole:
    return _costruisci_mappe(_tabella_regole(None))


def _mappe(regole: Any = None, aggiuntive: Any = None) -> _MappeRegole:
    if regole is None and not aggiuntive:
        return _mappe_predefinite()
    df = _tabella_regole(regole)
    if aggiuntive:
        extra = _tabella_regole(aggiuntive)
        df = pd.concat([df[["prefisso", "compatibile", "motivo"]].astype("object"),
                        extra[["prefisso", "compatibile", "motivo"]].astype("object")], ignore_index=True)
    return _costruisci_mappe(df)


def _icd9_su_unici(codici: pd.Series, mappe: _MappeRegole, predefinito: bool | None,
                   se_non_valido: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Valuta le regole sui codici distinti e riporta il risultato sulle righe.

    Restituisce (posizione del codice distinto per riga, compatibile, motivo, prefisso) sui distinti.
    """
    pos, unici = pd.factorize(codici, use_na_sentinel=True)
    u = _normalizza_icd9(pd.Series(unici, dtype="object"))
    m = len(u)
    comp = np.full(m, None, dtype=object)
    motivo = np.full(m, None, dtype=object)
    prefisso = np.full(m, None, dtype=object)
    if m:
        uu = u.to_numpy(dtype=object)
        valido = u.str.fullmatch(_RE_ICD9).fillna(False).to_numpy(dtype=bool)
        lun = u.str.len().fillna(0).to_numpy(dtype=int)
        trovato = np.zeros(m, dtype=bool)
        for L in mappe.lunghezze:
            da_fare = valido & ~trovato & (lun >= L)
            if not da_fare.any():
                continue
            idx = u[da_fare].str.slice(0, L).map(mappe.indice)
            presenti = idx.notna().to_numpy(dtype=bool)
            if not presenti.any():
                continue
            righe = np.flatnonzero(da_fare)[presenti]
            r = idx[presenti].to_numpy(dtype=int)
            comp[righe] = mappe.compatibile[r]
            motivo[righe] = mappe.motivo[r]
            for k in righe:
                prefisso[k] = uu[k][:L]
            trovato[righe] = True
        senza = valido & ~trovato
        comp[senza] = predefinito
        motivo[senza] = MOTIVO_SENZA_REGOLA
        non_validi = ~valido
        scelta = {"non_classificabile": None, "vero": True, "falso": False, "predefinito": predefinito}[se_non_valido]
        comp[non_validi] = scelta
        motivo[non_validi] = MOTIVO_CODICE_NON_VALIDO
    return pos, comp, motivo, prefisso


def _da_unici_a_righe(pos: np.ndarray, valori: np.ndarray) -> np.ndarray:
    out = np.full(len(pos), None, dtype=object)
    ok = pos >= 0
    out[ok] = valori[pos[ok]]
    return out


def _booleano(valori_obj: np.ndarray) -> pd.arrays.BooleanArray:
    nullo = np.array([v is None for v in valori_obj], dtype=bool) if len(valori_obj) else np.zeros(0, bool)
    vero = np.array([v is True for v in valori_obj], dtype=bool) if len(valori_obj) else np.zeros(0, bool)
    return pd.arrays.BooleanArray(vero, nullo)


def valuta_icd9(codici: pd.Series | Sequence[str], regole: Any = None, predefinito: bool | None = True,
                se_non_valido: str = "non_classificabile") -> pd.DataFrame:
    """Applica le regole ICD-9-CM per prefisso (vince il prefisso più lungo).

    - `regole`: None (regole del pacchetto), DataFrame/elenco con prefisso, compatibile, motivo, o file CSV.
    - Codice senza regola: `predefinito` (True, False o None = non valutabile).
    - Codice con formato non ICD-9-CM: `se_non_valido` (non_classificabile, vero, falso, predefinito).
    - Codice mancante: compatibile vuoto, motivo vuoto.

    Restituisce un DataFrame con lo stesso indice: compatibile (boolean), motivo (string), prefisso (string).
    """
    s = codici if isinstance(codici, pd.Series) else pd.Series(list(codici), dtype="object")
    if se_non_valido not in SE_NON_VALIDO:
        raise ValueError(f"se_non_valido non previsto: {se_non_valido!r}")
    mappe = regole if isinstance(regole, _MappeRegole) else _mappe(regole)
    pos, comp_u, mot_u, pref_u = _icd9_su_unici(s, mappe, predefinito, se_non_valido)
    comp_u_bool = _booleano(comp_u)
    ok = pos >= 0
    take = np.where(ok, pos, 0)
    if len(comp_u):
        vero = comp_u_bool.to_numpy(dtype=bool, na_value=False)[take] & ok
        nullo = comp_u_bool.isna()[take] | ~ok
    else:
        vero = np.zeros(len(pos), dtype=bool)
        nullo = np.ones(len(pos), dtype=bool)
    return pd.DataFrame({
        "compatibile": pd.arrays.BooleanArray(vero, nullo),
        "motivo": pd.array(_da_unici_a_righe(pos, mot_u), dtype="string"),
        "prefisso": pd.array(_da_unici_a_righe(pos, pref_u), dtype="string"),
    }, index=s.index)


def valuta_icd9_preset(codici: pd.Series | Sequence[str], preset: str | Path | dict = "originale",
                       criterio: str = "diagnosi_principale") -> pd.DataFrame:
    """Come `valuta_icd9`, con le regole e le opzioni di un criterio `regole_icd9` del preset.

    Serve a tenere coerenti la dimensione delle diagnosi e la classificazione degli accessi.
    """
    p = carica_preset(preset)
    for c in p["criteri"]:
        if c["id"] == criterio:
            if c["tipo"] != "regole_icd9":
                raise ValueError(f"Il criterio {criterio} non è di tipo regole_icd9.")
            mappe = _mappe(c.get("regole"), c.get("regole_aggiuntive"))
            return valuta_icd9(codici, mappe, c["predefinito"], c["se_non_valido"])
    raise ValueError(f"Criterio non trovato nel preset {p['nome']}: {criterio}")


# ---------------------------------------------------------------------------------------------------------------
# Festivi e orari
# ---------------------------------------------------------------------------------------------------------------

def _pasqua(anno: int) -> date:
    """Domenica di Pasqua (calendario gregoriano, algoritmo anonimo)."""
    a = anno % 19
    b, c = divmod(anno, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ll = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ll) // 451
    mese = (h + ll - 7 * m + 114) // 31
    giorno = (h + ll - 7 * m + 114) % 31 + 1
    return date(anno, mese, giorno)


def _festivi_aggiuntivi(anni: Iterable[int], aggiuntivi: Iterable[str]) -> set[date]:
    out: set[date] = set()
    anni = sorted({int(a) for a in anni})
    for t in aggiuntivi or ():
        t = str(t).strip()
        try:
            if len(t) == 5:  # MM-GG
                mese, giorno = int(t[:2]), int(t[3:])
                out.update(date(a, mese, giorno) for a in anni)
            else:  # AAAA-MM-GG
                out.add(date.fromisoformat(t))
        except ValueError:
            continue
    return out


def _festivi_italiani(anni: Iterable[int], aggiuntivi: Iterable[str] = ()) -> set[date]:
    """Festivi nazionali italiani (con Pasqua e Pasquetta) più le date aggiuntive (ripiego interno)."""
    out: set[date] = set()
    anni = sorted({int(a) for a in anni})
    fissi = [(1, 1), (1, 6), (4, 25), (5, 1), (6, 2), (8, 15), (11, 1), (12, 8), (12, 25), (12, 26)]
    for a in anni:
        out.update(date(a, m, g) for m, g in fissi)
        if a >= 2026:  # San Francesco d'Assisi, di nuovo festa nazionale dal 2026
            out.add(date(a, 10, 4))
        p = _pasqua(a)
        out.update({p, p + timedelta(days=1)})
    return out | _festivi_aggiuntivi(anni, aggiuntivi)


def _festivi(anni: Iterable[int], parametri: dict) -> set[date]:
    """Festivi per gli anni indicati: da `dims.festivi_italiani` se disponibile, altrimenti calcolo interno."""
    anni = sorted({int(a) for a in anni})
    if not anni:
        return set()
    tempi = parametri.get("tempi") or {}
    aggiuntivi = list(tempi.get("festivi_aggiuntivi") or [])
    if not tempi.get("festivi_nazionali", True):
        return _festivi_aggiuntivi(anni, aggiuntivi)
    try:
        from .dims import festivi_italiani  # scritto in un altro passo: può mancare

        return {pd.Timestamp(d).date() for d in festivi_italiani(anni, aggiuntivi)}
    except Exception:  # ripiego interno
        return _festivi_italiani(anni, aggiuntivi)


def _risolvi_orario(spec: dict, parametri: dict) -> dict:
    """Orario completo (giorni, inizio, fine, aperto_festivi) da un criterio o da un parametro."""
    base: dict = {}
    if spec.get("parametro"):
        base = _leggi_percorso(parametri, str(spec["parametro"]))
        if not isinstance(base, dict):
            raise ValueError(f"Il parametro {spec['parametro']} non descrive un orario.")
    giorni = [int(g) for g in spec.get("giorni", base.get("giorni", [1, 2, 3, 4, 5, 6, 7]))]
    inizio = float(spec.get("inizio", base.get("inizio", 0)))
    fine = float(spec.get("fine", base.get("fine", 24)))
    aperto = spec.get("aperto_festivi", base.get("aperto_festivi", 7 in giorni))
    return {"giorni": giorni, "inizio": inizio, "fine": fine, "aperto_festivi": bool(aperto)}


# Usati solo se il registro dei parametri non ha cdc.orario_spoke / cdc.orario_hub (DM 77/2022).
_ORARIO_SPOKE_RIPIEGO = {"giorni": [1, 2, 3, 4, 5, 6], "inizio": 8, "fine": 20}
_ORARIO_HUB_RIPIEGO = {"giorni": [1, 2, 3, 4, 5, 6, 7], "inizio": 0, "fine": 24}


def _orario_parametro(parametri: dict, nome: str) -> dict:
    """Orario `cdc.<nome>` dal registro dei parametri (con ripiego sui valori del DM 77/2022)."""
    spec = _cdc(parametri).get(nome)
    if not isinstance(spec, dict):
        spec = _ORARIO_SPOKE_RIPIEGO if nome == "orario_spoke" else _ORARIO_HUB_RIPIEGO
    return _risolvi_orario(spec, parametri)


def _come_datetime(s: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(s.dtype):
        return s
    return pd.to_datetime(s, errors="coerce")


def _in_orario(dt: pd.Series, orario: dict, parametri: dict) -> tuple[np.ndarray, np.ndarray]:
    """(dentro l'orario, istante disponibile) per ogni riga."""
    dt = _come_datetime(dt)
    disponibile = dt.notna().to_numpy(dtype=bool)
    giorno = dt.dt.day_of_week.to_numpy(dtype="float64", na_value=np.nan) + 1
    ora = (dt.dt.hour.to_numpy(dtype="float64", na_value=np.nan)
           + dt.dt.minute.to_numpy(dtype="float64", na_value=np.nan) / 60
           + dt.dt.second.to_numpy(dtype="float64", na_value=np.nan) / 3600)
    nel_giorno = np.isin(giorno, orario["giorni"])
    inizio, fine = orario["inizio"], orario["fine"]
    with np.errstate(invalid="ignore"):
        if fine > inizio:
            in_ora = (ora >= inizio) & (ora < fine)
        elif fine < inizio:  # orario che passa la mezzanotte
            in_ora = (ora >= inizio) | (ora < fine)
        else:
            in_ora = np.zeros(len(ora), dtype=bool)
    dentro = nel_giorno & in_ora & disponibile
    if not orario["aperto_festivi"] and disponibile.any():
        anni = pd.unique(dt.dt.year.dropna().astype("int64"))
        fest = _festivi(anni, parametri)
        if fest:
            giorni_d = dt.to_numpy(dtype="datetime64[us]").astype("datetime64[D]")
            fest_arr = np.array(sorted(fest), dtype="datetime64[D]")
            dentro &= ~np.isin(giorni_d, fest_arr)
    return dentro, disponibile


# ---------------------------------------------------------------------------------------------------------------
# Valutazione dei criteri
# ---------------------------------------------------------------------------------------------------------------

@dataclass
class _Esito:
    criterio: dict
    vero: np.ndarray       # bool: criterio soddisfatto
    nullo: np.ndarray      # bool: non valutabile
    ignorato: np.ndarray   # bool: dato mancante con se_mancante = ignora (non conta per la classe)

    @property
    def falso(self) -> np.ndarray:
        return ~self.vero & ~self.nullo

    @property
    def nullo_conta(self) -> np.ndarray:
        return self.nullo & ~self.ignorato

    @property
    def passa(self) -> np.ndarray:
        return (self.vero & ~self.nullo) | self.ignorato


def _e_testo(s: pd.Series) -> bool:
    return isinstance(s.dtype, pd.StringDtype) or s.dtype == object or pd.api.types.is_string_dtype(s.dtype)


def _mancante(s: pd.Series) -> np.ndarray:
    m = np.array(s.isna().to_numpy(dtype=bool), dtype=bool, copy=True)
    if _e_testo(s):
        m |= s.astype("string").eq("").to_numpy(dtype=bool, na_value=False)
    return m


def _appartiene(s: pd.Series, valori: Sequence[Any]) -> np.ndarray:
    """Appartenenza all'insieme, confrontando come numeri o come testo secondo il tipo del campo."""
    if pd.api.types.is_bool_dtype(s.dtype):
        vals = [b for b in (_bool_regola(v) for v in valori) if b is not None]
        res = s.isin(vals)
    elif pd.api.types.is_numeric_dtype(s.dtype):
        num = pd.to_numeric(pd.Series(list(valori), dtype="object"), errors="coerce").dropna()
        vals = [int(v) if float(v).is_integer() else float(v) for v in num.tolist()]
        res = s.isin(vals)
    else:
        testo = s if isinstance(s.dtype, pd.StringDtype) else s.astype("string")
        res = testo.isin([_come_testo(v) for v in valori])
    return np.asarray(pd.array(res, dtype="boolean").to_numpy(dtype=bool, na_value=False))


def _come_testo(v: Any) -> str:
    """Valore di un preset come testo: 1 e 1.0 diventano "1" (i codici restano testo)."""
    if isinstance(v, (float, np.floating)) and float(v).is_integer():
        return str(int(v))
    return str(v).strip()


def _valuta_criterio(fact: pd.DataFrame, crit: dict, parametri: dict) -> _Esito | str:
    """Esito di un criterio, oppure il motivo per cui viene saltato."""
    campo = crit["campo"]
    if campo not in fact.columns:
        return "campo assente"
    s = fact[campo]
    n = len(s)
    mancante = _mancante(s)
    if n == 0 or mancante.all():
        return "campo vuoto in tutta la tabella"
    tipo = crit["tipo"]
    nullo = np.zeros(n, dtype=bool)
    if tipo in ("in_insieme", "non_in_insieme"):
        dentro = _appartiene(s, crit["valori"])
        vero = dentro if tipo == "in_insieme" else ~dentro
    elif tipo in ("massimo", "minimo"):
        x = pd.to_numeric(s, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)
        with np.errstate(invalid="ignore"):
            vero = x <= crit["soglia"] if tipo == "massimo" else x >= crit["soglia"]
        nullo |= np.isnan(x) & ~mancante  # valore presente ma non numerico
    elif tipo == "regole_icd9":
        mappe = _mappe(crit.get("regole"), crit.get("regole_aggiuntive"))
        ris = valuta_icd9(s, mappe, crit["predefinito"], crit["se_non_valido"])["compatibile"]
        vero = ris.to_numpy(dtype=bool, na_value=False)
        nullo |= ris.isna().to_numpy(dtype=bool) & ~mancante
    else:  # orario
        if pd.api.types.is_numeric_dtype(s.dtype) or pd.api.types.is_bool_dtype(s.dtype):
            raise ValueError(f"Criterio {crit['id']}: il tipo orario richiede un campo data-ora (es. dt_arrivo).")
        vero, disponibile = _in_orario(s, _risolvi_orario(crit, parametri), parametri)
        nullo |= ~disponibile & ~mancante
    if crit["valori_non_classificabili"]:
        nullo |= _appartiene(s, crit["valori_non_classificabili"]) & ~mancante
    ignorato = np.zeros(n, dtype=bool)
    regola = crit["se_mancante"]
    if regola == "vero":
        vero = vero | mancante
    elif regola == "falso":
        vero = vero & ~mancante
    else:
        nullo |= mancante
        if regola == "ignora":
            ignorato = mancante.copy()
    vero = np.asarray(vero, dtype=bool) & ~nullo
    return _Esito(crit, vero, nullo, ignorato)


def _valuta(fact: pd.DataFrame, preset: dict, parametri: dict) -> tuple[list[_Esito], list[dict], list[dict]]:
    """Valuta tutti i criteri attivi: (esiti, saltati, spenti)."""
    esiti: list[_Esito] = []
    saltati: list[dict] = []
    spenti: list[dict] = []
    for c in preset["criteri"]:
        voce = {"id": c["id"], "etichetta": c["etichetta"], "campo": c["campo"]}
        if not c["attivo"]:
            spenti.append(voce)
            continue
        e = _valuta_criterio(fact, c, parametri)
        if isinstance(e, str):
            saltati.append({**voce, "motivo": e})
        else:
            esiti.append(e)
    return esiti, saltati, spenti


def _stesso_preset(info: dict, preset: dict) -> bool:
    """Vero se la tabella è stata classificata con questa stessa definizione di preset."""
    definizione = info.get("definizione")
    if isinstance(definizione, dict):
        return definizione == preset
    return info.get("preset") == preset["nome"]


def _esiti_da_tabella(fact: pd.DataFrame, preset: dict, parametri: dict) -> tuple[list[_Esito], list[dict]]:
    """Esiti dei criteri letti dalle colonne cdc_<id> o ricalcolati.

    Le colonne si usano se la tabella è stata classificata con lo stesso preset, oppure se non ci sono
    informazioni sul preset (per esempio una tabella riletta da file). Altrimenti si ricalcola tutto.
    """
    info = fact.attrs.get("cdc") or {}
    stesso = _stesso_preset(info, preset) if info else False
    usa_colonne = stesso or not info
    saltati_prima = {s["id"] for s in info.get("saltati", [])} if stesso else set()
    esiti: list[_Esito] = []
    saltati: list[dict] = []
    for c in preset["criteri"]:
        if not c["attivo"]:
            continue
        voce = {"id": c["id"], "etichetta": c["etichetta"], "campo": c["campo"]}
        col = f"cdc_{c['id']}"
        if usa_colonne and col in fact.columns:
            s = pd.array(fact[col], dtype="boolean")
            nullo = s.isna()
            vero = s.to_numpy(dtype=bool, na_value=False) & ~nullo
            ignorato = np.zeros(len(fact), dtype=bool)
            if c["se_mancante"] == "ignora" and c["campo"] in fact.columns:
                ignorato = nullo & _mancante(fact[c["campo"]])
            esiti.append(_Esito(c, vero, np.asarray(nullo, dtype=bool), ignorato))
        elif c["id"] in saltati_prima:
            saltati.append({**voce, "motivo": "saltato nella classificazione"})
        else:
            e = _valuta_criterio(fact, c, parametri)
            if isinstance(e, str):
                saltati.append({**voce, "motivo": e})
            else:
                esiti.append(e)
    return esiti, saltati


def _classi_e_motivi(esiti: list[_Esito], n: int) -> tuple[np.ndarray, pd.Categorical]:
    """Codici di classe (0 compatibile, 1 non classificabile, 2 non compatibile) e motivo."""
    if not esiti:
        return np.ones(n, dtype=np.int8), pd.Categorical.from_codes(np.zeros(n, dtype=int),
                                                                    categories=[MOTIVO_NESSUN_CRITERIO])
    falsi = np.column_stack([e.falso for e in esiti])
    nulli = np.column_stack([e.nullo_conta for e in esiti])
    ha_falso = falsi.any(axis=1)
    ha_nullo = nulli.any(axis=1)
    etichette: list[str] = []
    pos_etichetta = []
    for e in esiti:
        et = e.criterio["etichetta"]
        if et not in etichette:
            etichette.append(et)
        pos_etichetta.append(etichette.index(et))
    pos_etichetta = np.array(pos_etichetta, dtype=int)
    codice_motivo = np.where(ha_falso, pos_etichetta[falsi.argmax(axis=1)],
                             np.where(ha_nullo, pos_etichetta[nulli.argmax(axis=1)], -1))
    classe = np.where(ha_falso, 2, np.where(ha_nullo, 1, 0)).astype(np.int8)
    return classe, pd.Categorical.from_codes(codice_motivo, categories=etichette)


def _testo_da_codici(codici: np.ndarray, categorie: Sequence[str], indice: pd.Index) -> pd.Series:
    cat = pd.Categorical.from_codes(codici, categories=list(categorie))
    return pd.Series(cat, index=indice).astype("string")


def classifica(fact: pd.DataFrame, preset: str | Path | dict | None = "originale",
               parametri: dict | str | Path | None = None) -> pd.DataFrame:
    """Aggiunge alla fact le colonne cdc_<id>, cdc_classe e cdc_motivo secondo il preset.

    Le colonne cdc_* già presenti vengono sostituite. Le informazioni sul preset, sui criteri
    saltati (campo vuoto) e su quelli spenti sono in `risultato.attrs["cdc"]`.
    """
    p = _parametri(parametri)
    if preset is None:
        preset = _cdc(p).get("preset") or "originale"
    pr = carica_preset(preset)
    esiti, saltati, spenti = _valuta(fact, pr, p)
    vecchie = [c for c in fact.columns if str(c).startswith("cdc_")]
    out = fact.drop(columns=vecchie) if vecchie else fact.copy(deep=False)
    for e in esiti:
        out[f"cdc_{e.criterio['id']}"] = pd.arrays.BooleanArray(e.vero, e.nullo)
    classe, motivo = _classi_e_motivi(esiti, len(fact))
    out["cdc_classe"] = _testo_da_codici(classe, CDC_CLASSI, fact.index).array
    out["cdc_motivo"] = pd.Series(motivo, index=fact.index).astype("string").array
    out.attrs = dict(fact.attrs)
    out.attrs["cdc"] = {
        "preset": pr["nome"],
        "etichetta": pr["etichetta"],
        "criteri": [e.criterio["id"] for e in esiti],
        "saltati": saltati,
        "spenti": spenti,
        "definizione": pr,
    }
    return out


# ---------------------------------------------------------------------------------------------------------------
# Rapporti aggregati
# ---------------------------------------------------------------------------------------------------------------

def _richiedi_classe(fact: pd.DataFrame) -> pd.Series:
    if "cdc_classe" not in fact.columns:
        raise ValueError("La tabella non è classificata: usare prima cdc.classifica().")
    return fact["cdc_classe"]


def _preset_di(fact: pd.DataFrame, preset: str | Path | dict | None) -> dict:
    if preset is not None:
        return carica_preset(preset)
    info = fact.attrs.get("cdc") or {}
    if info.get("definizione"):
        return carica_preset(info["definizione"])
    if info.get("preset"):
        return carica_preset(info["preset"])
    raise ValueError("Preset CdC non indicato e non presente nella tabella classificata.")


def _quota(a: float, b: float) -> float:
    return float(a) / float(b) if b else float("nan")


def imbuto(fact_classificata: pd.DataFrame, preset: str | Path | dict | None = None,
           parametri: dict | str | Path | None = None, ordine: Sequence[str] | None = None) -> pd.DataFrame:
    """Imbuto sequenziale: a ogni passo restano gli accessi veri su tutti i criteri fin lì.

    Colonne: passo, criterio, etichetta, rimasti, esclusi (falsi + non valutabili), falsi, non_valutabili
    (vuoti a quel passo, tra i rimasti del passo prima), quota_rimasti. Un criterio con se_mancante = ignora
    lascia passare i dati mancanti. `ordine`: ordine dei criteri per la presentazione (predefinito: quello
    del preset); il punto d'arrivo non cambia.
    """
    pr = _preset_di(fact_classificata, preset)
    esiti, saltati = _esiti_da_tabella(fact_classificata, pr, _parametri(parametri))
    if ordine:
        pos = {k: i for i, k in enumerate(ordine)}
        esiti.sort(key=lambda e: pos.get(e.criterio["id"], len(pos)))
    n = len(fact_classificata)
    righe = [{"passo": 0, "criterio": "tutti", "etichetta": "Tutti gli accessi", "rimasti": n, "esclusi": 0,
              "falsi": 0, "non_valutabili": 0}]
    restano = np.ones(n, dtype=bool)
    for i, e in enumerate(esiti, start=1):
        nuovi = restano & e.passa
        righe.append({"passo": i, "criterio": e.criterio["id"], "etichetta": e.criterio["etichetta"],
                      "rimasti": int(nuovi.sum()), "esclusi": int(restano.sum() - nuovi.sum()),
                      "falsi": int((restano & e.falso).sum()),
                      "non_valutabili": int((restano & e.nullo_conta).sum())})
        restano = nuovi
    df = pd.DataFrame(righe)
    df["quota_rimasti"] = df["rimasti"] / n if n else np.nan
    df["criterio"] = df["criterio"].astype("string")
    df["etichetta"] = df["etichetta"].astype("string")
    df.attrs["saltati"] = saltati
    df.attrs["preset"] = pr["nome"]
    return df


def dettaglio_criteri(fact_classificata: pd.DataFrame, preset: str | Path | dict | None = None,
                      parametri: dict | str | Path | None = None) -> pd.DataFrame:
    """Per ogni criterio: veri, falsi, non valutabili, ignorati e accessi che diventerebbero compatibili
    spegnendo solo quel criterio (tutti gli altri soddisfatti)."""
    pr = _preset_di(fact_classificata, preset)
    esiti, _ = _esiti_da_tabella(fact_classificata, pr, _parametri(parametri))
    passa = np.column_stack([e.passa for e in esiti]) if esiti else np.ones((len(fact_classificata), 0), bool)
    n_ok = passa.sum(axis=1) if esiti else np.zeros(len(fact_classificata), int)
    righe = []
    for j, e in enumerate(esiti):
        solo_questo = ~passa[:, j] & (n_ok == len(esiti) - 1)
        righe.append({"criterio": e.criterio["id"], "etichetta": e.criterio["etichetta"],
                      "campo": e.criterio["campo"], "veri": int(e.vero.sum()), "falsi": int(e.falso.sum()),
                      "non_valutabili": int(e.nullo_conta.sum()), "ignorati": int(e.ignorato.sum()),
                      "compatibili_se_spento": int(solo_questo.sum())})
    df = pd.DataFrame(righe, columns=["criterio", "etichetta", "campo", "veri", "falsi", "non_valutabili",
                                      "ignorati", "compatibili_se_spento"])
    for col in ("criterio", "etichetta", "campo"):
        df[col] = df[col].astype("string")
    return df


def riepilogo_classi(fact_classificata: pd.DataFrame) -> pd.DataFrame:
    """Una riga per classe: classe, accessi, quota, valore_prestazioni_eur, quota_valore."""
    codici = pd.Categorical(_richiedi_classe(fact_classificata), categories=list(CDC_CLASSI)).codes
    n = len(codici)
    ok = codici >= 0
    accessi = np.bincount(codici[ok], minlength=3).astype("int64")
    valore = np.full(3, np.nan)
    tot_valore = float("nan")
    if "valore_prestazioni_eur" in fact_classificata.columns:
        v = pd.to_numeric(fact_classificata["valore_prestazioni_eur"], errors="coerce").to_numpy(
            dtype="float64", na_value=np.nan)
        con_valore = ok & np.isfinite(v)
        somme = np.bincount(codici[con_valore], weights=v[con_valore], minlength=3)
        presenti = np.bincount(codici[con_valore], minlength=3)
        valore = np.where(presenti > 0, somme, np.nan)  # nessun valore nella classe = vuoto
        if np.isfinite(v).any():
            tot_valore = float(np.nansum(v[np.isfinite(v)]))
    df = pd.DataFrame({
        "classe": pd.array(list(CDC_CLASSI), dtype="string"),
        "accessi": accessi,
        "quota": [_quota(a, n) for a in accessi],
        "valore_prestazioni_eur": valore.astype("float64"),
    })
    df["quota_valore"] = df["valore_prestazioni_eur"] / tot_valore if tot_valore else np.nan
    return df


def motivi(fact_classificata: pd.DataFrame) -> pd.DataFrame:
    """Accessi non compatibili e non classificabili per motivo (primo criterio falso o vuoto).

    Colonne: classe, motivo, accessi, quota_classe, quota_totale.
    """
    classe = _richiedi_classe(fact_classificata).astype("string")
    if "cdc_motivo" in fact_classificata.columns:
        motivo = fact_classificata["cdc_motivo"].astype("string")
    else:
        motivo = pd.Series(pd.NA, index=fact_classificata.index, dtype="string")
    n = len(fact_classificata)
    righe = []
    for cl in (NON_COMPATIBILE, NON_CLASSIFICABILE):
        sel = (classe == cl).to_numpy(dtype=bool, na_value=False)
        if not sel.any():
            continue
        conteggi = motivo[sel].fillna("Non indicato").value_counts()
        tot = int(sel.sum())
        for mot, k in conteggi.items():
            righe.append({"classe": cl, "motivo": str(mot), "accessi": int(k),
                          "quota_classe": _quota(k, tot), "quota_totale": _quota(k, n)})
    df = pd.DataFrame(righe, columns=["classe", "motivo", "accessi", "quota_classe", "quota_totale"])
    df["classe"] = df["classe"].astype("string")
    df["motivo"] = df["motivo"].astype("string")
    df["accessi"] = df["accessi"].astype("int64")
    df["quota_classe"] = df["quota_classe"].astype("float64")
    df["quota_totale"] = df["quota_totale"].astype("float64")
    return df


def _giorni_periodo(fact: pd.DataFrame) -> int | None:
    """Giorni coperti dagli arrivi (dal primo all'ultimo, estremi compresi)."""
    for col in ("data_arrivo", "dt_arrivo"):
        if col in fact.columns:
            d = _come_datetime(fact[col]).dropna()
            if len(d):
                return int((d.max().normalize() - d.min().normalize()).days) + 1
    return None


def scenari(fact_classificata: pd.DataFrame, parametri: dict | str | Path | None = None,
            giorni: int | None = None) -> pd.DataFrame:
    """Scenari di presa in carico da parte delle CdC.

    Una riga per ogni quota in `cdc.quote_presa_in_carico` (la quota base è segnata) più lo scenario
    "Ampio": quota massima dei compatibili + `cdc.quota_non_classificabili_scenario_ampio` dei non classificabili.
    Colonne: scenario, quota, quota_non_classificabili, base, accessi_presi_in_carico, annui
    (x 365 / giorni del periodo), riduzione_accessi_ps (quota sul totale degli accessi).
    """
    classe = _richiedi_classe(fact_classificata)
    p = _cdc(_parametri(parametri))
    n = len(classe)
    n_comp = int((classe == COMPATIBILE).sum())
    n_ncl = int((classe == NON_CLASSIFICABILE).sum())
    quote = [float(q) for q in (p.get("quote_presa_in_carico") or [0.3, 0.5, 0.7])]
    base = float(p.get("quota_base", 0.5))
    if not any(np.isclose(base, q) for q in quote):
        quote.append(base)
    quote = sorted(set(quote))
    q_ampio = float(p.get("quota_compatibili_scenario_ampio", max(quote)))
    q_ncl = float(p.get("quota_non_classificabili_scenario_ampio", 0.3))
    giorni = giorni or _giorni_periodo(fact_classificata)
    fattore = 365.0 / giorni if giorni else float("nan")
    righe = [{"scenario": f"Presa in carico {q:.0%}" + (" (base)" if np.isclose(q, base) else ""),
              "quota": q, "quota_non_classificabili": 0.0, "base": bool(np.isclose(q, base))} for q in quote]
    righe.append({"scenario": "Ampio", "quota": q_ampio, "quota_non_classificabili": q_ncl, "base": False})
    df = pd.DataFrame(righe)
    df["accessi_presi_in_carico"] = df["quota"] * n_comp + df["quota_non_classificabili"] * n_ncl
    df["annui"] = df["accessi_presi_in_carico"] * fattore
    df["riduzione_accessi_ps"] = df["accessi_presi_in_carico"] / n if n else np.nan
    df["scenario"] = df["scenario"].astype("string")
    df.attrs.update({"accessi": n, "compatibili": n_comp, "non_classificabili": n_ncl, "giorni": giorni,
                     "fattore_annuo": fattore,
                     "avviso": ("Periodo inferiore a un anno: annualizzazione proporzionale, senza stagionalità."
                                if giorni and giorni < 365 else "")})
    return df


def quota_da_dati(fact_classificata: pd.DataFrame, parametri: dict | str | Path | None = None,
                  codici_invio: Sequence[str] | None = None,
                  gruppi_arrivo: Sequence[str] | None = None) -> dict:
    """Stima dai dati della quota di presa in carico.

    Passi: compatibili -> con invio per decisione propria (`responsabile_invio`, predefinito "6") e arrivo
    autonomo (`modalita_arrivo_gruppo` = "Autonomo") -> di questi, arrivati nell'orario spoke (`cdc.orario_spoke`,
    festivi esclusi). La quota stimata è l'ultimo passo diviso per i compatibili. Solo conteggi aggregati.
    """
    classe = _richiedi_classe(fact_classificata)
    par = _parametri(parametri)
    p = _cdc(par)
    codici_invio = [str(c) for c in (codici_invio or p.get("invio_autonomo") or ["6"])]
    gruppi_arrivo = [str(g) for g in (gruppi_arrivo or p.get("gruppi_arrivo_autonomo") or ["Autonomo"])]
    comp = (classe == COMPATIBILE).to_numpy(dtype=bool, na_value=False)
    n_comp = int(comp.sum())
    note: list[str] = []
    cond = comp.copy()
    condizioni: list[str] = []
    for campo, valori, testo in (("responsabile_invio", codici_invio, "invio per decisione propria"),
                                 ("modalita_arrivo_gruppo", gruppi_arrivo, "arrivo con mezzi propri")):
        if campo in fact_classificata.columns and not _mancante(fact_classificata[campo]).all():
            cond &= _appartiene(fact_classificata[campo], valori)
            condizioni.append(testo)
        else:
            note.append(f"Campo {campo} non disponibile: condizione '{testo}' non applicata.")
    n_aut = int(cond.sum())
    orario = _orario_parametro(par, "orario_spoke")
    if "dt_arrivo" in fact_classificata.columns and fact_classificata["dt_arrivo"].notna().any():
        dentro, _ = _in_orario(fact_classificata["dt_arrivo"], orario, par)
        n_ora = int((cond & dentro).sum())
    else:
        n_ora = n_aut
        note.append("Ora di arrivo non disponibile: condizione sull'orario spoke non applicata.")
    q = _quota(n_ora, n_comp)
    return {
        "compatibili": n_comp,
        "autonomi": n_aut,
        "quota_autonomi": _quota(n_aut, n_comp),
        "autonomi_in_orario_spoke": n_ora,
        "quota_stimata": q,
        "quota_arrotondata": round(q * 20) / 20 if q == q else float("nan"),
        "quota_base_parametro": float(p.get("quota_base", float("nan"))),
        "condizioni": condizioni,
        "orario_spoke": orario,
        "passi": [
            {"passo": "Compatibili", "accessi": n_comp, "quota": 1.0 if n_comp else float("nan")},
            {"passo": "Invio autonomo e mezzi propri", "accessi": n_aut, "quota": _quota(n_aut, n_comp)},
            {"passo": "Arrivo in orario spoke", "accessi": n_ora, "quota": q},
        ],
        "note": note,
    }


def _fasce_orarie(fact: pd.DataFrame, parametri: dict) -> np.ndarray:
    """Fascia per riga: 0 orario spoke, 1 solo hub, 2 fuori orario CdC, 3 ora non disponibile."""
    spoke = _orario_parametro(parametri, "orario_spoke")
    hub = _orario_parametro(parametri, "orario_hub")
    if "dt_arrivo" not in fact.columns:
        return np.full(len(fact), 3, dtype=np.int8)
    in_spoke, disp = _in_orario(fact["dt_arrivo"], spoke, parametri)
    in_hub, _ = _in_orario(fact["dt_arrivo"], hub, parametri)
    return np.select([~disp, in_spoke, in_hub], [3, 0, 1], default=2).astype(np.int8)


_FASCE = ("Orario spoke", "Solo hub", "Fuori orario CdC", "Ora non disponibile")


def _maschera_classi(fact: pd.DataFrame, classi: Sequence[str]) -> np.ndarray:
    return _richiedi_classe(fact).isin(list(classi)).to_numpy(dtype=bool, na_value=False)


def per_orario_cdc(fact_classificata: pd.DataFrame, parametri: dict | str | Path | None = None,
                   classi: Sequence[str] = (COMPATIBILE,), matrice: bool = False) -> pd.DataFrame:
    """Accessi (di default i compatibili) arrivati nell'orario spoke e in quello solo hub.

    Colonne: fascia, accessi, quota, annui. Le fasce "Fuori orario CdC" e "Ora non disponibile"
    compaiono solo se hanno accessi. Con `matrice=True` restituisce invece la matrice giorno x ora
    (vedi `matrice_orario_cdc`).
    """
    if matrice:
        return matrice_orario_cdc(fact_classificata, parametri, classi)
    par = _parametri(parametri)
    sel = _maschera_classi(fact_classificata, classi)
    fasce = _fasce_orarie(fact_classificata, par)[sel]
    conteggi = np.bincount(fasce, minlength=4) if len(fasce) else np.zeros(4, dtype=int)
    giorni = _giorni_periodo(fact_classificata)
    fattore = 365.0 / giorni if giorni else float("nan")
    tot = int(sel.sum())
    righe = [{"fascia": _FASCE[i], "accessi": int(conteggi[i]), "quota": _quota(conteggi[i], tot),
              "annui": conteggi[i] * fattore} for i in range(4) if i < 2 or conteggi[i] > 0]
    df = pd.DataFrame(righe)
    df["fascia"] = df["fascia"].astype("string")
    return df


def matrice_orario_cdc(fact_classificata: pd.DataFrame, parametri: dict | str | Path | None = None,
                       classi: Sequence[str] = (COMPATIBILE,)) -> pd.DataFrame:
    """Matrice giorno della settimana x ora degli arrivi (di default i compatibili).

    Colonne: giorno_settimana (1 lun..7 dom), giorno_nome, ora (0-23), accessi, giorni (quanti di quel
    giorno nel periodo), accessi_medi, in_orario_spoke (cella dentro l'orario spoke, festivi a parte).
    """
    par = _parametri(parametri)
    sel = _maschera_classi(fact_classificata, classi)
    g = np.repeat(np.arange(1, 8), 24)
    o = np.tile(np.arange(24), 7)
    conteggi = np.zeros(7 * 24, dtype=np.int64)
    if "dt_arrivo" in fact_classificata.columns and len(fact_classificata):
        dt = _come_datetime(fact_classificata["dt_arrivo"])[sel].dropna()
        if len(dt):
            cella = dt.dt.day_of_week.to_numpy(dtype=np.int64) * 24 + dt.dt.hour.to_numpy(dtype=np.int64)
            conteggi = np.bincount(cella, minlength=7 * 24)
    n_giorni = np.zeros(7, dtype=np.int64)
    if "dt_arrivo" in fact_classificata.columns:
        tutte = _come_datetime(fact_classificata["dt_arrivo"]).dropna()
        if len(tutte):
            giorni_periodo = pd.date_range(tutte.min().normalize(), tutte.max().normalize(), freq="D")
            n_giorni = np.bincount(giorni_periodo.day_of_week.to_numpy(), minlength=7)
    spoke = _orario_parametro(par, "orario_spoke")
    in_spoke = np.isin(g, spoke["giorni"]) & (o >= spoke["inizio"]) & (o < spoke["fine"])
    gg = n_giorni[g - 1]
    df = pd.DataFrame({
        "giorno_settimana": g.astype("int64"),
        "giorno_nome": pd.array([GIORNI_NOMI[i - 1] for i in g], dtype="string"),
        "ora": o.astype("int64"),
        "accessi": conteggi.astype("int64"),
        "giorni": gg.astype("int64"),
    })
    with np.errstate(invalid="ignore", divide="ignore"):
        df["accessi_medi"] = np.where(gg > 0, conteggi / np.where(gg > 0, gg, 1), np.nan)
    df["in_orario_spoke"] = in_spoke
    return df


def confronta_preset(fact: pd.DataFrame, presets: Sequence[str | Path | dict],
                     parametri: dict | str | Path | None = None) -> dict[str, Any]:
    """Confronto tra preset sulla stessa tabella.

    Restituisce un dizionario:
    - "riepilogo": una riga per preset (accessi per classe e quote, criteri saltati);
    - "incrocio": tabella incrociata delle classi tra i primi due preset (righe = primo, colonne = secondo),
      con totali; None se c'è un solo preset;
    - "concordanza": quota di accessi con la stessa classe nei primi due preset.
    """
    par = _parametri(parametri)
    if not presets:
        raise ValueError("Indicare almeno un preset da confrontare.")
    n = len(fact)
    righe = []
    classi: list[np.ndarray] = []
    nomi: list[str] = []
    for pr_in in presets:
        pr = carica_preset(pr_in)
        esiti, saltati, _ = _valuta(fact, pr, par)
        cl, _ = _classi_e_motivi(esiti, n)
        classi.append(cl)
        nome = pr["nome"]
        while nome in nomi:
            nome += "'"
        nomi.append(nome)
        conteggi = np.bincount(cl, minlength=3) if n else np.zeros(3, dtype=int)
        righe.append({"preset": nome, "etichetta": pr["etichetta"], "accessi": n,
                      "compatibili": int(conteggi[0]), "non_classificabili": int(conteggi[1]),
                      "non_compatibili": int(conteggi[2]), "quota_compatibili": _quota(conteggi[0], n),
                      "quota_non_classificabili": _quota(conteggi[1], n),
                      "quota_non_compatibili": _quota(conteggi[2], n),
                      "criteri_saltati": ", ".join(s["id"] for s in saltati)})
    riepilogo = pd.DataFrame(righe)
    for col in ("preset", "etichetta", "criteri_saltati"):
        riepilogo[col] = riepilogo[col].astype("string")
    incrocio = None
    concordanza = float("nan")
    if len(classi) >= 2:
        a, b = classi[0].astype(np.int64), classi[1].astype(np.int64)
        m = np.bincount(a * 3 + b, minlength=9).reshape(3, 3).astype(np.int64)
        incrocio = pd.DataFrame(m, index=pd.Index(list(CDC_CLASSI), name=nomi[0]),
                                columns=pd.Index(list(CDC_CLASSI), name=nomi[1]))
        incrocio["Totale"] = incrocio.sum(axis=1)
        incrocio.loc["Totale"] = incrocio.sum(axis=0)
        concordanza = _quota(np.trace(m), n)
    return {"riepilogo": riepilogo, "incrocio": incrocio, "concordanza": concordanza}


__all__ = [
    "COMPATIBILE", "NON_CLASSIFICABILE", "NON_COMPATIBILE", "TIPI_CRITERIO", "SE_MANCANTE",
    "elenco_preset", "carica_preset", "modifica_criterio", "tabella_criteri", "valuta_icd9", "valuta_icd9_preset",
    "classifica", "imbuto", "dettaglio_criteri", "riepilogo_classi", "motivi", "scenari", "quota_da_dati",
    "per_orario_cdc", "matrice_orario_cdc", "confronta_preset",
]
