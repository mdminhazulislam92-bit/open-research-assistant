"""Read research papers from PDF files and show what is in them.

    python read_papers.py                       read all PDFs in the folder "papers"
    python read_papers.py a.pdf b.pdf           read only these files
    python read_papers.py --find "sample size"  quote every sentence with these words
    python read_papers.py --ask "Does walking improve sleep?"  quotes that fit a question
    python read_papers.py --section methods     show one section of every paper
    python read_papers.py --offline             do not ask any database
"""
import argparse
import os

from ask import BEST_PER_PAPER, ask, can_search, key_words
from evidence import find_facts, find_quotes, show
from paper_library import (
    best_title, check_online, compare, detail_conflicts, find_duplicates, list_pdfs,
    read_papers, skip_online,
)
from paper_structure import SECTION_NAMES
from pdf_reader import FAILED, FULL, NEEDS_OCR, describe_pages
from reliability import CONCERN, HEADLINES, describe_status

FOLDER = "papers"
FACTS_TO_SHOW = 5
QUOTES_TO_SHOW = 10
START_LENGTH = 200  # how many letters of a section to show in the overview


def shorten(text, length=START_LENGTH):
    text = " ".join(text.split())
    return text if len(text) <= length else text[:length].rstrip() + "... (shortened)"


def print_ids(paper):
    """Show identifiers, and whether a database confirmed them."""
    record = paper["record"]
    if record:
        print(f"DOI: {record['doi'] or 'Not available'} (confirmed)")
        print(f"PMID: {record['pmid'] or 'Not available'}")
    else:
        for kind, label in (("doi", "DOI"), ("pmid", "PMID")):
            seen = paper["ids"][kind]
            text = "; ".join(x["value"] + (f" (page {x['page']})" if x["page"]
                                           else " (file details)") for x in seen)
            print(f"{label}: " + (f"seen in the PDF, not confirmed: {text}" if text
                                  else "Not found in the PDF"))
    for x in paper["ids"]["arxiv"]:
        print(f"arXiv: {x['value']} (page {x['page']})")


def print_sections(paper):
    print("Sections found:")
    for name in SECTION_NAMES:
        section = paper["sections"].get(name)
        if section:
            pages = describe_pages({p["page"] for p in section["passages"]})
            headings = ", ".join(dict.fromkeys(h["text"] for h in section["headings"]))
            print(f"  {name.capitalize()} (page {pages}; heading: '{headings}')")
    if not paper["sections"]:
        print("  none")
    if paper["missing"]:
        print("Not found under a heading: " + ", ".join(paper["missing"]))
    if paper["other_headings"]:
        print("Other headings: " + "; ".join(
            f"{h['text']} (page {h['page']})" for h in paper["other_headings"][:15]))


def print_paper_report(number, paper):
    """Print what we know about one PDF, and what we do not know."""
    print(f"\n{'=' * 60}\n{number}. {paper['filename']}")
    if paper["copy_of"]:
        print(f"This is an exact copy of {paper['copy_of']}. It is not shown twice.")
        return
    print(f"Reading: {paper['state']}")
    if paper["state"] == FULL:
        print("  (Text only. Pictures, and the words inside them, are not read.)")
    print(f"Pages: {paper['page_count'] or 'unknown'}")
    for problem in paper["problems"]:
        print(f"  Problem: {problem}")
    for note in paper["notes"]:
        print(f"  Note: {note}")
    if paper["state"] == FAILED:
        return
    if paper["state"] != NEEDS_OCR:
        title, origin = best_title(paper)
        print(f"Title: {title or 'Not found'} ({origin})")
        if paper["record"]:
            print(f"Authors: {', '.join(paper['record']['authors']) or 'Not listed'}")
        elif paper["authors"]:
            print(f"Authors: {', '.join(paper['authors']['names'])} "
                  f"(guessed from page {paper['authors']['page']}, may be incomplete)")
        else:
            print("Authors: Not found")
    for conflict in detail_conflicts(paper):
        print(f"  Check: {conflict}")
    print_ids(paper)
    print("\n".join(describe_status(paper["status"])))
    if paper["record"]:
        for point in paper["record"]["disagreements"]:
            print(f"Databases disagree: {point}")
    for line in paper["online"]:
        print(f"  {line}")
    if paper["state"] == NEEDS_OCR:
        return

    print_sections(paper)
    abstract = paper["sections"].get("abstract")
    if abstract:
        first = abstract["passages"][0]
        print(f"Abstract begins: \"{shorten(first['text'])}\" "
              f"[{paper['filename']}, page {first['page']}]")
    facts = find_facts(paper)
    if facts:
        print(f"Numbers found by fixed rules (showing {min(len(facts), FACTS_TO_SHOW)} "
              f"of {len(facts)}):")
        for fact in facts[:FACTS_TO_SHOW]:
            print(f"- {show(fact)}")


def print_comparison(papers):
    """Show the papers side by side."""
    rows = compare(papers)
    if len(rows) < 2:
        return
    print(f"\n{'=' * 60}\nCOMPARISON")
    for i, row in enumerate(rows, 1):
        print(f"[{i}] {row['filename']}: {shorten(row['title'] or 'Title not found', 90)}")
    print("\n" + "Page of each part".ljust(22) + "".join(f"[{i}]".ljust(8)
                                                       for i in range(1, len(rows) + 1)))
    for name in SECTION_NAMES:
        cells = [str(row["sections"][name][0]) if row["sections"][name] else "-"
                 for row in rows]
        print(name.capitalize().ljust(22) + "".join(c.ljust(8) for c in cells))
    print("Pages read".ljust(22) + "".join(
        f"{row['pages_read']}/{row['page_count'] or '?'}".ljust(8) for row in rows))
    print("('-' means that no such heading was found. The paper may still discuss it.)")
    for i, row in enumerate(rows, 1):
        sizes = list(dict.fromkeys(f"{f.value} (page {f.page})" for f in row["facts"]
                                   if f.name == "sample size"))
        print(f"[{i}] sample size: {', '.join(sizes[:6]) or 'none found by our rule'}")
        warning = " <-- WARNING" if row["level"] >= CONCERN else ""
        print(f"[{i}] status: {HEADLINES[row['level']]}{warning}")


