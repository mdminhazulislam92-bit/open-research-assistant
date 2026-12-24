"""Tests for main.py. Run them with: python -m unittest -v

They use sample records instead of the internet, so they are fast
and give the same result every time.
"""
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import requests

import main


def make_paper(**changes):
    """Build a normal journal article, then apply any changes."""
    paper = {
        "DOI": "10.1016/j.jchf.2024.03.008",
        "type": "journal-article",
        "title": ["Pre-Heart Failure, Heart Stress, and Subclinical Heart Failure"],
        "container-title": ["JACC: Heart Failure"],
        "author": [{"family": "Bayes-Genis"}, {"family": "Bozkurt"}],
        "published": {"date-parts": [[2024, 6]]},
    }
    paper.update(changes)
    return paper


def make_notice(update_type="correction", **changes):
    """Build a notice about a different paper."""
    return make_paper(**{
        "DOI": "10.1002/ejhf.3776",
        "title": ["Correction to 'What's New in Heart Failure?'"],
        "update-to": [{"DOI": "10.1002/ejhf.3342", "type": update_type}],
        **changes,
    })


def run_search(items):
    """Run search_papers with sample records and return what it printed."""
    response = Mock()
    response.json.return_value = {"message": {"items": items}}
    output = io.StringIO()
    with patch("main.requests.get", return_value=response):
        with redirect_stdout(output):
            main.search_papers("heart failure")
    return output.getvalue()


class TestClassifyPaper(unittest.TestCase):
    def group(self, paper):
        return main.classify_paper(paper)[0]

    def test_journal_article_is_kept(self):
        self.assertEqual(self.group(make_paper()), "article")

    def test_non_journal_types_are_excluded(self):
        for kind in ("book-chapter", "posted-content", "proceedings-article"):
            with self.subTest(kind=kind):
                self.assertEqual(self.group(make_paper(type=kind)), "excluded")

    def test_notices_are_excluded(self):
        for kind in ("correction", "erratum", "retraction"):
            with self.subTest(kind=kind):
                self.assertEqual(self.group(make_notice(kind)), "excluded")

    def test_new_version_of_an_article_is_kept(self):
        paper = make_paper(**{"update-to": [{"DOI": "10.1/old", "type": "new_version"}]})
        self.assertEqual(self.group(paper), "article")

    def test_article_with_notice_about_itself_is_uncertain(self):
        paper = make_paper(**{"update-to": [
            {"DOI": "10.1016/J.JCHF.2024.03.008", "type": "correction"}]})
        self.assertEqual(self.group(paper), "uncertain")

    def test_missing_or_unknown_type_is_uncertain(self):
        no_type = make_paper()
        del no_type["type"]
        for paper in (no_type, make_paper(type="other"), make_paper(type="brand-new")):
            self.assertEqual(self.group(paper), "uncertain")

    def test_notice_title_without_proof_is_uncertain(self):
        paper = make_paper(title=["Erratum: Heart failure in women"])
        self.assertEqual(self.group(paper), "uncertain")

    def test_real_article_about_correcting_something_is_kept(self):
        paper = make_paper(title=["Correction of anaemia in heart failure"])
        self.assertEqual(self.group(paper), "article")

    def test_title_that_is_only_the_journal_name_is_uncertain(self):
        # Crossref sometimes uses a special space (\u00a0) in titles.
        paper = make_paper(title=["JACC: Heart\u00a0Failure"])
        self.assertEqual(self.group(paper), "uncertain")


class TestSearchPapers(unittest.TestCase):
    def test_normal_results(self):
        text = run_search([make_notice(), make_paper(type="book-chapter"), make_paper()])
        self.assertIn("1. Pre-Heart Failure", text)
        self.assertIn("Authors: Bayes-Genis, Bozkurt", text)
        self.assertIn("Journal: JACC: Heart Failure", text)
        self.assertIn("Year: 2024", text)
        self.assertIn("Link: https://doi.org/10.1016/j.jchf.2024.03.008", text)
        self.assertNotIn("Correction to", text)
        self.assertIn("Left out 2:", text)
        self.assertIn("- book-chapter: 1", text)
        self.assertIn("- correction notice: 1", text)

    def test_articles_come_before_uncertain_records(self):
        text = run_search([make_paper(type="other", title=["Mystery"]), make_paper()])
        self.assertLess(text.index("Pre-Heart Failure"), text.index("Mystery"))
        self.assertIn("Check: publication type is 'other'", text)

    def test_empty_results(self):
        self.assertIn("No papers found", run_search([]))

    def test_only_excluded_results(self):
        text = run_search([make_paper(type="book")])
        self.assertIn("None found", text)
        self.assertIn("- book: 1", text)

    def test_missing_title_is_shown_as_uncertain(self):
        no_title = make_paper()
        del no_title["title"]
        for paper in (no_title, make_paper(title=[])):
            text = run_search([paper])
            self.assertIn("1. Untitled", text)
            self.assertIn("Check: title is missing", text)

    def test_missing_authors(self):
        no_authors = make_paper()
        del no_authors["author"]
        self.assertIn("Authors: Not listed", run_search([no_authors]))

    def test_group_author(self):
        text = run_search([make_paper(author=[{"name": "WHO Group"}])])
        self.assertIn("Authors: WHO Group", text)

    def test_missing_doi_journal_and_year(self):
        paper = make_paper()
        for field in ("DOI", "container-title", "published"):
            del paper[field]
        text = run_search([paper])
        self.assertIn("Link: Not available", text)
        self.assertIn("Journal: Not listed", text)
        self.assertIn("Year: Unknown", text)

    def test_long_lists_say_how_many_were_found(self):
        text = run_search([make_paper()] * 7 + [make_paper(type="other")] * 6)
        self.assertIn("showing 5 of 7", text)
        self.assertIn("showing 5 of 6", text)

    def test_network_error_is_reported(self):
        output = io.StringIO()
        with patch("main.requests.get", side_effect=requests.ConnectionError("offline")):
            with redirect_stdout(output):
                main.search_papers("heart failure")
        self.assertIn("Search error: offline", output.getvalue())


if __name__ == "__main__":
    unittest.main()
