"""Tests for ask.py: a question must get real quotes, or an honest 'nothing found'."""
import contextlib
import io
import sys
import unittest
from unittest.mock import patch

import ask as a
import paper_library as pl
import read_papers
import reliability as r
from evidence import QUOTE, is_supported
from sample_pdfs import heading, normal_paper, scan, text
from test_paper_library import LibraryTest

COFFEE = [[text("Coffee and memory in young students of medicine", 18, bold=True),
           heading("Abstract"),
           text("Coffee improved the memory of the students in this trial."),
           text("Sleep was not measured in these young students at all."),
           heading("Methods"),
           text("We gave coffee to 40 students every morning for a week.")]]


class TestWords(unittest.TestCase):
    def test_forms_of_a_word_are_the_same(self):
        for group in ("exercise exercises exercised exercising", "improve improved improvement",
                      "extraction extracted extracting", "therapy therapies", "study studied",
                      "analysis analyses", "associated association", "stop stopped stopping"):
            self.assertEqual(len({a.simplify(w) for w in group.split()}), 1, group)

    def test_different_words_stay_different(self):
        for one, two in (("station", "state"), ("cement", "cent"), ("during", "duration"),
                         ("illness", "ill"), ("virus", "vir"), ("need", "ne")):
            self.assertNotEqual(a.simplify(one), a.simplify(two))

    def test_small_words_are_dropped(self):
        self.assertEqual(list(a.key_words("Does walking improve the patient's sleep?").values()),
                         ["walking", "improve", "patient", "sleep"])

    def test_question_without_a_subject_has_no_key_words(self):
        for question in ("", "  ?", "What is it about?"):
            self.assertEqual(a.key_words(question), {})

    def test_at_least_half_of_the_words_are_needed(self):
        self.assertEqual([a.words_needed(n) for n in (1, 2, 3, 4, 5, 6)], [1, 2, 2, 2, 3, 3])


class AskTest(LibraryTest):
    def library(self, **files):
        for name, pages in files.items():
            self.add(name + ".pdf", pages)
        papers = pl.read_papers(pl.list_pdfs([self.folder]))
        for paper in papers:
            paper["status"] = r.make_status("Crossref")
        return papers


