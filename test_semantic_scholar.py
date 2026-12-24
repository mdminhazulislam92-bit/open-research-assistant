"""Tests for semantic_scholar.py and for searching all databases together."""
import io
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import requests

import main
import pubmed
import reliability as r
import semantic_scholar as s2
from test_main import make_paper
from test_pubmed import make_notice, read

# A real record (shortened). Semantic Scholar shows the retraction only in the title.
LANCET = {
    "paperId": "ad95bd0975810182981975fca1a0448daa54d43a",
    "externalIds": {"DOI": "10.1016/S0140-6736(20)31180-6", "PubMed": "32450107"},
    "url": "https://www.semanticscholar.org/paper/ad95bd09",
    "title": "RETRACTED: Hydroxychloroquine or chloroquine",
    "venue": "The Lancet", "year": 2020, "citationCount": 744,
    "publicationTypes": ["JournalArticle"],
    "journal": {"name": "Lancet (London, England)"},
    "authors": [{"authorId": "1", "name": "M. Mehra"}, {"authorId": "2", "name": "S. Desai"}],
    "abstract": "Summary Background",
}


def reply(code=200, data=None, headers=None):
    answer = Mock(status_code=code, headers=headers or {})
    answer.json.return_value = data
    if data == "not json":
        answer.json.side_effect = ValueError("bad")
    if code >= 400:
        answer.raise_for_status.side_effect = requests.HTTPError(str(code))
    return answer


class S2Test(unittest.TestCase):
    def setUp(self):
        self.sleep = patch("semantic_scholar.time.sleep").start()
        self.get = patch("semantic_scholar.requests.get").start()
        patch.dict(os.environ).start()
        os.environ.pop("SEMANTIC_SCHOLAR_API_KEY", None)
        self.addCleanup(patch.stopall)


class TestReadPaper(unittest.TestCase):
    def test_all_details(self):
        paper = s2.read_paper(LANCET)
        expected = {
            "title": "RETRACTED: Hydroxychloroquine or chloroquine",
            "authors": ["M. Mehra", "S. Desai"], "surnames": ["mehra", "desai"],
            "year": 2020, "abstract": "Summary Background",
            "doi": "10.1016/S0140-6736(20)31180-6", "pmid": "32450107",
            "journal": "Lancet (London, England)", "citations": 744,
            "s2_id": LANCET["paperId"], "s2_url": LANCET["url"], "group": "article"}
        for field, value in expected.items():
            self.assertEqual(paper[field], value)

    def test_missing_details_stay_missing(self):
        empty = dict.fromkeys(LANCET)
        for source in ({"paperId": "x"}, empty):
            paper = s2.read_paper(source)
            for field in ("title", "year", "abstract", "doi", "pmid", "journal",
                          "citations", "group"):
                self.assertIsNone(paper[field])
            self.assertEqual(paper["authors"], [])

    def test_types(self):
        for types, group in ((["JournalArticle", "Editorial"], "article"),
                             (["Conference"], "excluded"), (["News"], "uncertain"),
                             ([], None), (None, None)):
            self.assertEqual(s2.classify(types)[0], group)


class TestRequests(S2Test):
    def test_search(self):
        self.get.return_value = reply(data={"total": 1, "data": [LANCET]})
        self.assertEqual(len(s2.search_semantic_scholar("covid-19")), 1)
        self.assertEqual(self.get.call_args[1]["params"]["query"], "covid 19")

    def test_nothing_found(self):
        self.get.return_value = reply(data={"total": 0, "offset": 0})
        self.assertEqual(s2.search_semantic_scholar("zzz"), [])

    def test_waits_longer_each_time_then_works(self):
        self.get.side_effect = [reply(429), reply(500), reply(data={"data": []})]
        s2.search_semantic_scholar("x")
        self.assertEqual([c[0][0] for c in self.sleep.call_args_list],
                         [s2.PAUSE, 2, s2.PAUSE, 4, s2.PAUSE])

    def test_gives_up_politely(self):
        self.get.return_value = reply(429)
        with self.assertRaises(s2.TooBusyError):
            s2.search_semantic_scholar("x")
        self.assertEqual(self.get.call_count, 4)

    def test_obeys_the_servers_waiting_time_within_a_limit(self):
        self.assertEqual(s2.wait_time(reply(headers={"Retry-After": "9"}), 2), 9)
        self.assertEqual(s2.wait_time(reply(headers={"Retry-After": "9999"}), 2), 30)
        self.assertEqual(s2.wait_time(reply(headers={"Retry-After": "soon"}), 2), 2)

    def test_unusable_replies(self):
        for bad in (reply(400), reply(403), reply(data="not json"), reply(data=[]),
                    reply(data={"message": "?"})):
            self.get.return_value = bad
            with self.assertRaises(s2.SemanticScholarError):
                s2.search_semantic_scholar("x")

    def test_key_is_sent_only_in_the_header(self):
        os.environ["SEMANTIC_SCHOLAR_API_KEY"] = "secret"
        self.get.return_value = reply(data={"data": []})
        s2.search_semantic_scholar("x")
        self.assertEqual(self.get.call_args[1]["headers"], {"x-api-key": "secret"})
        self.assertNotIn("secret", str(self.get.call_args[0]) +
                         str(self.get.call_args[1]["params"]))

    def test_look_up_uses_doi_then_pmid_and_counts_failures(self):
        self.get.side_effect = [reply(data=LANCET), reply(404), reply(429), reply(429),
                                requests.Timeout()]
        papers = [{"doi": "10.1/a(1)", "pmid": "1"}, {"doi": None, "pmid": "2"},
                  {"doi": "10.1/c", "pmid": None}, {"doi": "10.1/d", "pmid": None}]
        found, not_there, not_checked = s2.look_up_papers(papers)
        self.assertEqual((len(found), not_there, not_checked), (1, 1, 2))
        self.assertTrue(self.get.call_args_list[0][0][0].endswith("/paper/DOI:10.1/a(1)"))
        self.assertTrue(self.get.call_args_list[1][0][0].endswith("/paper/PMID:2"))


