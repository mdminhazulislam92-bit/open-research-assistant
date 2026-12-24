"""Tests for paper_library.py and read_papers.py: working with several PDFs."""
import contextlib
import io
import os
import sys
import unittest
from unittest.mock import Mock, patch

import requests

import paper_library as pl
import read_papers
import reliability as r
from evidence import find_quotes
from pdf_reader import FAILED, FULL, NEEDS_OCR
from sample_pdfs import PAPER_TITLE, heading, lock, make_pdf, normal_paper, scan, text
from test_pdf_reader import PdfTest

OTHER_TITLE = "Coffee and memory in young students of medicine"
DOI = "10.1234/sleep.2020.1"


def crossref(title=PAPER_TITLE, **details):
    return {"DOI": DOI, "title": [title], "type": "journal-article",
            "author": [{"given": "Anna", "family": "Smith"}],
            "published": {"date-parts": [[2020]]}, **details}


def reply(code=200, message=None):
    answer = Mock(status_code=code)
    answer.json.return_value = {"message": message}
    return answer


def pubmed_paper(*notices, title=PAPER_TITLE, doi=DOI):
    return {"pmid": "32000001", "doi": doi, "title": title, "authors": ["Smith A"],
            "abstract": None, "journal": "Sleep", "date": "2020", "types": ["Journal Article"],
            "notice_kind": None, "status": r.make_status("PubMed", [
                {"type": n, "date": "2021", "source": "PubMed", "link": "x"} for n in notices])}


class LibraryTest(PdfTest):
    """Never use the internet. Tests change the answers they need."""

    def setUp(self):
        super().setUp()
        self.crossref = patch("paper_library.requests.get",
                              return_value=reply(message=crossref())).start()
        self.pubmed = patch("paper_library.search_pubmed", return_value=([], [])).start()
        self.scholar = patch("paper_library.look_up_papers", return_value=([], 1, 0)).start()
        self.addCleanup(patch.stopall)

    def add(self, name, pages=None, data=None):
        return self.save(make_pdf(pages or normal_paper()) if data is None else data, name)

    def read_one(self, pages=None):
        return pl.read_papers([self.add("a.pdf", pages)])[0]


class TestSeveralPapers(LibraryTest):
    def test_each_paper_keeps_its_own_details(self):
        self.add("a.pdf")
        self.add("b.pdf", normal_paper("10.5555/coffee", OTHER_TITLE))
        a, b = pl.read_papers(pl.list_pdfs([self.folder]))
        self.assertEqual((a["filename"], b["filename"]), ("a.pdf", "b.pdf"))
        self.assertEqual((a["title"]["text"], b["title"]["text"]), (PAPER_TITLE, OTHER_TITLE))
        self.assertEqual(b["ids"]["doi"][0]["value"], "10.5555/coffee")
        self.assertEqual({q.filename for q in find_quotes(b, "clinics")}, {"b.pdf"})

    def test_bad_files_do_not_stop_the_good_ones(self):
        self.add("1.pdf", data=b"broken")
        self.add("2.pdf", data=lock(make_pdf(normal_paper()), "x"))
        self.add("3.pdf", [[scan()]])
        self.add("4.pdf")
        papers = pl.read_papers(pl.list_pdfs([self.folder]))
        self.assertEqual([p["state"] for p in papers], [FAILED, FAILED, NEEDS_OCR, FULL])

    def test_only_pdfs_are_listed(self):
        self.add("a.PDF")
        self.save(b"x", "notes.txt")
        self.assertEqual([os.path.basename(p) for p in pl.list_pdfs([self.folder])], ["a.PDF"])

    def test_comparison_keeps_papers_apart(self):
        self.add("a.pdf")
        self.add("b.pdf", [[heading("Methods"), text("We asked 45 people (n = 45).")]])
        a, b = pl.compare(pl.read_papers(pl.list_pdfs([self.folder])))
        self.assertEqual(a["sections"]["methods"], [2])
        self.assertEqual(b["sections"]["methods"], [1])
        self.assertIsNone(b["sections"]["results"])
        self.assertEqual([(f.filename, f.value) for f in b["facts"]], [("b.pdf", "n = 45")])


