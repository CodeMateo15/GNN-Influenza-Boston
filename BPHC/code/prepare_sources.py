"""Turn each data source's weekly counts into the city folder the forecasting model reads.

    python prepare_sources.py --config sources.local.toml --out live            # every source
    python prepare_sources.py --config sources.local.toml --out live --only maven_flu
    python prepare_sources.py --config sources.local.toml --check              # look, write nothing

For BPHC's own surveillance feeds (MAVEN Flu, NSSP Flu, NSSP ILI), not the public
dashboard export (that one is bphc_export_to_city.py). Each source in the config
names a **weekly counts file**: one row per week and ZIP code (or neighborhood),
with the number of cases that week. Columns:

    week     any date in the week (it is moved to the week's Sunday, as BPHC dates weeks)
    area     a 5-digit ZIP code, or one of the 14 BPHC neighborhood names
    count    the number of cases (a whole number, 0 or more)

**This script never reads case-level (one row per person or visit) data.** The
feeds arrive that way, so a small script that stays on the BPHC computer
(`aggregate.local.py`, never committed; see SOURCES_SETUP.md) counts the cases
per week and ZIP and writes this file. A file that looks case-level (repeated
week + area rows, or columns such as patient, MRN or date of birth) is refused.

For each source it then:
- maps ZIP codes to the 14 neighborhoods (zip_to_area.csv, plus
  zip_to_area.local.csv for any ZIP to add or override), and sums them;
- counts a neighborhood-week with no row as 0 cases (a count file has no
  suppression), from the first week in the file to the last;
- turns counts into a rate per 100,000 residents with population.csv, because
  neighborhoods differ in size (the models forecast rates; make_bphc.py turns
  the forecast back into expected counts);
- writes live/boston_<key>/: rates.csv, counts.csv, the neighborhood map and
  borders, weather (Open-Meteo; skip with --no-weather), and source.json (what
  the numbers measure, for the tables and the website).

Problems exit with status 2 and a plain message. --check prints only weekly
totals and unmatched ZIP codes, never a row of the file.

Needs Python 3.11+ (tomllib) and the full requirements.txt (areafluforecast).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
AREAS = ["Allston/Brighton", "Back Bay/Beacon Hill/Downtown/North End/West End", "Charlestown",
         "Dorchester", "East Boston", "Fenway", "Hyde Park", "Jamaica Plain", "Mattapan",
         "Roslindale", "Roxbury", "South Boston", "South End", "West Roxbury"]
COLUMNS = ["week", "area", "count"]
# Column names that mean a file holds people or visits, not weekly totals
# (areaFluForecast's constitution, Article 1).
PERSON_LEVEL = re.compile(r"patient|mrn|medical.?record|birth|dob|address|street|phone|e-?mail|"
                          r"first.?name|last.?name|full.?name|ssn|case.?id|visit.?id|"
                          r"encounter|accession|specimen.?id", re.I)
MIN_WEEKS = 104  # two years: the models need past seasons to learn from
MEASURES = {"ed_ili_rate", "confirmed_rate", "other"}


class InputError(ValueError):
    """A missing or unusable input; the command line exits with status 2."""


# --- config ---------------------------------------------------------------------

def read_config(path: Path) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:
        raise InputError("prepare_sources.py needs Python 3.11 or newer (for tomllib)") from None
    if not path.is_file():
        hint = (" Copy sources.example.toml to sources.local.toml and fill it in."
                if path.name == "sources.local.toml" else "")
        raise InputError(f"no config file {path}.{hint}")
    config = tomllib.loads(path.read_text())
    if not config.get("sources"):
        raise InputError(f"{path} has no [sources.<key>] tables")
    for key, src in config["sources"].items():
        if not re.fullmatch(r"[a-z0-9_]+", key):
            raise InputError(f"source key {key!r}: use lower-case letters, digits and _ only")
        for field in ("label", "counts", "measure", "unit", "unit_short"):
            if not src.get(field):
                raise InputError(f"[sources.{key}] needs {field} = ...")
        if src["measure"] not in MEASURES:
            raise InputError(f"[sources.{key}] measure must be one of {sorted(MEASURES)}")
    return config


def resolve(base: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else base / path


def zip_map(config: dict, base: Path) -> dict[str, str]:
    defaults = config.get("defaults", {})
    out = {}
    for name in (defaults.get("zip_map", "zip_to_area.csv"),
                 defaults.get("zip_map_local", "zip_to_area.local.csv")):
        path = resolve(base, name)
        if not path.is_file():
            continue
        frame = pd.read_csv(path, dtype=str)
        bad = sorted(set(frame["area"]) - set(AREAS))
        if bad:
            raise InputError(f"{path} maps to unknown neighborhoods {bad}; use one of {AREAS}")
        out.update(zip(frame["zip"].str.strip().str.zfill(5), frame["area"]))
    if not out:
        raise InputError("no ZIP map found (zip_to_area.csv)")
    return out


def population(config: dict, base: Path) -> pd.Series:
    path = resolve(base, config.get("defaults", {}).get("population", "population.csv"))
    if not path.is_file():
        raise InputError(f"no population file {path}")
    pop = pd.read_csv(path).set_index("area")["population"].astype(float)
    missing = sorted(set(AREAS) - set(pop.index))
    if missing or (pop.reindex(AREAS) <= 0).any():
        raise InputError(f"{path} needs a population above 0 for every neighborhood "
                         f"(missing: {missing})")
    return pop.reindex(AREAS)


# --- one source ---------------------------------------------------------------------

def read_counts(path: Path, zips: dict[str, str]) -> tuple[pd.DataFrame, dict]:
    """Weeks x the 14 neighborhoods of case counts, and what was dropped (totals only)."""
    if not path.is_file():
        raise InputError(f"no weekly counts file {path}. Run aggregate.local.py first "
                         "(SOURCES_SETUP.md, step 2).")
    frame = pd.read_csv(path, dtype={"area": str}) if path.suffix != ".parquet" else \
        pd.read_parquet(path)
    person = [c for c in frame.columns if PERSON_LEVEL.search(str(c))]
    if person:
        raise InputError(f"{path} has columns that look case-level ({person}). This script "
                         "takes weekly counts only: week, area, count. Count the cases per week "
                         "and ZIP first (aggregate.local.py).")
    missing = [c for c in COLUMNS if c not in frame.columns]
    if missing:
        raise InputError(f"{path} lacks columns {missing}; it needs exactly week, area, count")
    extra = [c for c in frame.columns if c not in COLUMNS]
    if extra:
        raise InputError(f"{path} has extra columns {extra}; keep only week, area, count")
    frame["week"] = pd.to_datetime(frame["week"], errors="coerce")
    frame["count"] = pd.to_numeric(frame["count"], errors="coerce")
    bad = frame["week"].isna() | frame["count"].isna() | frame["area"].isna()
    if bad.any():
        raise InputError(f"{path}: {int(bad.sum())} row(s) with a blank or unreadable week, "
                         "area or count")
    if (frame["count"] < 0).any() or (frame["count"] % 1 != 0).any():
        raise InputError(f"{path}: counts must be whole numbers, 0 or more")
    # Sunday-start weeks, as BPHC and the models date them.
    frame["week"] = (frame["week"] - pd.to_timedelta((frame["week"].dt.dayofweek + 1) % 7,
                                                     unit="D")).dt.normalize()
    frame["area"] = frame["area"].astype(str).str.strip()
    if frame.duplicated(["week", "area"]).any():
        n = int(frame.duplicated(["week", "area"]).sum())
        raise InputError(f"{path}: {n} repeated week + area row(s). A counts file has one row "
                         "per week and ZIP; repeated rows usually mean case-level data or a "
                         "week split in two.")
    is_zip = frame["area"].str.fullmatch(r"\d{3,5}(-\d{4})?")
    frame.loc[is_zip, "area"] = frame.loc[is_zip, "area"].str[:5].str.zfill(5)
    frame["hood"] = frame["area"].where(frame["area"].isin(AREAS), frame["area"].map(zips))
    unmatched = frame[frame["hood"].isna()].groupby("area")["count"].sum().sort_values(
        ascending=False)
    kept = frame.dropna(subset=["hood"])
    if kept.empty:
        raise InputError(f"{path}: no row matched a Boston ZIP code or neighborhood")
    wide = kept.groupby(["week", "hood"])["count"].sum().unstack("hood")
    weeks = pd.date_range(wide.index.min(), wide.index.max(), freq="7D")
    wide = wide.reindex(index=weeks, columns=AREAS).fillna(0.0)
    wide.index.name = "week"
    report = {"rows": len(frame), "cases": int(frame["count"].sum()),
              "cases_unmatched": int(unmatched.sum()), "unmatched": unmatched.head(15).to_dict(),
              "first_week": str(weeks.min().date()), "last_week": str(weeks.max().date()),
              "weeks": len(weeks)}
    return wide, report


def display(src: dict) -> dict:
    """What the website and tables say the numbers are (data.CITY_INFO keys)."""
    out = {"unit": src["unit"], "unit_short": src["unit_short"],
           "source": src.get("source", src["label"]),
           "measure_noun": src.get("measure_noun", "flu"),
           "indicator": src.get("indicator", src["label"]),
           "suppressed_note": "Counts come from BPHC's internal feed and are not suppressed: "
                              "a week with no cases shows 0. For BPHC use only.",
           "flusight_target": "wk inc flu rate"}
    return out


def write_source(key: str, src: dict, counts: pd.DataFrame, pop: pd.Series, out: Path,
                 weather: bool) -> Path:
    import dataclasses

    import areafluforecast as af

    rates = counts.div(pop, axis=1) * 100_000
    city = af.load_sample("boston", weather=False).with_rates(rates)
    city = dataclasses.replace(city, label=f"Boston ({src['label']})")
    if weather:
        city.fetch_weather(verbose=False)
    folder = out / f"boston_{key}"
    af.save_city(city, folder)
    counts.astype(int).to_csv(folder / "counts.csv", date_format="%Y-%m-%d")
    pop.rename("population").rename_axis("area").to_csv(folder / "population.csv")
    (folder / "source.json").write_text(json.dumps({
        "key": key, "label": src["label"], "measure": src["measure"],
        "measure_note": src.get("measure_note", ""), "rate_per": 100_000,
        "display": display(src)}, indent=2) + "\n")
    return folder


# --- command line ---------------------------------------------------------------------

def run(args) -> None:
    config = read_config(args.config)
    base = args.config.resolve().parent
    zips, pop = zip_map(config, base), population(config, base)
    keys = args.only or list(config["sources"])
    unknown = sorted(set(keys) - set(config["sources"]))
    if unknown:
        raise InputError(f"no source {unknown} in {args.config} (it has {list(config['sources'])})")
    for key in keys:
        src = config["sources"][key]
        counts, report = read_counts(resolve(base, src["counts"]), zips)
        total = counts.sum(axis=1)
        print(f"{key} ({src['label']}): {report['weeks']} weeks, {report['first_week']} to "
              f"{report['last_week']}; {report['cases']} cases in {report['rows']} rows, "
              f"{report['cases_unmatched']} outside the ZIP map", flush=True)
        if report["unmatched"]:
            print("  unmatched areas (cases): " + ", ".join(
                f"{a} ({int(n)})" for a, n in report["unmatched"].items()), flush=True)
        print("  last 8 weeks, citywide cases: " + ", ".join(
            f"{w.date()}: {int(n)}" for w, n in total.tail(8).items()), flush=True)
        if report["weeks"] < MIN_WEEKS:
            raise InputError(f"{key}: only {report['weeks']} weeks of data; the models need at "
                             f"least {MIN_WEEKS} (two years). Give the aggregator older files.")
        if args.check:
            continue
        folder = write_source(key, src, counts, pop, args.out, weather=not args.no_weather)
        print(f"  wrote {folder}", flush=True)
    if not args.check:
        print(f"Outputs: {args.out}", flush=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", type=Path, default=HERE / "sources.local.toml",
                        help="the sources file (default: sources.local.toml beside this script)")
    parser.add_argument("--out", type=Path, default=Path("live"),
                        help="where to write boston_<key>/ folders (default: live)")
    parser.add_argument("--only", nargs="+", metavar="KEY", help="just these sources")
    parser.add_argument("--check", action="store_true",
                        help="read and report (weekly totals only); write nothing")
    parser.add_argument("--no-weather", action="store_true", help="skip the Open-Meteo fetch")
    args = parser.parse_args(argv)
    try:
        run(args)
    except InputError as exc:
        print(f"prepare_sources: {exc}", file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
