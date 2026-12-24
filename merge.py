"""Find the same paper in several databases and join the copies.

Copies are matched by DOI first, then PMID, then title. A title alone is
never enough: the year or the authors must agree too. The original records
are always kept, and disagreements are reported instead of hidden.
"""
import html
import re
import unicodedata
from itertools import combinations

from reliability import (
    HEADLINES, NONE, RETRACTED, UNKNOWN, find_level, look_up_crossref_status,
    title_says_retracted,
)

SHORT_TITLE = 5  # titles with fewer words, like "Heart failure", are common

# A detail comes from the first database in the list that has it.
BEST_SOURCE = {
    "title": ("Crossref", "PubMed", "Semantic Scholar"),
    "journal": ("Crossref", "PubMed", "Semantic Scholar"),
    "year": ("Crossref", "PubMed", "Semantic Scholar"),
    "date": ("PubMed",),
    "doi": ("Crossref", "PubMed", "Semantic Scholar"),
    "pmid": ("PubMed", "Semantic Scholar"),
    "abstract": ("PubMed", "Semantic Scholar"),
    "citations": ("Semantic Scholar",),
    "s2_id": ("Semantic Scholar",),
    "s2_url": ("Semantic Scholar",),
}

EMPTY_STATUS = {"level": NONE, "notices": [], "checked": [], "problems": []}


def make_record(source, **details):
    """Build a record. Every database uses this same shape."""
    record = dict.fromkeys(
        ("title", "year", "date", "abstract", "journal", "doi", "pmid",
         "citations", "s2_id", "s2_url", "group", "label", "rank"))
    record.update(source=source, authors=[], surnames=[], status=EMPTY_STATUS)
    record.update(details)
    return record


# --- Cleaning text so that it can be compared ---

def plain_text(text):
    """Remove web formatting such as <i> and &amp; from a text."""
    text = re.sub(r"</?[a-zA-Z][^>]*>", "", text or "")
    return " ".join(html.unescape(text).split()) or None


def normalize_doi(doi):
    """Write a DOI in one standard way."""
    doi = (doi or "").strip().lower()
    return re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", doi) or None


def simple_letters(text):
    """Lowercase, without accents: 'Müller' becomes 'muller'."""
    text = unicodedata.normalize("NFKD", text or "").casefold()
    return "".join(c for c in text if not unicodedata.combining(c))


def normalize_title(title):
    """Keep only the words of a title, and drop a 'RETRACTED:' label."""
    words = re.sub(r"[\W_]+", " ", simple_letters(plain_text(title))).strip()
    return re.sub(r"^(retracted( article)?|withdrawn) ", "", words) or None


def surname(name):
    """The last word of a name, ready to compare."""
    words = simple_letters(name).split()
    return words[-1] if words else ""


# --- Deciding if two groups of records are the same paper ---

def values(group, field, clean=lambda value: value):
    """All the different values that a group of records has for one detail."""
    return {clean(r[field]) for r in group if r[field]} - {None}


def dois(group):
    return values(group, "doi", normalize_doi)


def pmids(group):
    return values(group, "pmid", lambda pmid: str(pmid).strip())


def same_doi(a, b):
    return bool(dois(a) & dois(b))


def same_pmid(a, b):
    """Same PMID, and the DOIs do not say that they are different papers."""
    return bool(pmids(a) & pmids(b)) and not (dois(a) and dois(b))


def same_title(a, b):
    """Same title, no ID that differs, and the year or authors agree."""
    if (dois(a) and dois(b)) or (pmids(a) and pmids(b)):
        return False  # both have the same kind of ID, and it did not match

    titles = values(a, "title", normalize_title) & values(b, "title", normalize_title)
    if not titles:
        return False

    evidence = []
    years_a, years_b = values(a, "year"), values(b, "year")
    if years_a and years_b:
        # Online and printed versions are often one year apart.
        evidence.append(any(abs(x - y) <= 1 for x in years_a for y in years_b))
    names_a = {name for r in a for name in r["surnames"] if name}
    names_b = {name for r in b for name in r["surnames"] if name}
    if names_a and names_b:
        evidence.append(bool(names_a & names_b))

    needed = 2 if len(min(titles).split()) < SHORT_TITLE else 1
    return all(evidence) and len(evidence) >= needed


def join_groups(groups, same, reason):
    """Join the groups that match. If a match is unclear, join nothing."""
    waiting = list(groups)
    result = []
    while waiting:
        family = [waiting.pop(0)]
        for member in family:  # the list grows while we find more matches
            found = [g for g in waiting if same(member["records"], g["records"])]
            family += found
            waiting = [g for g in waiting if not any(g is f for f in found)]

        if len(family) == 1:
            result += family
        elif all(same(a["records"], b["records"]) for a, b in combinations(family, 2)):
            result.append({
                "records": [r for g in family for r in g["records"]],
                "matched_by": [m for g in family for m in g["matched_by"]] + [reason],
                "unclear": any(g["unclear"] for g in family),
            })
        else:
            # Example: one record fits two papers that are clearly different.
            for g in family:
                g["unclear"] = True
            result += family
    return result


# --- Joining the details ---

def pick(records, field):
    """Take a detail from the best database that has it."""
    for source in BEST_SOURCE[field]:
        for record in records:
            if record["source"] == source and record[field] not in (None, ""):
                return record[field]
    return None


def pick_authors(records):
    """Use the longest list from PubMed or Crossref, else Semantic Scholar."""
    for sources in (("PubMed", "Crossref"), ("Semantic Scholar",)):
        lists = [r["authors"] for s in sources for r in records if r["source"] == s]
        best = max(lists, key=len, default=[])
        if best:
            return best
    return []


