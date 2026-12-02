"""The clinical specialist's case feedback — the programme's own "Clinical Specialist — Case Feedback" form.

Asked the day after the last case day (followups.py), through a personal link. The page
(public/case_feedback.html with case_feedback.js) builds the form from `initial(fu)` — what the request already
says — and the lists, and posts it back as one JSON payload. Here it is checked the way the programme's form
checks it (`clean`), read back for the request's page and the PDF (`sections`), and written out as the
tracker's machine-readable lines (`record`).

The case detail uses the request form's lists and their "when chosen" rules (Masters), so both forms ask the same
things; the adverse-event, outcome and observation vocabulary is the programme tracker's, fixed here.
"""

from datetime import date

from . import masters
from .models import FollowUp, Hospital, MerilContact, Offer, Proctor

VERSION = 3  # 3: Vishesh's form update of 18 Nov (delivery system, cases declined, CORE pillars)
LETTERS = "abcdefgh"
MAX_CASES = 8
MAX_EVENTS = 4

YES_NO = ["Yes", "No"]
YES_NO_NA = ["Yes", "No", "N/A"]
SUCCESS = ["Yes", "No", "Case cancelled", "Pending"]
IMAGES = ["Yes", "No", "Pending"]
IRF = ["Yes", "Pending"]
OTHER_ACCESS = "Other"  # a route not on the list: described in a box
# Vishesh's form update (18 Nov) — the tracker's Lists sheet.
DELIVERY = ["Python", "Python Neo", "Other", "Not recorded"]
DELIVERY_OTHER = "Other"  # which sheath, then
DECLINE_REASONS = ["Anatomy unsuitable on review", "Imaging inadequate", "Patient unfit on the day",
                   "Equipment or sizing not available", "Site not ready", "Other"]
CORE_PILLARS = ["Coaxiality", "Orientation", "Repositioning", "Expansion"]
AE_CATEGORIES = [
    "Conduction disturbance - persistent at discharge", "Conduction disturbance - Pacemaker implantation",
    "Transient arrhythmia - corrected", "Deep implant", "PVL / AR", "Valve dived during deployment",
    "Embolisation / migration", "Valve slipped on balloon", "Vascular / access-site",
    "Pericardial effusion / tamponade", "Sedation-related", "Annular or root injury",
    "Coronary obstruction / dissection", "Stroke / TIA", "Death", "Other",
]
TIMING = ["Pre-procedure", "Access", "Valve crossing", "Predilatation", "Deployment", "Post-deployment",
          "Post-procedure", "Not specified"]
MINOR, MAJOR = "Minor", "Major (IRF required)"
SEVERITY = [MINOR, MAJOR]
PVL_GRADES = ["Trivial", "Mild", "Moderate", "Severe"]
RELATIONSHIP = ["Index event", "Consequence of", "Independent finding - same case", "Unknown"]
CONSEQUENCE = "Consequence of"
ATTRIBUTED = ["Device", "Technique", "Anatomy", "Patient factors", "Operator", "Unknown"]
MANAGEMENT = ["None", "Medical", "Cardioversion / defibrillation", "CPR", "Percutaneous", "Surgical",
              "Pacemaker implant", "Procedure abandoned"]
OUTCOME = ["Resolved - no sequelae", "Resolved - with sequelae", "Persistent at discharge", "Ongoing", "Death",
           "Case abandoned"]
# Major by programme definition, whatever the outcome — each needs an IRF.
AUTO_MAJOR = {
    "Death": "death",
    "Embolisation / migration": "valve embolisation or migration",
    "Pericardial effusion / tamponade": "pericardial effusion or tamponade",
    "Conduction disturbance - Pacemaker implantation": "new permanent pacemaker",
    "Annular or root injury": "annular or root injury",
    "Coronary obstruction / dissection": "coronary obstruction or dissection",
    "Stroke / TIA": "stroke or TIA",
}
AUTO_MAJOR_MANAGEMENT = {"Surgical": "conversion to surgery"}
PVL_MAJOR = ("Moderate", "Severe")

