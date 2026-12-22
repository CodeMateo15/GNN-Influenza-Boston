# Copy to config.local.R (git ignores it) and fill in. Placeholders only here:
# this repository is public.
#
#     cp sharepoint/config.example.R sharepoint/config.local.R
#
# Environment variables of the same names override these. Keep passwords, client
# secrets and tokens out of both files where you can (use the environment, or the
# sign-in your upload code already uses).
sharepoint <- list(
  SHAREPOINT_SITE = "https://your-tenant.sharepoint.com/sites/your-site",
  SHAREPOINT_LIBRARY = "Documents",
  SHAREPOINT_FOLDER = "Flu forecasts",          # NULL for the library's top level
  SHAREPOINT_FILE_NAME = "boston_flu_outlook.html"
)
