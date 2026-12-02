"""Build the Italian municipalities reference data from public ISTAT files.

Inputs (public ISTAT open data, CC-BY 4.0):
  --confini  folder with Com01012026_g / ProvCM01012026_g / Reg01012026_g shapefiles (WGS84 UTM32N)
  --posas    POSAS_<anno>_it_Comuni.zip (population by single year of age and sex)
Outputs (in --out):
  comuni.csv.gz           one row per municipality: codes, names, centroid, area, population by 5-year band
  geo/comuni_reg_NN.geojson.gz   simplified polygons per region (property: cod_istat)
"""
from __future__ import annotations

import argparse
import glob
import gzip
import json
import os
import re
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd

BANDS = [(a, a + 4) for a in range(0, 85, 5)] + [(85, 200)]


def band_label(lo: int, hi: int) -> str:
    return f"pop_{lo:02d}_{hi:02d}" if hi < 200 else f"pop_{lo:02d}_plus"


def read_posas(path: str) -> tuple[pd.DataFrame, int]:
    year = int(re.search(r"(\d{4})", os.path.basename(path)).group(1))
    with zipfile.ZipFile(path) as z:
        name = [n for n in z.namelist() if n.lower().endswith(".csv")][0]
        with z.open(name) as f:
            df = pd.read_csv(f, sep=";", skiprows=1, encoding="utf-8-sig", dtype={"Codice comune": str})
    df = df.rename(columns={"Codice comune": "cod_istat", "Età": "eta", "Totale maschi": "m", "Totale femmine": "f", "Totale": "tot"})
    df = df[df["eta"] != 999]  # 999 = total row in some POSAS releases
    df["eta"] = pd.to_numeric(df["eta"], errors="coerce")
    df = df.dropna(subset=["eta"])
    df["cod_istat"] = df["cod_istat"].str.zfill(6)
    out = df.groupby("cod_istat")[["m", "f", "tot"]].sum().rename(columns={"m": "pop_m", "f": "pop_f", "tot": "pop_tot"})
    for lo, hi in BANDS:
        sel = df[(df["eta"] >= lo) & (df["eta"] <= hi)]
        out[band_label(lo, hi)] = sel.groupby("cod_istat")["tot"].sum()
    out = out.fillna(0).astype("int64").reset_index()
    names = df[["cod_istat", "Comune"]].drop_duplicates("cod_istat").rename(columns={"Comune": "comune"})
    return out, year, names


