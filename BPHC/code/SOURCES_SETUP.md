# Setting up BPHC's own data sources (instructions for the AI assistant on the BPHC computer)

You are an AI coding assistant on a BPHC computer that can read BPHC's
surveillance files. A person will ask you to follow this file. It wires three
internal sources (MAVEN Flu, NSSP Flu, NSSP ILI) into the forecasts in this
folder, so the weekly run reads them straight from the shared drive and nobody
uploads a CSV.

The code in this repository was written without access to the data. Your job is
the part that needs it: look at the files, fill in local settings, and write one
small local script. Each step ends with a **Done when** check.

## Rules (read first)

1. **Edit only files whose names contain `.local.`.** Examples are
   `sources.local.toml`, `aggregate.local.py`, `zip_to_area.local.csv`,
   `sharepoint/config.local.R` and `sharepoint/upload.local.R`. Git ignores them,
   so `git pull` never touches them.
2. **Never commit, push or open pull requests.** This repository is public. If
   you think tracked code needs to change, stop. Write the change as a short note
   (file, what to change and why) for the person to pass on to the maintainer.
3. **Never copy case-level data out of the source files.** Each of the three
   sources has one row per case or visit. Don't print rows, sample rows, names,
   dates of birth, addresses or record IDs into the chat, logs, notes or any file.
   To understand a file, look at:
   - column names and types;
   - row counts;
   - the number of distinct values;
   - date ranges;
   - counts per week.
4. **Only weekly totals leave your script.** The forecasting code reads one file
   per source with three columns, `week, area, count`. It refuses anything that
   looks case-level.
5. **Don't change what the numbers mean.** Each source keeps its own measure.
   - MAVEN Flu is lab-confirmed cases.
   - NSSP Flu is ED visits with a flu diagnosis.
   - NSSP ILI is ED visits for influenza-like illness.

   Never mix them, and never relabel one as another.

## Step 1. Local settings

```bash
cd BPHC/code
cp sources.example.toml sources.local.toml
```

In `sources.local.toml`, set each source's `raw_folder` to the real folder on
the shared drive. The person will tell you the folders. Leave `counts`,
`measure`, `unit` and the other labels as they are, unless the person asks for
different wording.

**Done when** each `raw_folder` exists and holds the source's files.

## Step 2. Write `aggregate.local.py` (case-level → weekly counts)

For each source in `sources.local.toml`, inspect the newest file matching
`raw_glob` in `raw_folder`. Look at column names and types only, as in rule 3.
Decide:

| Decision | What to look for |
|---|---|
| **files** | Is each file a full extract (use the newest only) or one week's increment (stack them all)? Look at the date ranges in a few files. |
| **date** | Which column dates the case. Use the date closest to illness onset that's reliably filled in: specimen collection for MAVEN, visit/admit date for NSSP. **Don't use report date.** |
| **ZIP** | The patient's residential ZIP column. Keep the first 5 digits. |
| **which rows count** | MAVEN: confirmed cases only, if there's a status/classification column. NSSP: the rows already define the syndrome. |
| **duplicates** | One person counted twice in a week (repeat specimens, transfers). Find the column that identifies a case or visit and count each one once. |

Then write `aggregate.local.py`. It must:

- read `sources.local.toml` (with `tomllib`) for each source's `raw_folder`, `raw_glob` and
  `counts`;
- read the files, keep the rows that count, drop duplicates, and assign each row
  its week: the **Sunday** on or before its date;
- count rows per `(week, ZIP)`, and write `counts` as a CSV with exactly the
  columns `week, area, count`. `area` is the 5-digit ZIP. Write one row per week and
  ZIP that had cases;
- print only totals: rows read, rows kept, first and last week;
- read the raw files from the shared drive in place, and never write a copy of them.

Start the history as early as the files allow. The models need at least two
years, and the past-season check (step 4) needs three more complete seasons.

**Done when** `python aggregate.local.py` writes all three `counts` files, and
`python prepare_sources.py --check` reads them without errors.

## Step 3. Check the ZIP codes

```bash
python prepare_sources.py --check
```

It prints, per source:
- weeks covered;
- cases read;
- cases whose ZIP isn't in Boston's map (`unmatched areas`);
- citywide weekly cases for the last 8 weeks.

