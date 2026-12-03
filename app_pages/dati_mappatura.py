"""Mappatura: collega le colonne del file ai campi dello strumento, codifiche e valori non riconosciuti."""
import pandas as pd
import streamlit as st
import yaml

from app_lib import componenti, formati, stato
from ptcdc import codes, mapping, schema
from ptcdc.mapping import Mappatura

componenti.titolo(
    "Mappatura delle colonne",
    "Lo strumento propone a quale campo corrisponde ogni colonna del file. Controlla la proposta, "
    "correggila se serve e salvala.",
)

g = stato.grezzo()
m = stato.mappatura()
if g is None or m is None:
    componenti.stato_vuoto("Per la mappatura serve un file caricato. Carica il tuo file oppure usa i dati "
                           "dimostrativi.", titolo="Nessun file caricato", chiave="mappatura_vuoto")
    st.stop()

v = stato.versione_mappatura()
NESSUNA = "— nessuna colonna —"
colonne = [str(c) for c in g.columns]
opzioni = [NESSUNA, *colonne]
suggerimenti = {s.campo: s for s in (st.session_state.get("suggerimenti") or [])}
confermata = bool(st.session_state.get("mappatura_confermata"))
da_confermare = set(mapping.campi_da_confermare(list(suggerimenti.values()))) if not confermata else set()
GRUPPI = {"identificazione": "Identificazione", "paziente": "Paziente", "tempi": "Tempi", "accesso": "Accesso",
          "clinica": "Clinica", "economia": "Economia"}
CAMPI_CON_VALORI = ("diagnosi_principale", "diagnosi_secondaria", "comune_residenza")
NOMI_VARIANTI = {
    "lettere": "lettere (M/F)", "numerico": "numeri (1/2)", "colori_4": "colori (R, G, V, B, N)",
    "numerico_5": "livelli 1-5 (linee guida 2019)", "lettere_5": "lettere a 5 livelli (R, A, Z, V, B)",
    "emur": "EMUR", "ministeriale": "ministeriale", "istat": "ISTAT", "icd9cm": "ICD-9-CM",
}
AUTOMATICA = "automatica"


def _etichetta_variante(x: str) -> str:
    return "rileva dai valori" if x == AUTOMATICA else NOMI_VARIANTI.get(x, x.replace("_", " "))


def _salva_form() -> None:
    """Callback del pulsante del form: costruisce la nuova mappatura dai widget."""
    ss = st.session_state
    vecchia = stato.mappatura()
    nuove_colonne = {}
    for c in schema.CAMPI:
        scelta = ss.get(f"mappa_{v}_{c.nome}", NESSUNA)
        if scelta and scelta != NESSUNA:
            nuove_colonne[c.nome] = scelta
    usate: dict[str, list[str]] = {}
    for campo, col in nuove_colonne.items():
        usate.setdefault(col, []).append(schema.CAMPI_PER_NOME[campo].etichetta)
    doppie = {col: campi for col, campi in usate.items() if len(campi) > 1}
    if doppie:
        testo = "; ".join(f"«{col}» → {formati.elenco(campi)}" for col, campi in doppie.items())
        ss["mappatura_messaggio"] = ("errore", f"Una colonna può andare a un solo campo. Da correggere: {testo}.")
        return
    varianti = {}
    for c in schema.CAMPI:
        scelta = ss.get(f"variante_{v}_{c.nome}")
        if c.sistema_codifica and c.nome in nuove_colonne and scelta and scelta != AUTOMATICA:
            varianti[c.nome] = scelta
    opzioni_lettura = dict(vecchia.opzioni or {})
    formato_date = ss.get(f"opz_date_{v}", "automatico")
    if formato_date == "giorno/mese/anno":
        opzioni_lettura[mapping.OPZIONE_GIORNO_PRIMA] = True
    elif formato_date == "mese/giorno/anno":
        opzioni_lettura[mapping.OPZIONE_GIORNO_PRIMA] = False
    else:
        opzioni_lettura.pop(mapping.OPZIONE_GIORNO_PRIMA, None)
    decimale = ss.get(f"opz_decimale_{v}", "automatico")
    if decimale == "virgola":
        opzioni_lettura[mapping.OPZIONE_DECIMALE] = ","
    elif decimale == "punto":
        opzioni_lettura[mapping.OPZIONE_DECIMALE] = "."
    else:
        opzioni_lettura.pop(mapping.OPZIONE_DECIMALE, None)
    if "ticket" in nuove_colonne:
        opzioni_lettura[mapping.OPZIONE_TICKET_CENTESIMI] = bool(ss.get(f"opz_ticket_{v}", False))
    # le correzioni dei valori restano solo per i campi che puntano ancora alla stessa colonna
    valori = {campo: dict(mappa) for campo, mappa in (vecchia.valori or {}).items()
              if nuove_colonne.get(campo) == vecchia.colonne.get(campo)}
    nuova = Mappatura(colonne=nuove_colonne, valori=valori, varianti=varianti, opzioni=opzioni_lettura)
    stato.imposta_mappatura(nuova, confermata=True)
    ss["mappatura_messaggio"] = ("ok", f"Mappatura salvata: {len(nuove_colonne)} campi collegati. Ora controlla "
                                       "la compatibilità.")


