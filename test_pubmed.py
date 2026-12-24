"""Tests for pubmed.py and for printing PubMed results."""
import io
import os
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import requests

import main
import pubmed
import reliability as r


def make_xml(pmid="9500320", notices="", types="<PublicationType>Journal Article"
             "</PublicationType>", article=None):
    """Build a PubMed record, shortened from the real 1998 Lancet one."""
    if article is None:
        article = """
        <Journal><JournalIssue><PubDate><Year>1998</Year><Month>Feb</Month>
          <Day>28</Day></PubDate></JournalIssue>
          <Title>Lancet (London, England)</Title></Journal>
        <ArticleTitle>Ileal-lymphoid hyperplasia in <i>children</i>.</ArticleTitle>
        <Abstract><AbstractText Label="BACKGROUND">We studied 12.</AbstractText>
          <AbstractText Label="METHODS">They were referred.</AbstractText></Abstract>
        <AuthorList><Author><LastName>Wakefield</LastName><Initials>AJ</Initials>
          </Author><Author><CollectiveName>Study Group</CollectiveName></Author>
        </AuthorList>"""
    return f"""<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID>
      <Article>{article}<PublicationTypeList>{types}</PublicationTypeList></Article>
      <CommentsCorrectionsList>{notices}</CommentsCorrectionsList></MedlineCitation>
      <PubmedData><ArticleIdList><ArticleId IdType="pubmed">{pmid}</ArticleId>
        <ArticleId IdType="doi">10.1016/s0140-6736(97)11096-0</ArticleId>
      </ArticleIdList><ReferenceList><Reference><ArticleIdList>
        <ArticleId IdType="doi">10.1/cited-paper</ArticleId></ArticleIdList>
      </Reference></ReferenceList></PubmedData></PubmedArticle>"""


def make_notice(ref_type, pmid="20137807"):
    return (f'<CommentsCorrections RefType="{ref_type}"><RefSource>Lancet. 2010 Feb 6'
            f'</RefSource><PMID>{pmid}</PMID></CommentsCorrections>')


def make_type(name):
    return f"<PublicationType>{name}</PublicationType>"


def read(**options):
    return pubmed.read_record(ET.fromstring(make_xml(**options)))


def reply(content=None, json=None):
    return Mock(content=content, json=Mock(return_value=json))


def run_search(ids, *records, crossref=None):
    """Run the PubMed search with sample replies and return what it printed."""
    found = reply(json={"esearchresult": {"idlist": ids}})
    xml = f"<PubmedArticleSet>{''.join(records)}</PubmedArticleSet>".encode()
    output = io.StringIO()
    with patch("pubmed.time.sleep"), \
            patch("pubmed.requests.post", side_effect=[found, reply(xml)]), \
            patch("pubmed.look_up_crossref_status",
                  return_value=crossref or r.make_status("Crossref")), \
            redirect_stdout(output):
        main.search_pubmed_papers("test")
    return output.getvalue()


class TestReadRecord(unittest.TestCase):
    def test_all_details_are_read(self):
        paper = read()
        self.assertEqual(paper["pmid"], "9500320")
        self.assertEqual(paper["doi"], "10.1016/s0140-6736(97)11096-0")
        self.assertEqual(paper["title"], "Ileal-lymphoid hyperplasia in children.")
        self.assertEqual(paper["authors"], ["Wakefield AJ", "Study Group"])
        self.assertEqual(paper["abstract"],
                         "BACKGROUND: We studied 12.\nMETHODS: They were referred.")
        self.assertEqual(paper["journal"], "Lancet (London, England)")
        self.assertEqual(paper["date"], "1998 Feb 28")

    def test_missing_details_stay_missing(self):
        paper = read(article="<ArticleTitle></ArticleTitle>")
        for field in ("title", "abstract", "journal", "date"):
            self.assertIsNone(paper[field])
        self.assertEqual(paper["authors"], [])

    def test_doi_of_a_cited_paper_is_never_used(self):
        xml = make_xml().replace(
            '<ArticleId IdType="doi">10.1016/s0140-6736(97)11096-0</ArticleId>', "")
        self.assertIsNone(pubmed.read_record(ET.fromstring(xml))["doi"])

    def test_unusual_date_is_kept_as_written(self):
        paper = read(article="<Journal><JournalIssue><PubDate><MedlineDate>"
                     "1998 Dec-1999 Jan</MedlineDate></PubDate></JournalIssue></Journal>")
        self.assertEqual(paper["date"], "1998 Dec-1999 Jan")


