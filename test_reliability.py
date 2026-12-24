"""Tests for reliability.py. The sample records are shortened real ones."""
import unittest
from unittest.mock import Mock, patch

import requests

import main
import reliability as r
from test_main import make_paper, run_search


def update(kind, doi="10.1/notice", source="retraction-watch", date=(2020, 6, 4)):
    return {"DOI": doi, "type": kind, "source": source,
            "updated": {"date-parts": [list(date)]}}


# The 1998 Lancet paper: corrected in 2004, retracted in 2010.
LANCET_1998 = make_paper(**{
    "DOI": "10.1016/s0140-6736(97)11096-0",
    "title": ["RETRACTED: Ileal-lymphoid-nodular hyperplasia"],
    "updated-by": [
        update("correction", "10.1016/s0140-6736(04)15715-2", date=(2004, 3, 6)),
        update("retraction", "10.1016/s0140-6736(10)60175-4", date=(2010, 2, 6)),
    ],
})

# The 2020 Lancet paper. Its publisher also listed the links backwards, in
# "update-to", which makes the retracted paper look like a retraction notice.
LANCET_2020 = make_paper(**{
    "DOI": "10.1016/s0140-6736(20)31180-6",
    "title": ["RETRACTED: Hydroxychloroquine or chloroquine"],
    "updated-by": [
        update("expression_of_concern", "10.1016/s0140-6736(20)31290-3"),
        update("retraction", "10.1016/s0140-6736(20)31324-6"),
    ],
    "update-to": [update("retraction", "10.1016/s0140-6736(20)31324-6", "publisher")],
})


class TestCrossrefStatus(unittest.TestCase):
    def level(self, *kinds):
        paper = make_paper(**{"updated-by": [update(k) for k in kinds]})
        return r.crossref_status(paper)["level"]

    def test_each_kind_of_notice_is_kept_apart(self):
        self.assertEqual(self.level("retraction"), r.RETRACTED)
        self.assertEqual(self.level("withdrawal"), r.RETRACTED)
        self.assertEqual(self.level("expression_of_concern"), r.CONCERN)
        self.assertEqual(self.level("correction"), r.CORRECTED)
        self.assertEqual(self.level("erratum"), r.CORRECTED)

    def test_most_serious_notice_wins(self):
        self.assertEqual(self.level("correction", "retraction"), r.RETRACTED)
        self.assertEqual(self.level("erratum", "expression_of_concern"), r.CONCERN)

    def test_real_retracted_paper_keeps_every_notice(self):
        text = "\n".join(r.describe_status(r.crossref_status(LANCET_1998)))
        self.assertIn("RETRACTED OR WITHDRAWN", text)
        self.assertIn("retraction, 2010-02-06, from Retraction Watch, "
                      "https://doi.org/10.1016/s0140-6736(10)60175-4", text)
        self.assertIn("correction, 2004-03-06", text)

    def test_no_notice_is_not_called_verified(self):
        text = "\n".join(r.describe_status(r.crossref_status(make_paper())))
        self.assertIn("does not prove", text)
        self.assertNotIn("verified", text.lower())

    def test_new_version_is_not_a_warning(self):
        self.assertEqual(self.level("new_version"), r.NONE)

    def test_unfamiliar_notice_type_is_unknown(self):
        self.assertEqual(self.level("something_new"), r.UNKNOWN)
        self.assertEqual(self.level("something_new", "correction"), r.UNKNOWN)

    def test_title_alone_is_unknown_not_retracted(self):
        paper = make_paper(title=["RETRACTED: A study"])
        self.assertEqual(r.crossref_status(paper)["level"], r.UNKNOWN)

    def test_notice_stored_on_the_papers_own_record(self):
        paper = make_paper()
        paper["update-to"] = [update("retraction", paper["DOI"].upper())]
        self.assertEqual(r.crossref_status(paper)["level"], r.RETRACTED)

    def test_notice_about_another_paper_does_not_mark_this_one(self):
        paper = make_paper(**{"update-to": [update("retraction", "10.1/other")]})
        self.assertEqual(r.crossref_status(paper)["level"], r.NONE)


class TestLookUp(unittest.TestCase):
    def look_up(self, **reply):
        with patch("reliability.requests.get", **reply) as get:
            return r.look_up_crossref_status("10.1016/s0140-6736(97)11096-0"), get

    def test_found(self):
        reply = Mock(status_code=200)
        reply.json.return_value = {"message": LANCET_1998}
        status, get = self.look_up(return_value=reply)
        self.assertEqual(status["level"], r.RETRACTED)
        self.assertIn("10.1016%2Fs0140-6736%2897%2911096-0", get.call_args[0][0])

    def test_every_failure_is_unknown(self):
        broken = Mock(status_code=200)
        broken.json.return_value = {}
        for reply in ({"side_effect": requests.Timeout()},
                      {"return_value": Mock(status_code=404)},
                      {"return_value": broken}):
            status, _ = self.look_up(**reply)
            self.assertEqual(status["level"], r.UNKNOWN)
            self.assertEqual(status["checked"], [])

    def test_no_doi_is_unknown(self):
        self.assertEqual(r.look_up_crossref_status(None)["level"], r.UNKNOWN)


class TestCombine(unittest.TestCase):
    def test_one_failed_source_makes_a_clean_result_unknown(self):
        both = r.combine_statuses(r.make_status("PubMed"),
                                  r.make_status("Crossref", problem="failed"))
        self.assertEqual(both["level"], r.UNKNOWN)
        self.assertIn("Checked: PubMed", "\n".join(r.describe_status(both)))

    def test_retraction_wins_when_the_other_source_failed(self):
        both = r.combine_statuses(r.crossref_status(LANCET_1998),
                                  r.make_status("PubMed", problem="failed"))
        self.assertEqual(both["level"], r.RETRACTED)


class TestSearchShowsStatus(unittest.TestCase):
    def test_retracted_paper_listed_backwards_is_not_hidden(self):
        self.assertEqual(main.classify_paper(LANCET_2020)[0], "uncertain")
        text = run_search([LANCET_2020, make_paper()])
        self.assertIn("WARNING - RETRACTED OR QUESTIONED (showing 1 of 1)", text)
        self.assertIn("JOURNAL ARTICLES (showing 1 of 1)", text)
        self.assertIn("Left out 0", text)

    def test_concern_is_a_warning_but_correction_stays_an_article(self):
        concern = make_paper(**{"updated-by": [update("expression_of_concern")]})
        corrected = make_paper(**{"updated-by": [update("correction")]})
        text = run_search([concern, corrected])
        self.assertIn("QUESTIONED (showing 1 of 1)", text)
        self.assertIn("JOURNAL ARTICLES (showing 1 of 1)", text)
        self.assertIn("CORRECTED - read the correction", text)

    def test_unknown_status_goes_to_uncertain(self):
        text = run_search([make_paper(title=["RETRACTED: A study"])])
        self.assertIn("UNCERTAIN - PLEASE CHECK (showing 1 of 1)", text)
        self.assertIn("JOURNAL ARTICLES (showing 0 of 0)", text)


if __name__ == "__main__":
    unittest.main()
