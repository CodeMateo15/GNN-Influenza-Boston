# Boston flu forecast: BPHC folder

Weekly flu forecasts for Boston's 14 neighborhoods and citywide, 1 to 4 weeks
ahead. They come from four models, the models' average and a "same as last week"
yardstick. This folder holds the code that makes them each week, a sample of its
output, and a record of how accurate past forecasts were. It is set up to run on
a BPHC computer and feed a reporting pipeline or a SharePoint page.

It can forecast four kinds of data, each on its own:

| Data source | What it counts | Where it comes from | Set up with |
|---|---|---|---|
| **BPHC dashboard ILI** | ED visits for influenza-like illness | The public BPHC dashboard export | `bphc_export_to_city.py` |
| **MAVEN Flu** | Lab-confirmed influenza cases | BPHC's MAVEN case surveillance | `prepare_sources.py` |
| **NSSP Flu** | ED visits with an influenza diagnosis | BPHC's NSSP syndromic feed | `prepare_sources.py` |
| **NSSP ILI** | ED visits for influenza-like illness | BPHC's NSSP syndromic feed | `prepare_sources.py` |

The three internal sources are read straight from BPHC's shared drive, so nobody
uploads a CSV. Setting them up the first time is in
[`code/SOURCES_SETUP.md`](code/SOURCES_SETUP.md), written for the AI assistant
on the BPHC computer that can see the data.