# What the clinical specialist saw the proctor do — ticked, with a comment. The last only when there was an event.
OBSERVATIONS = [
    {"id": "expertise", "title": "Clinical expertise and CORE technique", "items": [
        "Explained sizing and implant-depth rationale against the CT",
        "Anticipated the difficult step before it arose",
        "Adapted the plan to unexpected anatomy or haemodynamics",
        "Worked through the CORE technique steps in sequence"]},
    {"id": "teaching", "title": "Teaching effectiveness", "items": [
        "Talked through each step as it was performed",
        "Let the operator perform the steps with guidance rather than taking over",
        "Took the wire or catheter only when patient safety required it",
        "Debriefed the team after the case"]},
    {"id": "communication", "title": "Communication with the team", "items": [
        "Briefed the cath lab team before the first case",
        "Gave clear, unambiguous instructions during deployment",
        "Engaged the imaging and anaesthesia teams, not only the operator",
        "Language was not a barrier"]},
    {"id": "professionalism", "title": "Professionalism", "items": [
        "Arrived on time and stayed for all planned cases",
        "Had reviewed the CT or 3mensio before arriving",
        "Respected site protocols and staff",
        "Represented the programme appropriately"]},
    {"id": "complication", "title": "Complication management", "ae_only": True, "items": [
        "Recognised the problem early",
        "Directed a clear, staged response",
        "Kept the team calm and organised",
        "Explained afterwards what to do differently"]},
]

CASE_FIELDS = ("date", "valveType", "pathology", "pathologyFree", "procedureType", "priorValve", "access",
               "accessFree", "complexity", "complexityFree", "complexJust", "annulus", "vivDetail",
               "success", "successWhy", "core", "coreWhy", "ae", "nEvents")
EVENT_FIELDS = ("category", "categoryOther", "pvlGrade", "timing", "severity", "irf", "irfRef", "relationship",
                "causedBy", "attributedTo", "management", "outcome", "narrative")
VISIT_TEXT = ("hospital", "visitDate", "operator", "proctor", "cs", "series", "delivery", "deliveryOther",
              "cancelWhy", "declineReason", "declineWhat", "ctShared", "onlineDisc", "onsiteDisc", "prepWhy", "images",
              "imagesWhere", "imagesWhy")
LONG_TEXT = ("wentWell", "challenges", "suggestions", "siteFeedback", "changes", "other")


# ── What the page starts from ────────────────────────────────────────────────
def lists():
    """Every list the page offers: the request form's (Masters), the tracker's, and the proctors."""
    form = masters.form_lists()
    return {
        "series": form["series"], "valveType": form["valveType"], "pathology": form["pathology"],
        "procedureType": form["procedureType"], "priorValve": ["N/A"] + form["priorValve"],
        "access": form["access"] + [OTHER_ACCESS], "complexity": form["complexity"], "behaviour": form["behaviour"],
        "yesNo": YES_NO, "yesNoNa": YES_NO_NA, "success": SUCCESS, "images": IMAGES, "irf": IRF,
        "aeCategory": AE_CATEGORIES, "timing": TIMING, "severity": SEVERITY, "pvlGrade": PVL_GRADES,
        "relationship": RELATIONSHIP, "attributedTo": ATTRIBUTED, "management": MANAGEMENT, "outcome": OUTCOME,
        "autoMajor": AUTO_MAJOR, "autoMajorManagement": AUTO_MAJOR_MANAGEMENT, "pvlMajor": list(PVL_MAJOR),
        "major": MAJOR, "observations": OBSERVATIONS, "maxCases": MAX_CASES, "maxEvents": MAX_EVENTS,
        "delivery": DELIVERY, "declineReason": DECLINE_REASONS, "corePillars": CORE_PILLARS,
        "proctors": list(Proctor.objects.filter(is_active=True).order_by("name").values_list("name", flat=True)),
        # Type-ahead, as on the request form: the hospital and clinical specialist lists (Masters).
        "hospitals": sorted({h.name for h in Hospital.objects.filter(active=True)}, key=str.casefold),
        "specialists": sorted({c.name for c in MerilContact.objects.filter(active=True, is_cs=True)}, key=str.casefold),
    }


