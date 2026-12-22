# Step 5: put the week's offline website on BPHC's SharePoint page.
#
#     Rscript sharepoint/publish_sharepoint.R --html ../output/boston_flu_outlook.html
#
# Run from BPHC/code/, after make_site.py (step 4). It reads the site, library and
# folder from sharepoint/config.local.R (copy config.example.R; git ignores the
# .local file), or from environment variables of the same names, so no address or
# credential is ever committed: this repository is public.
#
# The upload itself is BPHC's own code, in sharepoint/upload.local.R on the BPHC
# computer (git ignores it): a function upload_html(path, settings), see below.
# Everything else (arguments, config, checks, exit codes) is fixed here, so the
# README's weekly steps and any scheduler can rely on it:
#   exit 0  uploaded
#   exit 2  a missing file, setting or package, with a plain message
#   exit 1  the upload itself failed (the message comes from upload_html)

args <- commandArgs(trailingOnly = TRUE)
fail <- function(...) {
  message("publish_sharepoint: ", ...)
  quit(save = "no", status = 2)
}

html <- NULL
i <- match("--html", args)
if (!is.na(i) && length(args) > i) html <- args[[i + 1]]
if (is.null(html)) fail("usage: Rscript sharepoint/publish_sharepoint.R --html <file.html>")
if (!file.exists(html)) fail("no file ", html, ". Run step 4 (make_site.py) first.")

# Settings: config.local.R if present, then environment variables override.
here <- dirname(sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1]))
config_file <- file.path(here, "config.local.R")
settings <- list()
if (file.exists(config_file)) settings <- local({ source(config_file, local = TRUE); sharepoint })
for (key in c("SHAREPOINT_SITE", "SHAREPOINT_LIBRARY", "SHAREPOINT_FOLDER", "SHAREPOINT_FILE_NAME")) {
  value <- Sys.getenv(key, "")
  if (nzchar(value)) settings[[key]] <- value
}
for (key in c("SHAREPOINT_SITE", "SHAREPOINT_LIBRARY")) {
  if (is.null(settings[[key]]) || !nzchar(settings[[key]]))
    fail(key, " is not set: copy sharepoint/config.example.R to sharepoint/config.local.R ",
         "and fill it in (or set the environment variable).")
}
if (is.null(settings$SHAREPOINT_FILE_NAME)) settings$SHAREPOINT_FILE_NAME <- basename(html)

# upload.local.R defines:
#   upload_html <- function(path, settings) { ... }
# `path` is the .html file to upload. `settings` is a list with SHAREPOINT_SITE,
# SHAREPOINT_LIBRARY, SHAREPOINT_FOLDER (may be NULL) and SHAREPOINT_FILE_NAME.
# It signs in, uploads `path` as SHAREPOINT_FILE_NAME (replacing last week's), and
# returns the address of the uploaded file (a string), or stop()s with a message.
# Secrets come from the environment or the sign-in the code already uses.
upload_file <- file.path(here, "upload.local.R")
if (!file.exists(upload_file))
  fail("no ", upload_file, ": put BPHC's SharePoint upload code there as a function ",
       "upload_html(path, settings) (SOURCES_SETUP.md, step 6).")
source(upload_file)
if (!exists("upload_html", mode = "function"))
  fail(upload_file, " must define upload_html(path, settings)")

result <- tryCatch(upload_html(normalizePath(html), settings), error = function(e) {
  message("publish_sharepoint: upload failed: ", conditionMessage(e))
  quit(save = "no", status = 1)
})
cat("uploaded ", html, " (", round(file.size(html) / 1e6, 1), " MB)\n", sep = "")
cat("Outputs: ", result, "\n", sep = "")
