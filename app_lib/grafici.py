"""Opzioni ECharts pronte per `st.echarts_chart`, a partire da tabelle già aggregate.

Ogni funzione restituisce un dizionario di opzioni; `mostra(opzioni, alt=...)` lo disegna.

    from app_lib import grafici

    mensile = kpi.serie_mensile(fact)                       # anno_mese, accessi, ...
    mensile["Mese"] = mensile["anno_mese"].map(formati.mese_anno)
    grafici.mostra(grafici.barre(mensile.rename(columns={"accessi": "Accessi"}), "Mese", "Accessi"),
                   alt="Accessi per mese: picco a gennaio")

Regole comuni:
- i nomi delle colonne dei valori diventano i nomi delle serie (legenda e tooltip): rinominarle prima
  in italiano ("Accessi", "Attesa mediana", ...);
- l'asse delle categorie è sempre testo; le date diventano "gg/mm/aaaa" (vedi `formati.data`);
- i tooltip mostrano i numeri già scritti all'italiana (`formato`: "numero", "intero", "decimale",
  "percentuale", "euro", "minuti", "ore" oppure una funzione, vedi `formati.FORMATI`);
- i colori seguono la palette del tema; per il triage usare `colori_triage()` (colori fissi);
- i dati vanno in `dataset.source` quando possibile; sankey, imbuto, torta e piramide usano `series.data`
  (poche voci).
"""
from __future__ import annotations

import html
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from app_lib import formati

ALTEZZA = 360
COLORE_MANCANTE = "#94A3B8"     # grigio per "non indicato" / valori mancanti
SUFFISSO_TESTO = " (testo)"     # colonne nascoste con il valore già formattato, usate dai tooltip
COLORI_CLASSI_CDC: dict[str, str] = {
    # Classi CdC: verde = compatibile, ambra = dubbio, grigio-blu = non compatibile
    "Compatibile": "#15803D", "Non classificabile": "#D97706", "Non compatibile": "#64748B",
}

Formato = str | Callable[[Any], str] | None


# --------------------------------------------------------------------------------------------
# Colori
# --------------------------------------------------------------------------------------------

def colori_triage(variante: str | None = None, per: str = "codice") -> dict[str, str]:
    """Colori fissi del triage dalla codifica di ptcdc: {codice: "#RRGGBB"} (o {etichetta: colore}).

    `variante`: variante del triage (es. "colori_4", "numerico_5"; vedi `risultato.meta["triage_sistema"]`);
    None = variante predefinita. Con `per="etichetta"` le chiavi sono le etichette ("Rosso", "Verde", ...).
    Le chiavi "Non indicato" e "" hanno il grigio dei valori mancanti.
    """
    from ptcdc import codes

    tab = codes.tabella_codifica("triage", variante)
    chiavi = tab["codice" if per == "codice" else "etichetta"].astype(str).tolist()
    out = dict(zip(chiavi, tab["colore"].astype(str).tolist(), strict=True))
    out.setdefault("Non indicato", COLORE_MANCANTE)
    out.setdefault("", COLORE_MANCANTE)
    return out


def etichette_triage(variante: str | None = None) -> dict[str, str]:
    """Codice di triage -> etichetta ("V" -> "Verde")."""
    from ptcdc import codes

    tab = codes.tabella_codifica("triage", variante)
    return dict(zip(tab["codice"].astype(str), tab["etichetta"].astype(str), strict=True))


def palette(tipo: str = "categorica") -> list[str]:
    """Colori del tema corrente (`tipo`: "categorica" o "sequenziale") letti da .streamlit/config.toml."""
    modo = "dark" if _tema_scuro() else "light"
    nome = "chartCategoricalColors" if tipo == "categorica" else "chartSequentialColors"
    try:
        colori = st.get_option(f"theme.{modo}.{nome}") or st.get_option(f"theme.{nome}")
    except Exception:  # opzione non disponibile in questa versione
        colori = None
    if colori:
        return list(colori)
    if tipo == "categorica":
        return ["#0F766E", "#2563EB", "#7C3AED", "#D97706", "#BE123C", "#0284C7", "#64748B", "#65A30D"]
    return ["#F0FDFA", "#CCFBF1", "#99F6E4", "#5EEAD4", "#2DD4BF", "#14B8A6", "#0D9488", "#0F766E", "#115E59",
            "#134E4A"]