def initial(fu):
    """The form as the request already fills it in — hospital, date, operator, proctor, series and each case —
    or, once sent, as it was sent."""
    req = fu.request
    if (fu.answers or {}).get("version"):  # sent — under this version or an earlier one
        return {"planned": req.n_cases, **fu.answers}
    approved = req.offers.select_related("proctor").filter(status=Offer.APPROVED).first()
    cases = []
    for i in range(min(max(req.n_cases, len(req.cases or [])), MAX_CASES)):
        planned = (req.cases or [])[i] if i < len(req.cases or []) else {}
        case = {key: str(planned.get(key) or "") for key in CASE_FIELDS if key in planned}
        case.setdefault("date", req.first_date.isoformat())
        cases.append(case)
    return {
        "hospital": req.hospital, "visitDate": req.first_date.isoformat(), "operator": req.physician,
        "proctor": approved.proctor.name if approved else "", "cs": fu.name or req.cs_name, "series": req.series,
        "nCases": len(cases), "nCancelled": 0, "nDeclined": 0, "cases": cases,
        "planned": req.n_cases,  # fewer performed: what happened to each one not done (Vishesh's review)
    }


# ── Checking what came back ──────────────────────────────────────────────────
def _text(value, limit=300):
    return " ".join(str(value or "").split())[:limit]


def _long(value):
    return str(value or "").strip()[:4000]


def _int(value, low, high, default):
    try:
        return min(max(int(value), low), high)
    except (TypeError, ValueError):
        return default


def _day(value):
    try:
        return date.fromisoformat(str(value or "")[:10]).isoformat()
    except ValueError:
        return ""


def auto_major(event):
    """Why an event is Major by programme definition — "" when it isn't."""
    if event.get("category") in AUTO_MAJOR:
        return AUTO_MAJOR[event["category"]]
    if event.get("category") == "PVL / AR" and event.get("pvlGrade") in PVL_MAJOR:
        return f"{event['pvlGrade'].lower()} paravalvular leak"
    return AUTO_MAJOR_MANAGEMENT.get(event.get("management"), "")


def _how(field, value):
    return masters.form_lists()["behaviour"].get(field, {}).get(value, "")


