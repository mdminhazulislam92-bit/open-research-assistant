"""Search PubMed with the official NCBI E-utilities.

It takes two steps: ESearch finds the ID numbers (PMIDs), then EFetch
downloads the records. Missing details stay None. We never guess them.
"""
import os
import time
import xml.etree.ElementTree as ET

import requests

from reliability import RETRACTED, combine_statuses, look_up_crossref_status, make_status

BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
RECORDS_TO_CHECK = 10
PAUSE = 0.4  # seconds. NCBI allows 3 requests per second without a key.

# How PubMed says "a notice about THIS paper was published in ..."
NOTICES_ABOUT_THIS_PAPER = {
    "RetractionIn": "retraction",
    "RetractedandRepublishedIn": "retraction",
    "PartialRetractionIn": "partial_retraction",
    "ExpressionOfConcernIn": "expression_of_concern",
    "ErratumIn": "erratum",
    "CorrectedandRepublishedIn": "correction",
}

# Publication types that mean the record IS a notice about another paper.
NOTICE_RECORD_TYPES = {
    "Retraction Notice": "retraction notice",
    "Retraction of Publication": "retraction notice",
    "Expression of Concern": "expression of concern notice",
    "Published Erratum": "correction notice",
}


class PubMedError(Exception):
    """PubMed could not give a usable answer."""


def ask_ncbi(tool_name, **data):
    """Send one request to NCBI and return the reply."""
    data.update(db="pubmed", tool="open-research-assistant")
    # Optional settings. They are read from the computer, never saved in code.
    if os.environ.get("NCBI_EMAIL"):
        data["email"] = os.environ["NCBI_EMAIL"]
    if os.environ.get("NCBI_API_KEY"):
        data["api_key"] = os.environ["NCBI_API_KEY"]

    time.sleep(PAUSE)
    # "post" keeps the email and key out of the web address and error messages.
    response = requests.post(BASE_URL + tool_name, data=data, timeout=30)
    response.raise_for_status()
    return response


def find_pmids(query):
    """Step 1: get the PMIDs of the most relevant records."""
    reply = ask_ncbi("esearch.fcgi", term=query, retmode="json",
                     retmax=RECORDS_TO_CHECK, sort="relevance").json()
    result = reply.get("esearchresult", {})
    error = reply.get("error") or result.get("ERROR")
    if error or "idlist" not in result:
        raise PubMedError(error or "the search reply was not understood")
    return result["idlist"]


def get_text(element, path):
    """Get the text at a path, including text in italics, or None."""
    found = element.find(path)
    if found is None:
        return None
    return " ".join("".join(found.itertext()).split()) or None


def get_doi(record):
    """Find the paper's own DOI (not the DOIs in its reference list)."""
    for item in record.findall("MedlineCitation/Article/ELocationID"):
        if item.get("EIdType") == "doi" and item.get("ValidYN", "Y") == "Y":
            return (item.text or "").strip() or None
    for item in record.findall("PubmedData/ArticleIdList/ArticleId"):
        if item.get("IdType") == "doi":
            return (item.text or "").strip() or None
    return None


def get_authors(article):
    """List the authors, including groups such as research networks."""
    names = []
    for author in article.findall("AuthorList/Author"):
        last = get_text(author, "LastName")
        initials = get_text(author, "Initials")
        name = f"{last} {initials}" if last and initials else last
        name = name or get_text(author, "CollectiveName")
        if name:
            names.append(name)
    return names


def get_abstract(article):
    """Join the parts of the abstract, keeping labels such as METHODS."""
    parts = []
    for part in article.findall("Abstract/AbstractText"):
        text = " ".join("".join(part.itertext()).split())
        if text:
            label = part.get("Label")
            parts.append(f"{label}: {text}" if label else text)
    return "\n".join(parts) or None


def get_date(article):
    """Get the date exactly as PubMed gives it, such as '1998 Feb 28'."""
    for path in ("Journal/JournalIssue/PubDate", "ArticleDate"):
        date = article.find(path)
        if date is not None:
            parts = [get_text(date, p)
                     for p in ("Year", "Month", "Day", "Season", "MedlineDate")]
            text = " ".join(p for p in parts if p)
            if text:
                return text
    return None


def pubmed_status(record):
    """Read the notices that PubMed lists for one paper."""
    notices = []
    path = "MedlineCitation/CommentsCorrectionsList/CommentsCorrections"
    for item in record.findall(path):
        kind = NOTICES_ABOUT_THIS_PAPER.get(item.get("RefType"))
        if kind:
            pmid = get_text(item, "PMID")
            link = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "no link"
            notices.append({
                "type": kind,
                "date": get_text(item, "RefSource") or "date not given",
                "source": "PubMed",
                "link": link,
            })

    status = make_status("PubMed", notices)
    if "Retracted Publication" in get_types(record) and status["level"] < RETRACTED:
        notices.append({"type": "retraction", "date": "date not given",
                        "source": "PubMed", "link": "no link"})
        status = make_status("PubMed", notices)
    return status


def get_types(record):
    """List PubMed's publication types, such as 'Journal Article'."""
    path = "MedlineCitation/Article/PublicationTypeList/PublicationType"
    return [t.text for t in record.findall(path)]


def read_record(record):
    """Turn one PubMed record into a simple dictionary."""
    article = record.find("MedlineCitation/Article")
    if article is None:
        raise PubMedError("a record had no article details")
    types = get_types(record)
    return {
        "pmid": get_text(record, "MedlineCitation/PMID"),
        "doi": get_doi(record),
        "title": get_text(article, "ArticleTitle"),
        "authors": get_authors(article),
        "abstract": get_abstract(article),
        "journal": get_text(article, "Journal/Title"),
        "date": get_date(article),
        "types": types,
        "notice_kind": next(
            (NOTICE_RECORD_TYPES[t] for t in types if t in NOTICE_RECORD_TYPES), None),
        "status": pubmed_status(record),
    }


def fetch_records(pmids):
    """Step 2: download the records. Also list any PMIDs we did not get."""
    reply = ask_ncbi("efetch.fcgi", id=",".join(pmids), retmode="xml")
    root = ET.fromstring(reply.content)
    if root.tag != "PubmedArticleSet":
        raise PubMedError("the download reply was not understood")
    papers = [read_record(r) for r in root.findall("PubmedArticle")]
    received = {p["pmid"] for p in papers}
    return papers, [p for p in pmids if p not in received]


def search_pubmed(query):
    """Find papers in PubMed, then double-check each one in Crossref."""
    try:
        pmids = find_pmids(query)
        if not pmids:
            return [], []
        papers, missing = fetch_records(pmids)
    except ET.ParseError as error:
        raise PubMedError("the download reply was not valid XML") from error
    for paper in papers:
        paper["status"] = combine_statuses(
            paper["status"], look_up_crossref_status(paper["doi"]))
    return papers, missing
