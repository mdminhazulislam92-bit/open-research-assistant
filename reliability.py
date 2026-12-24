"""Check if a paper was retracted, questioned or corrected.

We only repeat what an official source says. If a source cannot be
checked, the answer is UNKNOWN. It is never "safe" or "verified".
"""
from urllib.parse import quote

import requests

# How serious each level is. A bigger number wins.
NONE, CORRECTED, UNKNOWN, CONCERN, RETRACTED = range(5)

HEADLINES = {
    RETRACTED: "RETRACTED OR WITHDRAWN - do not use as evidence",
    CONCERN: "EXPRESSION OF CONCERN - the journal has questioned this paper",
    UNKNOWN: "UNKNOWN - could not be fully checked",
    CORRECTED: "CORRECTED - read the correction as well",
    NONE: "No notice found (this does not prove the paper is reliable)",
}

# Notice type -> how serious it is.
NOTICE_LEVELS = {
    "retraction": RETRACTED,
    "partial_retraction": RETRACTED,
    "removal": RETRACTED,
    "withdrawal": RETRACTED,
    "expression_of_concern": CONCERN,
    "addendum": CORRECTED,
    "clarification": CORRECTED,
    "correction": CORRECTED,
    "corrigendum": CORRECTED,
    "erratum": CORRECTED,
    "new_edition": NONE,
    "new_version": NONE,
}

SOURCE_NAMES = {"retraction-watch": "Retraction Watch", "publisher": "publisher"}


def find_level(notices, problems=()):
    """Find the most serious level. Any problem means at least UNKNOWN."""
    levels = [NOTICE_LEVELS.get(n["type"], UNKNOWN) for n in notices]
    if problems:
        levels.append(UNKNOWN)
    return max(levels, default=NONE)


def title_says_retracted(title):
    """Some databases only show a retraction in the title."""
    return (title or "").lower().startswith(("retracted", "withdrawn"))


def make_status(source, notices=(), problem=None):
    """Build a status from what one source told us."""
    return {
        "level": find_level(notices, [problem] if problem else []),
        "notices": list(notices),
        "checked": [] if problem else [source],
        "problems": [f"{source}: {problem}"] if problem else [],
    }


def combine_statuses(*statuses):
    """Join answers from several sources. The most serious one wins."""
    return {
        "level": max(s["level"] for s in statuses),
        "notices": [n for s in statuses for n in s["notices"]],
        "checked": [c for s in statuses for c in s["checked"]],
        "problems": [p for s in statuses for p in s["problems"]],
    }


def format_date(update):
    """Turn Crossref's date, such as [[2010, 2, 6]], into 2010-02-06."""
    parts = ((update.get("updated") or {}).get("date-parts") or [[]])[0]
    return "-".join(f"{p:02d}" for p in parts if p) or "date not given"


def crossref_status(paper):
    """Read the notices that Crossref lists for one paper."""
    own_doi = (paper.get("DOI") or "").lower()
    updates = list(paper.get("updated-by") or [])

    # Some publishers put a notice on the paper's own record instead.
    for update in paper.get("update-to") or []:
        if own_doi and (update.get("DOI") or "").lower() == own_doi:
            updates.append(update)

    notices = []
    for update in updates:
        doi = update.get("DOI")
        source = update.get("source")
        notice = {
            "type": update.get("type") or "type not given",
            "date": format_date(update),
            "source": SOURCE_NAMES.get(source, source or "source not given"),
            "link": f"https://doi.org/{doi}" if doi else "no link",
        }
        if notice not in notices:
            notices.append(notice)

    problem = None
    title = (paper.get("title") or [""])[0]
    if title_says_retracted(title) and not any(
        NOTICE_LEVELS.get(n["type"]) == RETRACTED for n in notices
    ):
        problem = "the title says retracted or withdrawn, but no notice is listed"
    return make_status("Crossref", notices, problem)


def look_up_crossref_status(doi):
    """Ask Crossref about one DOI. Any failure gives UNKNOWN."""
    if not doi:
        return make_status("Crossref", problem="not checked, the paper has no DOI")
    url = f"https://api.crossref.org/works/{quote(doi, safe='')}"
    try:
        response = requests.get(url, timeout=20)
        if response.status_code == 404:
            return make_status("Crossref", problem="this DOI is not in Crossref")
        response.raise_for_status()
        return crossref_status(response.json()["message"])
    except (requests.RequestException, KeyError, TypeError) as error:
        return make_status("Crossref", problem=f"check failed ({type(error).__name__})")


def describe_status(status):
    """Turn a status into lines of text to print."""
    lines = [f"Status: {HEADLINES[status['level']]}"]
    for n in status["notices"]:
        kind = n["type"].replace("_", " ")
        lines.append(f"  Notice: {kind}, {n['date']}, from {n['source']}, {n['link']}")
    if status["checked"]:
        lines.append(f"  Checked: {', '.join(status['checked'])}")
    for problem in status["problems"]:
        lines.append(f"  Not confirmed: {problem}")
    return lines
