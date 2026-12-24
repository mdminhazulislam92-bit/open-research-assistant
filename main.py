import re

import requests

from merge import is_notice_label, make_record, merge_records, plain_text, surname
from pubmed import PubMedError, search_pubmed
from reliability import CONCERN, UNKNOWN, crossref_status, describe_status
from semantic_scholar import (
    SemanticScholarError, TooBusyError, look_up_papers, search_semantic_scholar,
)

MAX_RESULTS = 5       # how many papers to show in each section
RECORDS_TO_CHECK = 50  # how many records to ask Crossref for
ABSTRACT_LENGTH = 300  # how many letters of an abstract to show
LOOKUPS = 10           # how many papers to look up if a search is refused

# Crossref types that are definitely not journal articles.
NON_JOURNAL_TYPES = {
    "book", "book-chapter", "book-part", "book-section", "book-series",
    "book-set", "book-track", "component", "database", "dataset",
    "dissertation", "edited-book", "grant", "journal", "journal-issue",
    "journal-volume", "monograph", "peer-review", "posted-content",
    "proceedings", "proceedings-article", "proceedings-series",
    "reference-book", "reference-entry", "report", "report-component",
    "report-series", "standard",
}

# Notices about another paper. Crossref lists these under "update-to".
NOTICE_TYPES = {
    "addendum", "clarification", "correction", "corrigendum", "erratum",
    "expression_of_concern", "partial_retraction", "removal", "retraction",
    "withdrawal",
}

# Titles that look like a notice. This is only a clue, not proof.
NOTICE_TITLE_STARTS = (
    "addendum", "correction to", "correction:", "corrigendum", "erratum",
    "expression of concern", "retraction", "withdrawn",
)


def format_authors(authors):
    """Turn Crossref's author list into one line of names."""
    names = []
    for a in authors:
        # People have a "family" name. Groups (e.g. WHO) only have a "name".
        name = a.get("family") or a.get("name")
        if name:
            names.append(name)
    return ", ".join(names) or "Not listed"


def clean_text(text):
    """Make text lowercase with normal spaces, so it is easy to compare."""
    return " ".join((text or "").lower().split())


def title_is_notice(paper):
    """Does the title start like a notice? "Withdrawn: ..." can be a real paper."""
    title = clean_text((paper.get("title") or [""])[0])
    return title.startswith(NOTICE_TITLE_STARTS) and not title.startswith("withdrawn")


def classify_paper(paper):
    """Decide if a record is a journal article.

    Returns two things: a group ("article", "uncertain" or "excluded")
    and the reason for that choice.
    """
    paper_type = paper.get("type")

    if paper_type in NON_JOURNAL_TYPES:
        return "excluded", paper_type

    if paper_type != "journal-article":
        return "uncertain", f"publication type is '{paper_type or 'missing'}'"

    # Crossref also labels correction notices "journal-article",
    # so check whether this record is a notice about a different paper.
    own_doi = clean_text(paper.get("DOI"))
    for update in paper.get("update-to") or []:
        if update.get("type") in NOTICE_TYPES:
            if clean_text(update.get("DOI")) == own_doi:
                return "uncertain", f"has its own {update['type']} notice"
            # A notice is not normally retracted or corrected itself. If the
            # record has "updated-by" too, it may be a real paper, so keep it,
            # unless its title also says that it is a notice.
            if paper.get("updated-by") and not title_is_notice(paper):
                return "uncertain", "listed as both a notice and a changed paper"
            return "excluded", f"{update['type']} notice"

    title = clean_text((paper.get("title") or [""])[0])
    journals = [clean_text(j) for j in paper.get("container-title") or []]

    if not title:
        return "uncertain", "title is missing"
    if title.startswith(NOTICE_TITLE_STARTS):
        return "uncertain", "title looks like a correction or retraction notice"
    if title in journals:
        return "uncertain", "title is only the journal's name"

    return "article", "journal article"