def print_quotes(papers, words):
    """Show every sentence that contains the words, with its page."""
    print(f"\nSentences with \"{words}\" (reference lists are left out)")
    for paper in papers:
        if paper["copy_of"]:
            continue
        quotes = find_quotes(paper, words)
        print(f"\n{paper['filename']}: {len(quotes)} found")
        if paper["state"] != FULL:
            print(f"  Reading: {paper['state']}. There may be more in the unread pages.")
        if paper["status"]["level"] >= CONCERN:
            print(f"  WARNING: {HEADLINES[paper['status']['level']]}")
        for quote in quotes[:QUOTES_TO_SHOW]:
            print(f"- {show(quote)}")
        if len(quotes) > QUOTES_TO_SHOW:
            print(f"  ... and {len(quotes) - QUOTES_TO_SHOW} more")


def print_answer(papers, question):
    """Show the quotes that fit a question best, paper by paper."""
    results, unknown = ask(papers, question)
    print(f"\n{'=' * 60}\nQUESTION: {question}")
    print("Words searched for: " + ", ".join(key_words(question).values()))
    if unknown:
        print("In none of these papers: " + ", ".join(unknown)
              + ". Try another word with the same meaning.")
    print("These are quotes chosen by matching words. This is not an answer written by an AI.\n"
          "A quote can match your words and still not answer your question.")
    if not any(matches for _, matches in results):
        print("\nNo matching evidence found. "
              "This does not mean that the answer is no. Other words may work better.")
    for paper, matches in results:
        if not matches:
            continue
        print(f"\n{paper['filename']}: {shorten(best_title(paper)[0] or 'Title not found', 90)}")
        warning = "WARNING: " if paper["status"]["level"] >= CONCERN else "Status: "
        print(f"  {warning}{HEADLINES[paper['status']['level']]}")
        if paper["state"] != FULL:
            print(f"  Reading: {paper['state']}. There may be more in the unread pages.")
        for match in matches[:BEST_PER_PAPER]:
            print(f"- {show(match.quote)}")
            if match.quote.section:
                print(f"    section: {match.quote.section}")
            if match.missing:
                print(f"    does not mention: {', '.join(match.missing)}")
        if len(matches) > BEST_PER_PAPER:
            print(f"  ... and {len(matches) - BEST_PER_PAPER} weaker matches, not shown")
    empty = [paper for paper, matches in results if not matches]
    if empty:
        print("\nSearched, but no matching sentences found:")
    for paper in empty:
        print(f"- {paper['filename']}" + ("" if paper["state"] == FULL
                                          else f" (Reading: {paper['state']})"))
    for paper in papers:
        if not can_search(paper) and not paper["copy_of"]:
            print(f"\n{paper['filename']}: NOT SEARCHED. {paper['state']}")


def print_one_section(papers, name):
    """Show the full text of one section, page by page."""
    for paper in papers:
        if paper["copy_of"]:
            continue
        print(f"\n{'=' * 60}\n{name.upper()} - {paper['filename']}")
        if paper["state"] != FULL:
            print(f"Reading: {paper['state']}")
        if paper["status"]["level"] >= CONCERN:
            print(f"WARNING: {HEADLINES[paper['status']['level']]}")
        section = paper["sections"].get(name)
        if not section:
            print("No heading for this part was found.")
            continue
        for passage in section["passages"]:
            print(f"\n[{paper['filename']}, page {passage['page']}]\n{passage['text']}")


def main():
    parser = argparse.ArgumentParser(description="Read research papers from PDF files.")
    parser.add_argument("files", nargs="*", default=[FOLDER], help="PDF files or folders")
    parser.add_argument("--find", metavar="WORDS", help="quote sentences with these words")
    parser.add_argument("--ask", metavar="QUESTION", help="quote sentences that fit a question")
    parser.add_argument("--section", choices=SECTION_NAMES, help="show one section")
    parser.add_argument("--offline", action="store_true", help="do not ask any database")
    choice = parser.parse_args()
    if choice.ask is not None and not key_words(choice.ask):
        parser.error("the question needs at least one word about its subject")

    paths = list_pdfs(p for p in choice.files if p != FOLDER or os.path.isdir(p))
    if not paths:
        print(f"No PDFs found. Put them in the folder '{FOLDER}', "
              "or run: python upload_page.py")
        return
    papers = read_papers(paths, print)
    for paper in papers:
        if choice.offline or paper["copy_of"] or paper["state"] in (FAILED, NEEDS_OCR):
            skip_online(paper)
        else:
            print(f"Checking online: {paper['filename']}")
            check_online(paper)

    if choice.ask:
        print_answer(papers, choice.ask)
    elif choice.find:
        print_quotes(papers, choice.find)
    elif choice.section:
        print_one_section(papers, choice.section)
    else:
        for number, paper in enumerate(papers, 1):
            print_paper_report(number, paper)
        print_comparison(papers)
    copies = find_duplicates(papers)
    if copies:
        print("\nPOSSIBLE DUPLICATES (nothing was deleted)")
        for a, b, reason in copies:
            print(f"- {a} and {b}: {reason}")


if __name__ == "__main__":
    main()