class TestDuplicates(LibraryTest):
    def pairs(self):
        return pl.find_duplicates(pl.read_papers(pl.list_pdfs([self.folder])))

    def test_same_file_with_another_name(self):
        self.add("a.pdf")
        self.add("copy of a.pdf")
        self.assertEqual(self.pairs(), [("a.pdf", "copy of a.pdf", "exactly the same file")])

    def test_same_text_in_a_different_file(self):
        long = [text(f"Sentence {n} has several different words about topic {n * 7}.")
                for n in range(30)]
        self.add("a.pdf", [long])
        self.add("b.pdf", [long, [text("Downloaded on Monday.")]])
        self.assertIn("of the text is the same", self.pairs()[0][2])

    def test_same_confirmed_doi(self):
        self.add("a.pdf")
        self.add("b.pdf", [[text(PAPER_TITLE, 18, bold=True), text(f"doi: {DOI}"),
                            text("This is an early version with other words.")]])
        papers = pl.read_papers(pl.list_pdfs([self.folder]))
        for paper in papers:
            pl.check_online(paper)
        self.assertIn("the same DOI", pl.find_duplicates(papers)[0][2])

    def test_same_title_only_asks_the_reader_to_check(self):
        self.add("a.pdf", [[text(PAPER_TITLE, 18, bold=True), *[text("Some first words about sleep here.")] * 3]])
        self.add("b.pdf", [[text(PAPER_TITLE, 18, bold=True), *[text("Totally other content is in this one.")] * 3]])
        self.assertIn("please check", self.pairs()[0][2])

    def test_different_papers_and_unread_files_are_not_duplicates(self):
        self.add("a.pdf")
        self.add("b.pdf", [[text(OTHER_TITLE, 18, bold=True), text("Coffee was given.")]])
        self.add("c.pdf", data=b"")
        self.add("d.pdf", data=b"")
        self.assertEqual(self.pairs(), [])
        papers = pl.read_papers(pl.list_pdfs([self.folder]))
        self.assertEqual([p["copy_of"] for p in papers], [None] * 4)