def _ripristina() -> None:
    stato.proponi()
    st.session_state["mappatura_messaggio"] = ("ok", "Ripristinata la proposta automatica.")


# --- messaggi e riepilogo ----------------------------------------------------------------------
messaggio = st.session_state.pop("mappatura_messaggio", None)
if messaggio:
    tipo, testo = messaggio
    (st.error if tipo == "errore" else st.success)(testo, icon=":material/error:" if tipo == "errore"
                                                    else ":material/task_alt:")

m = stato.mappatura()
collegati = {c: col for c, col in m.colonne.items() if col}
obbligatori_ok = any(m.ha(c) for c in schema.GRUPPI_TEMPO["arrivo"][:2])
non_mappate = mapping.colonne_non_mappate(g, m)
componenti.riga_kpi([
    ("Campi collegati", formati.numero(len(collegati)), "Campi dello strumento collegati a una colonna"),
    ("Da confermare", formati.numero(len(da_confermare)), "Proposte con fiducia bassa: controllale"),
    ("Colonne non usate", formati.numero(len(non_mappate)), "Colonne del file non collegate a nessun campo"),
    ("Data di arrivo", "presente" if obbligatori_ok else "manca", "Campo obbligatorio: senza non si elabora"),
])
if not obbligatori_ok:
    st.error("Manca la **data di arrivo** (da sola o con l'ora): è l'unico campo obbligatorio. Scegli la colonna "
             "giusta in «Tempi».", icon=":material/error:")
if non_mappate:
    st.caption("Colonne non usate: " + ", ".join(f"`{c}`" for c in non_mappate))

with st.container(horizontal=True):
    st.button("Ripristina la proposta automatica", icon=":material/restart_alt:", on_click=_ripristina,
              key="mappatura_ripristina")