def print_paper(number, paper, note=None, status=None):
    """Print one paper, with its status and why it is uncertain (if it is)."""
    # "or" also covers an empty list, which used to crash the program.
    title = (paper.get("title") or ["Untitled"])[0]
    journal = (paper.get("container-title") or ["Not listed"])[0]
    year = paper.get("published", {}).get(
        "date-parts", [[None]]
    )[0][0]
    doi = paper.get("DOI")

    print(f"\n{number}. {title}")
    print(f"Authors: {format_authors(paper.get('author', []))}")
    print(f"Journal: {journal}")
    print(f"Year: {year or 'Unknown'}")
    print(f"Link: https://doi.org/{doi}" if doi else "Link: Not available")
    if status:
        print("\n".join(describe_status(status)))
    if note:
        print(f"Check: {note}")


def print_pubmed_paper(number, paper, note=None, status=None):
    """Print one PubMed paper. Missing details are shown as missing."""
    abstract = paper["abstract"] or "Not available in PubMed"
    if len(abstract) > ABSTRACT_LENGTH:
        abstract = abstract[:ABSTRACT_LENGTH].rstrip() + "... (shortened)"
    doi = paper["doi"]

    print(f"\n{number}. {paper['title'] or 'Untitled'}")
    print(f"Authors: {', '.join(paper['authors']) or 'Not listed'}")
    print(f"Journal: {paper['journal'] or 'Not listed'}")
    print(f"Date: {paper['date'] or 'Unknown'}")
    print(f"PMID: {paper['pmid']} https://pubmed.ncbi.nlm.nih.gov/{paper['pmid']}/")
    print(f"DOI: https://doi.org/{doi}" if doi else "DOI: Not available")
    print("\n".join(describe_status(status)))
    print(f"Abstract: {abstract}")
    if note:
        print(f"Check: {note}")


def print_section(heading, rows, printer=print_paper):
    """Print a heading, then up to MAX_RESULTS papers."""
    shown = min(len(rows), MAX_RESULTS)
    print(f"\n{heading} (showing {shown} of {len(rows)})")
    for i, (paper, note, status) in enumerate(rows[:MAX_RESULTS], 1):
        printer(i, paper, note, status)


def fetch_crossref(query):
    """Ask Crossref for papers about a topic."""
    url = "https://api.crossref.org/works"

    params = {
        "query": query,
        "rows": RECORDS_TO_CHECK
    }

    response = requests.get(url, params=params, timeout=20)
    response.raise_for_status()
    return response.json()["message"]["items"]


def search_papers(query):
    """Search only Crossref and print journal articles first."""
    try:
        papers = fetch_crossref(query)

        if not papers:
            print("No papers found. Try different words.")
            return

        articles = []
        warnings = []
        uncertain = []
        excluded = {}  # reason -> how many records

        for paper in papers:
            group, reason = classify_paper(paper)
            status = crossref_status(paper)
            if group == "excluded":
                excluded[reason] = excluded.get(reason, 0) + 1
            elif status["level"] >= CONCERN:
                warnings.append((paper, None, status))
            elif group == "uncertain" or status["level"] == UNKNOWN:
                note = reason if group == "uncertain" else "see the status above"
                uncertain.append((paper, note, status))
            else:
                articles.append((paper, None, status))

        print_section("JOURNAL ARTICLES", articles)
        if not articles:
            print("None found. Try different words.")
        if warnings:
            print_section("WARNING - RETRACTED OR QUESTIONED", warnings)
        if uncertain:
            print_section("UNCERTAIN - PLEASE CHECK", uncertain)

        print(f"\nChecked {len(papers)} records. "
              f"Left out {sum(excluded.values())}:")
        for reason, count in sorted(excluded.items()):
            print(f"- {reason}: {count}")
        if not excluded:
            print("- none")

    except requests.RequestException as error:
        print("Search error:", error)