def clean(payload, planned=0):
    """The posted form, kept to what it may hold, and what is missing: (answers, problems).

    The same rules as the programme's form: every starred answer, and each box an answer opens — and, from
    Vishesh's review, what happened to each planned case not done (`planned`, from the request), and why the
    fluoroscopic images weren't shared.
    """
    p = payload if isinstance(payload, dict) else {}
    a = {"version": VERSION}
    for key in VISIT_TEXT:
        a[key] = _text(p.get(key))
    for key in LONG_TEXT:
        a[key] = _long(p.get(key))
    a["visitDate"] = _day(p.get("visitDate"))
    a["nCases"] = _int(p.get("nCases"), 0, MAX_CASES, 0)
    a["nCancelled"] = _int(p.get("nCancelled"), 0, 99, 0)
    a["nDeclined"] = _int(p.get("nDeclined"), 0, 99, 0)
    problems = []

    def need(ok, what):
        if not ok:
            problems.append(what)

    for key, what in (("hospital", "Hospital"), ("visitDate", "Visit date"), ("operator", "Operator"),
                      ("proctor", "Proctor who attended"), ("cs", "Your name"), ("series", "Myval series used")):
        need(a[key], what)
    # The delivery system, once for the visit; "Other" says which sheath (Vishesh, 18 Nov).
    if a["delivery"] not in DELIVERY:
        a["delivery"] = ""
    need(a["delivery"], "Delivery system used")
    if a["delivery"] == DELIVERY_OTHER:
        need(a["deliveryOther"], "Which sheath was used")
    else:
        a["deliveryOther"] = ""
    if not a["nCancelled"]:
        a["cancelWhy"] = ""
    need(not a["nCancelled"] or a["cancelWhy"], "Why cases were not done")
    # Cases the proctor declined on the day — counted apart from those cancelled (18 Nov).
    if a["nDeclined"]:
        if a["declineReason"] not in DECLINE_REASONS:
            a["declineReason"] = ""
        need(a["declineReason"], "Main reason the proctor declined")
        need(a["declineWhat"], "What was agreed instead")
    else:
        a["declineReason"] = a["declineWhat"] = ""
    for key, what in (("ctShared", "CT / 3mensio shared with the proctor"), ("onlineDisc", "Online case discussion"),
                      ("onsiteDisc", "Case discussed on site")):
        if a[key] not in YES_NO_NA:
            a[key] = ""
        need(a[key], what)
    if "No" in (a["ctShared"], a["onlineDisc"], a["onsiteDisc"]):
        need(a["prepWhy"], "What prevented the preparation step(s)")
    else:
        a["prepWhy"] = ""
    if a["images"] not in IMAGES:
        a["images"] = ""
    need(a["images"], "Fluoroscopic images shared")
    if a["images"] == "No":
        need(a["imagesWhy"], "Why the fluoroscopic images weren't shared")
    else:
        a["imagesWhy"] = ""
    a["planned"] = planned or 0
    raw_missing = p.get("missing") if isinstance(p.get("missing"), list) else []
    a["missing"] = []
    for i in range(max(0, a["planned"] - a["nCases"])):
        reason = _text(raw_missing[i] if i < len(raw_missing) else "")
        a["missing"].append(reason)
        need(reason, f"Case {LETTERS[a['nCases'] + i] if a['nCases'] + i < len(LETTERS) else a['nCases'] + i + 1}: "
                     f"what happened to it (planned, not done)")

    raw_cases = p.get("cases") if isinstance(p.get("cases"), list) else []
    a["cases"] = []
    for i in range(a["nCases"]):
        case, case_problems = _clean_case(raw_cases[i] if i < len(raw_cases) and isinstance(raw_cases[i], dict) else {},
                                          LETTERS[i])
        a["cases"].append(case)
        problems += case_problems

    any_event = any(case["ae"] == "Yes" for case in a["cases"])
    raw_obs = p.get("obs") if isinstance(p.get("obs"), dict) else {}
    a["obs"] = {}
    for panel in OBSERVATIONS:
        if panel.get("ae_only") and not any_event:
            continue
        got = raw_obs.get(panel["id"]) if isinstance(raw_obs.get(panel["id"]), dict) else {}
        ticked = got.get("ticked") if isinstance(got.get("ticked"), list) else []
        a["obs"][panel["id"]] = {"ticked": [t for t in panel["items"] if t in ticked],
                                 "comment": _long(got.get("comment"))}
    return a, problems


def _clean_case(raw, letter):
    c = {key: _text(raw.get(key)) for key in CASE_FIELDS}
    c["date"] = _day(raw.get("date"))
    label = f"Case {letter}"
    problems = []

    def need(ok, what):
        if not ok:
            problems.append(f"{label}: {what}")

    for key, what in (("date", "case date"), ("valveType", "valve type"), ("pathology", "pathology"),
                      ("procedureType", "procedure type"), ("access", "access and technique"),
                      ("complexity", "complexity")):
        need(c[key], what)
    procedure = _how("procedureType", c["procedureType"])
    if procedure == "native":
        c["priorValve"] = "N/A"
    need(c["priorValve"], "prior valve type")
    if procedure == "viv":
        need(c["vivDetail"], "failing prosthesis")
    else:
        c["vivDetail"] = ""
    if _how("pathology", c["pathology"]) == "details":
        need(c["pathologyFree"], "pathology detail")
    else:
        c["pathologyFree"] = ""
    if c["access"] in (OTHER_ACCESS, "Not specified"):
        need(c["accessFree"], "access detail")
    else:
        c["accessFree"] = ""
    complexity = _how("complexity", c["complexity"])
    if complexity == "details":
        need(c["complexityFree"], "complexity detail")
    else:
        c["complexityFree"] = ""
    if c["complexity"] and complexity not in ("standard", "details"):
        need(c["complexJust"], "what made it non-standard")
    else:
        c["complexJust"] = ""

    for key, allowed, what in (("success", SUCCESS, "procedural success"), ("core", YES_NO_NA, "CORE technique"),
                               ("ae", YES_NO, "adverse events")):
        if c[key] not in allowed:
            c[key] = ""
        need(c[key], what)
    if c["success"] == "No":
        need(c["successWhy"], "what did not succeed")
    else:
        c["successWhy"] = ""
    if c["core"] == "No":
        need(c["coreWhy"], "which CORE step was not followed")
    else:
        c["coreWhy"] = ""
    # CORE followed: which pillars, at least one (Vishesh, 18 Nov). No keeps its question; N/A asks neither.
    ticked = raw.get("corePillars") if isinstance(raw.get("corePillars"), list) else []
    c["corePillars"] = [p for p in CORE_PILLARS if p in ticked] if c["core"] == "Yes" else []
    if c["core"] == "Yes":
        need(c["corePillars"], "which CORE pillars were followed")

    c["events"] = []
    if c["ae"] == "Yes":
        c["nEvents"] = str(_int(raw.get("nEvents"), 1, MAX_EVENTS, 1))
        raw_events = raw.get("events") if isinstance(raw.get("events"), list) else []
        for e in range(int(c["nEvents"])):
            event, event_problems = _clean_event(raw_events[e] if e < len(raw_events) and isinstance(raw_events[e], dict)
                                                 else {}, f"{label} event {e + 1}")
            c["events"].append(event)
            problems += event_problems
    else:
        c["nEvents"] = "0"
    return c, problems


