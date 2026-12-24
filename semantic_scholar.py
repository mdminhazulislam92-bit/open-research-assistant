"""Get papers from the official Semantic Scholar Academic Graph API.

Without a key, everyone shares one busy queue, so requests are often
refused ("Too Many Requests"). We wait and try again a few times, then
stop politely. Missing details stay None. We never guess them.
"""
import os
import time
from urllib.parse import quote

import requests

from merge import make_record, plain_text, surname

BASE_URL = "https://api.semanticscholar.org/graph/v1/paper/"
FIELDS = ("title,authors,year,abstract,externalIds,journal,venue,"
          "citationCount,url,publicationTypes")
RECORDS_TO_CHECK = 20
PAUSE = 1.1            # seconds. Even with a key the limit is 1 request a second.
SEARCH_WAITS = (2, 4, 8)  # seconds to wait before each new try
LOOKUP_WAITS = (2,)
LONGEST_WAIT = 30

ARTICLE_TYPES = {"JournalArticle", "Review", "ClinicalTrial", "MetaAnalysis",
                 "CaseReport", "Study"}
NON_JOURNAL_TYPES = {"Book", "BookSection", "Conference", "Dataset"}


class SemanticScholarError(Exception):
    """Semantic Scholar could not give a usable answer."""


class TooBusyError(SemanticScholarError):
    """Semantic Scholar refused because of its rate limit, or was down."""


def wait_time(response, planned):
    """Wait as long as the server asks, if it says so (with a limit)."""
    asked = response.headers.get("Retry-After", "")
    return min(max(planned, int(asked)), LONGEST_WAIT) if asked.isdigit() else planned


def ask(path, params, waits):
    """Send a request. If the server is busy, wait and try again."""
    # Optional setting. It is read from the computer, never saved in code.
    key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
    headers = {"x-api-key": key} if key else {}

    for planned in (*waits, None):
        time.sleep(PAUSE)
        response = requests.get(BASE_URL + path, params=params,
                                headers=headers, timeout=30)
        if response.status_code != 429 and response.status_code < 500:
            return response
        if planned is not None:
            time.sleep(wait_time(response, planned))
    raise TooBusyError(f"too busy (code {response.status_code})")


def read_json(response):
    """Turn a reply into Python data, or report that it was not usable."""
    try:
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as error:
        raise SemanticScholarError(
            f"unusable reply (code {response.status_code})") from error
    if not isinstance(data, dict):
        raise SemanticScholarError("the reply was not understood")
    return data


def classify(types):
    """Decide if a paper is a journal article, from its publication types."""
    if not types:
        return None, None  # not given, so we do not guess
    label = ", ".join(types)
    if ARTICLE_TYPES & set(types):
        return "article", label
    if set(types) <= NON_JOURNAL_TYPES:
        return "excluded", label
    return "uncertain", label


def read_paper(paper, rank=None):
    """Turn one Semantic Scholar paper into our shared record format."""
    ids = paper.get("externalIds") or {}
    names = [a["name"] for a in paper.get("authors") or [] if a.get("name")]
    group, label = classify(paper.get("publicationTypes"))
    return make_record(
        "Semantic Scholar",
        title=plain_text(paper.get("title")),
        authors=names,
        surnames=[surname(name) for name in names],
        year=paper.get("year"),
        abstract=plain_text(paper.get("abstract")),
        journal=(paper.get("journal") or {}).get("name") or paper.get("venue") or None,
        doi=ids.get("DOI"),
        pmid=ids.get("PubMed"),
        citations=paper.get("citationCount"),
        s2_id=paper.get("paperId"),
        s2_url=paper.get("url"),
        group=group,
        label=label,
        rank=rank,
    )


def search_semantic_scholar(query):
    """Find papers about a topic."""
    params = {
        "query": query.replace("-", " "),  # their guide says hyphens find nothing
        "limit": RECORDS_TO_CHECK,
        "fields": FIELDS,
    }
    data = read_json(ask("search", params, SEARCH_WAITS))
    if "data" not in data and data.get("total") != 0:
        raise SemanticScholarError("the reply was not understood")
    return [read_paper(p, rank) for rank, p in enumerate(data.get("data") or [])]


def look_up_papers(papers):
    """Look up papers we already found, one by one, by DOI or PMID.

    Returns the records, how many are not in Semantic Scholar, and how many
    could not be checked.
    """
    records, not_there, not_checked = [], 0, 0
    for paper in papers:
        paper_id = f"DOI:{paper['doi']}" if paper["doi"] else f"PMID:{paper['pmid']}"
        try:
            response = ask(quote(paper_id, safe="/:()"), {"fields": FIELDS}, LOOKUP_WAITS)
            if response.status_code == 404:
                not_there += 1
            else:
                records.append(read_paper(read_json(response)))
        except (requests.RequestException, SemanticScholarError):
            not_checked += 1
    return records, not_there, not_checked
