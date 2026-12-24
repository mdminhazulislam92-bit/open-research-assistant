"""Tests for merge.py: finding duplicates and joining their details."""
import unittest
from unittest.mock import patch

import merge
import reliability as r
from merge import make_record, merge_records

LONG = "Effects of early exercise training on patients with heart failure"


def status(source="Crossref", *kinds):
    """A status from one database, with any notices it lists."""
    name = "PubMed" if source == "PubMed" else "Retraction Watch"
    return r.make_status(source, [
        {"type": k, "date": "2020", "source": name, "link": "no link"} for k in kinds])


def record(source, **details):
    """A normal article. Tests change only what they need."""
    base = {"title": LONG, "year": 2020, "authors": ["Smith A"],
            "surnames": ["smith"], "group": "article", "label": "journal article"}
    if source != "Semantic Scholar":
        base["status"] = status(source)
    return make_record(source, **{**base, **details})


def crossref(**details):
    return record("Crossref", **details)


def pubmed(**details):
    return record("PubMed", **details)


def scholar(**details):
    return record("Semantic Scholar", **details)


class MergeTest(unittest.TestCase):
    """Never use the internet: Crossref answers 'no notice' by default."""

    def setUp(self):
        self.look_up = patch("merge.look_up_crossref_status",
                             return_value=r.make_status("Crossref")).start()
        self.addCleanup(patch.stopall)

    def one(self, *records):
        papers = merge_records(list(records))
        self.assertEqual(len(papers), 1)
        return papers[0]

    def separate(self, *records):
        papers = merge_records(list(records))
        self.assertEqual(len(papers), len(records))
        return papers


class TestDoi(MergeTest):
    def test_exact_doi_joins_three_databases(self):
        paper = self.one(crossref(doi="10.1/ABC"),
                         pubmed(doi="10.1/abc"),
                         scholar(doi="https://doi.org/10.1/abc"))
        self.assertEqual(paper["sources"], ["Crossref", "PubMed", "Semantic Scholar"])
        self.assertEqual(paper["matched_by"], ["DOI"])
        self.assertEqual(paper["disagreements"], [])

    def test_different_dois_are_never_joined_by_title(self):
        self.separate(crossref(doi="10.1/a"), scholar(doi="10.1/b"))

    def test_same_doi_with_different_pmids_is_reported(self):
        paper = self.one(pubmed(doi="10.1/a", pmid="1"), scholar(doi="10.1/a", pmid="2"))
        self.assertEqual(paper["pmid"], "1")
        self.assertIn("PMID - PubMed: 1; Semantic Scholar: 2", paper["disagreements"])


class TestPmid(MergeTest):
    def test_exact_pmid_joins_when_a_doi_is_missing(self):
        paper = self.one(pubmed(pmid="123", title="A"), scholar(pmid=123, doi="10.1/a", title="A"))
        self.assertEqual(paper["matched_by"], ["PMID"])
        self.assertEqual(paper["doi"], "10.1/a")

    def test_same_pmid_but_different_dois_is_reported_not_joined(self):
        for paper in self.separate(pubmed(pmid="1", doi="10.1/a"),
                                   scholar(pmid="1", doi="10.1/b")):
            self.assertIn("another result has the same PMID but a different DOI",
                          paper["disagreements"])

    def test_different_pmids_are_not_joined(self):
        self.separate(pubmed(pmid="1"), scholar(pmid="2"))


class TestTitle(MergeTest):
    def test_no_doi_and_no_pmid(self):
        paper = self.one(crossref(title=LONG), scholar(title=f"<i>{LONG.upper()}</i>."))
        self.assertEqual(paper["matched_by"], ["title"])

    def test_retracted_label_does_not_hide_a_duplicate(self):
        self.one(crossref(), scholar(title=f"RETRACTED: {LONG}"))

    def test_similar_titles_are_different_papers(self):
        self.separate(crossref(title=f"{LONG}: part 1"), scholar(title=f"{LONG}: part 2"))
        self.separate(crossref(), scholar(title=LONG.replace("early", "late")))

    def test_same_title_with_other_authors_or_year(self):
        self.separate(crossref(), scholar(surnames=["jones"]))
        self.separate(crossref(), scholar(year=2010))

    def test_one_year_apart_is_accepted_but_reported(self):
        paper = self.one(crossref(year=2020), scholar(year=2021))
        self.assertIn("year - Crossref: 2020; Semantic Scholar: 2021", paper["disagreements"])

    def test_title_alone_is_not_enough(self):
        self.separate(crossref(), scholar(year=None, authors=[], surnames=[]))

    def test_short_common_title_needs_year_and_authors(self):
        self.separate(crossref(title="Heart failure"),
                      scholar(title="Heart Failure.", authors=[], surnames=[]))
        self.one(crossref(title="Heart failure"), scholar(title="Heart Failure."))

    def test_missing_titles_never_match(self):
        self.separate(crossref(title=None), scholar(title=None))

    def test_record_that_fits_two_papers_is_not_joined(self):
        for order in ((0, 1, 2), (1, 0, 2), (2, 1, 0)):
            records = [crossref(doi="10.1/a"), scholar(), crossref(doi="10.1/b")]
            papers = self.separate(*[records[i] for i in order])
            self.assertTrue(all("possible duplicate" in p["disagreements"][0] for p in papers))