def _clean_event(raw, label):
    ev = {key: _long(raw.get(key)) if key == "narrative" else _text(raw.get(key)) for key in EVENT_FIELDS}
    problems = []

    def need(ok, what):
        if not ok:
            problems.append(f"{label}: {what}")

    for key, allowed in (("category", AE_CATEGORIES), ("timing", TIMING), ("severity", SEVERITY),
                         ("pvlGrade", PVL_GRADES), ("relationship", RELATIONSHIP), ("attributedTo", ATTRIBUTED),
                         ("management", MANAGEMENT), ("outcome", OUTCOME), ("irf", IRF)):
        if ev[key] not in allowed:
            ev[key] = ""
    if ev["category"] != "Other":
        ev["categoryOther"] = ""
    if ev["category"] != "PVL / AR":
        ev["pvlGrade"] = ""
    if ev["relationship"] != CONSEQUENCE:
        ev["causedBy"] = ""
    ev["autoMajor"] = auto_major(ev)
    if ev["autoMajor"]:
        ev["severity"] = MAJOR
    for key, what in (("category", "category"), ("timing", "timing"), ("severity", "severity"),
                      ("relationship", "relationship to other events"), ("attributedTo", "attributed to"),
                      ("management", "management"), ("outcome", "outcome"), ("narrative", "narrative")):
        need(ev[key], what)
    if ev["category"] == "Other":
        need(ev["categoryOther"], "category detail")
    if ev["category"] == "PVL / AR":
        need(ev["pvlGrade"], "PVL grade")
    if ev["relationship"] == CONSEQUENCE:
        need(ev["causedBy"], "caused by which event")
    if ev["severity"] == MAJOR:
        need(ev["irf"], "IRF status")
    else:
        ev["irf"] = ev["irfRef"] = ""
    return ev, problems


# ── Reading it back ──────────────────────────────────────────────────────────
def _rows(pairs):
    return [(label, str(value)) for label, value in pairs if value not in (None, "")]


def _with(value, detail):
    return f"{value}: {detail}" if value and detail else value