| Folder or file | What it is |
|---|---|
| `code/` | The scripts for each weekly step (see [Run it every week](#run-it-every-week)) |
| `models/2026_27/boston/` | This season's saved models for the dashboard ILI source |
| `sample_output/` | An example of what the weekly steps write: the forecast from the week of 2026-10-11 |
| `output/` | Your weekly outputs. Created on first run; git ignores it, so `git pull` never touches it |

## What the numbers mean

**Unit:** each source's weekly count per 100,000 residents. For the dashboard,
that's ED visits for flu-like illness per 100,000, the rate BPHC publishes on its
dashboard. For MAVEN, it's lab-confirmed cases per 100,000, and so on.

- **Forecasts are rates, not raw counts.** Neighborhoods differ a lot in size:
  Dorchester has about 141,000 residents, Charlestown about 20,000. In raw counts,
  Dorchester would look "worse" every week even with less flu.
- **Counts are given too.** For the internal sources, the tables also give each
  forecast as expected cases: the rate × residents ÷ 100,000. Residents come from
  the 2023 American Community Survey, by ZIP code (`code/population.csv`).
- **Measures stay separate.** A MAVEN forecast is not an ILI forecast. Each
  source's tables and website say what it measures. Compare their trends, not
  their levels.

Each forecast row gives five numbers for one neighborhood, one model and one
target week:

| Column | Plain meaning |
|---|---|
| `estimate` | The single best guess (the middle of the forecast) |
| `low50`, `high50` | The **likely range**: the real value should land inside about 1 week in 2 |
| `low95`, `high95` | The **wide range**: the real value should land inside about 19 weeks in 20 |

The ranges always nest: `low95 ≤ low50 ≤ estimate ≤ high50 ≤ high95`. A wide
range means the models are unsure. Ranges are widest at the start of a season,
when rates can turn quickly.

## The models

| Name in the tables | Name on the website | What it is |
|---|---|---|
| `GNN` | Graph model | A neural network that knows which neighborhoods border each other. It is built to catch flu moving from one area to the next. It was the most accurate in the past-season check. |
| `LSTM` | LSTM | A neural network that learns from all neighborhoods' recent weeks together. |
| `Cola-GNN` | Cola-GNN | A graph model from the research literature (Deng et al., 2020), included for comparison. |
| `ARIMA` | ARIMA | A classic statistical forecast. It fits each neighborhood on its own, from its recent weeks and the time of year. |
| `Average` | Average | The four models given equal weight, range by range: the average `low95` is the mean of the four `low95` values, and so on. |
| `Same as last week` | Same as last week | The simplest guess: next week looks like this week. It is the yardstick every model is scored against. |

The Average is there because one model can run high while another runs low, and
the middle is then closer to the truth. That doesn't always happen, and
`accuracy.csv` shows whether it did.

**Running all of them is the default.** `live_forecast.py run` forecasts with
GNN, LSTM, Cola-GNN and ARIMA, then adds the Average and "Same as last week".
`make_bphc.py` and the website show every model the forecast has. For fewer:

```bash
python live_forecast.py run --city boston --models gnn_st lstm --models-dir ../models/2026_27/boston
python make_bphc.py --origin live/2026_27/boston --models gnn_st lstm      # tables for just these
```

The model names on the command line are `gnn_st`, `lstm`, `colagnn` and
`arima`. The Average is added only when all four ran. In `make_bphc.py`,
`--models` picks which models the tables show and average. "Same as last week"
is always included.

**Trained once a season, loaded every week.** The neural networks are trained
once a season, on every week of data up to the season start (June 1), and saved
in `models/`. ARIMA's settings (which lags and trends each neighborhood uses) are
chosen and saved at the same time. Each week the saved models are loaded and fed
that week's data. That's how the past-season accuracy below was measured: one
model per past season, trained before that season opened.

## How "Citywide" is calculated

**Citywide is the simple average of the 14 neighborhoods' rates.** Each
neighborhood counts equally, so Fenway counts as much as Dorchester. The citywide
ranges are averaged the same way: citywide `low95` is the mean of the
neighborhoods' `low95`.

- **Why equal weights:** the dashboard export has no weekly population for each
  neighborhood, and the same rule is used for every source so they compare.
- **Why the ranges can be averaged:** neighborhoods tend to rise and fall
  together, so averaging their ranges gives an honest citywide range. Treating
  them as independent would make the range look far more certain than the
  models are.
- **Citywide counts:** in `forecast_2week_counts.csv`, the citywide count is the
  sum of the neighborhoods' expected counts, range by range.
- **Dorchester:** the dashboard publishes it as two ZIP groups, and the model's
  Dorchester is their average. The internal sources map all four Dorchester ZIPs
  to one area.

This is not BPHC's own citywide figure, if one is published. Compare trends,
not levels.

## How accurate it has been

`accuracy.csv` answers "how far off were the forecasts, and how often did the
ranges catch the real value?". It does that for each model, weeks ahead,
neighborhoods vs citywide, and season.

| Column | Question it answers |
|---|---|
| `source` | `backtest`: past seasons, forecast as if live using only data available at the time. `live`: this season's real forecasts, once their target week is observed. |
| `season` | Which flu season; `all` pools them |
| `scope` | `neighborhoods` (every neighborhood-week) or `citywide` |
| `n_forecasts` | How many forecasts the row is based on |
| `avg_error` | On average, how far the estimate was from the real rate (same unit as the forecast) |
| `wis` | One overall score of how good the whole forecast was, estimate and ranges together. Lower is better. |
| `wis_vs_last_week` | That score compared with "same as last week". **Below 1 means the model beat that guess**; 0.75 means 25% better. |
| `in_95_range`, `in_50_range` | How often the real value fell inside the wide / likely range (aim: 0.95 and 0.50) |

The `wis` score is the weighted interval score that the CDC's FluSight
forecasting challenge uses.

**Dashboard ILI, the last three seasons (2023-24 to 2025-26).** Each model was
forecast as if live, using only data available at the time. Rows are
neighborhood-weeks, 2,063 per column.

| | Off by, on average (1 wk / 2 wk) | Score vs "same as last week" (1 wk / 2 wk) | Wide range caught it (1 wk / 2 wk) |
|---|---|---|---|
| GNN (graph model) | 7.1 / 8.6 | 0.77 / 0.73 | 95% / 93% |
| Average | 7.3 / 9.2 | 0.80 / 0.80 | 95% / 93% |
| LSTM | 7.5 / 9.7 | 0.82 / 0.84 | 96% / 92% |
| Cola-GNN | 7.5 / 10.4 | 0.82 / 0.92 | 95% / 92% |
| ARIMA | 9.0 / 10.5 | 1.02 / 0.92 | 93% / 92% |
| Same as last week | 9.1 / 11.6 | 1.00 / 1.00 | 94% / 94% |

- **The graph model was the most accurate at both 1 and 2 weeks ahead:** 23% and
  27% better than "same as last week".
- **The Average came second, not first.** The weaker models pull it toward their
  misses more often than the four models' errors cancel out.
- **ARIMA alone was no better than "same as last week" at 1 week ahead.**
- **The wide ranges were about right,** catching the real value about 19 times
  in 20.
- **Citywide likely ranges are deliberately cautious.** They caught the real
  value 66–87% of the time, against an aim of 50%. Averaging neighborhood ranges
  errs on the wide side.

**The internal sources have no record until they are checked.** MAVEN and NSSP
get their own past-season check the first time each is forecast
(`code/SOURCES_SETUP.md`, step 4). The numbers above are for the dashboard ILI
source only. Don't quote them for MAVEN or NSSP.

## Output columns

These names and orders don't change from week to week, so a pipeline can depend
on them. Each source writes its own folder, `output/<source>/`, with the same
files.

`forecast_2week.csv`, one row per target week × area × model:

```
origin_date, target_date, weeks_ahead, area, model, estimate, low95, low50, high50, high95
```

- `origin_date` is the last observed week the forecast starts from.
- `target_date` is the week being forecast.
- Weeks are dated by their Sunday start, as on the BPHC dashboard.
- `area` is one of the 14 neighborhoods or `Citywide`.
- `model` is `ARIMA`, `LSTM`, `Cola-GNN`, `GNN`, `Average` or `Same as last week`.

`observed.csv`: `week, area, rate`. For the dashboard, weeks BPHC didn't report
(small counts are suppressed) are left out; they are not zeros. For the internal
sources, a week with no cases is 0.

`accuracy.csv`: `source, season, weeks_ahead, scope, model, n_forecasts,
avg_error, wis, wis_vs_last_week, in_95_range, in_50_range`.

Internal sources only:
- `forecast_2week_counts.csv`: same columns as `forecast_2week.csv`, in expected cases.
- `observed_counts.csv`: `week, area, count`.

`forecast_info.json` records:
- the forecast date;
- the source and what it measures;
- the unit;
- the models;
- any notes from the build.

All files are long ("tidy") CSV, one fact per row, which Power BI, Tableau, R or
Excel read directly.

## Set up once

Python 3.11 or newer.

```bash
cd code
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

- **What it installs:** the forecasting models from PyPI
  ([areaFluForecast](https://pypi.org/project/areaFluForecast/) 1.3.1).
- **Upgrading an older `.venv`:** if it was set up with 1.2.0 or 1.3.0, run
  `pip install -r requirements.txt` again inside it. 1.3.1 keeps PyTorch below
  2.16, which broke the graph models.
- **R, for step 5:** if you'll upload to SharePoint, install R 4.1+ and the
  packages your upload code uses.

For BPHC's internal sources, follow
[`code/SOURCES_SETUP.md`](code/SOURCES_SETUP.md) once. It sets up three things:
- the local settings file with the real folders, `code/sources.local.toml`;
- the small script that counts each week's cases, `code/aggregate.local.py`;
- each source's saved models.

Git ignores all three, because they hold BPHC's paths and data.

## Run it every week

**Run every command from `code/`,** with the virtual environment active
(`source .venv/bin/activate`). The steps pass files to each other through
`code/live/`, and every path below is relative to `code/`.

```
1. Data in             aggregate.local.py + prepare_sources.py   (minutes)
                       or bphc_export_to_city.py (dashboard)
        │
2. Forecast            live_forecast.py run, once per source     (a few minutes each)
        │
3. Tables + figures    make_bphc.py, once per source             (seconds)
        │
4. Website             make_site.py                              (about a minute per source)
        │
5. SharePoint          Rscript sharepoint/publish_sharepoint.R   (seconds)
```

```
code/weekly/                        step 1's weekly counts (internal sources)
code/live/boston*/                  step 1 writes it; step 2 reads it
code/live/2026_27/boston*/<week>/   step 2 writes it; steps 3 and 4 read it
code/live/runs/                     the past-season checks; step 2 reuses them
../output/                          steps 3 and 4 write here; step 5 uploads from here
```

### Step 1: data in

**Internal sources** (MAVEN Flu, NSSP Flu, NSSP ILI):

```bash
python aggregate.local.py                       # counts this week's cases per week and ZIP
python prepare_sources.py --out live            # weekly counts -> live/boston_<source>/
```

- **Reads** the folders named in `sources.local.toml`. Nothing to download or
  upload.
- **Writes** `live/boston_maven_flu/`, `live/boston_nssp_flu/` and
  `live/boston_nssp_ili/`: rates, counts, the neighborhood map and the weather.
- **Needs internet** for the weather from Open-Meteo. Weather requests send only
  neighborhood centre points and dates, never health data.
- `--check` prints weekly totals and stops, without writing. Use it if the
  numbers look odd.

**Dashboard ILI:** download "Influenza Neighborhood" from the BPHC dashboard, then:

```bash
python bphc_export_to_city.py --export "/path/to/BPHC Dashboard ... Neighborhood.csv" --out live/boston
```

Run step 1 **every week, before step 2**. Step 2 forecasts from whatever is in
`live/`, so skipping step 1 forecasts last week's data again.

### Step 2: forecast

```bash
python live_forecast.py run --city boston_maven_flu --models-dir ../models/2026_27/boston_maven_flu
python live_forecast.py run --city boston_nssp_flu  --models-dir ../models/2026_27/boston_nssp_flu
python live_forecast.py run --city boston_nssp_ili  --models-dir ../models/2026_27/boston_nssp_ili
python live_forecast.py run --city boston           --models-dir ../models/2026_27/boston   # dashboard
```

- **Reads** `live/<city>/` from step 1, and that source's saved models.
- **Writes** `live/2026_27/<city>/<week>/`, one folder per forecast, named by the
  newest week in the data. The last line it prints, `Outputs: ...`, is that folder.
- **Reuses the past-season check** in `live/runs/<city>/`. For the dashboard
  it's shipped in this folder: `live/runs/boston/backtest_20261013-arima`. Near the
  start it must say `Reusing backtest ...`. If it says
  `Backtesting seasons [2023, 2024, 2025]` instead, the check is missing:
  - for the dashboard, stop it with Ctrl-C and copy the folder in;
  - for a new internal source this is expected once, and takes about 12–17
    CPU-hours. Let it finish overnight.
- **Faster:** `--jobs 2` forecasts two weeks-ahead at a time if 2 or more cores
  are free. Same numbers, about half the time.
- **Optional:**
  `python live_forecast.py explain --city <city> --models-dir ../models/2026_27/<city>`
  fills the website's "What's driving it" tab for that week. It takes minutes.
- **Test before a long run:** set `AREAFLU_QUICK=1` to check that everything runs
  end to end. Every model is made tiny, so the numbers are meaningless, but every
  file gets written. Then delete the quick week's folder under `live/2026_27/`
  before the real run, or the real run refuses to overwrite it. Don't delete
  `live/runs/`.

### Step 3: tables and figures

```bash
for s in maven_flu nssp_flu nssp_ili; do
  python make_bphc.py --origin live/2026_27/boston_$s --out ../output/$s
done
python make_bphc.py --origin live/2026_27/boston --out ../output/dashboard
```

- **Reads** the newest week step 2 wrote, plus earlier weeks beside it for the
  live accuracy.
- **Writes** `../output/<source>/`:
  - `forecast_2week.csv`, `observed.csv`, `accuracy.csv`, `forecast_info.json`;
  - `figures/`;
  - for the internal sources, also the `_counts.csv` files.
- **Options:**
  - `--origin live/2026_27/boston/2026-12-13` uses one particular week;
  - `--weeks 4` publishes all four weeks ahead.

### Step 4: the website

```bash
python make_site.py --origin live/2026_27 --sources maven_flu nssp_flu nssp_ili \
    --out ../output/boston_flu_outlook.html
```

- **Writes** one HTML file: the whole Boston Flu Outlook site, with a **Data**
  control at the top beside "I am viewing as" and "Severity lines" that switches
  between the sources. See [The website](#the-website).
- **Which sources:** `--sources` takes any of `maven_flu`, `nssp_flu`, `nssp_ili`
  and `dashboard`. The first one listed is shown when the page opens.
- **One source only:** without `--sources`, it builds a single source and shows
  no Data control: `--origin live/2026_27/boston`.

### Step 5: SharePoint

```bash
Rscript sharepoint/publish_sharepoint.R --html ../output/boston_flu_outlook.html
```

- **Uploads** the file from step 4 to the page set in `sharepoint/config.local.R`.
- **The upload itself** is BPHC's own R code, in `sharepoint/upload.local.R`
  (`code/SOURCES_SETUP.md`, step 6).
- **Exit codes:** 0 uploaded; 2 a missing file or setting; 1 the upload failed.
- **Who can see it:** the file holds BPHC's internal surveillance data, so use a
  page limited to BPHC staff.

### Common errors

| Message | What it means | Fix |
|---|---|---|
| `No city data in live/boston_.../ (no city.json)` | Step 2 can't find step 1's output: step 1 hasn't been run, or was run from another folder | Run step 1 from `code/`, then step 2 from `code/` |
| `prepare_sources: no config file sources.local.toml` | The internal sources haven't been set up on this computer | Follow `code/SOURCES_SETUP.md` |
| `prepare_sources: no weekly counts file ...` | `aggregate.local.py` hasn't run, or wrote somewhere else | Run `python aggregate.local.py`, then step 1 again |
| `prepare_sources: ... has columns that look case-level` or `... repeated week + area row(s)` | The counts file isn't weekly totals | Fix `aggregate.local.py` so it writes one row per week and ZIP: `week, area, count` |
| `prepare_sources: ... only N weeks of data` | The counts start less than two years back | Point the aggregator at older files too |
| `../models/2026_27/<city>/manifest.json not found` | Step 2 was run from a folder other than `code/`, or the source's models aren't trained yet | `cd` into `code/`; for a new source see `SOURCES_SETUP.md`, step 4 |
| `... holds boston 2026_27 models, but this forecast is boston 2027_28` | The data has reached a new season; the saved models are for the last one | Train the new season's models (see [Once a season](#once-a-season)) |
| `live/2026_27/<city>/<week> exists. Archived forecasts are never overwritten` | That week was already forecast. Usually step 1 wasn't re-run with new data | Re-run step 1, then step 2 |
| Step 1 stops while fetching the weather | The computer can't reach Open-Meteo | Allow `archive-api.open-meteo.com`, or add `--no-weather` (the models then forecast without weather) |
| `DataError: The weekly rates before 2026-06-01 differ from the ones ... was trained on` | Old data was revised, and `live_forecast.py` or `pinned_rates.csv` is an older copy | `git pull`, then step 2 again |
| `ImportError: cannot import name 'is_freezable'`, or graph models fail with `torch.jit` errors | `.venv` has an older areaFluForecast or PyTorch 2.16 | `pip install -r requirements.txt`, then step 2 again |
| `make_bphc: missing input ...` or `make_site: no forecasts for ...` | `--origin` doesn't point at what step 2 wrote | Use the folder on step 2's `Outputs:` line |
| `publish_sharepoint: no sharepoint/upload.local.R` | The upload code isn't in place | `SOURCES_SETUP.md`, step 6 |

## Once a season

When the data reaches a new season (June), train each source's models on every
week before it. That's about 2.5 CPU-hours per source:

```bash
python live_forecast.py train --city boston_maven_flu --out ../models/2027_28/boston_maven_flu
python live_forecast.py train --city boston           --out ../models/2027_28/boston
```

- `--models lstm colagnn arima` adds those to a folder that already holds the GNN.
- Step 2 stops with a message, rather than quietly retraining, if the saved models
  are for another season or are missing a week ahead.
- Leave out `--models-dir` in step 2 to retrain every model every week instead
  (about 4 CPU-hours a week).

**When old weeks are revised.** `models/<season>/<city>/pinned_rates.csv` holds
the weeks before the season start exactly as the saved models learned them.
- Step 2 uses those, not the new data, for every week before the season start.
- It lists any old week that changed (`The export revised 1 rate(s) before
  2026-06-01; keeping ...`) and carries on.
- Every week from the season start on comes from the new data, revisions included.

## The website

`make_site.py` writes the whole [Boston Flu Outlook](https://codemateo15-boston-flu-outlook.share.connect.posit.cloud/)
site as **one HTML file**, from the same forecast folders step 3 reads.

- **Private and offline.** Open the file in any browser (Chrome, Edge, Firefox,
  Safari). It needs no internet connection and no server, loads nothing from
  anywhere, and sends nothing anywhere.
- **What's in it:**
  - every tab of the public site for Boston: This week with the map you can step
    through, Neighborhood, Severity, All neighborhoods, Track record, How it works;
  - both the briefing and analyst views;
  - dark mode;
  - the forecast and FluSight CSV downloads.
- **The Data control** appears when the file holds more than one source. It keeps
  your view, severity lines, neighborhood and tab when you switch.
  - Each source has its own severity lines, from its own past seasons.
  - Each source has its own track record.
  - The units and wording follow the source.
- **What's left out:** the Chicago tab. "What's driving it" appears only for weeks
  where `live_forecast.py explain` was run.
- **It is a snapshot.** It shows the week it was made from and doesn't update.
  Make a new one after each weekly forecast. It's about 14 MB per source.
- **Keep it inside BPHC** when it holds MAVEN or NSSP data. The public site only
  ever shows the dashboard source.
- **Needs** `requirements-report.txt` (numpy, pandas, shiny). No PyTorch.
- **The site's code is a copy** in `code/outlook/`, kept in step with the public
  site. Don't edit it there.

## Updating this folder (git pull)

This folder lives in a public git repository. Get updates on the BPHC computer
with:

```bash
cd path/to/GNN-Influenza-Boston
git pull
```

**What stays put.** Everything a weekly run writes is ignored by git, so a pull
never changes or deletes it:
- `output/`
- `code/live/`, apart from the shipped past-season check;
- `code/weekly/`
- the internal sources' models in `models/<season>/boston_*`;
- every `*.local.*` file: settings, the aggregator, the SharePoint code.

**The first pull after December 2026.** Before then, step 3 wrote into this
folder's top level. Those files are tracked, and a pull would stop on them with
"Your local changes would be overwritten". Once only:

```bash
cp -r BPHC/code/live ~/bphc-live-backup           # optional: your forecast archive (a pull won't touch it)
git stash push -- BPHC/forecast_2week.csv BPHC/observed.csv BPHC/accuracy.csv \
                  BPHC/forecast_info.json BPHC/figures
git pull
```

After that, a plain `git pull` is safe every time. Step 3 now writes to
`../output/` (`BPHC/output/`).

- **Don't edit tracked files** (the `.py` scripts, `README.md`,
  `sources.example.toml`). Local changes to them make `git pull` stop. Put local
  settings in the `*.local.*` files.
- **If a pull still stops on a file you changed:** run `git stash`, then
  `git pull`, then `git stash pop`. Or ask for the change to be made in the
  repository.
- **To check out only this folder** in a fresh clone:
  `git sparse-checkout set BPHC`.

## Put it in your reporting pipeline

- **If you only display forecasts,** you need steps 3 and 4 and
  `requirements-report.txt` (numpy, pandas, matplotlib, shiny), nothing else.
  Point `--origin` at an archived forecast folder.
- **If you make the forecasts yourself,** step 2 needs the full
  `requirements.txt` (PyTorch etc.). No GPU is needed.
- **Paths:** every path is a command-line argument or in a `*.local.*` file;
  nothing in the repository points at BPHC's or our machines.
- **Failures:** a missing input or model exits with status 2 and a
  plain-English message, so a scheduler can tell when a week failed. From
  Python, it raises `make_bphc.InputError`.
- **Progress:** each script prints `Outputs: <path>` as its last line when it
  finishes.

Use it from Python instead of the command line:

```python
import sys; sys.path.insert(0, "path/to/BPHC/code")
import make_bphc

tables = make_bphc.build("live/2026_27/boston_maven_flu")   # newest week
forecast = tables["forecast"]                               # pandas DataFrame, columns above
city = forecast[forecast["area"] == "Citywide"]
counts = tables.get("forecast_counts")                      # internal sources only
make_bphc.write(tables, "out/", figures=False)              # or skip files and use the frames
```

`build()` returns `forecast`, `observed`, `accuracy` (DataFrames), and for
internal sources `forecast_counts` and `observed_counts`. It also returns
`meta`, a dict holding:
- the forecast date;
- the source and unit;
- any notes, such as "no live forecast has reached its target week yet".

## Things to know

- **The dashboard revises past weeks.** About 0.6% of past neighborhood-weeks
  changed between two exports this year. Revisions to weeks before the season
  start are ignored (see "When old weeks are revised").
- **Suppressed weeks (dashboard).** When a neighborhood has very few visits, the
  dashboard leaves the week blank. The models treat it as unknown, not zero, and
  it is never scored. The internal sources aren't suppressed.
- **Small numbers.** Some neighborhoods have only a few MAVEN cases a week, so
  their rates jump around and their ranges are wide. Citywide is steadier.
- **Early season.** The first weeks of a season are low and noisy, so ranges are
  wide relative to the estimate. That's expected.
- **These are research forecasts** to support judgement, not replace it. They are
  for planning (staffing, outreach, clinics, messaging), not for decisions about
  individual people. They run late at turning points, so they are not an early
  warning of when a season turns.

## Credit

The models are the `areaFluForecast` package by Mateo Biggs (Northeastern
University), MIT licence: [source code](https://github.com/CodeMateo15/areaFluForecast).
Cite it with DOI [10.5281/zenodo.23327109](https://doi.org/10.5281/zenodo.23327109).
`code/live_forecast.py` is a standalone copy of the package's weekly script.

Data:
- Boston Public Health Commission: public dashboard, MAVEN and NSSP feeds.
- Population: U.S. Census Bureau, American Community Survey 2019–2023, by ZIP code.
- Weather: Open-Meteo.