class TestSearchAll(unittest.TestCase):
    """Run the whole search with sample replies from all three databases."""

    def run_all(self, crossref=(), medline=(), scholar=(), look_up=None):
        def answer(value):
            return ({"side_effect": value} if isinstance(value, Exception)
                    else {"return_value": value})
        medline = medline if isinstance(medline, Exception) else (list(medline), [])
        output = io.StringIO()
        with patch("main.fetch_crossref", **answer(crossref)), \
                patch("main.search_pubmed", **answer(medline)), \
                patch("main.search_semantic_scholar", **answer(scholar)), \
                patch("main.look_up_papers", return_value=look_up or ([], 0, 0)) as looked, \
                patch("merge.look_up_crossref_status",
                      return_value=r.make_status("Crossref")), \
                redirect_stdout(output):
            main.search_all("test")
        self.looked_up = looked
        return output.getvalue()

    def test_one_paper_in_three_databases(self):
        doi = "10.1016/s0140-6736(97)11096-0"
        text = self.run_all(
            [make_paper(DOI=doi, title=["Ileal-lymphoid hyperplasia in children"])],
            [read()],
            [s2.read_paper({**LANCET, "title": None, "externalIds": {"DOI": doi}}, 0)])
        self.assertIn("ARTICLES (showing 1 of 1)", text)
        self.assertIn("Found in: Crossref, PubMed, Semantic Scholar (matched by DOI)", text)
        self.assertIn("Citations: 744 (Semantic Scholar)", text)
        self.assertIn("Records read: 3. Different papers: 1. Papers with duplicates joined: 1.", text)
        self.assertIn("year - Crossref: 2024; PubMed: 1998", text)

    def test_retracted_paper_is_a_warning(self):
        text = self.run_all(medline=[read(notices=make_notice("RetractionIn"))])
        self.assertIn("WARNING - RETRACTED OR QUESTIONED (showing 1 of 1)", text)
        self.assertIn("ARTICLES (showing 0 of 0)", text)

    def test_notice_with_backwards_links_is_not_a_retracted_paper(self):
        # The Lancet lists the links of these records the wrong way round.
        links = {"updated-by": [{"DOI": "10.1/x", "type": "retraction"}],
                 "update-to": [{"DOI": "10.1/y", "type": "expression_of_concern"}]}
        notice = make_paper(title=["Expression of concern: A study"], **links)
        paper = make_paper(DOI="10.1/b", title=["WITHDRAWN: A study"], **links)
        text = self.run_all([notice, paper])
        self.assertIn("- expression_of_concern notice: 1", text)
        self.assertIn("QUESTIONED (showing 1 of 1)", text)
        self.assertIn("1. WITHDRAWN: A study", text)

    def test_retracted_book_is_still_a_warning(self):
        text = self.run_all([make_paper(type="book-chapter", **{
            "updated-by": [{"DOI": "10.1/x", "type": "retraction"}]})])
        self.assertIn("QUESTIONED (showing 1 of 1)", text)

    def test_missing_details_are_shown_as_missing(self):
        text = self.run_all(scholar=[s2.read_paper({"paperId": "x"}, 0)])
        for line in ("1. Untitled", "Authors: Not listed", "Journal: Not listed",
                     "Date: Unknown", "DOI: Not available", "PMID: Not available",
                     "Citations: Not available", "Abstract: Not available",
                     "Check: publication type not given"):
            self.assertIn(line, text)

    def test_books_and_notices_are_still_counted(self):
        text = self.run_all([make_paper(type="book-chapter")])
        self.assertIn("- book-chapter: 1", text)

    def test_missing_crossref_type_is_not_a_disagreement(self):
        paper = make_paper(DOI="10.1016/s0140-6736(97)11096-0", type=None)
        text = self.run_all([paper], [read()])
        self.assertIn("ARTICLES (showing 1 of 1)", text)
        self.assertNotIn("publication type", text)

    def test_missing_crossref_details_do_not_crash(self):
        self.run_all([{"DOI": "10.1/a"}, {"published": {"date-parts": [[]]}, "title": []},
                      make_paper(author=[{"name": "WHO Group"}, {}])])

    def test_refused_search_looks_up_known_papers(self):
        found = s2.read_paper({**LANCET, "title": None,
                               "externalIds": {"DOI": make_paper()["DOI"]}})
        text = self.run_all([make_paper()], scholar=s2.TooBusyError("busy"),
                            look_up=([found], 0, 0))
        self.assertEqual(len(self.looked_up.call_args[0][0]), 1)
        self.assertIn("search refused", text)
        self.assertIn("Found in: Crossref, Semantic Scholar (matched by DOI)", text)

    def test_one_broken_database_does_not_stop_the_others(self):
        offline = requests.ConnectionError("offline")
        text = self.run_all(offline, [read()], offline)
        self.assertIn("Crossref search error: offline", text)
        self.assertIn("Semantic Scholar: search failed, offline", text)
        self.assertIn("ARTICLES (showing 1 of 1)", text)
        text = self.run_all([make_paper()], pubmed.PubMedError("bad"), offline)
        self.assertIn("PubMed search error: bad", text)
        self.assertIn("ARTICLES (showing 1 of 1)", text)

    def test_everything_offline(self):
        offline = requests.ConnectionError("offline")
        self.assertIn("No papers found", self.run_all(offline, offline, s2.TooBusyError("busy")))
        self.looked_up.assert_not_called()


if __name__ == "__main__":
    unittest.main()
