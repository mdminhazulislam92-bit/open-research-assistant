"""Tests for paper_structure.py: title, authors, sections and identifiers."""
import re
import unittest
from unittest.mock import patch

import paper_structure as ps
from pdf_reader import read_pdf
from sample_pdfs import PAPER_TITLE, heading, make_pdf, normal_paper, text
from test_pdf_reader import PdfTest


class StructureTest(PdfTest):
    def paper(self, pages, **details):
        return ps.add_structure(read_pdf(self.save(make_pdf(pages, **details))))

    def words(self, paper, name):
        return " ".join(p["text"] for p in paper["sections"][name]["passages"])


class TestSections(StructureTest):
    def test_all_usual_parts(self):
        paper = self.paper(normal_paper())
        self.assertEqual(paper["missing"], [])
        self.assertIn("Poor sleep is common", self.words(paper, "introduction"))
        self.assertIn("two clinics", self.words(paper, "methods"))
        self.assertIn("not blinded", self.words(paper, "limitations"))

    def test_section_over_two_pages_keeps_both_page_numbers(self):
        passages = self.paper(normal_paper())["sections"]["results"]["passages"]
        self.assertEqual([p["page"] for p in passages], [2, 3])
        self.assertIn("2.1 points", passages[0]["text"])
        self.assertEqual(passages[1]["text"], "ends on page three.")

    def test_small_headings_inside_the_abstract_stay_there(self):
        page = [text(PAPER_TITLE, 18, bold=True), heading("Abstract"),
                text("Methods", bold=True), text("Short words about the methods."),
                text("Results", bold=True), text("Short words about the results.")]
        body = [heading("Introduction"), text("Start of the paper."),
                heading("Methods"), text("The real methods."),
                heading("Results"), text("The real results.")]
        paper = self.paper([page, body])
        self.assertIn("Short words about the results", self.words(paper, "abstract"))
        self.assertEqual(self.words(paper, "methods"), "The real methods.")
        self.assertEqual(self.words(paper, "results"), "The real results.")

    def test_abstract_headings_that_look_like_main_headings(self):
        paper = self.paper([
            [heading("Abstract"), heading("Methods"), text("Short methods.")],
            [heading("Methods"), text("The real methods."), heading("Results"),
             text("The real results.")]])
        self.assertIn("Short methods.", self.words(paper, "abstract"))
        self.assertEqual(self.words(paper, "methods"), "The real methods.")

    def test_conclusion_of_the_abstract_is_not_the_conclusion_of_the_paper(self):
        paper = self.paper([
            [heading("Abstract"), text("Background", bold=True), text("Why we did it."),
             text("Conclusions", bold=True), text("Short conclusion.")],
            [heading("Introduction"), text("The start."), heading("Results"), text("Numbers.")]])
        self.assertIn("Short conclusion.", self.words(paper, "abstract"))
        self.assertIn("conclusion", paper["missing"])
        self.assertIn("background", paper["missing"])

    def test_side_column_does_not_cut_the_abstract(self):
        paper = self.paper([
            [heading("Abstract"), text("Funding: This work had", 7, bold=True), text("no funding.", 7),
             text("The abstract itself is here."), text("It has two lines.")],
            [heading("Introduction"), *[text("The start of the paper.")] * 5]])
        self.assertEqual(self.words(paper, "abstract"),
                         "The abstract itself is here. It has two lines.")

    def test_main_headings_in_a_table_give_a_note(self):
        table = [x for n in ("Introduction", "Methods", "Results", "Discussion")
                 for x in (heading(n), text("Describe this item."))]
        page = [text("Normal words of the paper that go on and on.")] * 3
        self.assertIn("may come from a table",
                      " ".join(self.paper([page, table, page, page])["notes"]))
        self.assertNotIn("table", " ".join(self.paper(normal_paper())["notes"]))

    def test_the_word_abstract_in_an_appendix_is_not_an_abstract(self):
        paper = self.paper([*normal_paper()[1:], [text("ABSTRACT"), text("VILLAGER")]])
        self.assertIn("abstract", paper["missing"])

    def test_headings_in_a_font_that_does_not_say_bold(self):
        page = [text(PAPER_TITLE, 18), text("Methods", bold=True),
                *[text("We asked many people about their sleep.")] * 4,
                text("Results", bold=True), text("They slept well.")]
        with patch("pdf_reader.BOLD", re.compile("(?!)")):
            paper = self.paper([page])
        self.assertEqual(self.words(paper, "results"), "They slept well.")

    def test_missing_parts_are_reported_not_invented(self):
        paper = self.paper([[text("A short letter to the editor about sleep", 18, bold=True),
                             text("We read the results of this study with interest."),
                             text("The methods and conclusion need more detail.")]])
        self.assertEqual(paper["sections"], {})
        self.assertEqual(paper["missing"], ps.SECTION_NAMES)

    def test_missing_abstract_and_references(self):
        pages = normal_paper()
        pages[0] = pages[0][:4] + pages[0][7:]
        pages[2] = pages[2][:7]
        self.assertEqual(self.paper(pages)["missing"], ["abstract", "references"])

    def test_heading_without_text_is_not_a_section(self):
        paper = self.paper([[heading("Methods"), text("We asked people."), heading("Results")]])
        self.assertIn("results", paper["missing"])
        self.assertIn("no text after it", " ".join(paper["notes"]))

    def test_joined_headings(self):
        paper = self.paper([[heading("Results and Discussion"), text("Both parts together.")]])
        self.assertEqual(self.words(paper, "results"), self.words(paper, "discussion"))

    def test_unknown_heading_ends_the_part_before_it(self):
        paper = self.paper([[heading("Introduction"), text("The first part."),
                             heading("Model architecture"), text("Something else."),
                             heading("Results"), text("The numbers.")]])
        self.assertEqual(self.words(paper, "introduction"), "The first part.")
        self.assertEqual(paper["other_headings"], [{"text": "Model architecture", "page": 1}])

    def test_contents_list_is_not_the_paper(self):
        names = ["Introduction", "Methods", "Results", "Discussion"]
        body = [x for n in names for x in (heading(n), text(f"The real {n.lower()} text."))]
        contents = [heading("Introduction"), text("Aims and history"),
                    *[heading(n) for n in names[1:]]]
        paper = self.paper([contents, body])
        self.assertEqual(self.words(paper, "introduction"), "The real introduction text.")
        self.assertEqual(self.words(paper, "methods"), "The real methods text.")
        self.assertEqual(paper["sections"]["methods"]["passages"][0]["page"], 2)

    def test_heading_names(self):
        for words, expected in {
            "2.1 Materials and Methods": ["methods"], "A B S T R A C T": ["abstract"],
            "Conclusions and future work": ["conclusion"], "RESULTS": ["results"],
            "Conclusions and Clinical Significance": ["conclusion"],
            "Strengths and limitations of this study": ["limitations"],
            "Patients": [], "Results of the second survey in Dhaka": [],
            "Subjects and Materials": [], "The results": [],
        }.items():
            with self.subTest(words):
                self.assertEqual(ps.which_sections(ps.split_number(words)[1]), expected)