def _tema_scuro() -> bool:
    try:
        tema = st.context.theme
        return getattr(tema, "type", None) == "dark"
    except Exception:  # fuori da una sessione Streamlit
        return False


# --------------------------------------------------------------------------------------------
# Strumenti interni
# --------------------------------------------------------------------------------------------

def _testo_categoria(s: pd.Series) -> list[str]:
    if pd.api.types.is_datetime64_any_dtype(s):
        return [formati.data(x) for x in s.tolist()]
    return [formati.MANCANTE if formati.mancante(x) else str(x) for x in s.tolist()]


def _numeri(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce").astype("float64")


def _valore_json(x: Any) -> float | None:
    """Numero pronto per series.data (niente NaN, niente tipi numpy)."""
    if formati.mancante(x):
        return None
    v = float(x)
    return v if np.isfinite(v) else None


def _sorgente(df: pd.DataFrame, x: str, ys: Sequence[str], formato: Formato) -> tuple[pd.DataFrame, list[int]]:
    """Dataset con la categoria come testo, i valori numerici e una colonna di testo formattato per valore.

    Restituisce (dataframe, indici delle colonne di testo nello stesso ordine di `ys`).
    """
    fmt = formati.formattatore(formato)
    src = pd.DataFrame({x: pd.array(_testo_categoria(df[x]), dtype="string")})
    for y in ys:
        src[y] = _numeri(df[y]).to_numpy()
    for y in ys:
        src[f"{y}{SUFFISSO_TESTO}"] = pd.array([fmt(v) for v in src[y].tolist()], dtype="string")
    indici = [1 + len(ys) + i for i in range(len(ys))]
    return src, indici


def _tooltip_asse(nomi: Sequence[str], indici: Sequence[int]) -> dict:
    righe = "<br/>".join(f"{html.escape(str(n))}: <b>{{@[{i}]}}</b>" for n, i in zip(nomi, indici, strict=True))
    return {"trigger": "axis", "formatter": "{b}<br/>" + righe}


def _legenda(n_serie: int) -> dict:
    return {"show": n_serie > 1, "type": "scroll", "top": 0}


def _colore(colori: Mapping[str, str] | Sequence[str] | None, nome: str, i: int) -> str | None:
    if colori is None:
        return None
    if isinstance(colori, Mapping):
        return colori.get(str(nome))
    return list(colori)[i % len(colori)] if len(colori) else None


def _da_lunga(df: pd.DataFrame, x: str, y: str, serie: str) -> tuple[pd.DataFrame, list[str]]:
    """Tabella lunga (x, serie, y) -> larga (x, una colonna per serie), nell'ordine di comparsa."""
    ordine_x = list(dict.fromkeys(df[x].tolist()))
    ordine_s = [str(s) for s in dict.fromkeys(df[serie].tolist())]
    larga = (df.assign(**{serie: df[serie].astype(str)})
             .pivot_table(index=x, columns=serie, values=y, aggfunc="sum", observed=True, sort=False))
    larga = larga.reindex(index=ordine_x, columns=ordine_s).reset_index()
    larga.columns = [str(c) for c in larga.columns]
    return larga, ordine_s


# --------------------------------------------------------------------------------------------
# Grafici cartesiani
# --------------------------------------------------------------------------------------------

def barre(df: pd.DataFrame, x: str, y: str | Sequence[str], serie: str | None = None, orizzontale: bool = False,
          impilate: bool = False, colori: Mapping[str, str] | Sequence[str] | None = None,
          formato: Formato = None, titolo_valori: str | None = None, etichette: bool = False) -> dict:
    """Grafico a barre.

    - `x`: colonna delle categorie; `y`: colonna (o elenco di colonne) dei valori;
    - `serie`: colonna che divide i valori in serie (tabella "lunga": x, serie, y);
    - `orizzontale`: categorie sull'asse verticale, la prima riga in alto (utile per le classifiche);
    - `impilate`: serie impilate;
    - `colori`: {nome serie: colore} o elenco di colori per le serie; con una sola serie e un dizionario
      le cui chiavi sono le categorie (es. `colori_triage()`), ogni barra prende il suo colore;
    - `formato`: formato dei numeri nei tooltip ed etichette (vedi `formati.FORMATI`);
    - `etichette`: mostra il valore sopra (o accanto a) ogni barra.
    """
    ys = [y] if isinstance(y, str) else list(y)
    if serie is not None:
        if len(ys) != 1:
            raise ValueError("Con `serie` serve una sola colonna di valori.")
        df, ys = _da_lunga(df, x, ys[0], serie)
    asse_cat = {"type": "category", "axisLabel": {"width": 160, "overflow": "truncate"}}
    asse_val: dict[str, Any] = {"type": "value"}
    if titolo_valori:
        asse_val.update({"name": titolo_valori, "nameLocation": "middle", "nameGap": 40})
    if orizzontale:
        asse_cat["inverse"] = True
    fmt = formati.formattatore(formato)
    categorie = _testo_categoria(df[x])
    per_categoria = (len(ys) == 1 and isinstance(colori, Mapping) and serie is None
                     and any(str(c) in colori for c in categorie))
    if per_categoria:
        # Un colore per barra (es. triage): dati in series.data con colore e tooltip per voce
        valori = _numeri(df[ys[0]]).tolist()
        dati = []
        for cat, v in zip(categorie, valori, strict=True):
            voce: dict[str, Any] = {"value": _valore_json(v),
                                    "itemStyle": {"color": colori.get(cat, COLORE_MANCANTE)},  # type: ignore[union-attr]
                                    "tooltip": {"formatter": f"{html.escape(cat)}<br/>{html.escape(ys[0])}: "
                                                             f"<b>{html.escape(fmt(v))}</b>"}}
            if etichette:
                voce["label"] = {"show": True, "formatter": fmt(v),
                                 "position": "right" if orizzontale else "top"}
            dati.append(voce)
        asse_cat["data"] = categorie
        return {
            "tooltip": {"trigger": "item"},
            "xAxis": asse_val if orizzontale else asse_cat,
            "yAxis": asse_cat if orizzontale else asse_val,
            "series": [{"type": "bar", "name": ys[0], "data": dati}],
        }
    src, indici = _sorgente(df, x, ys, formato)
    series = []
    for i, nome in enumerate(ys):
        s: dict[str, Any] = {"type": "bar", "name": nome,
                             "encode": {"x": nome, "y": x} if orizzontale else {"x": x, "y": nome}}
        if impilate:
            s["stack"] = "totale"
        colore = _colore(colori, nome, i)
        if colore:
            s["itemStyle"] = {"color": colore}
        if etichette:
            s["label"] = {"show": True, "position": "right" if orizzontale else "top",
                          "formatter": f"{{@[{indici[i]}]}}"}
        series.append(s)
    return {
        "legend": _legenda(len(ys)),
        "tooltip": _tooltip_asse(ys, indici),
        "dataset": {"source": src},
        "xAxis": asse_val if orizzontale else asse_cat,
        "yAxis": asse_cat if orizzontale else asse_val,
        "series": series,
    }


def linee(df: pd.DataFrame, x: str, y_list: str | Sequence[str], area: bool = False, zoom: bool = True,
          formato: Formato = None, colori: Mapping[str, str] | Sequence[str] | None = None,
          tratteggiate: Sequence[str] = (), titolo_valori: str | None = None) -> dict:
    """Grafico a linee (una linea per colonna di `y_list`) su un asse di categorie (date come gg/mm/aaaa).

    - `area`: riempie sotto le linee;
    - `zoom`: barra di zoom sotto il grafico quando ci sono più di 31 punti;
    - `tratteggiate`: colonne da disegnare tratteggiate (es. una media mobile o un obiettivo).
    """
    ys = [y_list] if isinstance(y_list, str) else list(y_list)
    src, indici = _sorgente(df, x, ys, formato)
    series = []
    for i, nome in enumerate(ys):
        s: dict[str, Any] = {"type": "line", "name": nome, "encode": {"x": x, "y": nome},
                             "showSymbol": len(src) <= 31, "connectNulls": False}
        if area:
            s["areaStyle"] = {"opacity": 0.15}
        if nome in tratteggiate:
            s["lineStyle"] = {"type": "dashed"}
        colore = _colore(colori, nome, i)
        if colore:
            s["itemStyle"] = {"color": colore}
            s.setdefault("lineStyle", {})["color"] = colore
        series.append(s)
    asse_val: dict[str, Any] = {"type": "value"}
    if titolo_valori:
        asse_val.update({"name": titolo_valori, "nameLocation": "middle", "nameGap": 40})
    opzioni: dict[str, Any] = {
        "legend": _legenda(len(ys)),
        "tooltip": _tooltip_asse(ys, indici),
        "dataset": {"source": src},
        "xAxis": {"type": "category", "boundaryGap": False},
        "yAxis": asse_val,
        "series": series,
    }
    if zoom and len(src) > 31:
        opzioni["dataZoom"] = [{"type": "inside"}, {"type": "slider", "height": 18}]
    return opzioni


def heatmap(df: pd.DataFrame, x: str, y: str, valore: str, formato: Formato = None,
            ordine_x: Sequence[Any] | None = None, ordine_y: Sequence[Any] | None = None,
            nome_valore: str | None = None) -> dict:
    """Mappa di calore da una tabella lunga (x, y, valore), es. arrivi medi per ora e giorno.

    `ordine_x` / `ordine_y`: ordine delle categorie (predefinito: ordine di comparsa). L'asse y parte dal
    basso: per avere il primo valore in alto passare l'ordine al contrario. I colori seguono la palette
    sequenziale del tema.
    """
    fmt = formati.formattatore(formato)
    cx = _testo_categoria(df[x])
    cy = _testo_categoria(df[y])
    vals = _numeri(df[valore])
    src = pd.DataFrame({x: pd.array(cx, dtype="string"), y: pd.array(cy, dtype="string"), valore: vals.to_numpy()})
    src[f"{valore}{SUFFISSO_TESTO}"] = pd.array([fmt(v) for v in vals.tolist()], dtype="string")
    asse_x = [str(c) for c in ordine_x] if ordine_x is not None else list(dict.fromkeys(cx))
    asse_y = [str(c) for c in ordine_y] if ordine_y is not None else list(dict.fromkeys(cy))
    finiti = vals[np.isfinite(vals)]
    nome = nome_valore or valore
    return {
        "tooltip": {"trigger": "item"},
        "dataset": {"source": src},
        "xAxis": {"type": "category", "data": asse_x, "splitArea": {"show": True}},
        "yAxis": {"type": "category", "data": asse_y, "splitArea": {"show": True}},
        "visualMap": {"min": float(finiti.min()) if len(finiti) else 0.0,
                      "max": float(finiti.max()) if len(finiti) else 1.0,
                      "calculable": True, "orient": "horizontal", "left": "center", "bottom": 0,
                      "itemHeight": 120, "dimension": 2},
        "grid": {"bottom": 64},
        "series": [{
            "type": "heatmap", "name": nome, "encode": {"x": x, "y": y},
            "tooltip": {"formatter": f"{{@[1]}} · {{@[0]}}<br/>{html.escape(nome)}: <b>{{@[3]}}</b>"},
            "emphasis": {"itemStyle": {"borderWidth": 1}},
        }],
    }


# --------------------------------------------------------------------------------------------
# Grafici con series.data
# --------------------------------------------------------------------------------------------

def sankey(df: pd.DataFrame, sorgente: str = "sorgente", destinazione: str = "destinazione",
           valore: str = "accessi", formato: Formato = None) -> dict:
    """Diagramma di Sankey dai flussi (sorgente -> destinazione, valore), es. `kpi.flussi(fact)`.

    Se una stessa etichetta compare sia a sinistra sia a destra (es. "Non rilevato"), i due nodi restano
    distinti. Il formato dei numeri nel tooltip segue la lingua del browser.
    """
    fmt = formati.formattatore(formato)
    sinistra = [str(s) for s in df[sorgente].tolist()]
    destra_orig = [str(d) for d in df[destinazione].tolist()]
    nomi_sx = set(sinistra)
    destra = [d + "​" if d in nomi_sx else d for d in destra_orig]   # spazio invisibile: nodo distinto
    valori = _numeri(df[valore]).tolist()
    nodi = list(dict.fromkeys(sinistra)) + list(dict.fromkeys(destra))
    links = [{"source": s, "target": d, "value": _valore_json(v) or 0.0}
             for s, d, v in zip(sinistra, destra, valori, strict=True) if _valore_json(v)]
    totali: dict[str, float] = {}
    for s, d, v in zip(sinistra, destra, valori, strict=True):
        if _valore_json(v):
            totali[s] = totali.get(s, 0.0) + float(v)
            totali[d] = totali.get(d, 0.0) + float(v)
    dati_nodi = [{"name": n, "tooltip": {"formatter": f"{html.escape(n.rstrip(chr(0x200B)))}: "
                                                      f"<b>{html.escape(fmt(totali.get(n)))}</b>"}}
                 for n in nodi]
    return {
        "tooltip": {"trigger": "item", "valueFormatter": "localized"},
        "series": [{
            "type": "sankey", "data": dati_nodi, "links": links, "emphasis": {"focus": "adjacency"},
            "nodeAlign": "justify", "layoutIterations": 32, "left": 8, "right": 120,
            "label": {"overflow": "truncate", "width": 110},
            "lineStyle": {"color": "gradient", "curveness": 0.5},
        }],
    }


def imbuto(df: pd.DataFrame, etichetta: str = "etichetta", valore: str = "rimasti",
           formato: Formato = None) -> dict:
    """Imbuto dei passi (es. `cdc.imbuto(fact)`): ogni passo con il valore e la quota sul primo passo."""
    fmt = formati.formattatore(formato)
    nomi = [str(e) for e in df[etichetta].tolist()]
    valori = _numeri(df[valore]).tolist()
    primo = next((v for v in valori if _valore_json(v)), None)
    dati = []
    for nome, v in zip(nomi, valori, strict=True):
        quota = (float(v) / primo) if primo and _valore_json(v) is not None else None
        testo = f"{fmt(v)} ({formati.percentuale(quota)})" if quota is not None else fmt(v)
        dati.append({"name": nome, "value": _valore_json(v),
                     "label": {"formatter": f"{nome}\n{testo}"},
                     "tooltip": {"formatter": f"{html.escape(nome)}<br/><b>{html.escape(testo)}</b>"}})
    return {
        "tooltip": {"trigger": "item"},
        "series": [{
            "type": "funnel", "sort": "none", "min": 0, "max": _valore_json(primo) or 1, "minSize": "8%",
            "left": "10%", "right": "10%", "top": 8, "bottom": 8, "gap": 2, "data": dati,
            "label": {"position": "inside"},
        }],
    }


def piramide(df: pd.DataFrame, fascia: str = "fascia_eta", sesso: str = "sesso", valore: str = "accessi",
             formato: Formato = None, nomi: Mapping[str, str] | None = None) -> dict:
    """Piramide per età e sesso (es. `kpi.piramide(fact)`): maschi a sinistra, femmine a destra.

    Le fasce vanno dal basso (più giovani) verso l'alto, nell'ordine della tabella. `nomi`: etichette dei
    codici di sesso (predefinito M -> "Maschi", F -> "Femmine").
    """
    fmt = formati.formattatore(formato)
    nomi = dict(nomi or {"M": "Maschi", "F": "Femmine"})
    fasce = list(dict.fromkeys(str(f) for f in df[fascia].tolist()))
    tab = df.assign(**{fascia: df[fascia].astype(str), sesso: df[sesso].astype(str)})
    conta = tab.groupby([fascia, sesso], sort=False)[valore].sum()
    etichette = len(fasce) <= 20
    series = []
    for codice, segno in (("M", -1), ("F", 1)):
        dati = []
        for f in fasce:
            v = conta.get((f, codice), 0.0)
            voce = {"value": segno * (_valore_json(v) or 0.0),
                    "tooltip": {"formatter": f"{html.escape(nomi.get(codice, codice))} · {html.escape(f)}: "
                                             f"<b>{html.escape(fmt(v))}</b>"}}
            if etichette:
                voce["label"] = {"formatter": fmt(v)}
            dati.append(voce)
        series.append({"type": "bar", "name": nomi.get(codice, codice), "stack": "piramide", "data": dati,
                       "barCategoryGap": "15%",
                       "label": {"show": etichette, "position": "left" if segno < 0 else "right"}})
    return {
        "legend": {"top": 0},
        "tooltip": {"trigger": "item"},
        "xAxis": {"type": "value", "axisLabel": {"show": False}},
        "yAxis": {"type": "category", "data": fasce, "axisTick": {"show": False}},
        "series": series,
    }


def torta(df: pd.DataFrame, etichetta: str, valore: str, colori: Mapping[str, str] | Sequence[str] | None = None,
          formato: Formato = None, anello: bool = False) -> dict:
    """Grafico a torta (o ad anello) con quota e valore nelle etichette e nel tooltip."""
    fmt = formati.formattatore(formato)
    nomi = [formati.MANCANTE if formati.mancante(e) else str(e) for e in df[etichetta].tolist()]
    valori = _numeri(df[valore]).tolist()
    totale = float(np.nansum([v for v in valori if _valore_json(v) is not None])) or None
    dati = []
    for i, (nome, v) in enumerate(zip(nomi, valori, strict=True)):
        quota = formati.percentuale(float(v) / totale) if totale and _valore_json(v) is not None else formati.MANCANTE
        voce: dict[str, Any] = {"name": nome, "value": _valore_json(v),
                                "label": {"formatter": f"{nome}\n{quota}"},
                                "tooltip": {"formatter": f"{html.escape(nome)}<br/><b>{html.escape(fmt(v))}</b> "
                                                         f"({html.escape(quota)})"}}
        colore = _colore(colori, nome, i)
        if colore:
            voce["itemStyle"] = {"color": colore}
        dati.append(voce)
    return {
        "legend": {"type": "scroll", "bottom": 0},
        "tooltip": {"trigger": "item"},
        "series": [{"type": "pie", "radius": ["45%", "70%"] if anello else "70%", "center": ["50%", "46%"],
                    "data": dati, "avoidLabelOverlap": True,
                    "itemStyle": {"borderWidth": 1}}],
    }


def anello(df: pd.DataFrame, etichetta: str, valore: str, colori: Mapping[str, str] | Sequence[str] | None = None,
           formato: Formato = None) -> dict:
    """Grafico ad anello: come `torta(..., anello=True)`."""
    return torta(df, etichetta, valore, colori=colori, formato=formato, anello=True)


# --------------------------------------------------------------------------------------------
# Disegno
# --------------------------------------------------------------------------------------------

def mostra(opzioni: dict, alt: str, height: int | str = ALTEZZA, key: str | None = None) -> None:
    """Disegna le opzioni con `st.echarts_chart`. `alt` (obbligatorio) dice in breve cosa mostra il grafico."""
    if not alt or not str(alt).strip():
        raise ValueError("Ogni grafico ha bisogno di una descrizione `alt` per chi usa un lettore di schermo.")
    st.echarts_chart(opzioni, alt=str(alt), height=height, key=key)