def unique(items):
    """Remove repeats but keep the order."""
    return [item for i, item in enumerate(items) if item not in items[:i]]


def join_statuses(statuses):
    """Join warnings from all copies. Nothing serious is ever dropped."""
    checked = unique([c for s in statuses for c in s["checked"]])
    notices = unique([n for s in statuses for n in s["notices"]])
    # A failed check does not matter if the same database answered another time.
    problems = [p for p in unique([p for s in statuses for p in s["problems"]])
                if not any(p.startswith(f"{c}: check failed") for c in checked)]
    return {"level": find_level(notices, problems), "notices": notices,
            "checked": checked, "problems": problems}


def check_status(records, doi):
    """Join the warnings, and ask Crossref if it was not asked yet."""
    status = join_statuses([r["status"] for r in records])
    asked = "Crossref" in status["checked"] or any(
        p.startswith("Crossref:") for p in status["problems"])
    if not asked:
        status = join_statuses([status, look_up_crossref_status(doi)])

    # Semantic Scholar has no retraction field, only words in the title.
    if any(title_says_retracted(r["title"]) for r in records
           if r["source"] == "Semantic Scholar"):
        if status["level"] < RETRACTED:
            status["problems"].append(
                "Semantic Scholar: the title says retracted or withdrawn, "
                "but the other databases do not confirm it")
            status["level"] = max(status["level"], UNKNOWN)
    return status


def list_by_source(records, field):
    """For example: 'Crossref: 2024; PubMed: 2023'."""
    return "; ".join(unique([f"{r['source']}: {r[field]}" for r in records if r[field]]))


def is_notice_label(label):
    """For example 'retraction notice': a record about another paper."""
    return (label or "").endswith(" notice")


def type_opinions(records):
    """The records that say something useful about the publication type.

    Semantic Scholar has no type for notices and calls them articles, so it
    does not count when another database says that the record is a notice.
    """
    known = [r for r in records if r["group"]]
    if any(r["group"] == "excluded" and is_notice_label(r["label"]) for r in known):
        known = [r for r in known if r["source"] != "Semantic Scholar"]
    return known


def find_disagreements(records, status):
    """List every point where the databases do not agree."""
    found = []

    # Compare what each database says about retractions and corrections.
    levels = {}
    for source in ("PubMed", "Crossref"):
        if source in status["checked"]:
            own = [n for n in status["notices"]
                   if (n["source"] == "PubMed") == (source == "PubMed")]
            levels[source] = find_level(own)
    if len(set(levels.values())) > 1:
        found.append("status - " + "; ".join(
            f"{source}: {HEADLINES[level].split(' (')[0].split(' - ')[0]}"
            for source, level in levels.items()))

    types = type_opinions(records)
    if len(values(types, "group")) > 1:
        found.append("publication type - " + list_by_source(types, "label"))
    if len(values(records, "year")) > 1:
        found.append("year - " + list_by_source(records, "year"))
    if len(dois(records)) > 1:
        found.append("DOI - " + list_by_source(records, "doi"))
    if len(pmids(records)) > 1:
        found.append("PMID - " + list_by_source(records, "pmid"))

    titles = values(records, "title", normalize_title)
    if any(a not in b and b not in a for a, b in combinations(titles, 2)):
        found.append("title - " + list_by_source(records, "title"))
    return found


def choose_group(records):
    """Decide where to show the paper, and say why if it is uncertain."""
    known = type_opinions(records)
    groups = values(known, "group")
    if len(groups) > 1:
        return "uncertain", "the databases disagree about the publication type"
    if not groups:
        return "uncertain", "publication type not given"
    group = groups.pop()
    labels = unique([r["label"] for r in known])
    return group, None if group == "article" else ", ".join(labels)


def build_paper(group):
    """Turn a group of matching records into one paper."""
    records = group["records"]
    paper = {field: pick(records, field) for field in BEST_SOURCE}
    paper["doi"] = normalize_doi(paper["doi"])
    paper["authors"] = pick_authors(records)
    paper["records"] = records  # the originals, unchanged
    paper["sources"] = unique([r["source"] for r in records])
    paper["matched_by"] = unique(group["matched_by"])
    paper["status"] = check_status(records, paper["doi"])
    paper["disagreements"] = find_disagreements(records, paper["status"])
    paper["group"], paper["note"] = choose_group(records)
    if group["unclear"]:
        paper["disagreements"].append(
            "possible duplicate - it matches more than one different paper, "
            "so it was not joined")
    return paper


def best_rank(paper):
    """The highest place this paper had in any of the search results."""
    return min((r["rank"] for r in paper["records"] if r["rank"] is not None),
               default=1000)


def different_dois(a, b):
    """Both papers have DOIs, and the DOIs are different."""
    return bool(dois(a["records"]) and dois(b["records"])
                and not dois(a["records"]) & dois(b["records"]))


def merge_records(records):
    """Join duplicates. Papers found in more databases come first."""
    groups = [{"records": [r], "matched_by": [], "unclear": False} for r in records]
    for same, reason in ((same_doi, "DOI"), (same_pmid, "PMID"),
                         (same_title, "title")):
        groups = join_groups(groups, same, reason)
    papers = [build_paper(g) for g in groups]

    for a, b in combinations(papers, 2):
        if pmids(a["records"]) & pmids(b["records"]) and different_dois(a, b):
            for paper in (a, b):
                paper["disagreements"].append(
                    "another result has the same PMID but a different DOI")
    return sorted(papers, key=lambda p: (-len(p["sources"]), best_rank(p)))
