"""Tests for upload_page.py: a real upload over a local connection."""
import http.client
import io
import json
import os
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import quote

import upload_page
from sample_pdfs import make_pdf, normal_paper, text
from test_pdf_reader import PdfTest

PDF = make_pdf(normal_paper())


class UploadTest(PdfTest):
    def setUp(self):
        super().setUp()
        self.papers = os.path.join(self.folder, "papers")
        handler = type("Handler", (upload_page.UploadHandler,), {
            "folder": self.papers, "log_message": lambda *a: None})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, headers=None):
        link = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(link.close)
        link.request(method, path, body, headers or {})
        answer = link.getresponse()
        return answer.status, answer.read()

    def upload(self, name, data=PDF):
        code, body = self.ask("POST", "/upload", data, {"X-File-Name": quote(name)})
        return code, json.loads(body)["message"]

    def saved(self):
        return sorted(os.listdir(self.papers)) if os.path.isdir(self.papers) else []

    def test_page_opens(self):
        code, body = self.ask("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"multiple", body)

    def test_several_files_keep_their_names_and_content(self):
        other = make_pdf([[text("Another paper.")]])
        self.assertEqual(self.upload("Smith & Jones (2020).pdf"), (200, "saved"))
        self.assertEqual(self.upload("ঘুম গবেষণা.pdf", other), (200, "saved"))
        self.assertEqual(self.saved(), sorted(["Smith & Jones (2020).pdf", "ঘুম গবেষণা.pdf"]))
        with open(os.path.join(self.papers, "Smith & Jones (2020).pdf"), "rb") as file:
            self.assertEqual(file.read(), PDF)

    def test_another_file_is_never_replaced(self):
        self.upload("a.pdf")
        self.assertEqual(self.upload("a.pdf"), (200, "already saved earlier"))
        self.assertEqual(self.upload("a.pdf", make_pdf([[text("New")]]))[0], 409)
        with open(os.path.join(self.papers, "a.pdf"), "rb") as file:
            self.assertEqual(file.read(), PDF)
        self.assertEqual(self.saved(), ["a.pdf"])

    def test_dangerous_names_are_refused(self):
        for name in ("../evil.pdf", "/etc/evil.pdf", "..\\evil.pdf", ".hidden.pdf",
                     "C:evil.pdf", "bad\nname.pdf", "x" * 300 + ".pdf", "main.py", ""):
            with self.subTest(name):
                self.assertEqual(self.upload(name)[0], 400)
        self.assertEqual(self.saved(), [])
        self.assertEqual(os.listdir(self.folder), [])

    def test_wrong_content_is_refused(self):
        self.assertEqual(self.upload("a.pdf", b"<html>")[0], 400)
        self.assertEqual(self.upload("a.pdf", b"")[0], 400)
        with patch("upload_page.MAX_FILE_MB", 0.0001):
            self.assertEqual(self.upload("a.pdf")[0], 413)
        self.assertEqual(self.saved(), [])

    def test_other_websites_cannot_upload(self):
        """A foreign page cannot add our header, so it is refused."""
        self.assertEqual(self.ask("POST", "/upload", PDF)[0], 400)
        self.assertEqual(self.ask("GET", "/main.py")[0], 404)
        self.assertEqual(self.saved(), [])

    def test_broken_upload_leaves_nothing_behind(self):
        half = io.BytesIO(PDF[:50])
        code, _ = upload_page.save_upload("a.pdf", half, len(PDF), self.papers)
        self.assertEqual(code, 400)
        self.assertEqual(self.saved(), [])


if __name__ == "__main__":
    unittest.main()