class TestDetails(StructureTest):
    def test_title_and_authors(self):
        paper = self.paper(normal_paper(), title="Untitled-3.indd")
        self.assertEqual(paper["title"]["text"], PAPER_TITLE)
        self.assertEqual(paper["title"]["page"], 1)
        self.assertEqual(paper["authors"]["names"],
                         ["Anna Smith", "Peter Jones", "Maria de Silva"])

    def test_no_title_is_reported_as_none(self):
        paper = self.paper([[text("Only normal words here, without any title at all.")]])
        self.assertIsNone(paper["title"])
        self.assertIsNone(paper["authors"])

    def test_doi_in_the_reference_list_is_not_used(self):
        ids = self.paper(normal_paper())["ids"]
        self.assertEqual(ids["doi"], [{"value": "10.1234/sleep.2020.1", "page": 1}])

    def test_pmid_and_arxiv(self):
        ids = self.paper([[text("PMID: 12345678 and arXiv:2001.01234v2 are printed here.")]])["ids"]
        self.assertEqual(ids["pmid"][0]["value"], "12345678")
        self.assertEqual(ids["arxiv"][0]["value"], "2001.01234")

    def test_doi_over_two_lines(self):
        ids = self.paper([[text("Some words here. doi:10.1371/"),
                           text("journal.pmed.1000097 and more")]])["ids"]
        self.assertEqual(ids["doi"][0]["value"], "10.1371/journal.pmed.1000097")

    def test_doi_punctuation(self):
        self.assertEqual(ps.clean_doi("10.1016/S0140-6736(20)31180-6)."),
                         "10.1016/s0140-6736(20)31180-6")

    def test_printed_retraction(self):
        pages = normal_paper()
        pages[1].insert(0, text("RETRACTED", 40, bold=True))
        self.assertEqual(self.paper(pages)["retracted_page"], 2)
        self.assertIsNone(self.paper(normal_paper())["retracted_page"])

    def test_retracted_paper_in_the_reference_list_is_not_a_warning(self):
        pages = normal_paper()
        pages[2].append(text("RETRACTED: A study by other people. 2010."))
        self.assertIsNone(self.paper(pages)["retracted_page"])

    def test_sentence_about_retractions_is_not_a_warning(self):
        paper = self.paper([[text("Retracted papers were not included in this review.")]])
        self.assertIsNone(paper["retracted_page"])


if __name__ == "__main__":
    unittest.main()
