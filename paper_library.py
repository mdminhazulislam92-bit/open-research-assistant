"""Work with several PDFs: find copies, check them online, compare them.

Every paper keeps its own details. Only the DOI or PMID is sent to Crossref,
PubMed and Semantic Scholar. The PDF and its text never leave your computer.
"""
import os
import re
from difflib import SequenceMatcher
from itertools import combinations
from urllib.parse import quote

import requests

from evidence import find_facts
from main import from_crossref, from_pubmed
from merge import (
    EMPTY_STATUS, join_statuses, merge_records, normalize_doi, normalize_title,
    simple_letters,
)
from paper_structure import SECTION_NAMES, add_structure
from pdf_reader import FAILED, TEXT, read_pdf
from pubmed import PubMedError, search_pubmed
from reliability import CONCERN, UNKNOWN, make_status
from semantic_scholar import look_up_papers

IDS_TO_TRY = 3       # a PDF can mention DOIs of other papers
SAME_TEXT = 0.8      # how much text two PDFs must share to be called copies
WORDS_IN_A_ROW = 8


# --- Reading several files ---

def list_pdfs(places):
    """Find the PDFs in these files and folders."""
    paths = []
    for place in places:
        if os.path.isdir(place):
            paths += sorted(os.path.join(place, name) for name in os.listdir(place)
                            if name.lower().endswith(".pdf"))
        else:
            paths.append(place)
    return list(dict.fromkeys(paths))


def read_papers(paths, progress=lambda text: None):
    """Read the PDFs one by one. An exact copy of a file is read only once."""
    papers = []
    for number, path in enumerate(paths, 1):
        progress(f"Reading {number} of {len(paths)}: {os.path.basename(path)}")
        paper = add_structure(read_pdf(path))
        paper.update(record=None, copy_of=None, online=[],
                     status=make_status("Crossref", problem="not checked yet"))
        papers.append(paper)
    mark_copies(papers)
    return papers


# --- Finding duplicates ---

def mark_copies(papers):
    """Mark files that are exactly the same, even if their names differ."""
    first = {}
    for paper in papers:
        if paper["sha256"] and paper["page_count"]:
            original = first.setdefault(paper["sha256"], paper)
            if original is not paper:
                paper["copy_of"] = original["filename"]


def word_groups(paper):
    """All groups of 8 words in a row, to compare two texts."""
    words = re.findall(r"\w+", simple_letters(" ".join(p["text"] for p in paper["pages"])))
    return {hash(tuple(words[i:i + WORDS_IN_A_ROW]))
            for i in range(len(words) - WORDS_IN_A_ROW + 1)}


def known_doi(paper):
    return paper["record"]["doi"] if paper["record"] else None


def find_duplicates(papers):
    """List pairs that are, or may be, the same paper. Nothing is deleted."""
    texts = {id(p): word_groups(p) for p in papers if p["copy_of"] is None}
    pairs = []
    for a, b in combinations(papers, 2):
        reason = None
        if a["sha256"] and a["sha256"] == b["sha256"] and a["page_count"]:
            reason = "exactly the same file"
        elif a["copy_of"] or b["copy_of"]:
            continue  # the original is compared already
        elif known_doi(a) and known_doi(a) == known_doi(b):
            reason = f"the same DOI, {known_doi(a)}, but the files are different"
        else:
            one, two = texts[id(a)], texts[id(b)]
            shared = len(one & two) / len(one | two) if one and two else 0
            title_a, title_b = (normalize_title((p["title"] or {}).get("text"))
                                for p in (a, b))
            if shared >= SAME_TEXT:
                reason = f"{shared:.0%} of the text is the same"
            elif title_a and title_a == title_b:
                reason = "the same title, but the text is different (please check)"
        if reason:
            pairs.append((a["filename"], b["filename"], reason))
    return pairs


# --- Checking a paper online ---

def letters(text):
    return re.sub(r"[\W_]+", "", simple_letters(text))


def title_matches(paper, title):
    """Is this title printed at the start of the PDF?

    A PDF can mention the DOI of another paper, so a DOI alone is no proof.
    """
    wanted = letters(normalize_title(title))
    if len(wanted) < 10:
        return False
    pages = [p for p in paper["pages"] if p["text"]][:2]
    if any(wanted in letters(p["text"]) for p in pages):
        return True
    ours = letters(normalize_title((paper["title"] or {}).get("text")))
    return SequenceMatcher(None, wanted, ours, autojunk=False).ratio() > 0.85


def ask_crossref(doi):
    """Get the Crossref record of a DOI, or None if Crossref does not have it."""
    response = requests.get(f"https://api.crossref.org/works/{quote(doi, safe='')}", timeout=20)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()["message"]


