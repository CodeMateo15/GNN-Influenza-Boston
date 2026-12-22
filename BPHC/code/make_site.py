"""Make the offline website: the whole Boston Flu Outlook site as one HTML file.

    # one data source (the public dashboard's ILI rate)
    python make_site.py --origin live/2026_27/boston --out ../output/boston_flu_outlook.html

    # BPHC's own sources in one file, with a "Data" control in the top bar
    python make_site.py --origin live/2026_27 --sources maven_flu nssp_flu nssp_ili \
        --out ../output/boston_flu_outlook.html

Input: archived forecast folders, the same ones make_bphc.py reads (written each
week by `live_forecast.py run`). --origin is one week's folder, or a city folder
holding weeks (the newest is used). With --sources, --origin is the season folder
and each source's newest week is read from live/<season>/boston_<source>/
("dashboard" means live/<season>/boston/). Earlier weeks beside it and the season's
scores.csv, if present, fill in the live track record.

Output: a single .html file with every tab, neighborhood and chart of the public
site built in, about 14 MB per source. Open it in any browser: it needs no internet
connection and no server, makes no network requests, and nothing in it leaves the
computer. It is a snapshot: make a new one each week. Built from BPHC's own
sources, it holds their data: keep it inside BPHC.

Left out compared with the public site: the Chicago tab (BPHC's run has no Chicago
data). "What's driving it" appears only when `live_forecast.py explain` has been
run for that week. The site's code is in outlook/ (a copy; see outlook/README.md).

Needs numpy, pandas and shiny (requirements-report.txt); no PyTorch.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTLOOK = HERE / "outlook"
sys.path.insert(0, str(HERE))
from make_bphc import InputError, newest_week, source_info  # noqa: E402


def city_dir(key: str) -> str:
    """A source key -> its city folder name under live/ and live/<season>/."""
    return "boston" if key in ("dashboard", "boston") else f"boston_{key}"


def build(origin: str | Path, sources: list[str] | None = None) -> str:
    """The site as one HTML string, from an archived forecast folder (or, with
    `sources`, a season folder holding one city folder per source)."""
    origin = Path(origin)
    if not origin.exists():
        raise InputError(f"missing input {origin}")
    if sources:
        weeks = []
        for key in sources:
            folder = origin / city_dir(key)
            if not folder.exists():
                raise InputError(f"no forecasts for {key} in {folder}. Run step 2 for it: "
                                 f"python live_forecast.py run --city {city_dir(key)} ...")
            weeks.append((key, newest_week(folder)))
    else:
        weeks = [(None, newest_week(origin))]
    if str(OUTLOOK) not in sys.path:
        sys.path.insert(0, str(OUTLOOK))
    try:  # outlook/ is put on the path above
        from core.stage import StageError, stage
        import export_html
    except ModuleNotFoundError as exc:
        raise InputError(f"{exc.name} is not installed: pip install -r requirements-report.txt")
    geo = json.loads((OUTLOOK / "boston" / "geo.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        built = []
        try:
            for key, week in weeks:
                info = source_info(week)
                key = key or info["key"]
                out = Path(tmp) / key / "boston"
                stage("boston", week, out, edges=OUTLOOK / "boston" / "edges.csv", geo=geo,
                      display=info.get("display"))
                built.append((key, info["label"], out.parent))
            if len(built) == 1:
                return export_html.build(built[0][2])
            return export_html.build(sources=built)
        except (StageError, export_html.ExportError) as exc:
            raise InputError(str(exc)) from None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--origin", required=True, type=Path,
                        help="an archived forecast folder, e.g. live/2026_27/boston/2026-11-08 "
                             "(or live/2026_27/boston for the newest week); with --sources, the "
                             "season folder, e.g. live/2026_27")
    parser.add_argument("--sources", nargs="+", metavar="KEY",
                        help="several data sources in one file, e.g. maven_flu nssp_flu nssp_ili "
                             "(dashboard = the public dashboard's ILI rate); the first is shown "
                             "first")
    parser.add_argument("--out", type=Path, default=Path("../output/boston_flu_outlook.html"),
                        help="the .html file to write (default ../output/boston_flu_outlook.html)")
    args = parser.parse_args(argv)
    try:
        page = build(args.origin, args.sources)
    except InputError as exc:
        print(f"make_site: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page, encoding="utf-8")
    print(f"wrote {args.out} ({len(page.encode()) / 1e6:.1f} MB)")
    print(f"Outputs: {args.out}")


if __name__ == "__main__":
    main()