class TestPubMedStatus(unittest.TestCase):
    def test_each_kind_of_notice_is_kept_apart(self):
        for ref_type, level in (("RetractionIn", r.RETRACTED),
                                ("ExpressionOfConcernIn", r.CONCERN),
                                ("ErratumIn", r.CORRECTED),
                                ("CommentIn", r.NONE)):
            with self.subTest(ref_type=ref_type):
                paper = read(notices=make_notice(ref_type))
                self.assertEqual(paper["status"]["level"], level)

    def test_retracted_publication_type_is_enough(self):
        paper = read(types=make_type("Retracted Publication"))
        self.assertEqual(paper["status"]["level"], r.RETRACTED)

    def test_a_retraction_notice_is_not_a_retracted_paper(self):
        paper = read(notices=make_notice("RetractionOf"),
                     types=make_type("Retraction Notice"))
        self.assertEqual(paper["notice_kind"], "retraction notice")
        self.assertEqual(paper["status"]["level"], r.NONE)


class TestSearch(unittest.TestCase):
    def test_normal_result(self):
        text = run_search(["9500320"], make_xml())
        self.assertIn("PUBMED ARTICLES (showing 1 of 1)", text)
        self.assertIn("PMID: 9500320", text)
        self.assertIn("DOI: https://doi.org/10.1016/s0140-6736(97)11096-0", text)
        self.assertIn("Checked: PubMed, Crossref", text)

    def test_retracted_paper_is_a_warning_and_notice_is_left_out(self):
        text = run_search(["1", "2"],
                          make_xml("1", make_notice("RetractionIn")),
                          make_xml("2", types=make_type("Retraction Notice")))
        self.assertIn("QUESTIONED (showing 1 of 1)", text)
        self.assertIn("PUBMED ARTICLES (showing 0 of 0)", text)
        self.assertIn("- retraction notice: 1", text)

    def test_failed_crossref_check_is_uncertain(self):
        failed = r.make_status("Crossref", problem="check failed")
        text = run_search(["1"], make_xml("1"), crossref=failed)
        self.assertIn("UNCERTAIN - PLEASE CHECK (showing 1 of 1)", text)
        self.assertIn("Status: UNKNOWN", text)

    def test_missing_details_are_shown_as_missing(self):
        text = run_search(["1"], make_xml("1", article=""))
        for line in ("1. Untitled", "Authors: Not listed", "Journal: Not listed",
                     "Date: Unknown", "Abstract: Not available in PubMed"):
            self.assertIn(line, text)

    def test_empty_results(self):
        self.assertIn("No papers found", run_search([]))

    def test_record_that_did_not_arrive_is_reported(self):
        text = run_search(["1", "2"], make_xml("1"))
        self.assertIn("could not be read as articles: PMID 2", text)

    def test_errors_are_reported(self):
        bad_replies = (
            {"side_effect": requests.ConnectionError("offline")},
            {"return_value": reply(json={"error": "API rate limit exceeded"})},
            {"return_value": reply(json={"esearchresult": {"ERROR": "bad search"}})},
            {"side_effect": [reply(json={"esearchresult": {"idlist": ["1"]}}),
                             reply(b"not xml")]},
        )
        for bad in bad_replies:
            output = io.StringIO()
            with self.subTest(bad=bad), patch("pubmed.time.sleep"), \
                    patch("pubmed.requests.post", **bad), redirect_stdout(output):
                main.search_pubmed_papers("test")
                self.assertIn("PubMed search error:", output.getvalue())

    def test_key_is_sent_but_not_in_the_web_address(self):
        with patch.dict(os.environ, {"NCBI_API_KEY": "secret"}), \
                patch("pubmed.time.sleep"), patch("pubmed.requests.post") as post:
            pubmed.ask_ncbi("esearch.fcgi", term="test")
        self.assertEqual(post.call_args[1]["data"]["api_key"], "secret")
        self.assertNotIn("secret", post.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
