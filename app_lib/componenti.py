"""Pezzi di interfaccia riusati dalle pagine.

    from app_lib import componenti

    ris = componenti.richiede_risultato(["attese"])     # stato vuoto o avviso se manca qualcosa
    if ris is None:
        st.stop()
    componenti.riga_kpi([
        ("Accessi", 90842, "Accessi nel periodo filtrato"),
        ("Attesa mediana", formati.minuti(37), "Dall'arrivo alla presa in carico"),
    ])
    componenti.nota_metodo("La mediana è il valore centrale ...")

Funzioni principali: `riga_kpi`, `stato_vuoto`, `richiede_risultato`, `richiede_moduli`, `nota_metodo`,
`riquadro_dati` (stato dei dati nella barra laterale), `badge_verdetto`, `colonna_stato` (badge colorati
nelle tabelle), `scarica_csv`.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import pandas as pd
import streamlit as st

from app_lib import formati, stato
from ptcdc.pipeline import Risultato

PAGINA_CARICA = "app_pages/dati_carica.py"
PAGINA_MAPPATURA = "app_pages/dati_mappatura.py"
PAGINA_COMPATIBILITA = "app_pages/dati_compatibilita.py"
PAGINA_ELABORAZIONE = "app_pages/dati_elaborazione.py"
PAGINA_PANORAMICA = "app_pages/analisi_panoramica.py"

# Colori dei badge per gli stati di campi, moduli, controlli e verdetti (nomi accettati da st.badge)
COLORI_STATO: dict[str, str] = {
    "ok": "green", "attivo": "green", "compatibile": "green",
    "attenzione": "orange", "parziale": "orange", "compatibile con limiti": "orange",
    "errore": "red", "non disponibile": "red", "non compatibile": "red",
    "assente": "gray", "non valutabile": "gray",
}
ICONE_STATO: dict[str, str] = {
    "ok": ":material/check_circle:", "attivo": ":material/check_circle:", "compatibile": ":material/check_circle:",
    "attenzione": ":material/warning:", "parziale": ":material/warning:",
    "compatibile con limiti": ":material/warning:",
    "errore": ":material/cancel:", "non disponibile": ":material/block:", "non compatibile": ":material/cancel:",
    "assente": ":material/do_not_disturb_on:", "non valutabile": ":material/help:",
}
# Colori CSS per le stesse voci dentro le tabelle (MultiselectColumn)
_COLORI_TABELLA: dict[str, str] = {"green": "#15803D", "orange": "#C2410C", "red": "#B91C1C", "gray": "#64748B"}

KPI = tuple  # (etichetta, valore[, aiuto[, delta]])


# --------------------------------------------------------------------------------------------
# Titoli, KPI e note
# --------------------------------------------------------------------------------------------

def titolo(testo: str, descrizione: str | None = None, icona: str | None = None) -> None:
    """Titolo della pagina con una riga di spiegazione sotto."""
    st.title(testo, icon=icona)
    if descrizione:
        st.caption(descrizione)


def _valore_kpi(v: Any) -> str:
    if isinstance(v, str):
        return v
    return formati.numero_auto(v)


def riga_kpi(kpi: Iterable[KPI | Mapping[str, Any]], *, bordo: bool = True) -> None:
    """Riga di indicatori con `st.metric` in un contenitore orizzontale (va a capo sugli schermi stretti).

    Ogni voce è una tupla `(etichetta, valore[, aiuto[, delta]])` oppure un dizionario con le chiavi
    etichetta, valore, aiuto, delta, delta_colore ("normal", "inverse", "off").
    I numeri vengono scritti all'italiana; per minuti, euro e quote passare il testo già formattato
    (`formati.minuti(37)`, `formati.euro(x)`, `formati.percentuale(q)`).
    """
    voci = []
    for k in kpi:
        if isinstance(k, Mapping):
            voci.append((k.get("etichetta", ""), k.get("valore"), k.get("aiuto"), k.get("delta"),
                         k.get("delta_colore", "normal")))
        else:
            t = tuple(k) + (None,) * (4 - len(k))
            voci.append((t[0], t[1], t[2], t[3], "normal"))
    with st.container(horizontal=True, gap="small"):
        for etichetta, valore, aiuto, delta, colore in voci:
            st.metric(str(etichetta), _valore_kpi(valore), delta=delta, delta_color=colore, help=aiuto,
                      border=bordo, width="stretch")


def nota_metodo(testo: str, titolo: str = "Come si calcola") -> None:
    """Spiegazione del metodo in un riquadro richiudibile (testo in Markdown)."""
    with st.expander(titolo, icon=":material/menu_book:"):
        st.markdown(testo)


def badge_verdetto(verdetto: str | None) -> None:
    """Badge colorato con il verdetto di compatibilità."""
    if not verdetto:
        st.badge("Da controllare", icon=":material/help:", color="gray")
        return
    st.badge(verdetto.capitalize(), icon=ICONE_STATO.get(verdetto), color=COLORI_STATO.get(verdetto, "gray"))


def colonna_stato(etichetta: str, stati: Sequence[str] | None = None, aiuto: str | None = None):
    """Configurazione di colonna che mostra gli stati come badge colorati (in `st.dataframe`).

    I valori della colonna devono essere liste di un elemento: usare `come_badge(serie)`.
    """
    stati = list(stati or COLORI_STATO)
    colori = [_COLORI_TABELLA.get(COLORI_STATO.get(s, "gray"), "#64748B") for s in stati]
    return st.column_config.MultiselectColumn(etichetta, options=stati, color=colori, help=aiuto, width="medium")


def come_badge(valori: Iterable[Any]) -> list[list[str]]:
    """Valori -> liste di un elemento, come vuole `colonna_stato`."""
    return [[] if formati.mancante(v) else [str(v)] for v in valori]


# --------------------------------------------------------------------------------------------
# Stato vuoto e requisiti
# --------------------------------------------------------------------------------------------

def pulsante_demo(chiave: str = "demo", etichetta: str = "Usa i dati dimostrativi", primario: bool = False) -> None:
    """Pulsante che carica ed elabora i dati dimostrativi, poi ricarica la pagina."""
    if st.button(etichetta, key=f"pulsante_{chiave}", icon=":material/science:",
                 type="primary" if primario else "secondary",
                 help="Circa 90.000 accessi sintetici di un anno, 3 strutture: nessun paziente reale."):
        with st.status("Carico ed elaboro i dati dimostrativi…", expanded=False) as s:
            ris = stato.carica_demo()
            s.update(label=f"Dati dimostrativi pronti: {formati.numero(len(ris.fact))} accessi", state="complete")
        st.rerun()


def stato_vuoto(messaggio: str | None = None, *, titolo: str = "Nessun dato elaborato",
                chiave: str = "vuoto") -> None:
    """Avviso quando mancano i dati, con i pulsanti "Carica un file" e "Usa i dati dimostrativi".

    `chiave` serve solo se la funzione è chiamata due volte nella stessa pagina.
    """
    if messaggio is None:
        if stato.ha_dati():
            messaggio = ("Il file è caricato ma non è ancora stato elaborato. Controlla mappatura e compatibilità, "
                         "poi premi «Elabora» nella pagina Elaborazione.")
        else:
            messaggio = ("Per vedere questa pagina servono i dati degli accessi. Carica un file oppure prova "
                         "subito con i dati dimostrativi (sintetici).")
    st.info(messaggio, title=titolo, icon=":material/info:")
    with st.container(horizontal=True, vertical_alignment="center"):
        if stato.ha_dati():
            st.page_link(PAGINA_ELABORAZIONE, label="Vai all'elaborazione", icon=":material/play_circle:")
        st.page_link(PAGINA_CARICA, label="Carica un file", icon=":material/upload_file:")
        pulsante_demo(chiave)


def richiede_moduli(risultato: Risultato | None, moduli: Sequence[str]) -> bool:
    """Vero se tutti i moduli (es. ["attese", "triage"], vedi `ptcdc.schema.MODULI`) sono disponibili.

    Per ogni modulo non disponibile mostra un avviso con il motivo (campi mancanti); per quelli parziali
    una nota. Senza risultato mostra lo stato vuoto e restituisce False.
    """
    if risultato is None:
        stato_vuoto()
        return False
    esiti = {m.modulo: m for m in (risultato.rapporto.moduli or [])} if risultato.rapporto else {}
    ok = True
    for nome in moduli:
        e = esiti.get(nome)
        if e is None:
            stato_modulo = (risultato.meta.get("moduli") or {}).get(nome)
            if stato_modulo == "non disponibile":
                st.warning(f"L'analisi «{nome}» non è disponibile con questa tabella.", icon=":material/block:")
                ok = False
            continue
        if e.stato == "non disponibile":
            st.warning(f"L'analisi «{e.etichetta}» non è disponibile con questa tabella: {e.motivo}. "
                       "Controlla la mappatura delle colonne.", title="Analisi non disponibile", icon=":material/block:")
            ok = False
        elif e.stato == "parziale":
            st.caption(f":material/info: {e.etichetta}: analisi parziale ({e.motivo}).")
    return ok


def richiede_risultato(moduli: Sequence[str] = ()) -> Risultato | None:
    """Risultato dell'elaborazione, oppure None dopo aver mostrato lo stato vuoto o l'avviso sui moduli.

    Uso tipico in cima a una pagina di analisi:
        ris = componenti.richiede_risultato(["attese"])
        if ris is None:
            st.stop()
    """
    ris = stato.risultato()
    if ris is None:
        stato_vuoto()
        return None
    if moduli and not richiede_moduli(ris, moduli):
        return None
    return ris


# --------------------------------------------------------------------------------------------
# Barra laterale
# --------------------------------------------------------------------------------------------

def riquadro_dati() -> None:
    """Riquadro con lo stato dei dati: nome, righe, periodo, verdetto, elaborazione."""
    r = stato.riepilogo()
    with st.container(border=True, gap="small"):
        if not r["caricato"]:
            st.markdown(":material/dataset: **Nessun dato caricato**")
            st.caption("Carica un file o usa i dati dimostrativi.")
            return
        st.markdown(f":material/dataset: **{r['nome']}**")
        righe = f"{formati.numero(r['righe'])} righe · {formati.numero(r['colonne'])} colonne"
        st.caption(righe)
        if r["periodo"]:
            st.caption(f"Periodo: {formati.periodo(r['periodo'])}")
        with st.container(horizontal=True, gap="small"):
            badge_verdetto(r["verdetto"])
            if r["elaborato"] and r["aggiornato"]:
                st.badge("Elaborato", icon=":material/task_alt:", color="blue")
            elif r["elaborato"]:
                st.badge("Da rielaborare", icon=":material/sync:", color="orange")
            else:
                st.badge("Da elaborare", icon=":material/pending:", color="gray")


# --------------------------------------------------------------------------------------------
# Download
# --------------------------------------------------------------------------------------------

def csv_italiano(df: pd.DataFrame) -> bytes:
    """CSV per Excel in italiano: separatore ";", virgola decimale, UTF-8 con BOM."""
    return df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


def scarica_csv(df: pd.DataFrame, nome_file: str, etichetta: str = "Scarica la tabella (CSV)",
                key: str | None = None) -> None:
    """Pulsante per scaricare una tabella aggregata come CSV (separatore ";", virgola decimale)."""
    st.download_button(etichetta, csv_italiano(df), file_name=stato.nome_file_sicuro(nome_file),
                       mime="text/csv", icon=":material/download:", key=key, on_click="ignore")
