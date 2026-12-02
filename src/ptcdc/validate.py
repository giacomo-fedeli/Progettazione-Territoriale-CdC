"""Rapporto di compatibilità di una tabella di accessi.

Strutture dati condivise (non cambiarne i nomi). La logica è implementata più sotto.
Il rapporto contiene solo conteggi aggregati: mai valori di singoli pazienti.

Per restare veloce con milioni di righe, quote e controlli sulle singole righe si calcolano su un
campione casuale (riproducibile) e i conteggi vengono riportati al totale delle righe, con la nota
"stima". Sono invece esatti su tutta la tabella: numero di righe, periodo, duplicati e sesso incoerente.
Le regole di lettura sono le stesse di `transform.standardizza`.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import codes, parsing, transform
from .mapping import Mappatura
from .schema import CAMPI, CAMPI_PER_NOME, CONSIGLIATO, GRUPPI_TEMPO, GRUPPO_ETA, MODULI, OBBLIGATORIO, Campo

STATI_CAMPO = ("ok", "attenzione", "errore", "assente")
STATI_MODULO = ("attivo", "parziale", "non disponibile")

COMPATIBILE = "compatibile"
CON_LIMITI = "compatibile con limiti"
NON_COMPATIBILE = "non compatibile"
ESITO_OK, ESITO_ATTENZIONE, NON_VALUTABILE = "ok", "attenzione", "non valutabile"

# Soglie del rapporto (si possono cambiare con parametri["validazione"])
_VALIDAZIONE: dict[str, float] = {
    "campione": 200_000,        # righe esaminate per quote e controlli riga per riga
    "quota_ok": 0.95,           # quota di valori validi per lo stato "ok"
    "quota_errore": 0.5,        # sotto questa quota il campo è in "errore" (e non si usa)
    "quota_vuoti": 0.2,         # oltre questa quota di vuoti un campo obbligatorio o consigliato è "attenzione"
}
# Pesi del punteggio 0-100
PESO_OBBLIGATORI, PESO_CONSIGLIATI, PESO_QUALITA = 40, 35, 25
ESITO_GIUNTO_CADAVERE = "9"     # codice EMUR: implica il triage N (nero)
GRUPPO_RICOVERO = "Ricovero"
_RE_CODICE_FISCALE = r"^[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]$"
_RE_CODICE_BREVE = r"^[0-9A-Z]{1,4}$"   # solo codici brevi compaiono nei dettagli dei controlli
_ETICHETTE_GRUPPI = {
    "arrivo": "data e ora di arrivo", "presa_carico": "presa in carico", "dimissione": "dimissione",
    "eta": "età (età, data o anno di nascita)",
}
_IN_GRUPPO: dict[str, str] = {c: g for g, campi in GRUPPI_TEMPO.items() for c in campi}
_IN_GRUPPO.update({c: "eta" for c in GRUPPO_ETA})


@dataclass
class EsitoCampo:
    campo: str
    colonna: str | None
    livello: str
    stato: str
    quota_valida: float | None = None
    quota_vuoti: float | None = None
    note: list[str] = field(default_factory=list)


@dataclass
class EsitoModulo:
    modulo: str
    etichetta: str
    stato: str
    motivo: str


@dataclass
class Rapporto:
    righe: int
    colonne: int
    campi: list[EsitoCampo] = field(default_factory=list)
    moduli: list[EsitoModulo] = field(default_factory=list)
    controlli: list[dict] = field(default_factory=list)
    punteggio: int = 0
    verdetto: str = "non compatibile"
    periodo: tuple | None = None

    def tabella_campi(self) -> pd.DataFrame:
        return pd.DataFrame([vars(c) for c in self.campi])

    def tabella_moduli(self) -> pd.DataFrame:
        return pd.DataFrame([vars(m) for m in self.moduli])

    def tabella_controlli(self) -> pd.DataFrame:
        return pd.DataFrame(self.controlli)


# --------------------------------------------------------------------------------------------
# Strumenti
# --------------------------------------------------------------------------------------------

def _soglie(parametri: Mapping | None) -> dict[str, float]:
    out = dict(_VALIDAZIONE)
    extra = (parametri or {}).get("validazione") if isinstance(parametri, Mapping) else None
    if isinstance(extra, Mapping):
        for k, v in extra.items():
            if k in out and v is not None:
                out[k] = float(v.get("valore") if isinstance(v, Mapping) else v)
    return out


def _quota(x: float) -> str:
    return f"{100 * x:.1f}%".replace(".", ",")


def _numero(x: float) -> str:
    return f"{int(round(x)):,}".replace(",", ".")


class _Contesto:
    """Campione, sorgente e tempi già ricostruiti, condivisi tra i controlli."""

    def __init__(self, df: pd.DataFrame, mappatura: Mappatura, parametri: dict, soglie: dict[str, float]):
        self.df = df
        self.mappatura = mappatura
        self.parametri = parametri
        self.soglie = soglie
        self.n = len(df)
        m = int(soglie["campione"])
        if m > 0 and self.n > m:
            idx = np.sort(np.random.default_rng(0).choice(self.n, size=m, replace=False))
            self.campione = df.iloc[idx]
        else:
            self.campione = df
        self.m = len(self.campione)
        self.stima = self.m < self.n
        self.fattore = self.n / self.m if self.m else 1.0
        self.src = transform.Sorgente(self.campione, mappatura)
        opzioni = dict(mappatura.opzioni or {})
        self.giorno_prima = transform.giorno_prima(opzioni)
        self.decimale = transform.separatore_decimale(opzioni)
        self.arrivo = transform.tempo_evento(self.src, "arrivo", self.giorno_prima)
        rif = self.arrivo.dt.where(self.arrivo.ora_nota)
        self.presa = transform.tempo_evento(self.src, "presa_carico", self.giorno_prima, riferimento=rif)
        rif_dim = self.presa.dt.where(self.presa.ora_nota).fillna(rif)
        self.dimissione = transform.tempo_evento(self.src, "dimissione", self.giorno_prima, riferimento=rif_dim)
        self._residenza: pd.DataFrame | None = None

    def conteggio(self, k: int) -> int:
        """Conteggio sul campione riportato al totale delle righe."""
        return int(round(k * self.fattore))

    def nota_stima(self) -> str:
        return f"stima su un campione di {_numero(self.m)} righe" if self.stima else ""

    def residenza(self) -> pd.DataFrame | None:
        if self._residenza is None and self.src.ha("comune_residenza"):
            self._residenza = transform.risolvi_residenza(self.src.colonna("comune_residenza"))
        return self._residenza


def _evento(ctx: _Contesto, gruppo: str) -> transform.Evento:
    return {"arrivo": ctx.arrivo, "presa_carico": ctx.presa, "dimissione": ctx.dimissione}[gruppo]


# --------------------------------------------------------------------------------------------
# Campi
# --------------------------------------------------------------------------------------------

def _valori_validi(campo: Campo, s: pd.Series, ctx: _Contesto, note: list[str]) -> np.ndarray:
    """Maschera dei valori convertibili o riconosciuti (sulle righe del campione)."""
    nome, tipo = campo.nome, campo.tipo
    if nome == "comune_residenza":
        res = ctx.residenza()
        tipi = res["tipo"].to_numpy(dtype=object)
        metodi = res["metodo"].value_counts()
        estero = int((tipi == transform.RES_ESTERO).sum())
        dettagli = [f"{_quota(estero / max(len(s), 1))} estero"] if estero else []
        for metodo in ("codice storico", "zeri aggiunti", "nome"):
            if int(metodi.get(metodo, 0)):
                dettagli.append(f"{_quota(int(metodi.get(metodo, 0)) / max(len(s), 1))} con {metodo}")
        if dettagli:
            note.append("riconosciuti: " + ", ".join(dettagli))
        return np.isin(tipi, [transform.RES_ITALIA, transform.RES_ESTERO])
    if nome in ("diagnosi_principale", "diagnosi_secondaria"):
        numeri = transform._numeri_nella_colonna(s)
        if numeri:
            note.append(f"{_quota(numeri / max(len(s), 1))} scritti come numero: possibili zeri iniziali persi")
        return codes.icd9_valido(codes.normalizza_icd9(s)).to_numpy(dtype=bool)
    if campo.sistema_codifica:
        sistema = campo.sistema_codifica
        variante, quota = transform.variante_campo(nome, s, ctx.mappatura)
        if variante:
            note.append(f"codifica «{variante}» ({_quota(quota)} dei valori)")
        else:
            note.append("codifica non riconosciuta")
        return ~codes.codice_sconosciuto(sistema, s).to_numpy(dtype=bool)
    if nome == "ticket":
        centesimi = ctx.mappatura.opzioni.get("ticket_in_centesimi") if ctx.mappatura.opzioni else None
        if centesimi is None and transform.sembra_centesimi(s):
            note.append("valori di 7 cifre: letti come centesimi")
        return np.isfinite(parsing.parse_numero(s, ctx.decimale).to_numpy(dtype="float64"))
    if tipo == parsing.TIPO_DATA_ORA:
        return parsing.parse_datetime(s, ctx.giorno_prima).notna().to_numpy(dtype=bool)
    if tipo == parsing.TIPO_DATA:
        return parsing.parse_data(s, ctx.giorno_prima).notna().to_numpy(dtype=bool)
    if tipo == parsing.TIPO_ORA:
        return parsing.parse_ora(s).notna().to_numpy(dtype=bool)
    if tipo in (parsing.TIPO_INTERO, parsing.TIPO_NUMERO):
        x = parsing.parse_numero(s, ctx.decimale).to_numpy(dtype="float64")
        ok = np.isfinite(x)
        if tipo == parsing.TIPO_INTERO:
            ok &= np.floor(np.where(ok, x, 0)) == np.where(ok, x, 0)
        if nome == "anno_nascita" and not ok.any():
            ok = parsing.parse_datetime(s, ctx.giorno_prima).notna().to_numpy(dtype=bool)
        return ok
    pieni = ~parsing.vuoti(s)
    if nome == "id_paziente":
        t = parsing.a_testo(s).str.upper()
        cf = int(t.str.fullmatch(_RE_CODICE_FISCALE).fillna(False).sum())
        if cf:
            note.append(f"{_quota(cf / max(int(pieni.sum()), 1))} sembrano codici fiscali: vanno pseudonimizzati")
    if nome == "codice_struttura":
        note.append(f"{parsing.a_testo(s).nunique()} codici distinti" + (" nel campione" if ctx.stima else ""))
    return pieni


def _esito_campo(campo: Campo, ctx: _Contesto, mappati: set[str]) -> EsitoCampo:
    soglie = ctx.soglie
    colonna = (ctx.mappatura.colonne or {}).get(campo.nome) or None
    gruppo = _IN_GRUPPO.get(campo.nome)
    if not colonna:
        note: list[str] = []
        alternative = [c for c in (GRUPPI_TEMPO.get(gruppo, ()) if gruppo != "eta" else GRUPPO_ETA)
                       if c != campo.nome and c in mappati] if gruppo else []
        if alternative:
            note.append("non serve: c'è " + ", ".join(f"«{a}»" for a in alternative))
        elif campo.nome == "codice_struttura":
            note.append("tutti gli accessi a una sola struttura")
        elif campo.nome == "id_accesso":
            note.append("viene generato")
        return EsitoCampo(campo.nome, None, campo.livello, "assente", None, None, note)
    if campo.nome in ctx.src.non_trovate:
        return EsitoCampo(campo.nome, str(colonna), campo.livello, "errore", None, None,
                          [f"colonna «{colonna}» non trovata nella tabella"])
    s = ctx.src.colonna(campo.nome)
    pieni = ~parsing.vuoti(s)
    m = len(s)
    quota_vuoti = float(1 - pieni.mean()) if m else None
    note = []
    if not pieni.any():
        stato = "errore" if campo.livello == OBBLIGATORIO else "attenzione"
        return EsitoCampo(campo.nome, str(colonna), campo.livello, stato, None, quota_vuoti, ["colonna vuota"])
    validi = _valori_validi(campo, s, ctx, note) & pieni
    quota_valida = float(validi.sum() / pieni.sum())
    non_validi = int(pieni.sum() - validi.sum())
    if non_validi:
        note.insert(0, f"{_numero(ctx.conteggio(non_validi))} valori non leggibili o non previsti"
                    + (" (stima)" if ctx.stima else ""))
    if campo.nome == "id_accesso":
        doppi = int(parsing.a_testo(ctx.df[colonna]).duplicated(keep="first").sum()) if colonna in ctx.df else 0
        if doppi:
            note.append(f"{_numero(doppi)} identificativi ripetuti: resi unici")
    if quota_valida >= soglie["quota_ok"]:
        stato = "ok"
    elif quota_valida >= soglie["quota_errore"]:
        stato = "attenzione"
    else:
        stato = "errore"
    if (stato == "ok" and campo.livello in (OBBLIGATORIO, CONSIGLIATO) and quota_vuoti is not None
            and quota_vuoti > soglie["quota_vuoti"]):
        stato = "attenzione"
        note.append(f"molti valori vuoti ({_quota(quota_vuoti)})")
    return EsitoCampo(campo.nome, str(colonna), campo.livello, stato, quota_valida, quota_vuoti, note)


# --------------------------------------------------------------------------------------------
# Requisiti e moduli
# --------------------------------------------------------------------------------------------

def _quota_gruppo(gruppo: str, ctx: _Contesto, esiti: dict[str, EsitoCampo]) -> float:
    """Quota utilizzabile di un gruppo (0 se non c'è o non serve per le durate)."""
    if gruppo == "eta":
        quote = [esiti[c].quota_valida or 0.0 for c in GRUPPO_ETA if esiti[c].stato in ("ok", "attenzione")]
        return max(quote, default=0.0)
    ev = _evento(ctx, gruppo)
    campi = GRUPPI_TEMPO[gruppo]
    if not ev.mappato or any(esiti[c].stato == "errore" for c in campi if esiti[c].colonna):
        return 0.0
    if gruppo == "arrivo":
        return float(ev.data.notna().mean()) if ctx.m else 0.0
    if not ev.con_orario:
        return 0.0
    quote = [esiti[c].quota_valida for c in campi if esiti[c].quota_valida is not None]
    return min(quote) if quote else 0.0


def _usabile(nome: str, ctx: _Contesto, esiti: dict[str, EsitoCampo]) -> bool:
    if nome in GRUPPI_TEMPO or nome == "eta":
        return _quota_gruppo(nome, ctx, esiti) >= ctx.soglie["quota_errore"]
    e = esiti.get(nome)
    return e is not None and e.stato in ("ok", "attenzione")


def _etichetta_requisito(alternative: tuple[str, ...]) -> str:
    parti = [_ETICHETTE_GRUPPI.get(a) or CAMPI_PER_NOME[a].etichetta.lower() for a in alternative]
    return " o ".join(parti)


def _moduli(ctx: _Contesto, esiti: dict[str, EsitoCampo]) -> list[EsitoModulo]:
    out: list[EsitoModulo] = []
    for m in MODULI:
        mancano = [r for r in m.requisiti if not any(_usabile(a, ctx, esiti) for a in r)]
        consigliati = [r for r in m.consigliati if not any(_usabile(a, ctx, esiti) for a in r)]
        if mancano:
            stato, motivo = "non disponibile", "manca: " + "; ".join(_etichetta_requisito(r) for r in mancano)
        elif consigliati:
            stato, motivo = "parziale", "senza: " + "; ".join(_etichetta_requisito(r) for r in consigliati)
        else:
            stato, motivo = "attivo", "tutti i campi necessari sono presenti"
        out.append(EsitoModulo(m.nome, m.etichetta, stato, motivo))
    return out


# --------------------------------------------------------------------------------------------
# Controlli logici
# --------------------------------------------------------------------------------------------

def _controllo(nome: str, conteggio: int | None, dettaglio: str = "", valutabile: bool = True) -> dict:
    if not valutabile:
        return {"controllo": nome, "esito": NON_VALUTABILE, "conteggio": None, "dettaglio": dettaglio}
    esito = ESITO_ATTENZIONE if conteggio else ESITO_OK
    return {"controllo": nome, "esito": esito, "conteggio": int(conteggio or 0), "dettaglio": dettaglio}


def _dettaglio(*parti: str) -> str:
    return "; ".join(p for p in parti if p)


def _codici_brevi(valori: pd.Series, maschera: np.ndarray, massimo: int = 5) -> str:
    """Fino a `massimo` codici non previsti (solo codici brevi, mai testi lunghi) con il loro conteggio."""
    t = parsing.a_testo(valori[maschera]).str.upper()
    t = t[t.str.fullmatch(_RE_CODICE_BREVE).fillna(False).to_numpy(dtype=bool)]
    if t.empty:
        return ""
    conta = t.value_counts().head(massimo)
    return "valori: " + ", ".join(f"«{k}»" for k in conta.index)


def _controlli_tempi(ctx: _Contesto) -> list[dict]:
    out: list[dict] = []
    arr, pc, dim = ctx.arrivo, ctx.presa, ctx.dimissione
    stima = ctx.nota_stima()
    att = transform.durata_minuti(pc.dt, arr.dt, arr.ora_nota & pc.ora_nota)
    perm = transform.durata_minuti(dim.dt, arr.dt, arr.ora_nota & dim.ora_nota)
    trat = transform.durata_minuti(dim.dt, pc.dt, pc.ora_nota & dim.ora_nota)
    valutabile = arr.con_orario and (pc.con_orario or dim.con_orario)
    negative = (att < 0) | (perm < 0) | (trat < 0)
    out.append(_controllo("Ordine dei tempi (arrivo, presa in carico, dimissione)",
                          ctx.conteggio(int(negative.sum())),
                          _dettaglio("durate negative", stima), valutabile))
    soglia_att = float(transform.valore_parametro(ctx.parametri, "tempi.attesa_plausibile_max_ore"))
    soglia_perm = float(transform.valore_parametro(ctx.parametri, "tempi.permanenza_plausibile_max_ore"))
    out.append(_controllo(f"Attese oltre {soglia_att:g} ore", ctx.conteggio(int((att > soglia_att * 60).sum())),
                          stima, arr.con_orario and pc.con_orario))
    out.append(_controllo(f"Permanenze oltre {soglia_perm:g} ore",
                          ctx.conteggio(int((perm > soglia_perm * 60).sum())), stima, arr.con_orario and dim.con_orario))
    if arr.mappato and arr.solo_data:
        out.append(_controllo("Arrivi senza ora", ctx.conteggio(arr.solo_data),
                              _dettaglio("ore, turni e durate vuoti per questi accessi", stima)))
    return out


def _controlli_righe_intere(ctx: _Contesto) -> list[dict]:
    """Controlli che confrontano righe diverse: sempre su tutta la tabella."""
    out: list[dict] = []
    tutta = transform.Sorgente(ctx.df, ctx.mappatura)
    if not tutta.ha("id_paziente"):
        out.append(_controllo("Accessi duplicati (struttura, paziente, istante di arrivo)", None,
                              "manca l'identificativo del paziente", False))
        out.append(_controllo("Sesso diverso per lo stesso paziente", None,
                              "manca l'identificativo del paziente", False))
        return out
    paziente = pd.factorize(tutta.colonna("id_paziente"), use_na_sentinel=True)[0]
    parti = {"p": paziente}
    for campo in ("codice_struttura", *GRUPPI_TEMPO["arrivo"]):
        if tutta.ha(campo):
            parti[campo] = pd.factorize(tutta.colonna(campo), use_na_sentinel=True)[0]
    tempo = [c for c in GRUPPI_TEMPO["arrivo"] if c in parti]
    if tempo:
        chiave = pd.DataFrame(parti)
        valida = (paziente >= 0) & np.all(chiave[tempo].to_numpy() >= 0, axis=1)
        doppi = int((chiave.duplicated(keep="first").to_numpy(dtype=bool) & valida).sum())
        out.append(_controllo("Accessi duplicati (struttura, paziente, istante di arrivo)", doppi,
                              "righe ripetute oltre la prima"))
    else:
        out.append(_controllo("Accessi duplicati (struttura, paziente, istante di arrivo)", None,
                              "manca l'arrivo", False))
    if tutta.ha("sesso"):
        sesso = pd.factorize(codes.normalizza_codice("sesso", tutta.colonna("sesso")), use_na_sentinel=True)[0]
        ok = (paziente >= 0) & (sesso >= 0)
        coppie = np.unique(paziente[ok].astype("int64") * 4 + sesso[ok])
        n_sessi = np.bincount(coppie // 4, minlength=int(paziente.max()) + 1 if len(paziente) else 1)
        incoerenti = (paziente >= 0) & (n_sessi[np.clip(paziente, 0, None)] > 1)
        out.append(_controllo("Sesso diverso per lo stesso paziente", int(incoerenti.sum()),
                              f"{_numero(int((n_sessi > 1).sum()))} pazienti"))
    else:
        out.append(_controllo("Sesso diverso per lo stesso paziente", None, "manca il sesso", False))
    return out


def _controlli_accesso(ctx: _Contesto) -> list[dict]:
    out: list[dict] = []
    src, stima = ctx.src, ctx.nota_stima()
    esito = codes.normalizza_codice("esito", src.colonna("esito")) if src.ha("esito") else None
    if esito is not None and src.ha("reparto_ricovero"):
        ricovero = codes.decodifica("esito", esito, "gruppo").eq(GRUPPO_RICOVERO).fillna(False).to_numpy(dtype=bool)
        reparto = ~parsing.vuoti(src.colonna("reparto_ricovero"))
        out.append(_controllo("Reparto indicato senza ricovero", ctx.conteggio(int((reparto & ~ricovero).sum())), stima))
        out.append(_controllo("Ricovero senza reparto", ctx.conteggio(int((ricovero & ~reparto).sum())), stima))
    else:
        out.append(_controllo("Reparto e ricovero coerenti", None, "manca l'esito o il reparto", False))
    if esito is not None and src.ha("triage_ingresso"):
        triage = src.colonna("triage_ingresso")
        variante, _ = transform.variante_campo("triage_ingresso", triage, ctx.mappatura)
        livello = codes.livello_triage(triage, variante, transform.livelli_da_colore(ctx.parametri))
        cadavere = esito.eq(ESITO_GIUNTO_CADAVERE).fillna(False).to_numpy(dtype=bool)
        tab = codes.tabella_codifica("triage", variante) if variante else None
        con_nero = tab is not None and bool((tab["livello"] == 0).fillna(False).any())
        diverso = cadavere & livello.notna().to_numpy(dtype=bool) & livello.ne(0).fillna(False).to_numpy(dtype=bool)
        out.append(_controllo("Giunto cadavere con triage diverso da N", ctx.conteggio(int(diverso.sum())),
                              _dettaglio("esito 9 con triage in ingresso non nero", stima), con_nero))
    else:
        out.append(_controllo("Giunto cadavere con triage diverso da N", None, "manca l'esito o il triage", False))
    eta, _ = transform.calcola_eta(src, ctx.arrivo.data, ctx.giorno_prima, ctx.decimale)
    eta_max = float(transform.valore_parametro(ctx.parametri, "eta.eta_massima_plausibile"))
    if any(src.ha(c) for c in GRUPPO_ETA):
        fuori = int((np.isfinite(eta) & ((eta < 0) | (eta > eta_max))).sum())
        out.append(_controllo(f"Età fuori dall'intervallo 0-{eta_max:g} anni", ctx.conteggio(fuori), stima))
    else:
        out.append(_controllo(f"Età fuori dall'intervallo 0-{eta_max:g} anni", None, "manca l'età", False))
    for campo, sistema in transform.SISTEMA_CAMPO.items():
        if not src.ha(campo):
            continue
        s = src.colonna(campo)
        ignoto = codes.codice_sconosciuto(sistema, s).to_numpy(dtype=bool)
        out.append(_controllo(f"Codici non previsti: {campo}", ctx.conteggio(int(ignoto.sum())),
                              _dettaglio(_codici_brevi(s, ignoto) if ignoto.any() else "", stima)))
    res = ctx.residenza()
    if res is not None:
        tipi = res["tipo"].to_numpy(dtype=object)
        non_validi = tipi == transform.RES_NON_VALIDA
        out.append(_controllo("Comuni di residenza non riconosciuti", ctx.conteggio(int(non_validi.sum())),
                              _dettaglio(f"mancanti {_numero(ctx.conteggio(int((tipi == transform.RES_MANCANTE).sum())))}",
                                         stima)))
    else:
        out.append(_controllo("Comuni di residenza non riconosciuti", None, "manca il comune di residenza", False))
    for campo in ("n_prestazioni", "valore_prestazioni"):
        if src.ha(campo):
            x = parsing.parse_numero(src.colonna(campo), ctx.decimale).to_numpy(dtype="float64")
            out.append(_controllo(f"Valori non positivi: {campo}", ctx.conteggio(int((x <= 0).sum())), stima))
    return out


# --------------------------------------------------------------------------------------------
# Rapporto
# --------------------------------------------------------------------------------------------

def _periodo(ctx: _Contesto) -> tuple | None:
    """Prima e ultima data di arrivo su tutta la tabella."""
    if not ctx.arrivo.mappato:
        return None
    if ctx.stima:
        tutta = transform.Sorgente(ctx.df, ctx.mappatura)
        if tutta.ha("data_arrivo"):
            date = parsing.parse_data(tutta.colonna("data_arrivo"), ctx.giorno_prima)
            if tutta.ha("dt_arrivo"):
                date = date.fillna(parsing.parse_data(tutta.colonna("dt_arrivo"), ctx.giorno_prima))
        elif tutta.ha("dt_arrivo"):
            date = parsing.parse_data(tutta.colonna("dt_arrivo"), ctx.giorno_prima)
        else:
            return None
    else:
        date = ctx.arrivo.data
    date = date.dropna()
    if date.empty:
        return None
    return (date.min().date(), date.max().date())


def _punteggio(ctx: _Contesto, esiti: dict[str, EsitoCampo], controlli: list[dict]) -> tuple[int, float]:
    q_arrivo = _quota_gruppo("arrivo", ctx, esiti)
    unita: list[float] = []
    for gruppo in ("presa_carico", "dimissione", "eta"):
        unita.append(_quota_gruppo(gruppo, ctx, esiti))
    unita.append(q_arrivo if ctx.arrivo.con_orario else 0.0)          # ora di arrivo
    for c in CAMPI:
        if c.livello == CONSIGLIATO and c.nome not in _IN_GRUPPO:
            e = esiti[c.nome]
            unita.append((e.quota_valida or 0.0) if e.stato in ("ok", "attenzione") else 0.0)
    quote = [e.quota_valida for e in esiti.values() if e.quota_valida is not None and e.stato != "errore"]
    problemi = sum(c["conteggio"] or 0 for c in controlli if c["esito"] == ESITO_ATTENZIONE)
    qualita = (float(np.mean(quote)) if quote else 0.0) * (1 - min(1.0, problemi / ctx.n if ctx.n else 0.0))
    qualita *= q_arrivo                       # senza arrivo leggibile la qualità degli altri campi conta poco
    totale = PESO_OBBLIGATORI * q_arrivo + PESO_CONSIGLIATI * float(np.mean(unita)) + PESO_QUALITA * qualita
    return int(max(0, min(100, round(totale)))), q_arrivo


def rapporto_compatibilita(df: pd.DataFrame, mappatura: Mappatura, parametri: dict | None = None) -> Rapporto:
    """Rapporto di compatibilità: stato dei campi, analisi abilitate, controlli logici, punteggio e verdetto.

    - "non compatibile" solo se manca o non si legge la data di arrivo;
    - "compatibile" se l'arrivo si legge quasi sempre, nessun campo è in errore e tutte le analisi sono possibili;
    - altrimenti "compatibile con limiti".
    `parametri` (facoltativo): soglie di plausibilità e sezione facoltativa `validazione` (campione, quote).
    Vedi docs/sviluppo/architettura.md §3.5.
    """
    par = transform._parametri(parametri)
    soglie = _soglie(par)
    ctx = _Contesto(df, mappatura, par, soglie)
    mappati = {c for c in (mappatura.colonne or {}) if (mappatura.colonne or {}).get(c)}
    esiti = {c.nome: _esito_campo(c, ctx, mappati) for c in CAMPI}
    moduli = _moduli(ctx, esiti)
    controlli = _controlli_tempi(ctx) + _controlli_righe_intere(ctx) + _controlli_accesso(ctx)
    punteggio, q_arrivo = _punteggio(ctx, esiti, controlli)
    if q_arrivo < soglie["quota_errore"]:
        verdetto = NON_COMPATIBILE
    elif (q_arrivo >= soglie["quota_ok"] and all(m.stato != "non disponibile" for m in moduli)
          and all(e.stato != "errore" for e in esiti.values())):
        verdetto = COMPATIBILE
    else:
        verdetto = CON_LIMITI
    if verdetto == NON_COMPATIBILE:
        for nome in GRUPPI_TEMPO["arrivo"][:2]:
            e = esiti[nome]
            if e.stato == "assente" and not any(esiti[a].colonna for a in GRUPPI_TEMPO["arrivo"]):
                e.note.append("serve la data di arrivo (con l'ora, se possibile)")
    return Rapporto(righe=ctx.n, colonne=int(df.shape[1]), campi=[esiti[c.nome] for c in CAMPI], moduli=moduli,
                    controlli=controlli, punteggio=punteggio, verdetto=verdetto, periodo=_periodo(ctx))