class TestOnlineCheck(LibraryTest):
    def test_confirmed_paper(self):
        self.pubmed.return_value = ([pubmed_paper()], [])
        paper = self.read_one()
        pl.check_online(paper)
        self.assertEqual(paper["record"]["doi"], DOI)
        self.assertEqual(paper["record"]["pmid"], "32000001")
        self.assertEqual(paper["status"]["level"], r.NONE)
        self.assertEqual(paper["status"]["checked"], ["Crossref", "PubMed"])

    def test_retraction_in_crossref(self):
        self.crossref.return_value = reply(message=crossref(**{"updated-by": [
            {"type": "retraction", "DOI": "10.1234/r", "source": "retraction-watch"}]}))
        paper = self.read_one()
        pl.check_online(paper)
        self.assertEqual(paper["status"]["level"], r.RETRACTED)

    def test_retraction_only_in_pubmed(self):
        self.pubmed.return_value = ([pubmed_paper("retraction")], [])
        paper = self.read_one()
        pl.check_online(paper)
        self.assertEqual(paper["status"]["level"], r.RETRACTED)

    def test_correction_is_kept(self):
        self.pubmed.return_value = ([pubmed_paper("erratum")], [])
        paper = self.read_one()
        pl.check_online(paper)
        self.assertEqual(paper["status"]["level"], r.CORRECTED)

    def test_doi_of_another_paper_is_not_accepted(self):
        self.crossref.return_value = reply(message=crossref(title=OTHER_TITLE))
        paper = self.read_one()
        pl.check_online(paper)
        self.assertIsNone(paper["record"])
        self.assertEqual(paper["status"]["level"], r.UNKNOWN)
        self.assertIn("another title", paper["status"]["problems"][0])

    def test_unknown_doi_failure_and_missing_ids_give_unknown(self):
        for answer in (reply(404), requests.ConnectionError()):
            self.crossref.side_effect = [answer]
            paper = self.read_one()
            pl.check_online(paper)
            self.assertEqual(paper["status"]["level"], r.UNKNOWN)
        paper = self.read_one([[text("A page without any identifier on it at all.")]])
        pl.check_online(paper)
        self.assertEqual(paper["status"]["level"], r.UNKNOWN)
        self.assertIn("no DOI or PMID", paper["status"]["problems"][0])

    def test_pmid_is_used_when_there_is_no_doi(self):
        self.pubmed.return_value = ([pubmed_paper("retraction")], [])
        paper = self.read_one([[text(PAPER_TITLE, 18, bold=True), text("PMID: 32000001")]])
        pl.check_online(paper)
        self.assertEqual(paper["record"]["pmid"], "32000001")
        self.assertEqual(paper["status"]["level"], r.RETRACTED)

    def test_failed_pubmed_check_is_mentioned(self):
        self.pubmed.side_effect = requests.Timeout()
        paper = self.read_one()
        pl.check_online(paper)
        self.assertIn("PubMed: could not be checked (Timeout)", paper["online"])
        self.assertNotIn("PubMed", paper["status"]["checked"])

    def test_retraction_printed_on_the_pdf_is_never_lost(self):
        pages = normal_paper()
        pages[0].insert(0, text("RETRACTED", 40, bold=True))
        for check in (pl.check_online, pl.skip_online):
            paper = self.read_one(pages)
            check(paper)
            self.assertEqual(paper["status"]["level"], r.UNKNOWN)
            self.assertIn("RETRACTED or WITHDRAWN on page 1",
                          " ".join(paper["status"]["problems"]))

    def test_offline_is_not_called_safe(self):
        paper = self.read_one()
        pl.skip_online(paper)
        self.assertEqual(paper["status"]["level"], r.UNKNOWN)
        self.crossref.assert_not_called()

    def test_only_the_doi_is_sent(self):
        paper = self.read_one()
        pl.check_online(paper)
        sent = str(self.crossref.call_args) + str(self.pubmed.call_args) + str(
            self.scholar.call_args)
        self.assertIn("10.1234", sent)
        self.assertNotIn("clinics", sent)

    def test_wrong_title_inside_the_file_is_reported(self):
        path = self.save(make_pdf(normal_paper(), title="Invoice 2019"), "a.pdf")
        paper = pl.read_papers([path])[0]
        self.assertIn("Invoice 2019", pl.detail_conflicts(paper)[0])


class TestCommand(LibraryTest):
    def run_command(self, *options):
        output = io.StringIO()
        with patch.object(sys, "argv", ["read_papers.py", self.folder, *options]), \
                contextlib.redirect_stdout(output):
            read_papers.main()
        return output.getvalue()

    def test_full_report(self):
        self.add("a.pdf")
        self.add("b.pdf", normal_paper("10.5555/coffee", OTHER_TITLE))
        self.add("c.pdf", data=lock(make_pdf(normal_paper()), "x"))
        report = self.run_command()
        self.assertIn("confirmed by Crossref", report)
        self.assertIn("locked with a password", report)
        self.assertIn("COMPARISON", report)
        self.assertIn("Extracted fact - sample size: n = 120 [a.pdf, page 2]", report)

    def test_find_shows_quotes_with_pages(self):
        self.add("a.pdf")
        report = self.run_command("--find", "two clinics", "--offline")
        self.assertIn('Direct quotation: "We included 120 adults (n = 120) from two '
                      'clinics." [a.pdf, page 2]', report)

    def test_find_warns_about_unread_pages_and_retractions(self):
        self.add("a.pdf", [*normal_paper(), [scan()]])
        self.crossref.return_value = reply(message=crossref(**{"updated-by": [
            {"type": "retraction", "DOI": "10.1234/r", "source": "publisher"}]}))
        report = self.run_command("--find", "clinics")
        self.assertIn("INCOMPLETE", report)
        self.assertIn("WARNING: RETRACTED", report)

    def test_section(self):
        self.add("a.pdf")
        self.add("b.pdf", [[text("A page that has no headings at all, only words.")]])
        report = self.run_command("--section", "results", "--offline")
        self.assertIn("[a.pdf, page 2]", report)
        self.assertIn("[a.pdf, page 3]", report)
        self.assertIn("No heading for this part was found.", report)

    def test_empty_folder(self):
        self.assertIn("No PDFs found", self.run_command())


if __name__ == "__main__":
    unittest.main()