def search_pubmed_papers(query):
    """Search only PubMed and print the results in the same three groups."""
    print("\nSearching PubMed and checking each paper in Crossref...")
    try:
        papers, missing = search_pubmed(query)
    except (requests.RequestException, PubMedError) as error:
        print("PubMed search error:", error)
        return

    if not papers and not missing:
        print("No papers found. Try different words.")
        return

    articles = []
    warnings = []
    uncertain = []
    excluded = {}

    for paper in papers:
        status = paper["status"]
        kind = paper["notice_kind"]
        if status["level"] >= CONCERN:
            warnings.append((paper, None, status))
        elif kind:
            excluded[kind] = excluded.get(kind, 0) + 1
        elif status["level"] == UNKNOWN:
            uncertain.append((paper, "see the status above", status))
        elif "Journal Article" not in paper["types"]:
            types = ", ".join(paper["types"]) or "not given"
            uncertain.append((paper, f"PubMed type is: {types}", status))
        else:
            articles.append((paper, None, status))

    print_section("PUBMED ARTICLES", articles, print_pubmed_paper)
    if not articles:
        print("None found. Try different words.")
    if warnings:
        print_section("WARNING - RETRACTED OR QUESTIONED", warnings, print_pubmed_paper)
    if uncertain:
        print_section("UNCERTAIN - PLEASE CHECK", uncertain, print_pubmed_paper)

    print(f"\nChecked {len(papers)} PubMed records. "
          f"Left out {sum(excluded.values())}:")
    for reason, count in sorted(excluded.items()):
        print(f"- {reason}: {count}")
    if not excluded:
        print("- none")
    if missing:
        print(f"Found but could not be read as articles: PMID {', '.join(missing)}")


def from_crossref(paper, rank):
    """Turn a Crossref record into the shared format used for merging."""
    group, label = classify_paper(paper)
    people = paper.get("author") or []
    date = ((paper.get("published") or {}).get("date-parts") or [[]])[0]
    names = [" ".join(n for n in (a.get("given"), a.get("family")) if n) or a.get("name")
             for a in people]
    return make_record(
        "Crossref",
        title=plain_text((paper.get("title") or [None])[0]),
        authors=[name for name in names if name],
        surnames=[surname(a.get("family") or a.get("name")) for a in people],
        year=date[0] if date else None,
        journal=plain_text((paper.get("container-title") or [None])[0]),
        doi=paper.get("DOI"),
        status=crossref_status(paper),
        # A missing type is not an opinion, so it cannot cause a disagreement.
        group=group if paper.get("type") else None,
        label=label,
        rank=rank,
    )


def from_pubmed(paper, rank):
    """Turn a PubMed record into the shared format used for merging."""
    year = re.search(r"\d{4}", paper["date"] or "")
    if paper["notice_kind"]:
        group, label = "excluded", paper["notice_kind"]
    elif "Journal Article" in paper["types"]:
        group, label = "article", "journal article"
    else:
        group = "uncertain" if paper["types"] else None
        label = ", ".join(paper["types"]) or None
    return make_record(
        "PubMed",
        # PubMed names end with initials ("Wakefield AJ"), so drop those first.
        surnames=[surname(re.sub(r" [A-Z]+$", "", name)) for name in paper["authors"]],
        year=int(year.group()) if year else None,
        group=group, label=label, rank=rank,
        **{field: paper[field] for field in (
            "title", "authors", "abstract", "journal", "date", "doi", "pmid", "status")},
    )


def group_papers(papers):
    """Sort merged papers into articles, warnings, uncertain and left out."""
    articles, warnings, uncertain, excluded = [], [], [], {}
    for paper in papers:
        status = paper["status"]
        row = (paper, paper["note"], status)
        is_notice = paper["group"] == "excluded" and is_notice_label(paper["note"])
        if status["level"] >= CONCERN and not is_notice:
            warnings.append(row)  # a warning is always shown, whatever the type
        elif paper["group"] == "excluded":
            excluded[paper["note"]] = excluded.get(paper["note"], 0) + 1
        elif paper["group"] == "uncertain":
            uncertain.append(row)
        elif status["level"] == UNKNOWN:
            uncertain.append((paper, "see the status above", status))
        else:
            articles.append(row)
    return articles, warnings, uncertain, excluded


