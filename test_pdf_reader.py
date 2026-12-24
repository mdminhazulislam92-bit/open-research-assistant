"""Tests for pdf_reader.py: reading text, page numbers and broken files."""
import os
import tempfile
import unittest
from unittest.mock import patch

import pdf_reader as pr
from sample_pdfs import lock, make_pdf, normal_paper, scan, text


class PdfTest(unittest.TestCase):
    """Gives each test its own empty folder."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def save(self, data, name="paper.pdf"):
        path = os.path.join(self.folder, name)
        with open(path, "wb") as file:
            file.write(data)
        return path

    def read(self, data, name="paper.pdf"):
        return pr.read_pdf(self.save(data, name))


class TestNormalPdf(PdfTest):
    def test_reads_every_page(self):
        paper = self.read(make_pdf(normal_paper()), "Smith 2020 (final).pdf")
        self.assertEqual(paper["state"], pr.FULL)
        self.assertEqual(paper["page_count"], 3)
        self.assertEqual(paper["problems"], [])
        self.assertEqual(paper["filename"], "Smith 2020 (final).pdf")

    def test_text_stays_on_its_own_page(self):
        pages = [[text(f"This is the only sentence of page number {n}, the {word} page.")]
                 for n, word in enumerate(["first", "second", "third", "fourth"], 1)]
        paper = self.read(make_pdf(pages))
        for n, word in enumerate(["first", "second", "third", "fourth"], 1):
            self.assertEqual(paper["pages"][n - 1]["number"], n)
            self.assertEqual(paper["pages"][n - 1]["text"],
                             f"This is the only sentence of page number {n}, the {word} page.")

    def test_page_numbers_count_unread_pages(self):
        """A picture on page 1 must not turn page 2 into page 1."""
        paper = self.read(make_pdf([[scan()], [text("Real words that are on page two only.")]]))
        self.assertEqual(paper["pages"][1]["number"], 2)
        self.assertIn("page two", paper["pages"][1]["text"])

    def test_two_columns_are_not_mixed(self):
        left = [text(f"left {n} words of the first column", x=60) for n in range(12)]
        right = [text(f"right {n} words of the second column", x=320) for n in range(12)]
        right[0]["y"] = 668  # start again at the top
        words = self.read(make_pdf([left + right]))["pages"][0]["text"]
        self.assertLess(words.index("left 11"), words.index("right 0"))

    def test_repeated_page_headers_are_left_out(self):
        pages = [[{**text("Journal of Invented Sleep 2020"), "y": 760},
                  {**text(str(n)), "y": 30},
                  {**text(f"Normal sentence number {n} with enough words in it."), "y": 500}]
                 for n in range(1, 5)]
        for page in self.read(make_pdf(pages))["pages"]:
            self.assertEqual(page["text"], f"Normal sentence number {page['number']} "
                                           "with enough words in it.")

    def test_wrong_file_details_do_not_replace_the_text(self):
        paper = self.read(make_pdf(normal_paper(), title="Microsoft Word - draft7.doc"))
        self.assertEqual(paper["file_info"]["Title"], "Microsoft Word - draft7.doc")
        self.assertNotIn("draft7", paper["pages"][0]["text"])


class TestCleaning(unittest.TestCase):
    def line(self, words, **details):
        return {"text": words, "bold": False, "size": 10, "box": 0, **details}

    def test_word_cut_by_a_line_end_is_repaired(self):
        lines = [self.line("a treat-"), self.line("ment for all")]
        self.assertEqual(pr.join_lines(lines), "a treatment for all")

    def test_real_hyphen_is_kept(self):
        lines = [self.line("the follow-"), self.line("up visit")]
        self.assertEqual(pr.join_lines(lines, {"follow-up"}), "the follow-up visit")

    def test_numbers_are_never_joined(self):
        lines = [self.line("ages 10-"), self.line("20 years")]
        self.assertEqual(pr.join_lines(lines), "ages 10- 20 years")

    def test_joined_letters_and_accents(self):
        self.assertEqual(pr.tidy("eﬃcient Mouni ´e"), "efficient Mounié")

    def test_powers_are_not_changed(self):
        self.assertEqual(pr.tidy("10⁻³ and ½"), "10⁻³ and ½")

    def test_garbled_text_is_noticed(self):
        self.assertTrue(pr.is_garbled(pr.tidy("(cid:12)(cid:7)(cid:44) a")))
        self.assertFalse(pr.is_garbled("A normal sentence."))

    def test_page_lists(self):
        self.assertEqual(pr.describe_pages([1, 2, 3, 7]), "1-3, 7")


class TestBrokenFiles(PdfTest):
    def assert_failed(self, data, words):
        paper = self.read(data)
        self.assertEqual(paper["state"], pr.FAILED)
        self.assertIn(words, " ".join(paper["problems"]))
        self.assertEqual(paper["pages"], [])

    def test_empty_file(self):
        self.assert_failed(b"", "empty")

    def test_not_a_pdf(self):
        self.assert_failed(b"<html>Please sign in</html>", "not a PDF")

    def test_corrupted_file(self):
        self.assert_failed(b"%PDF-1.4\n" + b"\x00\xff garbage " * 50, "damaged")

    def test_password(self):
        self.assert_failed(lock(make_pdf(normal_paper()), "secret"), "password")

    def test_too_large_file(self):
        with patch("pdf_reader.MAX_FILE_MB", 0.0001):
            self.assert_failed(make_pdf(normal_paper()), "larger than")

    def test_missing_file(self):
        paper = pr.read_pdf(os.path.join(self.folder, "nothing.pdf"))
        self.assertEqual(paper["state"], pr.FAILED)
        self.assertIn("could not be opened", paper["problems"][0])

    def test_cut_off_file_is_never_called_complete(self):
        data = make_pdf(normal_paper())
        for share in (0.5, 0.7, 0.9, 0.98):
            with self.subTest(share=share):
                paper = self.read(data[:int(len(data) * share)])
                self.assertIn(paper["state"], (pr.PARTIAL, pr.FAILED))
                self.assertTrue(paper["problems"])

    def test_missing_end_mark_is_reported(self):
        paper = self.read(make_pdf(normal_paper()).replace(b"%%EOF", b""))
        self.assertEqual(paper["state"], pr.PARTIAL)
        self.assertIn("the end of the file is missing", paper["problems"][0])

    def test_missing_page_is_reported(self):
        data = make_pdf(normal_paper()).replace(b"/Count 3", b"/Count 9")
        paper = self.read(data)
        self.assertEqual(paper["state"], pr.PARTIAL)
        self.assertIn("9 pages, but 3", paper["problems"][0])


class TestIncompleteReading(PdfTest):
    def test_scanned_pdf_needs_ocr(self):
        paper = self.read(make_pdf([[scan()], [scan()]]))
        self.assertEqual(paper["state"], pr.NEEDS_OCR)
        self.assertEqual(paper["pages"][0]["text"], "")
        self.assertIn("page 1-2", paper["problems"][0])

    def test_symbols_that_cannot_be_read_are_shown_and_counted(self):
        paper = self.read(make_pdf([[text("The width was 0.4 (cid:7) in every one of the tests.")]]))
        self.assertEqual(paper["state"], pr.PARTIAL)
        self.assertIn("0.4 \ufffd in every", paper["pages"][0]["text"])
        self.assertIn("symbols that could not be read: 1.", paper["problems"][0])

    def test_scan_with_a_small_stamp_still_needs_ocr(self):
        page = [scan(), text("Downloaded from example.org on 1 May 2020 by a library")]
        self.assertEqual(self.read(make_pdf([page]))["state"], pr.NEEDS_OCR)

    def test_one_scanned_page_makes_it_incomplete(self):
        paper = self.read(make_pdf([*normal_paper(), [scan()]]))
        self.assertEqual(paper["state"], pr.PARTIAL)
        self.assertIn("1 of 4 pages", paper["problems"][0])
        self.assertIn("page 4", paper["problems"][0])

    def test_old_ocr_text_gets_a_note(self):
        page = [scan()] + [text("Many words of hidden text behind the picture.")] * 12
        paper = self.read(make_pdf([page]))
        self.assertIn("If it is a scan", paper["notes"][0])

    def test_blank_pages_only(self):
        paper = self.read(make_pdf([[], []]))
        self.assertEqual(paper["state"], pr.FAILED)
        self.assertIn("all pages are blank", paper["problems"])

    def test_one_blank_page_is_mentioned(self):
        paper = self.read(make_pdf([*normal_paper(), []]))
        self.assertEqual(paper["state"], pr.FULL)
        self.assertIn("page 4: this page is blank", paper["notes"])

    def test_very_long_pdf_is_read_in_part_and_says_so(self):
        with patch("pdf_reader.MAX_PAGES", 2):
            paper = self.read(make_pdf(normal_paper()))
        self.assertEqual(paper["state"], pr.PARTIAL)
        self.assertEqual(paper["page_count"], 3)
        self.assertIn("only the first 2 pages are read", " ".join(paper["notes"]))

    def test_slow_pdf_stops_and_says_so(self):
        with patch("pdf_reader.TIME_LIMIT", -1):
            paper = self.read(make_pdf(normal_paper()))
        self.assertEqual(paper["state"], pr.FAILED)
        self.assertIn("not read", paper["problems"][0])

    def test_one_failing_page_does_not_stop_the_others(self):
        real = pr.PageReader.read

        def fail_on_two(reader, page, number):
            if number == 2:
                raise KeyError("broken")
            return real(reader, page, number)

        with patch.object(pr.PageReader, "read", fail_on_two):
            paper = self.read(make_pdf(normal_paper()))
        self.assertEqual(paper["state"], pr.PARTIAL)
        self.assertIn("page 2", paper["problems"][0])
        self.assertIn("ends on page three", paper["pages"][2]["text"])


if __name__ == "__main__":
    unittest.main()