# --- form dei campi ------------------------------------------------------------------------------
with st.form(f"form_mappatura_{v}", border=False):
    for gruppo, nome_gruppo in GRUPPI.items():
        campi = [c for c in schema.CAMPI if c.gruppo == gruppo]
        if not campi:
            continue
        st.subheader(nome_gruppo)
        for c in campi:
            attuale = m.colonne.get(c.nome)
            s = suggerimenti.get(c.nome)
            col1, col2, col3 = st.columns([3, 3, 4], vertical_alignment="center")
            with col1:
                st.markdown(f"**{c.etichetta}**")
                st.caption(f"{c.livello} · `{c.nome}`")
            with col2:
                st.selectbox(c.etichetta, opzioni, index=opzioni.index(attuale) if attuale in opzioni else 0,
                             key=f"mappa_{v}_{c.nome}", label_visibility="collapsed", help=c.descrizione)
            with col3:
                if c.nome in da_confermare:
                    st.badge("Da confermare", icon=":material/help:", color="orange")
                if s is not None and s.colonna and s.colonna == attuale:
                    st.caption(f"Fiducia {formati.percentuale(s.fiducia, 0)} · {s.motivo}")
                elif s is not None and not attuale:
                    st.caption(s.motivo.capitalize())
                elif attuale:
                    st.caption("Scelta manuale")

    with st.expander("Codifiche e opzioni di lettura", icon=":material/tune:"):
        st.caption("Di solito lo strumento le riconosce da solo dai valori. Cambiale solo se i codici o i numeri "
                   "vengono letti male.")
        codificati = [c for c in schema.CAMPI if c.sistema_codifica and m.ha(c.nome)]
        for c in codificati:
            varianti = [AUTOMATICA, *codes.elenco_varianti(c.sistema_codifica)]
            attuale = (m.varianti or {}).get(c.nome, AUTOMATICA)
            st.selectbox(f"Codifica di «{c.etichetta}»", varianti,
                         index=varianti.index(attuale) if attuale in varianti else 0,
                         format_func=_etichetta_variante, key=f"variante_{v}_{c.nome}")
        giorno_prima = (m.opzioni or {}).get(mapping.OPZIONE_GIORNO_PRIMA)
        formati_date = ["automatico", "giorno/mese/anno", "mese/giorno/anno"]
        st.segmented_control("Formato delle date", formati_date, key=f"opz_date_{v}",
                             default="automatico" if giorno_prima is None
                             else ("giorno/mese/anno" if giorno_prima else "mese/giorno/anno"), required=True)
        decimale = (m.opzioni or {}).get(mapping.OPZIONE_DECIMALE)
        st.segmented_control("Separatore dei decimali", ["automatico", "virgola", "punto"], key=f"opz_decimale_{v}",
                             default={",": "virgola", ".": "punto"}.get(decimale, "automatico"), required=True)
        if m.ha("ticket"):
            st.toggle("Ticket in centesimi (es. 0002500 = 25,00 €)", key=f"opz_ticket_{v}",
                      value=bool((m.opzioni or {}).get(mapping.OPZIONE_TICKET_CENTESIMI, False)))

    st.form_submit_button("Salva la mappatura", type="primary", icon=":material/save:", on_click=_salva_form,
                          key=f"mappatura_salva_{v}")

# --- valori non riconosciuti ---------------------------------------------------------------------
st.subheader("Valori non riconosciuti")
st.caption("Per i campi codificati (triage, esito, sesso, ...), le diagnosi e i comuni: i valori che lo "
           "strumento non riconosce, con il numero di accessi. Puoi indicare il codice giusto.")
campi_valori = [c for c in schema.CAMPI if (c.sistema_codifica or c.nome in CAMPI_CON_VALORI) and m.ha(c.nome)]
if not campi_valori:
    st.info("Nessun campo codificato collegato.", icon=":material/info:")