def sections(a):
    """The answers for the request's page and the PDF: [(title, [(label, value)])], empty answers left out."""
    out = [("Case identification", _rows([
        ("Hospital", a.get("hospital")), ("Visit date", a.get("visitDate")), ("Operator", a.get("operator")),
        ("Proctor who attended", a.get("proctor")), ("Clinical specialist", a.get("cs")),
        ("Myval series used", a.get("series")), ("Delivery system used", a.get("delivery")),
        ("Which sheath was used", a.get("deliveryOther")), ("Cases actually performed", a.get("nCases")),
        ("Cases cancelled or not done", a.get("nCancelled") or ""), ("Why cases were not done", a.get("cancelWhy")),
        ("Cases the proctor declined on the day", a.get("nDeclined") or ""),
        ("Main reason the proctor declined", a.get("declineReason")),
        ("What was agreed instead", a.get("declineWhat")),
        *[(f"Planned case not done ({i + 1})", reason) for i, reason in enumerate(a.get("missing") or [])],
    ])), ("Pre-case preparation", _rows([
        ("CT / 3mensio shared with the proctor before the case", a.get("ctShared")),
        ("Online case discussion held before the case", a.get("onlineDisc")),
        ("Case discussed on site before the procedure", a.get("onsiteDisc")),
        ("What prevented the step(s)", a.get("prepWhy")),
    ]))]
    cases = a.get("cases") or []
    for i, c in enumerate(cases):
        # "Case a - Case 1 of 2", as the programme's form heads it (18 Nov).
        out.append((f"Case {LETTERS[i]} - Case {i + 1} of {len(cases)}", _rows([
            ("Case date", c.get("date")), ("Valve type", c.get("valveType")),
            ("Pathology", _with(c.get("pathology"), c.get("pathologyFree"))),
            ("Procedure type", c.get("procedureType")), ("Prior valve type", c.get("priorValve")),
            ("Failing prosthesis", c.get("vivDetail")),
            ("Access and technique", _with(c.get("access"), c.get("accessFree"))),
            ("Case complexity", _with(c.get("complexity"), c.get("complexityFree"))),
            ("What made it non-standard", c.get("complexJust")), ("Annulus / reference dimension", c.get("annulus")),
            ("Procedural success", c.get("success")), ("What did not succeed, and what was done", c.get("successWhy")),
            ("CORE technique followed", c.get("core")),
            ("CORE pillars followed", ", ".join(c.get("corePillars") or [])),
            ("CORE step not followed, and why", c.get("coreWhy")),
            ("Adverse events", c.get("ae")),
        ])))
        for e, ev in enumerate(c.get("events") or []):
            severity = ev.get("severity", "")
            if ev.get("autoMajor"):
                severity += f" - {ev['autoMajor']}, Major by programme definition"
            out.append((f"Event {e + 1} - Case {LETTERS[i]} - adverse event {e + 1}", _rows([
                ("Category", _with(ev.get("category"), ev.get("categoryOther"))),
                ("Paravalvular leak / AR grade", ev.get("pvlGrade")), ("Timing", ev.get("timing")),
                ("Severity", severity), ("IRF completed", ev.get("irf")), ("IRF reference", ev.get("irfRef")),
                ("Relationship to other events", _with(ev.get("relationship"), ev.get("causedBy"))),
                ("Attributed to", ev.get("attributedTo")), ("Management", ev.get("management")),
                ("Outcome", ev.get("outcome")), ("Narrative", ev.get("narrative")),
            ])))
    observed = []
    for panel in OBSERVATIONS:
        got = (a.get("obs") or {}).get(panel["id"])
        if got is None:
            continue
        observed.append((panel["title"], "; ".join(got.get("ticked") or []) or "None ticked"))
        if got.get("comment"):
            observed.append((f"{panel['title']} - comment", got["comment"]))
    out.append(("Proctor - what you observed", observed))
    out.append(("Learnings and site feedback", _rows([
        ("What went well", a.get("wentWell")), ("Challenges", a.get("challenges")),
        ("Suggestions for improvement", a.get("suggestions")), ("Feedback from the site", a.get("siteFeedback")),
        ("Fluoroscopic images shared", a.get("images")), ("Why not shared", a.get("imagesWhy")),
        ("Where the images were shared", a.get("imagesWhere")),
        ("Changes vs the original request", a.get("changes")), ("Comments", a.get("other")),
    ])))
    return [(title, rows) for title, rows in out if rows]