- Unmatched ZIPs that are outside Boston (Brookline, Newton, Cambridge, ...) are
  expected. Leave them out.
- A Boston ZIP that is unmatched, or a neighborhood you know is mapped wrongly:
  add a line `zip,area` to `zip_to_area.local.csv` (same columns as
  `zip_to_area.csv`, one of the 14 neighborhood names). For PO-box ZIPs, use the
  neighborhood they sit in.
- `zip_to_area.csv` follows BPHC's usual ZIP grouping of the 14 neighborhoods
  (Dorchester = 02121, 02122, 02124, 02125, as on the public dashboard). If BPHC
  groups ZIPs differently internally, tell the person; don't edit the tracked file.

Check that the weekly totals look like what BPHC sees for that source. Ask the
person if unsure.

**Done when** almost every Boston case is matched, every source starts at least
two years back, and the totals look right to the person.

## Step 4. Train each source's models (once a season)

```bash
python prepare_sources.py --out live            # writes live/boston_<source>/ (+ weather)
python live_forecast.py train --city boston_maven_flu --out ../models/2026_27/boston_maven_flu
python live_forecast.py train --city boston_nssp_flu  --out ../models/2026_27/boston_nssp_flu
python live_forecast.py train --city boston_nssp_ili  --out ../models/2026_27/boston_nssp_ili
```

- Each `train` takes about 2.5 CPU-hours. Run them one at a time, overnight if needed.
- **The past-season check (the backtest).** The first weekly run of a source
  (step 5) has no backtest for it. So it backtests the last three complete
  seasons first, about 12–17 CPU-hours per source, once. That is what fills the
  site's Track record and the trust labels. Without it there is no evidence the
  forecasts beat "same as last week". Run it once per source, overnight, before
  showing anyone the forecasts.
- The models and the backtest are written under `../models/` and
  `live/runs/`. Git ignores both for these sources, because they hold BPHC's
  weekly rates. Don't commit them.

**Done when** each `../models/2026_27/boston_<source>/manifest.json` exists.

## Step 5. The weekly run

Do this once to check it works, then each week (README, "Run it every week"):

```bash
python aggregate.local.py
python prepare_sources.py --out live
python live_forecast.py run --city boston_maven_flu --models-dir ../models/2026_27/boston_maven_flu
python live_forecast.py run --city boston_nssp_flu  --models-dir ../models/2026_27/boston_nssp_flu
python live_forecast.py run --city boston_nssp_ili  --models-dir ../models/2026_27/boston_nssp_ili
for s in maven_flu nssp_flu nssp_ili; do
  python make_bphc.py --origin live/2026_27/boston_$s --out ../output/$s
done
python make_site.py --origin live/2026_27 --sources maven_flu nssp_flu nssp_ili \
    --out ../output/boston_flu_outlook.html
```

**Done when** `../output/boston_flu_outlook.html` opens in a browser, and the
**Data** control at the top switches between the three sources.

## Step 6. SharePoint

```bash
cp sharepoint/config.example.R sharepoint/config.local.R
```

1. Fill in `config.local.R` with the site, library and folder the person gives you.
2. Put the person's existing R upload code in a new file, `sharepoint/upload.local.R`,
   as one function:

   ```r
   upload_html <- function(path, settings) {
     # sign in, upload `path` as settings$SHAREPOINT_FILE_NAME into
     # settings$SHAREPOINT_SITE / SHAREPOINT_LIBRARY / SHAREPOINT_FOLDER,
     # replacing last week's file; return the uploaded file's address
   }
   ```

   Read credentials from the environment or the sign-in the code already uses,
   never from a file in this folder. `publish_sharepoint.R` (tracked; don't edit
   it) loads this file, checks the inputs and sets the exit code.
3. Run it:

   ```bash
   Rscript sharepoint/publish_sharepoint.R --html ../output/boston_flu_outlook.html
   ```

**Done when** the page shows this week's file.

## If something needs a code change

Stop and write a note for the person, for example: "`prepare_sources.py` needs
a `sheet` option, because the NSSP extract is an Excel file". Don't edit tracked
files to work around it.
