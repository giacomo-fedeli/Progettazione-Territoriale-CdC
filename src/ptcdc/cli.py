"""Riga di comando `ptcdc`.

Comandi:
    ptcdc valida FILE [--foglio F] [--mappatura M.yaml]
    ptcdc elabora FILE --out CARTELLA [--mappatura M.yaml] [--parametri P.yaml] [--preset originale]
                  [--formati parquet,csv] [--pubblicabile] [--csv-italiano] [--foglio F]
                  [--strutture S.xlsx] [--diagnosi D.csv] [--segreto-file K.txt]
    ptcdc sintetico --out FILE [--giorni N] [--inizio AAAA-MM-GG] [--accessi-giorno N] [--strutture N]
                    [--provincia XX] [--stile emur|alternativo] [--seme N]
    ptcdc mappatura FILE --out M.yaml [--foglio F]

I messaggi contengono solo conteggi e nomi di colonne, mai valori di singoli accessi o pazienti.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ESITO_OK = 0
ESITO_ERRORE = 1
ESITO_NON_COMPATIBILE = 2
ESITO_NON_DISPONIBILE = 3
NESSUN_PRESET = ("nessuno", "no", "none", "")


# --------------------------------------------------------------------------------------------
# Strumenti
# --------------------------------------------------------------------------------------------

def _numero(n: Any) -> str:
    """Intero con il punto delle migliaia (12.345)."""
    try:
        return f"{int(n):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(n)


def _quota(x: Any) -> str:
    if x is None:
        return "-"
    try:
        if x != x:  # NaN
            return "-"
        return f"{float(x) * 100:.1f}%".replace(".", ",")
    except (TypeError, ValueError):
        return str(x)


def _foglio(valore: str | None) -> str | int | None:
    """Nome del foglio Excel, oppure il suo numero (da 0) se è scritto solo con cifre."""
    if valore is None:
        return None
    return int(valore) if valore.strip().isdigit() else valore


def _leggi(percorso: str, foglio: str | int | None = None):
    """Legge il file dell'utente con `ptcdc.io.leggi_tabella`."""
    from . import io as pio

    p = Path(percorso)
    if not p.is_file():
        raise FileNotFoundError(f"File non trovato: {percorso}")
    return pio.leggi_tabella(str(p), nome_file=p.name, foglio=foglio)


def _mappatura(percorso: str | None, df) -> tuple[Any, list]:
    from .mapping import Mappatura, proponi_mappatura

    if percorso:
        return Mappatura.carica(percorso), []
    return proponi_mappatura(df)


def _tabella(righe: list[list[str]], intestazioni: list[str]) -> list[str]:
    larghezze = [max(len(str(x)) for x in col) for col in zip(intestazioni, *righe, strict=True)]
    fmt = "  ".join(f"{{:<{w}}}" for w in larghezze)
    out = [fmt.format(*intestazioni), fmt.format(*("-" * w for w in larghezze))]
    out += [fmt.format(*(str(x) for x in r)) for r in righe]
    return ["  " + r.rstrip() for r in out]


def formatta_rapporto(rapporto: Any) -> str:
    """Testo del rapporto di compatibilità (solo conteggi aggregati e nomi di colonne)."""
    righe = [
        f"Righe: {_numero(rapporto.righe)} · Colonne: {_numero(rapporto.colonne)}",
        f"Verdetto: {rapporto.verdetto} (punteggio {rapporto.punteggio}/100)",
    ]
    if rapporto.periodo:
        inizio, fine = (str(x)[:10] for x in rapporto.periodo[:2])
        righe.append(f"Periodo: dal {inizio} al {fine}")
    campi = [[c.campo, c.colonna or "-", c.livello, c.stato, _quota(c.quota_valida), _quota(c.quota_vuoti),
              "; ".join(str(n) for n in (c.note or []))] for c in rapporto.campi]
    if campi:
        righe += ["", "Campi"] + _tabella(campi, ["campo", "colonna", "livello", "stato", "validi", "vuoti", "note"])
    moduli = [[m.etichetta or m.modulo, m.stato, m.motivo or ""] for m in rapporto.moduli]
    if moduli:
        righe += ["", "Analisi abilitate"] + _tabella(moduli, ["analisi", "stato", "motivo"])
    controlli = [[str(c.get("controllo", "")), str(c.get("esito", "")), _numero(c.get("conteggio", "")),
                  str(c.get("dettaglio", "") or "")] for c in rapporto.controlli]
    if controlli:
        righe += ["", "Controlli"] + _tabella(controlli, ["controllo", "esito", "accessi", "dettaglio"])
    return "\n".join(righe)