class TestDetails(MergeTest):
    def test_missing_values_never_replace_real_ones(self):
        paper = self.one(
            crossref(doi="10.1/a", title=None, journal=None, authors=[], year=None),
            pubmed(doi="10.1/a", pmid="5", journal="Heart", abstract="Text", date="2020 May"),
            scholar(doi="10.1/a", citations=0, s2_id="x", abstract=None, journal=None))
        self.assertEqual(paper["title"], LONG)
        self.assertEqual(paper["journal"], "Heart")
        self.assertEqual(paper["abstract"], "Text")
        self.assertEqual(paper["authors"], ["Smith A"])
        self.assertEqual((paper["year"], paper["date"], paper["pmid"]), (2020, "2020 May", "5"))
        self.assertEqual(paper["citations"], 0)

    def test_everything_missing_stays_missing(self):
        paper = self.one(make_record("Semantic Scholar"))
        for field in ("title", "abstract", "journal", "doi", "pmid", "citations", "year"):
            self.assertIsNone(paper[field])
        self.assertEqual(paper["authors"], [])

    def test_longest_author_list_is_used(self):
        paper = self.one(crossref(doi="10.1/a", authors=["A Smith", "B Jones"]),
                         pubmed(doi="10.1/a", authors=["Smith A"]))
        self.assertEqual(paper["authors"], ["A Smith", "B Jones"])

    def test_original_records_are_kept_unchanged(self):
        first, second = crossref(doi="10.1/a", year=2019), pubmed(doi="10.1/a", year=2020)
        before = [dict(first), dict(second)]
        self.assertEqual(self.one(first, second)["records"], before)

    def test_conflicting_type_is_uncertain_and_reported(self):
        paper = self.one(crossref(doi="10.1/a"),
                         pubmed(doi="10.1/a", group="uncertain", label="Editorial"))
        self.assertEqual(paper["group"], "uncertain")
        self.assertIn("publication type - Crossref: journal article; PubMed: Editorial",
                      paper["disagreements"])

    def test_type_that_is_not_given_is_not_a_disagreement(self):
        paper = self.one(crossref(doi="10.1/a"), scholar(doi="10.1/a", group=None, label=None))
        self.assertEqual((paper["group"], paper["disagreements"]), ("article", []))

    def test_notice_is_not_a_paper_when_semantic_scholar_says_article(self):
        notice = {"group": "excluded", "label": "retraction notice"}
        paper = self.one(crossref(doi="10.1/a", **notice), scholar(doi="10.1/a"))
        self.assertEqual((paper["group"], paper["disagreements"]), ("excluded", []))
        paper = self.one(crossref(doi="10.1/a", **notice), pubmed(doi="10.1/a"))
        self.assertEqual(paper["group"], "uncertain")

    def test_very_different_titles_are_reported(self):
        paper = self.one(crossref(doi="10.1/a"), scholar(doi="10.1/a", title="Bees"))
        self.assertIn("title - ", paper["disagreements"][0])

    def test_papers_in_more_databases_come_first(self):
        papers = merge_records([crossref(doi="10.1/a", rank=0), crossref(doi="10.1/b", rank=1),
                                pubmed(doi="10.1/b", rank=3)])
        self.assertEqual([p["doi"] for p in papers], ["10.1/b", "10.1/a"])


class TestWarnings(MergeTest):
    def test_retraction_from_one_database_is_kept_and_reported(self):
        paper = self.one(crossref(doi="10.1/a"),
                         pubmed(doi="10.1/a", status=status("PubMed", "retraction")),
                         scholar(doi="10.1/a"))
        self.assertEqual(paper["status"]["level"], r.RETRACTED)
        self.assertIn("status - PubMed: RETRACTED OR WITHDRAWN; Crossref: No notice found",
                      paper["disagreements"])

    def test_every_kind_of_notice_is_kept(self):
        paper = self.one(crossref(doi="10.1/a", status=status("Crossref", "correction")),
                         pubmed(doi="10.1/a", status=status("PubMed", "expression_of_concern")))
        self.assertEqual([n["type"] for n in paper["status"]["notices"]],
                         ["correction", "expression_of_concern"])
        self.assertEqual(paper["status"]["level"], r.CONCERN)

    def test_agreement_is_not_reported_and_repeats_are_removed(self):
        both = r.combine_statuses(status("PubMed", "retraction"), status("Crossref", "retraction"))
        paper = self.one(crossref(doi="10.1/a", status=status("Crossref", "retraction")),
                         pubmed(doi="10.1/a", status=both))
        self.assertEqual(len(paper["status"]["notices"]), 2)
        self.assertEqual(paper["disagreements"], [])

    def test_title_warning_that_is_not_confirmed_is_shown(self):
        for known, level in (((), r.UNKNOWN), (("expression_of_concern",), r.CONCERN)):
            paper = self.one(crossref(doi="10.1/a", status=status("Crossref", *known)),
                             scholar(doi="10.1/a", title=f"RETRACTED: {LONG}"))
            self.assertEqual(paper["status"]["level"], level)
            self.assertIn("do not confirm it", paper["status"]["problems"][0])

    def test_paper_only_in_semantic_scholar_is_checked_in_crossref(self):
        self.look_up.return_value = status("Crossref", "retraction")
        paper = self.one(scholar(doi="10.1/A"))
        self.look_up.assert_called_once_with("10.1/a")
        self.assertEqual(paper["status"]["level"], r.RETRACTED)

    def test_paper_without_doi_is_unknown(self):
        self.look_up.side_effect = r.look_up_crossref_status
        self.assertEqual(self.one(scholar())["status"]["level"], r.UNKNOWN)

    def test_failed_check_is_replaced_by_a_good_one_but_never_ignored(self):
        failed = r.make_status("Crossref", problem="check failed (Timeout)")
        mine = pubmed(doi="10.1/a", status=r.combine_statuses(status("PubMed"), failed))
        self.assertEqual(self.one(mine)["status"]["level"], r.UNKNOWN)
        self.assertEqual(self.one(mine, crossref(doi="10.1/a"))["status"]["level"], r.NONE)


if __name__ == "__main__":
    unittest.main()
