"""The live track: forecast 1-4 weeks past the newest week, archive it, score it later.

    # refresh the data first (step 1 of BPHC/README.md), then
    python bphc_export_to_city.py --export "BPHC Dashboard Influenza Neighborhood.csv" --out live/boston
    python prepare_sources.py --config sources.local.toml --out live      # or: internal sources

    # every week: load the season's saved models (minutes; nothing is retrained).
    # All four models by default (gnn_st lstm colagnn arima); "avg", their average, and
    # "persistence" (same as last week) are added to every forecast.
    python live_forecast.py run --city boston --models-dir ../models/2026_27/boston

    # once a season (heavy, ~2.5 h; --models lstm colagnn arima adds to a folder that
    # already holds gnn_st):
    python live_forecast.py train --city boston --out ../models/2026_27/boston

    # optional: what drove the graph model's forecast (drivers.csv in the newest week's
    # folder; fills the site's "What's driving it" tab)
    python live_forecast.py explain --city boston --models-dir ../models/2026_27/boston

    # all in one, retraining everything (~4 h; or AREAFLU_QUICK=1 for a quick test)
    python live_forecast.py run --city boston

    # or split up, to run the pieces in parallel (e.g. the past-season backtest for a
    # new data source, 12 parts of about 1-1.5 CPU-hours each):
    python live_forecast.py backtest-part --city boston --index 0..11
    python live_forecast.py forecast-part --city boston --horizon 1..4
    python live_forecast.py assemble --city boston

    python live_forecast.py score --city boston     # light: once new weeks arrive

A copy of areaFluForecast's scripts/live_forecast.py (the package's current script,
which runs on release 1.3.1), standalone: it needs only the installed package. One
addition: a plain message, instead of a traceback, when the city folder from step 1
is missing.

Layout under --root (default live/):
    <city>/                         the data, as export_sample.py --out writes it
    runs/<city>/backtest_*          the trust-check backtest, reused until the seasons change
    runs/<city>/parts/              per-task pieces before `assemble`
    models/<season>/<city>/         `train` output: <model>_h<h>.pt + manifest.json +
                                    pinned_rates.csv (the pre-season weeks they learned from)
    <season>/<city>/<origin>/       one frozen folder per forecast: forecast.csv,
                                    forecast_flusight.csv, trust.md, rates_asof.csv, meta.json,
                                    runtime.csv (seconds per model and horizon),
                                    drivers.csv + drivers.json (`explain`)
    <season>/<city>/scores.csv      every archived forecast joined to what happened

This track is separate from the paper's backtest: its forecasts are written once and
never re-run, so the scores are a true prospective record. Persistence is forecast
alongside the models so each week has its "same as last week" reference, and "avg"
(the four models' quantiles averaged, areafluforecast.ensemble) is added to every
archive and backtest the four models are all in.

With --models-dir, the weeks before the season start come from the folder's
pinned_rates.csv, not the new export: the source keeps revising old weeks (a Fenway
week from 2025 moved 4.0 -> 2.6 in a later BPHC download), and frozen models must see the
history they were trained on. Every week from the season start on comes from the new
export, revisions included. Changed old weeks are listed and then ignored; a forecast only
reads the last few weeks, so retraining for them is not worth it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import tempfile
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pandas as pd

import areafluforecast as af
from areafluforecast.backtest import BacktestResult, combine
from areafluforecast.configs import DEFAULT_MODELS, is_freezable
from areafluforecast.engine import make_split, make_window
from areafluforecast.ensemble import ENSEMBLE, backtest_with_average, with_average
from areafluforecast.forecast import _trust
from areafluforecast.scoring import add_cell_scores


HORIZONS = (1, 2, 3, 4)
PINNED = "pinned_rates.csv"
SEASON_GLOB = "[0-9][0-9][0-9][0-9]_[0-9][0-9]"



def maybe_quick(config):
    """AREAFLU_QUICK=1 shrinks a config to seconds, to test the script end to end."""
    from dataclasses import fields

    if not os.environ.get("AREAFLU_QUICK"):
        return config
    names = {f.name for f in fields(config)}
    small = {"n_seeds": 1, "epochs": 2, "mc_samples": 4}
    return replace(config, **{k: v for k, v in small.items() if k in names})

HORIZONS = (1, 2, 3, 4)
PINNED = "pinned_rates.csv"
SEASON_GLOB = "[0-9][0-9][0-9][0-9]_[0-9][0-9]"


# --- helpers -------------------------------------------------------------------

def city_folder(args) -> Path:
    """The city folder step 1 writes (--data, else <root>/<city>), checked to exist."""
    folder = Path(args.data or Path(args.root) / args.city)
    if not (folder / "city.json").is_file():
        # Added in the BPHC copy: the package would stop with a bare FileNotFoundError.
        step1 = (f'    python bphc_export_to_city.py --export "BPHC Dashboard Influenza Neighborhood.csv"'
                 f" --out {folder}\n" if args.city == "boston" else
                 f"    python prepare_sources.py --config sources.local.toml --out {Path(args.root)}\n")
        raise SystemExit(
            f"No city data in {folder}/ (no city.json). Run step 1 first, from this same folder:\n"
            + step1 +
            "It writes the folder this command reads. If you already ran it somewhere else, run "
            "this from that folder, or pass the folder it wrote with --data.")
    return folder


def load(args) -> af.City:
    city = af.load_city(city_folder(args), name=args.city)
    if getattr(args, "models_dir", None):
        city = pin_history(city, Path(args.models_dir))
    if getattr(args, "as_of", None):
        as_of = pd.Timestamp(args.as_of)
        weather = {k: v.loc[:as_of] for k, v in city.weather.items()} if city.weather else None
        city = replace(city, rates=city.rates.loc[:as_of], weather=weather)
    return city


def pin_history(city: af.City, folder: Path) -> af.City:
    """`city` with the weeks before `folder`'s anchor replaced by its pinned_rates.csv,
    the rates its frozen models were trained on. Reports any old week the export changed."""
    path, manifest = folder / PINNED, folder / "manifest.json"
    if not path.is_file() or not manifest.is_file():
        return city
    anchor = pd.Timestamp(json.loads(manifest.read_text())["anchor"])
    pinned = pd.read_csv(path, index_col=0, parse_dates=True)
    pinned.columns = pinned.columns.astype(str)
    if sorted(pinned.columns) != sorted(city.rates.columns):
        raise SystemExit(f"{path} has other areas than the export; retrain with `train`.")
    pinned = pinned.loc[pinned.index < anchor, list(city.rates.columns)]
    fresh = city.rates.loc[city.rates.index < anchor].reindex(pinned.index)
    a, b = pinned.round(6), fresh.round(6)
    changed = (a != b) & ~(a.isna() & b.isna())
    cells = [(week, area) for week, area in changed.stack().loc[lambda x: x].index]
    if cells:
        print(f"The export revised {len(cells)} rate(s) before {anchor.date()}; keeping the "
              f"values the frozen models were trained on ({path}):", flush=True)
        for week, area in cells[:20]:
            print(f"  {week.date()} {area}: kept {a.at[week, area]}, export has "
                  f"{b.at[week, area]}", flush=True)
        if len(cells) > 20:
            print(f"  ... and {len(cells) - 20} more", flush=True)
    rates = pd.concat([pinned, city.rates.loc[city.rates.index >= anchor]])
    return replace(city, rates=rates)


def season_year(city: af.City, week: pd.Timestamp) -> int:
    return week.year if week >= city.season_window(week.year)[0] else week.year - 1


def season_of(city: af.City, week: pd.Timestamp) -> str:
    return city.season_label(season_year(city, week)).replace("-", "_")


def season_start(city: af.City) -> pd.Timestamp:
    """Where the live season's scored window opens: the anchor `train` uses, as the
    backtest does for each past season."""
    return city.season_window(season_year(city, city.rates.index.max()))[0]


def saved_models(models) -> list[str]:
    """The models `train` saves and --models-dir loads: all but the baselines."""
    return [m for m in models if is_freezable(af.resolve(m))]


def check_models_dir(args, city: af.City) -> Path | None:
    """--models-dir, checked to hold this season's frozen models for every saved model
    and horizon. Fails rather than quietly retraining."""
    if not getattr(args, "models_dir", None):
        return None
    folder = Path(args.models_dir)
    manifest = folder / "manifest.json"
    if not manifest.is_file():
        raise SystemExit(f"{manifest} not found. Run `live_forecast.py train` first.")
    info = json.loads(manifest.read_text())
    season = season_of(city, city.rates.index.max())
    if info.get("season") != season or info.get("city") != args.city:
        raise SystemExit(f"{folder} holds {info.get('city')} {info.get('season')} models, but this "
                         f"forecast is {args.city} {season}. Retrain for the new season with "
                         "`live_forecast.py train`.")
    missing = [f"{m}_h{h}.pt" for m in saved_models(args.models) for h in HORIZONS
               if not (folder / f"{m}_h{h}.pt").is_file()]
    if missing:
        raise SystemExit(f"{folder} is missing {missing}. Run `live_forecast.py train`.")
    return folder


def trust_seasons(args, city: af.City) -> list[int]:
    return list(args.seasons or city.complete_seasons()[-3:])


def quick_configs(models) -> dict:
    """AREAFLU_QUICK=1: tiny configs to smoke-test the script before the cluster."""
    out = {}
    for m in models:
        full, small = af.resolve(m), maybe_quick(af.resolve(m))
        if small != full:
            out[m] = {k: v for k, v in asdict(small).items() if k in ("n_seeds", "epochs", "mc_samples")}
    return out


def cached_backtest(runs: Path, city: str, seasons, models) -> BacktestResult | None:
    root = runs / city
    for meta in sorted(root.glob("backtest_*/backtest.json"), reverse=True) if root.exists() else []:
        info = json.loads(meta.read_text())
        if (info.get("seasons") == list(seasons) and set(HORIZONS) <= set(info.get("horizons", []))
                and set(models) <= set(info.get("models", []))):
            return BacktestResult.load(meta.parent)
    return None


def machine() -> str:
    """Where a forecast ran, in words that say nothing about who ran it."""
    name = {"Darwin": "macOS"}.get(platform.system(), platform.system())
    return f"{name} {platform.machine()}, {os.cpu_count()} CPUs"


def timed_forecast(city: af.City, models, horizons, configs: dict, frozen: Path | None = None,
                   jobs: int = 1) -> tuple[pd.DataFrame, pd.DataFrame]:
    """af.forecast one model and horizon at a time, timing each. Each config carries
    its own seed, so the numbers match a single call with every model, and running
    horizons in `jobs` parallel processes changes nothing but the wall time. Graph
    models are loaded from `frozen` when given. The trust check is left to
    archive(), which has the backtest."""
    horizons = list(horizons)
    if jobs > 1 and len(horizons) > 1:
        with ProcessPoolExecutor(max_workers=min(jobs, len(horizons))) as pool:
            parts = list(pool.map(timed_forecast, [city] * len(horizons), [models] * len(horizons),
                                  [(h,) for h in horizons], [configs] * len(horizons),
                                  [frozen] * len(horizons)))
        return (pd.concat([t for t, _ in parts], ignore_index=True),
                pd.concat([r for _, r in parts], ignore_index=True))
    loaded = set(saved_models(models)) if frozen is not None else set()
    frames, rows = [], []
    for horizon in horizons:
        for model in models:
            started = time.perf_counter()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", af.TrustWarning)
                fc = af.forecast(city, (model,), horizons=(horizon,), configs=configs, backtest=None,
                                 out_dir=None, frozen=frozen if model in loaded else None)
            seconds = time.perf_counter() - started
            frames.append(fc.table)
            config = af.resolve(model, configs.get(model))
            rows.append({"model": model, "horizon": horizon, "seconds": round(seconds, 2),
                         "n_seeds": getattr(config, "n_seeds", None),
                         "epochs": 0 if model in loaded else getattr(config, "epochs", None),
                         "loaded": model in loaded, "machine": machine()})
            print(f"{model} {horizon} wk: {seconds:.1f}s{' (loaded)' if model in loaded else ''}",
                  flush=True)
    return pd.concat(frames, ignore_index=True), pd.DataFrame(rows)


def training_window(city: af.City, model: str = "gnn_st", horizon: int = 1,
                    anchor: pd.Timestamp | None = None) -> dict:
    """The target weeks one model learned from and held out, by the same split
    forecast() uses (anchored at the season start for frozen models), so the app
    can say which seasons are training seasons."""
    last = city.rates.index.max()
    future = pd.date_range(last + pd.Timedelta(days=7), periods=max(HORIZONS), freq="7D")
    index = city.rates.index.append(future)
    window = make_window(af.resolve(model), horizon, future[0] if anchor is None else anchor,
                         future[-1])
    split = make_split(index, window, only_origin=len(city.rates) - 1)
    span = lambda origins: [str(index[origins[0] + horizon].date()),
                            str(index[origins[-1] + horizon].date())]
    return {"model": model, "horizon": horizon, "train_targets": span(split.train),
            "validation_targets": span(split.val)}


def archive(args, city: af.City, table: pd.DataFrame, bt: BacktestResult, quick: bool,
            runtime: pd.DataFrame | None = None, frozen: Path | None = None) -> Path:
    """Write the frozen forecast folder. Never overwrites without --force."""
    origin = city.rates.index.max()
    season = season_of(city, origin)
    folder = Path(args.root) / season / args.city / str(origin.date())
    if folder.exists() and not args.force:
        raise SystemExit(f"{folder} exists. Archived forecasts are never overwritten; "
                         "pass --force only to replace a broken run.")
    ref = af.forecast(city, ("persistence",), horizons=HORIZONS, backtest=None, out_dir=None,
                      progress=False)
    # The average of the four models, when all four ran; scored in the backtest the same way.
    table = with_average(table)
    bt = backtest_with_average(bt)
    models = [*args.models, *([ENSEMBLE] if ENSEMBLE in set(table["model"]) else [])]
    trust, notes = _trust(bt, models, HORIZONS)
    table = pd.concat([table.drop(columns=["trust"], errors="ignore").merge(
                           trust, on=["model", "horizon"], how="left"),
                       ref.table.assign(trust="reference")], ignore_index=True)
    folder.mkdir(parents=True, exist_ok=True)
    table.to_csv(folder / "forecast.csv", index=False)
    af.ForecastResult(city=args.city, table=table, history=city.rates,
                      trust=trust).to_flusight().to_csv(folder / "forecast_flusight.csv", index=False)
    (folder / "trust.md").write_text("# Trust check\n\n" + "\n".join(
        f"- {n}" for n in notes or ["Every model beat persistence in the backtest."]) + "\n")
    city.rates.to_csv(folder / "rates_asof.csv", date_format="%Y-%m-%d")
    bt.comparison.to_csv(folder / "backtest_comparison.csv", index=False)
    bt.scores.to_csv(folder / "backtest_scores.csv", index=False)
    if runtime is not None and not runtime.empty:
        runtime.to_csv(folder / "runtime.csv", index=False)
    (folder / "meta.json").write_text(json.dumps({
        "city": args.city, "label": city.label, "season": season,
        "origin": str(origin.date()), "horizons": list(HORIZONS), "models": list(args.models),
        "ensemble": ({"name": ENSEMBLE, "members": list(DEFAULT_MODELS), "method": "quantile mean"}
                     if ENSEMBLE in models else None),
        "backtest": str(bt.path), "backtest_seasons": bt.meta.get("season_labels"),
        "training": training_window(city, anchor=season_start(city) if frozen else None),
        "frozen_models": (json.loads((frozen / "manifest.json").read_text())
                          if frozen is not None else None),
        "issued": time.strftime("%Y-%m-%dT%H:%M:%S"), "quick": quick}, indent=2) + "\n")
    print(f"Outputs: {folder}", flush=True)
    return folder


# --- commands --------------------------------------------------------------------

def run(args) -> None:
    city = load(args)
    print(city.summary(), flush=True)
    frozen = check_models_dir(args, city)
    configs = quick_configs(args.models)
    seasons = trust_seasons(args, city)
    runs = Path(args.root) / "runs"
    bt = cached_backtest(runs, args.city, seasons, args.models)
    if bt is None:
        print(f"Backtesting seasons {seasons} for the trust check", flush=True)
        bt = af.backtest(city, args.models, seasons=seasons, horizons=HORIZONS, configs=configs,
                         out_dir=runs)
    else:
        print(f"Reusing backtest {bt.path}", flush=True)
    table, runtime = timed_forecast(city, args.models, HORIZONS, configs, frozen, args.jobs)
    archive(args, city, table, bt, bool(configs), runtime, frozen)


def backtest_part(args) -> None:
    """One (season, horizon) of the trust-check backtest. --index i maps to
    seasons[i // 4], horizon HORIZONS[i % 4]."""
    city = load(args)
    seasons = trust_seasons(args, city)
    season, horizon = seasons[args.index // len(HORIZONS)], HORIZONS[args.index % len(HORIZONS)]
    out = Path(args.root) / "runs" / args.city / "parts" / f"bt_{season}_h{horizon}"
    print(f"Backtest part {args.index}: season {city.season_label(season)}, {horizon} wk", flush=True)
    bt = af.backtest(city, args.models, seasons=[season], horizons=(horizon,),
                     configs=quick_configs(args.models), out_dir=None)
    bt.save(out)
    print(f"Outputs: {out}", flush=True)


def train(args) -> None:
    """Train each model on the weeks before the live season starts and save it
    for --models-dir: the same training the backtest gives each past season."""
    city = load(args)
    print(city.summary(), flush=True)
    models = saved_models(args.models)
    if not models:
        raise SystemExit(f"None of {list(args.models)} has anything to train.")
    origin = city.rates.index.max()
    season, anchor = season_of(city, origin), season_start(city)
    out = Path(args.out or Path(args.root) / "models" / season / args.city)
    horizons = (args.horizon,) if args.horizon else HORIZONS
    manifest_path = out / "manifest.json"
    same_season = (manifest_path.is_file() and
                   json.loads(manifest_path.read_text()).get("anchor") == str(anchor.date()))
    if same_season:
        # Adding models to a folder: train them on the history the others were.
        city = pin_history(city, out)
    print(f"Training {models} for {season}, on the weeks before {anchor.date()}", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        fc = af.forecast(city, models, horizons=horizons, configs=quick_configs(models),
                         anchor=anchor, save_models=True, backtest=None, out_dir=tmp)
        out.mkdir(parents=True, exist_ok=True)
        for saved in fc.meta["saved_models"]:
            shutil.copy2(saved, out / Path(saved).name)
    if not (same_season and (out / PINNED).is_file()):
        city.rates.loc[city.rates.index < anchor].to_csv(out / PINNED, date_format="%Y-%m-%d")
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.glob("*.pt"))}
    # Models trained in an earlier call stay listed: train can add models to a folder.
    before = json.loads((out / "manifest.json").read_text()) if (out / "manifest.json").exists() else {}
    if before and before.get("anchor") != str(anchor.date()):
        before = {}
    trained = {**before.get("trained", {m: before.get("trained_through") for m in
                                        before.get("models", [])}),
               **{m: str(origin.date()) for m in models}}
    manifest = {"city": args.city, "season": season, "anchor": str(anchor.date()),
                "trained_through": str(origin.date()),
                "models": [m for m in DEFAULT_MODELS if m in trained] +
                          sorted(set(trained) - set(DEFAULT_MODELS)),
                "trained": trained,
                "package_version": af.__version__, "quick": bool(quick_configs(models)),
                "files": files, "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}
    # Array tasks finish one horizon each; the last to finish lists them all.
    partial = out / f".manifest.{os.getpid()}.json"
    partial.write_text(json.dumps(manifest, indent=2) + "\n")
    partial.replace(out / "manifest.json")
    print(f"Outputs: {out}", flush=True)


def forecast_part(args) -> None:
    city = load(args)
    frozen = check_models_dir(args, city)
    origin = str(city.rates.index.max().date())
    out = Path(args.root) / "runs" / args.city / "parts" / origin / f"fc_h{args.horizon}.csv"
    table, runtime = timed_forecast(city, args.models, (args.horizon,), quick_configs(args.models),
                                    frozen)
    out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out, index=False)
    runtime.to_csv(out.parent / f"runtime_h{args.horizon}.csv", index=False)
    print(f"Outputs: {out}", flush=True)


def assemble(args) -> None:
    city = load(args)
    seasons = trust_seasons(args, city)
    runs = Path(args.root) / "runs"
    parts_dir = runs / args.city / "parts"
    bt = cached_backtest(runs, args.city, seasons, args.models)
    if bt is None:
        wanted = [parts_dir / f"bt_{s}_h{h}" for s in seasons for h in HORIZONS]
        missing = [p.name for p in wanted if not (p / "backtest.json").exists()]
        if missing:
            raise SystemExit(f"Backtest parts missing: {missing}. Run MODE=live_backtest first.")
        parts = [BacktestResult.load(p) for p in wanted]
        stale = [p.name for p, part in zip(wanted, parts)
                 if not set(args.models) <= set(part.predictions["model"])]
        if stale:
            raise SystemExit(f"Backtest parts {stale} predate models {list(args.models)}; delete "
                             "them and rerun MODE=live_backtest.")
        bt = combine(parts)
        bt.save(runs / args.city / f"backtest_{time.strftime('%Y%m%d-%H%M%S')}")
        print(f"Combined {len(wanted)} backtest parts into {bt.path}", flush=True)
    origin = str(city.rates.index.max().date())
    files = [parts_dir / origin / f"fc_h{h}.csv" for h in HORIZONS]
    missing = [f.name for f in files if not f.exists()]
    if missing:
        raise SystemExit(f"Forecast parts for {origin} missing: {missing}. Run MODE=live_forecast.")
    table = pd.concat([pd.read_csv(f, parse_dates=["origin_date", "target_date"], dtype={"area": str})
                       for f in files], ignore_index=True)
    timings = [parts_dir / origin / f"runtime_h{h}.csv" for h in HORIZONS]
    runtime = (pd.concat([pd.read_csv(f) for f in timings], ignore_index=True)
               if all(f.exists() for f in timings) else None)
    archive(args, city, table, bt, bool(quick_configs(args.models)), runtime,
            check_models_dir(args, city))
    print(bt.report(show=False))


def explain(args) -> None:
    """What drove the graph model's forecast at every week since the season start, as
    drivers.csv (+ drivers.json) beside the newest archived forecast. Weeks explained
    in an earlier folder with the same saved models are copied from it, so each week
    only the new origin is computed."""
    from areafluforecast.drivers import METHOD
    from areafluforecast.drivers import explain as explain_frozen

    city = load(args)
    frozen = check_models_dir(argparse.Namespace(**{**vars(args), "models": ["gnn_st"]}), city)
    if frozen is None:
        raise SystemExit("explain needs --models-dir: only saved models can be explained exactly.")
    origin = city.rates.index.max()
    season = season_of(city, origin)
    archive_dir = Path(args.root) / season / args.city
    folder = archive_dir / str(origin.date())
    if not (folder / "meta.json").is_file():
        raise SystemExit(f"{folder} has no forecast yet; run `live_forecast.py run` first.")
    if not json.loads((folder / "meta.json").read_text()).get("frozen_models"):
        raise SystemExit(f"{folder} was forecast by retraining, so the weights behind it were not "
                         "saved and it can't be explained exactly. Forecast with --models-dir.")
    if (folder / "drivers.csv").exists() and not args.force:
        raise SystemExit(f"{folder / 'drivers.csv'} exists; pass --force to explain again.")
    manifest = json.loads((frozen / "manifest.json").read_text())
    key = {"method": METHOD, "seed": args.seed, "anchor": manifest["anchor"],
           "files": {f"gnn_st_h{h}.pt": manifest["files"][f"gnn_st_h{h}.pt"] for h in HORIZONS}}

    cached, source = pd.DataFrame(), None
    for previous in sorted(archive_dir.glob("*/drivers.json"), reverse=True):
        info = json.loads(previous.read_text())
        if previous.parent != folder and {k: info.get(k) for k in key} == key:
            cached = pd.read_csv(previous.parent / "drivers.csv", parse_dates=["origin_date",
                                                                              "target_date"])
            cached = cached[cached["origin_date"] < origin]
            source = previous.parent.name
            break
    weeks = city.rates.index[(city.rates.index >= pd.Timestamp(manifest["anchor"])) &
                             (city.rates.index <= origin)]
    done = set(cached["origin_date"]) if len(cached) else set()
    missing = [w for w in weeks if w not in done]
    print(f"Explaining {len(missing)} origin(s)" +
          (f"; {len(done)} reused from {source}" if done else ""), flush=True)
    started = time.perf_counter()
    new = explain_frozen(city, frozen, origins=missing, horizons=HORIZONS, seed=args.seed,
                         n_perm={w: 256 if w == origin else 128 for w in missing})
    seconds = time.perf_counter() - started

    # The published median is the MC-Dropout mean; the gap to the explained
    # (deterministic) forecast is its own row, so each waterfall ends on it.
    published = pd.read_csv(folder / "forecast.csv", parse_dates=["origin_date"])
    published = published[published["model"] == "gnn_st"].set_index(["horizon", "area"])["predicted"]
    live = new[new["origin_date"] == origin].drop_duplicates(["horizon", "area"])
    adjust = live.assign(driver="adjust", source_area="", se=0.0,
                         value=[published[(h, a)] - out for h, a, out in
                                zip(live["horizon"], live["area"], live["output"])])
    table = pd.concat([cached, new, adjust], ignore_index=True)
    rates = city.rates
    table["actual"] = [rates.at[t, a] if t in rates.index else np.nan
                       for t, a in zip(table["target_date"], table["area"].astype(str))]
    table = table.sort_values(["origin_date", "horizon", "area", "driver", "source_area"])
    table.to_csv(folder / "drivers.csv", index=False, float_format="%.4f",
                 date_format="%Y-%m-%d")
    (folder / "drivers.json").write_text(json.dumps({
        **key, "n_perm": {"live": 256, "earlier": 128}, "origins": len(weeks),
        "computed": [str(w.date()) for w in missing], "reused_from": source,
        "seconds": round(seconds, 1), "machine": machine(),
        "created": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=2) + "\n")
    gap = adjust["value"].abs().max()
    print(f"Explained {len(missing)} origin(s) in {seconds:.0f}s; largest gap to the published "
          f"median {gap:.3f}", flush=True)
    print(f"Outputs: {folder / 'drivers.csv'}", flush=True)


def score(args) -> None:
    root = Path(args.root)
    truth = af.load_city(city_folder(args), name=args.city, weather=False).rates
    actual = truth.stack().rename("actual").rename_axis(["target_date", "area"]).reset_index()
    frames = []
    for path in sorted(root.glob(f"{SEASON_GLOB}/{args.city}/*/forecast.csv")):
        fc = pd.read_csv(path, parse_dates=["origin_date", "target_date"], dtype={"area": str})
        frames.append(fc.merge(actual, on=["target_date", "area"], how="left")
                      .assign(season=path.parents[2].name))
    if not frames:
        raise SystemExit(f"No archived forecasts for {args.city} under {root}.")
    scored = add_cell_scores(pd.concat(frames, ignore_index=True))
    keep = ["season", "model", "origin_date", "target_date", "horizon", "area", "predicted",
            "lower", "upper", "actual", "wis", "abs_error", "covered95", "covered50"]
    for season, part in scored.groupby("season"):
        out = root / season / args.city / "scores.csv"
        part[keep].to_csv(out, index=False)
        done = part[np.isfinite(part["wis"])]
        if done.empty:
            print(f"{season}: no forecast has reached its target week yet ({out})")
            continue
        summary = done.groupby(["horizon", "model"]).agg(
            weeks=("origin_date", "nunique"), wis=("wis", "mean"), coverage95=("covered95", "mean"),
            coverage50=("covered50", "mean"))
        if "persistence" in done["model"].values:
            ref = summary.xs("persistence", level="model")["wis"]
            summary["relative_wis"] = summary["wis"] / summary.index.get_level_values("horizon").map(ref)
        print(f"{season} ({args.city}), scored through {truth.index.max().date()}:")
        print(summary.round(3).to_string())
        print(f"Outputs: {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    commands = {"run": run, "train": train, "backtest-part": backtest_part,
                "forecast-part": forecast_part, "assemble": assemble, "explain": explain,
                "score": score}
    for name in commands:
        p = sub.add_parser(name)
        p.add_argument("--city", required=True)
        p.add_argument("--root", default="live")
        p.add_argument("--data", help="city folder (default <root>/<city>)")
        if name == "score":
            continue
        p.add_argument("--models", nargs="+", default=list(DEFAULT_MODELS))
        p.add_argument("--seasons", nargs="+", type=int,
                       help="trust-check seasons (default: the last 3 complete)")
        p.add_argument("--as-of", help="pretend the data ends this week (sanity checks)")
        if name in ("run", "assemble", "explain"):
            p.add_argument("--force", action="store_true")
        if name == "explain":
            p.add_argument("--seed", type=int, default=0, help="seed for the sampled orderings")
        if name == "backtest-part":
            p.add_argument("--index", type=int, required=True)
        if name == "forecast-part":
            p.add_argument("--horizon", type=int, required=True, choices=HORIZONS)
        if name == "train":
            p.add_argument("--horizon", type=int, choices=HORIZONS,
                           help="train one horizon (one array task); default all four")
            p.add_argument("--out", help="default <root>/models/<season>/<city>")
        if name in ("run", "forecast-part", "assemble", "explain"):
            p.add_argument("--models-dir", help="load the models `train` saved here instead "
                           "of retraining them")
        if name == "run":
            p.add_argument("--jobs", type=int, default=1,
                           help="forecast the horizons in this many processes (same numbers)")
    args = parser.parse_args()
    commands[args.command](args)


if __name__ == "__main__":
    main()