def _stampa(testo: str = "") -> None:
    print(testo)


def _errore(testo: str) -> None:
    print(f"Errore: {testo}", file=sys.stderr)


# --------------------------------------------------------------------------------------------
# Comandi
# --------------------------------------------------------------------------------------------

def _cmd_valida(args: argparse.Namespace) -> int:
    from .validate import rapporto_compatibilita

    df = _leggi(args.file, _foglio(args.foglio))
    mappatura, _ = _mappatura(args.mappatura, df)
    rapporto = rapporto_compatibilita(df, mappatura)
    _stampa(formatta_rapporto(rapporto))
    return ESITO_NON_COMPATIBILE if rapporto.verdetto == "non compatibile" else ESITO_OK


def _formati(testo: str) -> tuple[str, ...]:
    formati = tuple(f.strip().lower() for f in testo.split(",") if f.strip())
    if not formati:
        raise ValueError("Indicare almeno un formato (parquet, csv, xlsx).")
    return formati


def _cmd_elabora(args: argparse.Namespace) -> int:
    from . import config, privacy
    from .export import esporta_cartella
    from .pipeline import esegui

    df = _leggi(args.file, _foglio(args.foglio))
    mappatura = None
    if args.mappatura:
        from .mapping import Mappatura

        mappatura = Mappatura.carica(args.mappatura)
    parametri = config.carica_parametri(args.parametri) if args.parametri else None
    par = parametri if parametri is not None else config.carica_parametri()
    segreto = None
    if args.segreto_file:
        segreto = Path(args.segreto_file).read_bytes().strip()
    elif config.valore(par, "generale.pseudonimizza_pazienti", False):
        segreto = privacy.nuovo_segreto()   # chiave della sola sessione: non viene salvata
    strutture = _leggi(args.strutture) if args.strutture else None
    if args.diagnosi:   # descrizioni delle diagnosi: una tabella, passata a parte rispetto al registro
        parametri = {**(parametri or {}), "diagnosi_codebook": _leggi(args.diagnosi)}
    preset = None if args.preset.strip().lower() in NESSUN_PRESET else args.preset
    risultato = esegui(df, mappatura=mappatura, parametri=parametri, preset_cdc=preset, segreto=segreto,
                       strutture=strutture)
    manifest = esporta_cartella(risultato, args.out, formati=_formati(args.formati),
                                pubblicabile=args.pubblicabile, csv_italiano=args.csv_italiano)
    meta = risultato.meta
    _stampa(f"Accessi elaborati: {_numero(len(risultato.fact))}")
    periodo = meta.get("periodo")
    if periodo:
        _stampa(f"Periodo: dal {str(periodo[0])[:10]} al {str(periodo[1])[:10]}")
    _stampa(f"Verdetto di compatibilità: {risultato.rapporto.verdetto}")
    if risultato.preset_cdc:
        classi = (meta.get("cdc") or {}).get("classi") or {}
        testo = ", ".join(f"{k} {_numero(v)}" for k, v in classi.items())
        _stampa(f"Classificazione CdC (preset {risultato.preset_cdc}): {testo}")
    if meta.get("pseudonimizzato"):
        nota = "chiave letta dal file indicato" if args.segreto_file else "chiave casuale della sessione, non salvata"
        _stampa(f"Identificativi dei pazienti pseudonimizzati ({nota}).")
    tabelle = manifest.get("tabelle") or {}
    _stampa(f"Tabelle scritte in {args.out}: {len(tabelle)}")
    for nome, info in tabelle.items():
        _stampa(f"  {nome}: {_numero(info.get('righe', 0))} righe")
    if args.pubblicabile:
        _stampa("Esportazione pubblicabile: niente righe per accesso o per paziente, celle piccole oscurate.")
    return ESITO_OK


def _scrivi_tabella(df, percorso: Path, stile: str) -> None:
    estensione = percorso.suffix.lower()
    percorso.parent.mkdir(parents=True, exist_ok=True)
    if estensione == ".parquet":
        df.to_parquet(percorso, index=False)
    elif estensione in (".xlsx", ".xlsm"):
        df.to_excel(percorso, index=False)
    elif estensione in (".csv", ".txt", ""):
        if stile == "alternativo":   # separatore ";" e virgola decimale, come un CSV salvato da Excel in italiano
            df.to_csv(percorso, index=False, sep=";", decimal=",", encoding="utf-8-sig")
        else:
            df.to_csv(percorso, index=False, encoding="utf-8")
    else:
        raise ValueError(f"Estensione non prevista: {estensione!r} (usare .csv, .xlsx o .parquet)")


