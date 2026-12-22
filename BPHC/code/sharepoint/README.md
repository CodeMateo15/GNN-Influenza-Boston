# sharepoint/

Step 5 of the weekly run: put the offline website on BPHC's SharePoint page.

```bash
Rscript sharepoint/publish_sharepoint.R --html ../output/boston_flu_outlook.html
```

| File | Tracked in git? | What it is |
|---|---|---|
| `publish_sharepoint.R` | yes | The wrapper: arguments, settings, checks, exit codes. Don't edit it. |
| `upload.local.R` | **no** (ignored) | BPHC's own upload code, as a function `upload_html(path, settings)` |
| `config.example.R` | yes | Placeholder settings |
| `config.local.R` | **no** (ignored) | The real site, library and folder, on the BPHC computer only |

- **Needs** R 4.1 or newer and whichever packages BPHC's upload code uses (for
  example `Microsoft365R`, or `httr2` with an app registration). Install them
  once on the computer that runs the forecasts.
- **Exit codes:** 0 uploaded; 2 a missing file or setting; 1 the upload failed.
  A scheduler can alert on anything but 0.
- The file it uploads holds BPHC's own surveillance data when it was built
  from MAVEN or NSSP: upload it only to a page limited to BPHC staff.
