"""Tests for evidence.py: every quote must be on the page that it names."""
import dataclasses
import unittest

import evidence as ev
from test_paper_structure import StructureTest
from sample_pdfs import normal_paper


class EvidenceTest(StructureTest):
    def setUp(self):
        super().setUp()
        self.sample = self.paper(normal_paper())


class TestQuotes(EvidenceTest):
    def test_quote_keeps_file_page_and_section(self):
        quote = ev.find_quotes(self.sample, "two clinics")[0]
        self.assertEqual(quote.kind, ev.QUOTE)
        self.assertEqual((quote.filename, quote.page, quote.section), ("paper.pdf", 2, "methods"))
        self.assertEqual(quote.text, "We included 120 adults (n = 120) from two clinics.")
        self.assertEqual(quote.cite(), "[paper.pdf, page 2]")

    def test_invented_words_are_refused(self):
        with self.assertRaises(ev.EvidenceError):
            ev.make_quote(self.sample, 2, "Walking cures insomnia.")

    def test_right_words_with_the_wrong_page_are_refused(self):
        with self.assertRaises(ev.EvidenceError):
            ev.make_quote(self.sample, 1, "We included 120 adults")

    def test_page_that_does_not_exist_is_refused(self):
        for number in (0, 4, None):
            with self.assertRaises(ev.EvidenceError):
                ev.make_quote(self.sample, number, "We included 120 adults")

    def test_changed_number_is_refused(self):
        with self.assertRaises(ev.EvidenceError):
            ev.make_quote(self.sample, 2, "Sleep scores improved by 3.1 points")

    def test_empty_quote_is_refused(self):
        with self.assertRaises(ev.EvidenceError):
            ev.make_quote(self.sample, 1, " - ")

    def test_sentence_over_two_pages_gives_two_quotes(self):
        first = ev.find_quotes(self.sample, "starts on page two")[0]
        second = ev.find_quotes(self.sample, "ends on page three")[0]
        self.assertEqual((first.page, second.page), (2, 3))

    def test_every_sentence_is_on_its_page(self):
        found = list(ev.sentences(self.sample, skip=()))
        self.assertGreater(len(found), 10)
        for page, _, sentence in found:
            ev.make_quote(self.sample, page, sentence)  # must not fail

    def test_reference_list_is_not_evidence(self):
        self.assertEqual(ev.find_quotes(self.sample, "Brown"), [])
        self.assertNotIn("n = 999", [f.value for f in ev.find_facts(self.sample)])

    def test_common_short_forms_do_not_end_a_sentence(self):
        words = "Smith et al. Found it in Fig. 2 too. The next one."
        self.assertEqual(ev.split_sentences(words),
                         ["Smith et al. Found it in Fig. 2 too.", "The next one."])


class TestFacts(EvidenceTest):
    def test_facts_have_a_value_a_page_and_a_quote(self):
        facts = {f.name: f for f in ev.find_facts(self.sample)}
        self.assertEqual(facts["sample size"].value, "n = 120")
        self.assertEqual(facts["p-value"].value, "p = 0.003")
        self.assertEqual(facts["95% confidence interval"].value, "95% CI 1.2 to 3.0")
        for fact in facts.values():
            self.assertEqual((fact.kind, fact.page), (ev.FACT, 2))
            self.assertIn(fact.value, fact.text)

    def test_value_that_is_not_in_the_sentence_is_refused(self):
        with self.assertRaises(ev.EvidenceError):
            ev.make_fact(self.sample, 2, "sample size", "n = 500",
                         "We included 120 adults (n = 120) from two clinics.")


class TestInterpretations(EvidenceTest):
    def test_label_and_source_are_always_shown(self):
        quote = ev.find_quotes(self.sample, "2.1 points")[0]
        idea = ev.make_interpretation("Walking may improve sleep.", [quote])
        self.assertIn("AI-generated", ev.show(idea))
        self.assertIn("[paper.pdf, page 2]", ev.show(idea))
        self.assertNotIn("Direct quotation", ev.show(idea))

    def test_without_evidence_it_is_refused(self):
        quote = ev.find_quotes(self.sample, "2.1 points")[0]
        idea = ev.make_interpretation("Walking may improve sleep.", [quote])
        for support in ([], [idea]):
            with self.assertRaises(ev.EvidenceError):
                ev.make_interpretation("Walking is best.", support)

    def test_three_kinds_look_different(self):
        self.assertEqual(len({ev.QUOTE, ev.FACT, ev.INTERPRETATION}), 3)


class TestCheckingAgain(EvidenceTest):
    def test_changed_evidence_is_noticed(self):
        quote = ev.find_quotes(self.sample, "2.1 points")[0]
        self.assertTrue(ev.is_supported(quote, [self.sample]))
        for change in ({"page": 1}, {"text": "It never helped."}, {"filename": "other.pdf"},
                       {"file_id": "0"}):
            with self.subTest(change):
                wrong = dataclasses.replace(quote, **change)
                self.assertFalse(ev.is_supported(wrong, [self.sample]))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            quote.page = 1


if __name__ == "__main__":
    unittest.main()