def _cmd_sintetico(args: argparse.Namespace) -> int:
    from .synth import genera

    df = genera(n_giorni=args.giorni, inizio=args.inizio, accessi_giorno=args.accessi_giorno,
                strutture=args.strutture, provincia=args.provincia, stile=args.stile, seme=args.seme,
                triage=args.triage)
    out = Path(args.out)
    _scrivi_tabella(df, out, args.stile)
    _stampa(f"Dati sintetici scritti in {out}: {_numero(len(df))} accessi, {_numero(df.shape[1])} colonne "
            f"(stile {args.stile}).")
    return ESITO_OK


def _cmd_mappatura(args: argparse.Namespace) -> int:
    from .mapping import proponi_mappatura

    df = _leggi(args.file, _foglio(args.foglio))
    mappatura, suggerimenti = proponi_mappatura(df)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    mappatura.salva(out)
    righe = [[s.campo, s.colonna or "-", f"{s.fiducia:.2f}".replace(".", ","), s.motivo,
              "da confermare" if s.colonna and s.fiducia < 0.6 else ""] for s in suggerimenti]
    _stampa(f"Mappatura proposta salvata in {out}: {len(mappatura.colonne)} campi riconosciuti.")
    if righe:
        _stampa("\n".join(_tabella(righe, ["campo", "colonna", "fiducia", "motivo", "nota"])))
    return ESITO_OK


# --------------------------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------------------------

class _Formattatore(argparse.HelpFormatter):
    """Aiuto in italiano ("uso:" al posto di "usage:")."""

    def add_usage(self, usage, actions, groups, prefix=None):  # noqa: D401
        return super().add_usage(usage, actions, groups, prefix="uso: " if prefix is None else prefix)


_TRADUZIONI_ERRORI: tuple[tuple[str, str], ...] = (
    ("the following arguments are required", "mancano gli argomenti obbligatori"),
    ("unrecognized arguments", "argomenti non riconosciuti"),
    ("invalid choice", "scelta non valida"),
    ("choose from", "valori ammessi"),
    ("expected one argument", "serve un valore"),
    ("invalid int value", "numero intero non valido"),
    ("invalid float value", "numero non valido"),
    ("argument ", "argomento "),
)


class _Parser(argparse.ArgumentParser):
    """Parser con i messaggi di errore principali in italiano."""

    def error(self, message: str):  # noqa: D401
        for inglese, italiano in _TRADUZIONI_ERRORI:
            message = message.replace(inglese, italiano)
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: errore: {message}\n")


def _parser(sotto: Any | None = None, nome: str | None = None, **kw: Any) -> argparse.ArgumentParser:
    kw.setdefault("formatter_class", _Formattatore)
    p = sotto.add_parser(nome, add_help=False, **kw) if sotto is not None else _Parser(add_help=False, **kw)
    p._optionals.title = "opzioni"
    p._positionals.title = "argomenti"
    p.add_argument("-h", "--help", action="help", help="mostra questo aiuto ed esce")
    return p