else:
    campo = st.selectbox("Campo da controllare", [c.nome for c in campi_valori], key=f"valori_campo_{v}",
                         format_func=lambda n: schema.CAMPI_PER_NOME[n].etichetta)
    info = schema.CAMPI_PER_NOME[campo]
    tab = mapping.suggerimenti_valori(g, m, campo)
    correzioni = dict((m.valori or {}).get(campo) or {})
    if tab.empty:
        st.success(f"Tutti i valori di «{info.etichetta}» sono riconosciuti.", icon=":material/task_alt:")
    else:
        st.caption(f"{formati.numero(len(tab))} valori non riconosciuti (al massimo 50, i più frequenti).")
        editor = pd.DataFrame({
            "valore": tab["valore"].astype("string"),
            "accessi": [formati.numero(x) for x in tab["accessi"]],
            "quota": [formati.percentuale(x) for x in tab["quota"]],
            "codice": tab["proposta"].astype("string"),
        })
        if info.sistema_codifica:
            codifica = codes.tabella_codifica(info.sistema_codifica, (m.varianti or {}).get(campo))
            etichette = dict(zip(codifica["codice"].astype(str), codifica["etichetta"].astype(str), strict=True))
            config_codice = st.column_config.SelectboxColumn(
                "Codice giusto", options=list(etichette), format_func=lambda c: f"{c} · {etichette.get(c, '')}",
                help="Codice della codifica a cui corrisponde il valore. Vuoto = lascia non riconosciuto.")
        else:
            config_codice = st.column_config.TextColumn(
                "Codice giusto", help="Codice ICD-9-CM o ISTAT da usare al posto del valore. Vuoto = lascia così.")
        modificata = st.data_editor(
            editor, key=f"valori_editor_{v}_{campo}", hide_index=True, disabled=["valore", "accessi", "quota"],
            alt=f"Valori non riconosciuti di {info.etichetta} con il numero di accessi",
            column_config={
                "valore": st.column_config.TextColumn("Valore nel file"),
                "accessi": st.column_config.TextColumn("Accessi", alignment="right"),
                "quota": st.column_config.TextColumn("Quota", alignment="right"),
                "codice": config_codice,
            },
        )
        if st.button("Applica i codici scelti", icon=":material/check:", key=f"valori_applica_{v}_{campo}"):
            nuove = {str(r.valore): str(r.codice).strip() for r in modificata.itertuples()
                     if not formati.mancante(r.codice) and str(r.codice).strip()}
            if nuove:
                nuova = Mappatura.from_dict(m.to_dict())
                nuova.valori[campo] = {**correzioni, **nuove}
                stato.imposta_mappatura(nuova, confermata=confermata)
                st.session_state["mappatura_messaggio"] = (
                    "ok", f"{len(nuove)} valori di «{info.etichetta}» collegati a un codice.")
                st.rerun()
            else:
                st.warning("Nessun codice scelto.", icon=":material/warning:")
    if correzioni:
        with st.expander(f"Correzioni già salvate per «{info.etichetta}» ({len(correzioni)})"):
            st.dataframe(pd.DataFrame({"Valore nel file": list(correzioni), "Codice": list(correzioni.values())}),
                         hide_index=True, alt=f"Correzioni salvate per {info.etichetta}")
            if st.button("Togli queste correzioni", icon=":material/delete:", key=f"valori_togli_{v}_{campo}"):
                nuova = Mappatura.from_dict(m.to_dict())
                nuova.valori.pop(campo, None)
                stato.imposta_mappatura(nuova, confermata=confermata)
                st.rerun()

# --- profilo della mappatura ---------------------------------------------------------------------
st.subheader("Profilo della mappatura")
st.caption("Salva la mappatura in un file YAML per riusarla con file dello stesso tipo (contiene solo nomi di "
           "colonne, codifiche e correzioni dei codici).")
col_a, col_b = st.columns(2)
with col_a:
    st.download_button("Scarica il profilo (YAML)",
                       yaml.safe_dump(stato.mappatura().to_dict(), allow_unicode=True, sort_keys=False),
                       file_name="mappatura.yaml", mime="application/x-yaml", icon=":material/download:",
                       key="profilo_scarica", on_click="ignore")
with col_b:
    profilo = st.file_uploader("Carica un profilo", type=["yaml", "yml", "json"], key=f"profilo_file_{v}")
    if profilo is not None and st.button("Applica il profilo", icon=":material/file_open:",
                                         key=f"profilo_applica_{v}"):
        try:
            dati = yaml.safe_load(profilo.getvalue().decode("utf-8"))
            caricata = Mappatura.from_dict(dati if isinstance(dati, dict) else {})
        except (yaml.YAMLError, UnicodeDecodeError, AttributeError, TypeError, ValueError) as e:
            st.error(f"Il profilo non si legge: {e}", icon=":material/error:")
        else:
            assenti = sorted({col for col in caricata.colonne.values() if col and col not in colonne})
            caricata.colonne = {k: c for k, c in caricata.colonne.items()
                                if k in schema.CAMPI_PER_NOME and c in colonne}
            stato.imposta_mappatura(caricata, confermata=True, ridisegna=True)
            testo = f"Profilo applicato: {len(caricata.colonne)} campi collegati."
            if assenti:
                testo += " Colonne del profilo assenti nel file (ignorate): " + ", ".join(assenti) + "."
            st.session_state["mappatura_messaggio"] = ("ok", testo)
            st.rerun()

st.page_link(componenti.PAGINA_COMPATIBILITA, label="Prossimo passo: controlla la compatibilità",
             icon=":material/arrow_forward:")
