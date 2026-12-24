import requests

MAX_RESULTS = 5       # how many papers to show in each section
RECORDS_TO_CHECK = 50  # how many records to ask Crossref for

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
    "expression_of_concern", "removal", "retraction", "withdrawal",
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


def print_paper(number, paper, note=None):
    """Print one paper. The note explains why a record is uncertain."""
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
    if note:
        print(f"Check: {note}")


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
        uncertain = []
        excluded = {}  # reason -> how many records

        for paper in papers:
            group, reason = classify_paper(paper)
            if group == "article":
                articles.append(paper)
            elif group == "uncertain":
                uncertain.append((paper, reason))
            else:
                excluded[reason] = excluded.get(reason, 0) + 1

        shown = min(len(articles), MAX_RESULTS)
        print(f"\nJOURNAL ARTICLES (showing {shown} of {len(articles)})")
        if not articles:
            print("None found. Try different words.")
        for i, paper in enumerate(articles[:MAX_RESULTS], 1):
            print_paper(i, paper)

        if uncertain:
            shown = min(len(uncertain), MAX_RESULTS)
            print(f"\nUNCERTAIN - PLEASE CHECK (showing {shown} of {len(uncertain)})")
            for i, (paper, reason) in enumerate(uncertain[:MAX_RESULTS], 1):
                print_paper(i, paper, reason)

        print(f"\nChecked {len(papers)} records. "
              f"Left out {sum(excluded.values())}:")
        for reason, count in sorted(excluded.items()):
            print(f"- {reason}: {count}")
        if not excluded:
            print("- none")

    except requests.RequestException as error:
        print("Search error:", error)


if __name__ == "__main__":
    topic = input("Enter research topic: ").strip()
    if topic:
        search_papers(topic)
    else:
        print("Please type a topic.")