def print_merged_paper(number, paper, note=None, status=None):
    """Print one paper with details joined from all the databases."""
    abstract = paper["abstract"] or "Not available"
    if len(abstract) > ABSTRACT_LENGTH:
        abstract = abstract[:ABSTRACT_LENGTH].rstrip() + "... (shortened)"
    found_in = ", ".join(paper["sources"])
    if paper["matched_by"]:
        found_in += f" (matched by {', '.join(paper['matched_by'])})"
    doi, pmid, citations = paper["doi"], paper["pmid"], paper["citations"]

    print(f"\n{number}. {paper['title'] or 'Untitled'}")
    print(f"Authors: {', '.join(paper['authors']) or 'Not listed'}")
    print(f"Journal: {paper['journal'] or 'Not listed'}")
    print(f"Date: {paper['date'] or paper['year'] or 'Unknown'}")
    print(f"DOI: https://doi.org/{doi}" if doi else "DOI: Not available")
    print(f"PMID: {pmid} https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid
          else "PMID: Not available")
    print("Citations: " + ("Not available" if citations is None
                           else f"{citations} (Semantic Scholar)"))
    if paper["s2_id"]:
        print(f"Semantic Scholar ID: {paper['s2_id']}")
        print(f"Semantic Scholar page: {paper['s2_url'] or 'Not available'}")
    print(f"Found in: {found_in}")
    print("\n".join(describe_status(status)))
    for point in paper["disagreements"]:
        print(f"Databases disagree: {point}")
    print(f"Abstract: {abstract}")
    if note:
        print(f"Check: {note}")


def get_semantic_scholar(query, records):
    """Search Semantic Scholar. If it refuses, look up papers we already have."""
    try:
        return search_semantic_scholar(query)
    except TooBusyError:
        print("Semantic Scholar: search refused, too many people are using it.")
    except (requests.RequestException, SemanticScholarError) as error:
        print("Semantic Scholar: search failed,", error)
        return []

    articles, warnings, uncertain, _ = group_papers(merge_records(records))
    shown = articles[:MAX_RESULTS] + warnings[:MAX_RESULTS] + uncertain[:MAX_RESULTS]
    papers = [row[0] for row in shown if row[0]["doi"] or row[0]["pmid"]][:LOOKUPS]
    if not papers:
        return []
    print(f"Looking up {len(papers)} papers there one by one instead. Please wait...")
    found, not_there, not_checked = look_up_papers(papers)
    print(f"Semantic Scholar: {len(found)} found, {not_there} not listed there, "
          f"{not_checked} could not be checked.")
    return found


def search_all(query):
    """Search all three databases, join duplicates and print the papers."""
    records = []
    print("Searching Crossref...")
    try:
        records += [from_crossref(p, i) for i, p in enumerate(fetch_crossref(query))]
    except (requests.RequestException, KeyError, TypeError) as error:
        print("Crossref search error:", error)

    print("Searching PubMed...")
    try:
        papers, missing = search_pubmed(query)
        records += [from_pubmed(p, i) for i, p in enumerate(papers)]
        if missing:
            print(f"PubMed records that could not be read: {', '.join(missing)}")
    except (requests.RequestException, PubMedError) as error:
        print("PubMed search error:", error)

    print("Searching Semantic Scholar...")
    records += get_semantic_scholar(query, records)

    if not records:
        print("No papers found. Try different words.")
        return

    papers = merge_records(records)
    articles, warnings, uncertain, excluded = group_papers(papers)
    print_section("ARTICLES", articles, print_merged_paper)
    if not articles:
        print("None found. Try different words.")
    if warnings:
        print_section("WARNING - RETRACTED OR QUESTIONED", warnings, print_merged_paper)
    if uncertain:
        print_section("UNCERTAIN - PLEASE CHECK", uncertain, print_merged_paper)

    joined = sum(1 for p in papers if len(p["records"]) > 1)
    print(f"\nRecords read: {len(records)}. Different papers: {len(papers)}. "
          f"Papers with duplicates joined: {joined}.")
    print(f"Left out {sum(excluded.values())}:")
    for reason, count in sorted(excluded.items()):
        print(f"- {reason}: {count}")
    if not excluded:
        print("- none")


if __name__ == "__main__":
    topic = input("Enter research topic: ").strip()
    if topic:
        search_all(topic)
    else:
        print("Please type a topic.")