def find_record(paper):
    """Find the paper in the databases. Return its records and what went wrong."""
    problems = []
    for found in paper["ids"]["doi"][:IDS_TO_TRY]:
        doi = found["value"]
        try:
            record = ask_crossref(doi)
        except (requests.RequestException, KeyError, TypeError, ValueError) as error:
            problems.append(f"check of DOI {doi} failed ({type(error).__name__})")
            continue
        title = ((record or {}).get("title") or [None])[0]
        if record is None:
            problems.append(f"DOI {doi} is not in Crossref")
        elif not title_matches(paper, title):
            problems.append(f"DOI {doi} belongs to a paper with another title: '{title}'")
        else:
            return [from_crossref(record, 0)], []
    for found in paper["ids"]["pmid"][:IDS_TO_TRY]:
        try:
            records = [from_pubmed(p, 0) for p in search_pubmed(f"{found['value']}[uid]")[0]]
        except (requests.RequestException, PubMedError) as error:
            problems.append(f"check of PMID {found['value']} failed ({type(error).__name__})")
            continue
        if records and title_matches(paper, records[0]["title"]):
            return records, []
        problems.append(f"PMID {found['value']} was not found or has another title")
    return [], problems or ["not checked, no DOI or PMID was found in the PDF"]


def add_other_databases(records, notes):
    """Ask the other databases about a paper that we already identified."""
    doi = normalize_doi(records[0]["doi"])
    if doi and records[0]["source"] != "PubMed":
        try:
            found = [from_pubmed(p, 0) for p in search_pubmed(f'"{doi}"[doi]')[0]]
            found = [r for r in found if normalize_doi(r["doi"]) == doi]
            records += found
            notes.append("PubMed: " + ("found" if found else "not listed there"))
        except (requests.RequestException, PubMedError) as error:
            notes.append(f"PubMed: could not be checked ({type(error).__name__})")
    pmid = next((r["pmid"] for r in records if r["pmid"]), None)
    found, not_there, _ = look_up_papers([{"doi": doi, "pmid": pmid}])
    records += found
    notes.append("Semantic Scholar: " + (
        "found" if found else "not listed there" if not_there else "could not be checked"))


def check_online(paper):
    """Add the database record and any retraction or correction warnings."""
    paper["online"] = []
    records, problems = find_record(paper)
    if records:
        add_other_databases(records, paper["online"])
        paper["record"] = merge_records(records)[0]
        status = paper["record"]["status"]
    else:
        status = join_statuses([make_status("Crossref", problem=p) for p in problems])
    paper["status"] = add_printed_warning(paper, status)


def skip_online(paper):
    """Say clearly that nothing was checked. That is not the same as 'no notice'."""
    paper["status"] = add_printed_warning(
        paper, make_status("Crossref", problem="not checked, the online check was off"))


def add_printed_warning(paper, status):
    """A PDF may have RETRACTED printed on it. Never lose that."""
    if not paper["retracted_page"] or status["level"] > CONCERN:
        return status
    printed = {**EMPTY_STATUS, "level": UNKNOWN, "problems": [
        f"the PDF says RETRACTED or WITHDRAWN on page {paper['retracted_page']}, "
        "but no database confirmed it. Do not use this paper before you check it"]}
    joined = join_statuses([status, printed])
    return {**joined, "level": max(joined["level"], status["level"])}


def detail_conflicts(paper):
    """Compare the details inside the PDF file with the title on the page."""
    conflicts = []
    title = (paper["title"] or {}).get("text")
    saved = paper["file_info"].get("Title")
    if saved and title and letters(saved) not in letters(title) \
            and letters(title) not in letters(saved):
        conflicts.append(f"the title saved inside the file is different: '{saved[:100]}'")
    official = paper["record"] and paper["record"]["title"]
    if official and title and SequenceMatcher(
            None, letters(official), letters(title), autojunk=False).ratio() < 0.6:
        conflicts.append("the title we read from the page differs from the database")
    return conflicts


# --- Comparing papers ---

def best_title(paper):
    """The confirmed title if there is one, else the title read from the page."""
    if paper["record"]:
        return paper["record"]["title"], "confirmed by " + ", ".join(paper["record"]["sources"])
    if paper["title"]:
        return paper["title"]["text"], (
            f"read from page {paper['title']['page']}, not confirmed")
    return None, "not found"


def compare(papers):
    """Put the papers side by side. Each value belongs to one paper only."""
    rows = []
    for paper in papers:
        if paper["copy_of"] or paper["state"] == FAILED:
            continue
        rows.append({
            "filename": paper["filename"],
            "title": best_title(paper)[0],
            "state": paper["state"],
            "pages_read": sum(p["state"] == TEXT for p in paper["pages"]),
            "page_count": paper["page_count"],
            "level": paper["status"]["level"],
            "sections": {name: [p["page"] for p in paper["sections"][name]["passages"]]
                         if name in paper["sections"] else None for name in SECTION_NAMES},
            "facts": find_facts(paper),
        })
    return rows