def norm_name(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    s = s.split("/")[0]
    return re.sub(r"[^a-z0-9]", "", s.lower())


def write_states(path: str, extra: str | None, out: str) -> None:
    """Full ISTAT list of foreign states -> cittadinanza.csv (codice, paese, area, continente, iso2, iso3,
    codice_catastale). Codes in `extra` that ISTAT no longer lists (historic states) are kept."""
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)
    rows = rows["resultset"] if isinstance(rows, dict) else rows
    d = pd.DataFrame(rows)
    d = d[d["TIPOLOGIA_PAESE_ESTERO"].astype(str).str.lower().str.startswith("stato")].copy()
    codice = d["CODICE_ISTAT"].astype(int).astype(str).str.zfill(3)
    ue = d["DESC_COD_SUB_CONT_IT"].astype(str).str.lower().str.contains("unione europea")
    europa = d["DESC_CONT_IT"].astype(str).str.lower().eq("europa")
    area = np.where(codice == "100", "Italia", np.where(ue, "UE", np.where(europa, "Europa extra UE", "Extra Europa")))
    out_df = pd.DataFrame({
        "codice": codice, "paese": d["DENOMINAZIONE_IT"].astype(str), "area": area,
        "continente": d["DESC_CONT_IT"].astype(str), "iso2": d.get("ISO_3166_ALPHA2"),
        "iso3": d.get("ISO_3166_ALPHA3"), "codice_catastale": d.get("COD_AT"),
    }).drop_duplicates("codice")
    if extra and os.path.exists(extra):
        old = pd.read_csv(extra, dtype=str)
        old = old[~old["codice"].isin(out_df["codice"])]
        out_df = pd.concat([out_df, old], ignore_index=True)
    out_df.sort_values("codice").to_csv(out, index=False)
    print(f"cittadinanza: {len(out_df)} states")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--confini", required=True)
    ap.add_argument("--posas", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tolerance", type=float, default=120.0, help="simplification tolerance in metres")
    ap.add_argument("--situas", nargs="*", help="ISTAT SITUAS code-translation JSON files (pfun=99)")
    ap.add_argument("--paesi", help="ISTAT foreign states JSON (SITUAS pfun=466)")
    ap.add_argument("--cittadinanza-extra", help="existing cittadinanza.csv whose codes missing from ISTAT are kept")
    a = ap.parse_args()

    com = gpd.read_file(glob.glob(os.path.join(a.confini, "Com*", "*.shp"))[0], encoding="utf-8")
    prov = gpd.read_file(glob.glob(os.path.join(a.confini, "ProvCM*", "*.shp"))[0], encoding="utf-8").drop(columns="geometry")
    reg = gpd.read_file(glob.glob(os.path.join(a.confini, "Reg*", "*.shp"))[0], encoding="utf-8").drop(columns="geometry")

    prov = prov[["COD_UTS", "SIGLA", "DEN_UTS"]].rename(columns={"COD_UTS": "cod_uts", "SIGLA": "sigla_prov", "DEN_UTS": "provincia"})
    reg = reg[["COD_REG", "DEN_REG"]].rename(columns={"COD_REG": "cod_reg", "DEN_REG": "regione"})

    pts = com.geometry.representative_point().to_crs(4326)
    base = pd.DataFrame({
        "cod_istat": com["PRO_COM_T"].astype(str).str.zfill(6),
        "comune": com["COMUNE"],
        "comune_alt": com["COMUNE_A"].fillna(""),
        "cod_uts": com["COD_UTS"],
        "cod_reg": com["COD_REG"],
        "lat": pts.y.round(5),
        "lon": pts.x.round(5),
        "area_km2": (com.geometry.area / 1e6).round(3),
    })
    base = base.merge(prov, on="cod_uts", how="left").merge(reg, on="cod_reg", how="left")
    base["cod_prov"] = base["cod_istat"].str[:3]

    pop, year, names = read_posas(a.posas)
    # Codes that changed after the population year (e.g. the 2025 Sardinian provinces reform):
    # match them by normalised name among the POSAS codes that no longer exist.
    gone = sorted(set(pop["cod_istat"]) - set(base["cod_istat"]))
    new = base[~base["cod_istat"].isin(pop["cod_istat"])]
    gone_names = names[names["cod_istat"].isin(gone)].copy()
    gone_names["key"] = gone_names["comune"].map(norm_name)
    dup = gone_names["key"].duplicated(keep=False)
    gone_names = gone_names[~dup]
    new_keys = new.assign(key=new["comune"].map(norm_name))[["cod_istat", "key"]]
    alias = new_keys.merge(gone_names[["cod_istat", "key"]], on="key", suffixes=("", "_storico"))
    alias = alias[["cod_istat_storico", "cod_istat"]].assign(tipo="cambio codice")
    # Mergers (fusioni / incorporazioni): an old municipality whose name appears inside the name of a
    # current municipality of the same province, or the only current municipality of that province
    # still without population.
    left = names[names["cod_istat"].isin(set(gone) - set(alias["cod_istat_storico"]))].copy()
    still_missing = set(new["cod_istat"]) - set(alias["cod_istat"])
    cur = base[["cod_istat", "comune", "cod_prov"]].assign(key=base["comune"].map(norm_name))
    fus = []
    for _, r in left.iterrows():
        k, prov3 = norm_name(r["comune"]), r["cod_istat"][:3]
        cand = cur[(cur["cod_prov"] == prov3) & cur["key"].str.contains(k, regex=False)] if len(k) >= 4 else cur.iloc[0:0]
        if len(cand) != 1:
            cand = cur[(cur["cod_prov"] == prov3) & cur["cod_istat"].isin(still_missing)]
        if len(cand) == 1:
            fus.append({"cod_istat_storico": r["cod_istat"], "cod_istat": cand["cod_istat"].iloc[0], "tipo": "fusione"})
    alias = pd.concat([alias, pd.DataFrame(fus, columns=alias.columns)], ignore_index=True)
    pop_alias = pop.merge(alias, left_on="cod_istat", right_on="cod_istat_storico", suffixes=("_old", ""))
    pop_alias = pop_alias.drop(columns=["cod_istat_old", "cod_istat_storico", "tipo"])
    pop_all = pd.concat([pop[pop["cod_istat"].isin(base["cod_istat"])], pop_alias], ignore_index=True)
    pop_all = pop_all.groupby("cod_istat", as_index=False).sum()
    base = base.merge(pop_all, on="cod_istat", how="left")
    base["anno_popolazione"] = year
    missing = base["pop_tot"].isna().sum()
    print(f"historical codes mapped by name: {len(alias)}")
    # Official ISTAT translation tables (SITUAS "traslazione codici", pfun=99): older code -> current code.
    for path in a.situas or []:
        with open(path, encoding="utf-8") as f:
            rows = json.load(f)
        rows = rows["resultset"] if isinstance(rows, dict) else rows
        tr = pd.DataFrame(rows)[["PRO_COM_T_DT_IN", "PRO_COM_T_DT_FI"]].astype(str)
        tr.columns = ["cod_istat_storico", "cod_istat"]
        tr = tr[(tr["cod_istat_storico"] != tr["cod_istat"]) & tr["cod_istat"].isin(base["cod_istat"])]
        tr = tr[~tr["cod_istat_storico"].isin(alias["cod_istat_storico"]) & ~tr["cod_istat_storico"].isin(base["cod_istat"])]
        tr = tr.drop_duplicates("cod_istat_storico").assign(tipo="traslazione ISTAT")
        alias = pd.concat([alias, tr], ignore_index=True)
        print(f"{os.path.basename(path)}: +{len(tr)} historical codes")
    alias.sort_values("cod_istat_storico").to_csv(os.path.join(a.out, "comuni_codici_storici.csv"), index=False)
    if a.paesi:
        write_states(a.paesi, a.cittadinanza_extra, os.path.join(a.out, "cittadinanza.csv"))
    pop_cols = [c for c in base.columns if c.startswith("pop_")]
    base[pop_cols] = base[pop_cols].astype("Int64")
    cols = ["cod_istat", "comune", "comune_alt", "cod_prov", "sigla_prov", "provincia", "cod_reg", "regione",
            "lat", "lon", "area_km2", "anno_popolazione"] + pop_cols
    base = base[cols].sort_values("cod_istat")

    os.makedirs(os.path.join(a.out, "geo"), exist_ok=True)
    base.to_csv(os.path.join(a.out, "comuni.csv.gz"), index=False, compression="gzip")
    print(f"comuni: {len(base)} rows, population year {year}, without population: {missing}")
    # comuni that exist in POSAS but not in the boundaries and could not be mapped (fusioni after the population year)
    unmapped = sorted(set(gone) - set(alias["cod_istat_storico"]))
    names[names["cod_istat"].isin(unmapped)].to_csv(os.path.join(a.out, "comuni_soppressi_non_mappati.csv"), index=False)
    print(f"codes in POSAS {year} not in boundaries: {len(gone)}, unmapped: {len(unmapped)}")

    simp = com[["PRO_COM_T", "COD_REG", "geometry"]].copy()
    simp["geometry"] = simp.geometry.simplify(a.tolerance, preserve_topology=True)
    simp = simp.to_crs(4326)
    total = 0
    for cod_reg, g in simp.groupby("COD_REG"):
        g = g.rename(columns={"PRO_COM_T": "cod_istat"})[["cod_istat", "geometry"]]
        gj = json.loads(g.to_json(drop_id=True))
        txt = json.dumps(gj, separators=(",", ":"))
        txt = re.sub(r"(\d+\.\d{4})\d+", r"\1", txt)  # 4 decimals ~ 10 m
        path = os.path.join(a.out, "geo", f"comuni_reg_{int(cod_reg):02d}.geojson.gz")
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(txt)
        total += os.path.getsize(path)
    print(f"geojson written, total compressed size {total/1e6:.1f} MB")


if __name__ == "__main__":
    main()