def record(a, generated):
    """The tracker's machine-readable lines (#FORM, #VISIT, #PREP, #CASE, #EVENT, #PROCTOR_OBS, #FEEDBACK)."""
    def flat(value):
        if isinstance(value, list):
            value = ";".join(str(v) for v in value)
        # A count of 0 is written as 0, as the programme's form writes it.
        return " ".join(str("" if value is None else value).replace("|", "/").split())

    # Read by key, not by position: the keys added on 18 Nov sit where the programme's form puts them.
    lines = [f"#FORM|type=cs-case-feedback|version={a.get('version') or VERSION}|generated={generated:%Y-%m-%dT%H:%M}",
             "#VISIT|" + "|".join(f"{k}={flat(a.get(v))}" for k, v in (
                 ("hospital", "hospital"), ("visit_date", "visitDate"), ("operator", "operator"),
                 ("proctor", "proctor"), ("clinical_specialist", "cs"), ("series", "series"),
                 ("delivery_system", "delivery"), ("delivery_other", "deliveryOther"), ("n_cases", "nCases"),
                 ("n_cancelled", "nCancelled"), ("cancel_reason", "cancelWhy"), ("n_declined", "nDeclined"),
                 ("decline_reason", "declineReason"), ("decline_outcome", "declineWhat"), ("n_planned", "planned"))),
             "#PREP|" + "|".join(f"{k}={flat(a.get(v))}" for k, v in (
                 ("ct_shared", "ctShared"), ("online_discussion", "onlineDisc"),
                 ("onsite_discussion", "onsiteDisc"), ("prep_gap", "prepWhy")))]
    for i, c in enumerate(a.get("cases") or []):
        lines.append(f"#CASE {LETTERS[i]}|" + "|".join(f"{k}={flat(c.get(v))}" for k, v in (
            ("date", "date"), ("valve", "valveType"), ("pathology", "pathology"), ("pathology_free", "pathologyFree"),
            ("procedure", "procedureType"), ("prior_valve", "priorValve"), ("access", "access"),
            ("access_free", "accessFree"), ("complexity", "complexity"), ("complexity_free", "complexityFree"),
            ("complexity_reason", "complexJust"), ("annulus", "annulus"), ("failing_prosthesis", "vivDetail"),
            ("success", "success"), ("success_note", "successWhy"), ("core", "core"), ("core_note", "coreWhy"),
            ("core_pillars", "corePillars"), ("ae", "ae"), ("n_events", "nEvents"))))
        for e, ev in enumerate(c.get("events") or []):
            category = f"Other — {ev.get('categoryOther')}" if ev.get("category") == "Other" else ev.get("category")
            lines.append(f"#EVENT {LETTERS[i]}{e + 1}|category={flat(category)}|" + "|".join(
                f"{k}={flat(v)}" for k, v in (
                    ("pvl_grade", ev.get("pvlGrade")), ("timing", ev.get("timing")), ("severity", ev.get("severity")),
                    ("auto_major", ev.get("autoMajor") or "no"), ("relationship", ev.get("relationship")),
                    ("caused_by", ev.get("causedBy")), ("attributed_to", ev.get("attributedTo")),
                    ("management", ev.get("management")), ("outcome", ev.get("outcome")),
                    ("irf", ev.get("irf") or "N/A"), ("irf_ref", ev.get("irfRef")), ("narrative", ev.get("narrative")))))
    for i, reason in enumerate(a.get("missing") or []):
        lines.append(f"#NOT_DONE {i + 1}|reason={flat(reason)}")
    for panel in OBSERVATIONS:
        got = (a.get("obs") or {}).get(panel["id"])
        if got is not None:
            lines.append(f"#PROCTOR_OBS {panel['id']}|observed={len(got.get('ticked') or [])}/{len(panel['items'])}"
                         f"|ticked={flat(' ~ '.join(got.get('ticked') or []))}|comment={flat(got.get('comment'))}")
    lines.append("#FEEDBACK|" + "|".join(f"{k}={flat(a.get(v))}" for k, v in (
        ("went_well", "wentWell"), ("challenges", "challenges"), ("suggestions", "suggestions"),
        ("site_feedback", "siteFeedback"), ("images", "images"), ("images_why", "imagesWhy"),
        ("images_where", "imagesWhere"),
        ("changes", "changes"), ("comments", "other"))))
    return "\n".join(lines)


def is_case_feedback(fu):
    return fu.kind == FollowUp.CASE_SUMMARY
