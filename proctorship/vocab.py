"""The fixed answers of the Proctorship Request Form.

Every list the admin can change — countries, Myval series, valve types, pathologies,
procedures, prior valves, access routes, complexity tags, a proctor's expertise and
programme roles — is a master (models.ListItem, read through masters.py), kept on
the dashboard's Masters tab. What stays here never changes: the yes / no answers,
how many cases one visit can have, and how a sheet writes yes and no.
"""

YES_NO = ["Yes", "No"]
YES_NO_PENDING = ["Yes", "No", "Pending"]
ORIENTATION = ["Yes", "No", "Scheduled"]
# Who put the proctor's name forward, not who accepted (Vishesh's form update, 18 Nov) — the tracker's Lists sheet.
PROCTOR_SOURCES = ["Site asked for this proctor by name", "Local Meril team proposed", "Proposed centrally",
                   "Proctor offered", "Not specified"]
# A site with this many Myval series cases or fewer is a new site — derived, no longer asked (18 Nov).
NEW_SITE_MAX_CASES = 5
MAX_CASES = 8
MAX_PEOPLE = 5  # requesting physicians, and Meril points of contact, on one request
# How a doctor's name may start: left out to greet them ("Dear Dr Dubois") and to sort them A to Z.
TITLES = {"dr", "dr.", "prof", "prof.", "professor", "pr", "pr."}
MAX_PROCTORS = 3  # a requester picks up to three, in order — or none, for the proctorship team to choose
# The language for proctoring: one, chosen from the list (typing "Eng" finds English).
LANGUAGES = sorted([
    "Arabic", "Bulgarian", "Chinese", "Croatian", "Czech", "Danish", "Dutch", "English", "Estonian", "Finnish",
    "French", "German", "Greek", "Hebrew", "Hindi", "Hungarian", "Icelandic", "Italian", "Japanese", "Korean",
    "Latvian", "Lithuanian", "Norwegian", "Polish", "Portuguese", "Romanian", "Russian", "Serbian", "Slovak",
    "Slovenian", "Spanish", "Swedish", "Turkish", "Ukrainian",
])
# Files sent with a request: nginx takes 100 MB a request, so leave room for the form itself.
UPLOAD_MAX_MB = 95
REPORT_TYPES = (".pdf", ".png", ".jpg", ".jpeg", ".zip")  # a 3mensio report; a CT can be any DICOM export

# How a master sheet's Yes / No cells are written.
YES = {"yes", "y", "true", "1", "x", "✓", "✔"}
NO = {"no", "n", "false", "0", "-", "–"}
