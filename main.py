import requests

from pubmed import PubMedError, search_pubmed
from reliability import CONCERN, UNKNOWN, crossref_status, describe_status

MAX_RESULTS = 5       # how many papers to show in each section
RECORDS_TO_CHECK = 50  # how many records to ask Crossref for
ABSTRACT_LENGTH = 300  # how many letters of an abstract to show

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
            # record has "updated-by" too, it may be a real paper, so keep it.
            if paper.get("updated-by"):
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


def search_papers(query):
    """Search Crossref and print journal articles first."""
    url = "https://api.crossref.org/works"

    params = {
        "query": query,
        "rows": RECORDS_TO_CHECK
    }

    try:
        response = requests.get(url, params=params, timeout=20)
        response.raise_for_status()

        papers = response.json()["message"]["items"]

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
    """Search PubMed and print the results in the same three groups."""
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


if __name__ == "__main__":
    topic = input("Enter research topic: ").strip()
    if topic:
        search_papers(topic)
        search_pubmed_papers(topic)
    else:
        print("Please type a topic.")