def crea_parser() -> argparse.ArgumentParser:
    from . import __version__

    parser = _parser(
        prog="ptcdc",
        description="Dagli accessi di Pronto Soccorso alla progettazione delle Case della Comunità.",
        epilog="I messaggi mostrano solo conteggi aggregati, mai dati di singoli pazienti.")
    parser.add_argument("--versione", action="version", version=f"ptcdc {__version__}",
                        help="mostra la versione ed esce")
    sotto = parser.add_subparsers(dest="comando", metavar="COMANDO", title="comandi")

    p = _parser(sotto, "valida", help="controlla se la tabella è compatibile e stampa il rapporto",
                         description="Controlla la tabella degli accessi e stampa il rapporto di compatibilità.")
    p.add_argument("file", metavar="FILE", help="file degli accessi (CSV, Excel o Parquet)")
    p.add_argument("--foglio", help="foglio Excel: nome oppure numero (da 0)")
    p.add_argument("--mappatura", metavar="M.yaml", help="mappatura delle colonne salvata (YAML o JSON)")
    p.set_defaults(funzione=_cmd_valida)

    p = _parser(sotto, "elabora", help="elabora la tabella ed esporta il modello a stella",
                         description="Elabora la tabella (pulizia, dimensioni, domanda CdC) e scrive il modello "
                                     "a stella in una cartella.")
    p.add_argument("file", metavar="FILE", help="file degli accessi (CSV, Excel o Parquet)")
    p.add_argument("--out", required=True, metavar="CARTELLA", help="cartella di destinazione")
    p.add_argument("--foglio", help="foglio Excel: nome oppure numero (da 0)")
    p.add_argument("--mappatura", metavar="M.yaml", help="mappatura delle colonne salvata (YAML o JSON)")
    p.add_argument("--parametri", metavar="P.yaml", help="file YAML con i parametri da cambiare")
    p.add_argument("--preset", default="originale", help="preset delle regole CdC (\"nessuno\" per saltare la "
                                                         "classificazione); predefinito: originale")
    p.add_argument("--formati", default="parquet", help="formati separati da virgola: parquet, csv, xlsx "
                                                        "(predefinito: parquet)")
    p.add_argument("--pubblicabile", action="store_true",
                   help="solo tabelle aggregate, con le celle piccole oscurate")
    p.add_argument("--csv-italiano", action="store_true", help="CSV con ';' e virgola decimale")
    p.add_argument("--strutture", metavar="FILE", help="tabella delle strutture (codice_struttura, nome, "
                                                       "comune_sede, tipo)")
    p.add_argument("--diagnosi", metavar="FILE", help="tabella facoltativa con codice e descrizione delle "
                                                      "diagnosi ICD-9-CM")
    p.add_argument("--segreto-file", metavar="FILE", help="file con la chiave per pseudonimizzare i pazienti "
                                                          "(senza: chiave casuale della sessione)")
    p.set_defaults(funzione=_cmd_elabora)

    p = _parser(sotto, "sintetico", help="genera una tabella di accessi sintetici (inventati)",
                         description="Genera una tabella di accessi in PS inventati, utile per provare lo strumento.")
    p.add_argument("--out", required=True, metavar="FILE", help="file da scrivere (.csv, .xlsx o .parquet)")
    p.add_argument("--giorni", type=int, default=365, help="numero di giorni (predefinito 365)")
    p.add_argument("--inizio", default="2025-01-01", help="primo giorno AAAA-MM-GG (predefinito 2025-01-01)")
    p.add_argument("--accessi-giorno", type=float, default=250, help="accessi medi al giorno (predefinito 250)")
    p.add_argument("--strutture", type=int, default=3, help="numero di strutture (predefinito 3)")
    p.add_argument("--provincia", default="PV", help="sigla, codice o nome della provincia (predefinito PV)")
    p.add_argument("--stile", default="emur", choices=["emur", "alternativo"],
                   help="intestazioni del tracciato EMUR oppure intestazioni diverse (per provare la mappatura)")
    p.add_argument("--triage", default=None, choices=["colori_4", "numerico_5", "lettere_5"],
                   help="codifica del triage (predefinita in base allo stile)")
    p.add_argument("--seme", type=int, default=42, help="seme casuale: stesso seme, stessa tabella")
    p.set_defaults(funzione=_cmd_sintetico)

    p = _parser(sotto, "mappatura", help="propone la mappatura delle colonne e la salva",
                         description="Propone la mappatura tra le colonne del file e i campi canonici e la salva.")
    p.add_argument("file", metavar="FILE", help="file degli accessi (CSV, Excel o Parquet)")
    p.add_argument("--out", required=True, metavar="M.yaml", help="file della mappatura (YAML o JSON)")
    p.add_argument("--foglio", help="foglio Excel: nome oppure numero (da 0)")
    p.set_defaults(funzione=_cmd_mappatura)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Punto di ingresso della riga di comando. Restituisce il codice di uscita."""
    for flusso in (sys.stdout, sys.stderr):
        try:
            flusso.reconfigure(errors="replace")   # console che non mostrano tutti i caratteri
        except (AttributeError, ValueError):
            pass
    parser = crea_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not getattr(args, "funzione", None):
        parser.print_help()
        return ESITO_ERRORE
    try:
        return int(args.funzione(args))
    except NotImplementedError:
        _errore("questa funzione della libreria non è ancora disponibile.")
        return ESITO_NON_DISPONIBILE
    except ValueError as e:   # comprende la tabella non compatibile
        _errore(str(e))
        return ESITO_NON_COMPATIBILE if e.__class__.__name__ == "TabellaNonCompatibile" else ESITO_ERRORE
    except (FileNotFoundError, FileExistsError, PermissionError, ImportError, OSError) as e:
        _errore(str(e))
        return ESITO_ERRORE


if __name__ == "__main__":
    sys.exit(main())