class TestAsk(AskTest):
    def test_best_quote_has_file_page_and_section(self):
        papers = self.library(sleep=normal_paper(), coffee=COFFEE)
        results, unknown = a.ask(papers, "Does walking help older adults to sleep?")
        paper, matches = results[0]
        self.assertEqual(paper["filename"], "sleep.pdf")
        best = matches[0].quote
        self.assertEqual((best.kind, best.text, best.page, best.section),
                         (QUOTE, "Walking may help older adults to sleep.", 3, "discussion"))
        self.assertEqual((matches[0].missing, unknown), ((), []))

    def test_every_quote_is_really_on_its_page(self):
        papers = self.library(sleep=normal_paper(), coffee=COFFEE)
        results, _ = a.ask(papers, "sleep adults students")
        quotes = [m.quote for _, matches in results for m in matches]
        self.assertTrue(quotes)
        self.assertTrue(all(is_supported(q, papers) for q in quotes))

    def test_nothing_is_invented_when_nothing_fits(self):
        papers = self.library(sleep=normal_paper())
        results, unknown = a.ask(papers, "Does chocolate cure migraine?")
        self.assertEqual([matches for _, matches in results], [[]])
        self.assertEqual(unknown, ["chocolate", "cure", "migraine"])

    def test_one_shared_word_is_not_enough(self):
        results, _ = a.ask(self.library(coffee=COFFEE), "sleep apnoea")
        self.assertEqual(results[0][1], [])

    def test_missing_words_are_named(self):
        results, unknown = a.ask(self.library(sleep=normal_paper()), "older adults yoga")
        self.assertTrue(results[0][1])
        self.assertTrue(all("yoga" in m.missing for m in results[0][1]))
        self.assertEqual(unknown, ["yoga"])

    def test_title_and_reference_list_are_not_evidence(self):
        papers = self.library(sleep=normal_paper())
        for question in ("effects walking sleep quality older adults", "Brown sleep age"):
            for match in a.ask(papers, question)[0][0][1]:
                self.assertNotIn("Effects of walking", match.quote.text)
                self.assertNotIn("Brown", match.quote.text)

    def test_citation_line_with_the_title_is_not_evidence(self):
        title = "Green tea and blood pressure in adults"
        papers = self.library(tea=[[text(title, 18, bold=True), heading("Abstract"),
                                    text(f"Citation: Smith A (2020) {title}."),
                                    heading("Methods"), text("Tea and blood pressure in adults")]])
        self.assertEqual(a.ask(papers, "tea blood pressure")[0][0][1], [])

    def test_repeated_sentence_is_shown_once(self):
        line = "Green tea may lower blood pressure in adults."
        papers = self.library(tea=[[text(line), heading("Results"), text(line)]])
        self.assertEqual(len(a.ask(papers, "tea blood pressure")[0][0][1]), 1)

    def test_row_of_numbers_is_not_a_sentence(self):
        papers = self.library(tea=[[text("tea 12.5 13.1 pressure 14.2 0.7 1 2 3 9.9 8.8"),
                                    heading("Results"), text("Nothing else is on this page.")]])
        self.assertEqual(a.ask(papers, "tea pressure")[0][0][1], [])

    def test_rare_word_counts_more_than_a_common_one(self):
        page = [text(f"Trial number {i} measured pressure in adults.", gap=30) for i in range(8)]
        page += [text("Green tea was then given to all of the adults every day.", gap=30)]
        matches = a.ask(self.library(tea=[page]), "adults pressure tea")[0][0][1]
        self.assertIn("Green tea", matches[0].quote.text)

    def test_questioned_paper_comes_last(self):
        papers = self.library(a_best=normal_paper(), b_other=COFFEE)
        papers[0]["status"] = r.make_status("Crossref", [
            {"type": "retraction", "date": "2021", "source": "publisher", "link": "x"}])
        results, _ = a.ask(papers, "older adults sleep walking young students")
        self.assertEqual([p["filename"] for p, _ in results], ["b_other.pdf", "a_best.pdf"])
        self.assertTrue(all(matches for _, matches in results))

    def test_copies_and_scans_are_not_searched(self):
        papers = self.library(a=normal_paper(), b=normal_paper(), c=[[scan()]])
        self.assertEqual([p["filename"] for p, _ in a.ask(papers, "sleep")[0]], ["a.pdf"])

    def test_no_papers(self):
        self.assertEqual(a.ask([], "sleep"), ([], ["sleep"]))


class TestAskCommand(AskTest):
    def run_ask(self, question):
        output = io.StringIO()
        with patch.object(sys, "argv", ["read_papers.py", self.folder, "--offline",
                                        "--ask", question]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            read_papers.main()
        return output.getvalue()

    def test_answer_shows_source_and_says_it_is_not_ai(self):
        self.add("sleep.pdf", normal_paper())
        output = self.run_ask("Does walking help older adults to sleep?")
        self.assertIn('"Walking may help older adults to sleep." [sleep.pdf, page 3]', output)
        self.assertIn("not an answer written by an AI", output)
        self.assertIn("UNKNOWN - could not be fully checked", output)  # it was offline

    def test_nothing_found_is_said_clearly(self):
        self.add("sleep.pdf", normal_paper())
        output = self.run_ask("Does chocolate cure migraine?")
        self.assertIn("No matching evidence found", output)
        self.assertIn("does not mean that the answer is no", output)
        self.assertNotIn("Direct quotation", output)

    def test_unread_paper_is_named(self):
        self.add("scan.pdf", [[scan()]])
        self.assertIn("scan.pdf: NOT SEARCHED", self.run_ask("sleep"))

    def test_retracted_paper_has_a_warning(self):
        papers = self.library(sleep=normal_paper())
        papers[0]["status"] = r.make_status("Crossref", [
            {"type": "retraction", "date": "2021", "source": "publisher", "link": "x"}])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            read_papers.print_answer(papers, "adults sleep")
        self.assertIn("WARNING: RETRACTED", output.getvalue())

    def test_only_the_best_are_shown_and_the_rest_are_counted(self):
        self.add("tea.pdf", [[text(f"Trial {i} gave green tea to adults.", gap=30)
                              for i in range(8)]])
        output = self.run_ask("green tea")
        self.assertEqual(output.count("Direct quotation"), a.BEST_PER_PAPER)
        self.assertIn("... and 3 weaker matches, not shown", output)

    def test_question_without_a_subject_is_refused(self):
        with self.assertRaises(SystemExit):
            self.run_ask("What is it about?")


if __name__ == "__main__":
    unittest.main()
