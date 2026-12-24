"""Read the text of a PDF, page by page.

Every line of text stays on its own page, so that a finding can always be
traced back to the PDF. Problems are reported. They are never hidden.

This uses pdfminer.six, a free library with the same licence as this project.
"""
import hashlib
import logging
import os
import re
import time
import unicodedata
from collections import Counter

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LAParams, LTChar, LTCurve, LTFigure, LTImage, LTTextBox
from pdfminer.pdfdocument import PDFDocument, PDFPasswordIncorrect
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import resolve1, stream_value
from pdfminer.utils import decode_text

# The library prints many notes about colours. We report real problems ourselves.
logging.getLogger("pdfminer").setLevel(logging.ERROR)

MAX_FILE_MB = 100  # bigger files are not opened
MAX_PAGES = 300    # later pages are not read, and the report says so
TIME_LIMIT = 600   # seconds for one file

# How much of a PDF we could read.
FULL = "TEXT READ ON EVERY PAGE"
PARTIAL = "INCOMPLETE - some of this PDF could not be read"
NEEDS_OCR = "NEEDS OCR - the pages are pictures, so there is no text to read"
FAILED = "NOT READ"

# How one page went.
TEXT, BLANK, PICTURE, UNREADABLE, NOT_READ = (
    "text", "blank", "picture of text (needs OCR)", "unreadable", "not read")

FEW_LETTERS = 25      # a page with fewer letters has no real text
STAMP_LETTERS = 300   # a scan may still have a small printed stamp on it
MOST_OF_PAGE = 0.7

BOLD = re.compile(r"bold|black|heavy|demi|medi$|cmbx|[-.]b$", re.I)
LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl",
             "ﬅ": "st", "ﬆ": "st", "\u00a0": " ", "\u00ad": "-", "\u2010": "-"}
UNKNOWN_LETTER = "\ufffd"  # shown as �
ACCENTS = {"´": "\u0301", "¨": "\u0308", "˜": "\u0303", "ˇ": "\u030c"}


class PdfProblem(Exception):
    """The PDF cannot be read. The message says why."""


# --- Cleaning text ---

def tidy(text):
    """Repair joined letters (ﬁ) and loose accents (´e). Change nothing else.

    A letter that the PDF does not explain becomes �. It is never guessed.
    """
    for old, new in LIGATURES.items():
        text = text.replace(old, new)
    text = re.sub(r"\(cid:\d+\)", UNKNOWN_LETTER, text)
    text = re.sub(r"([cCsS])¸", lambda m: m[1] + "\u0327", text)
    text = re.sub(r"(?<=\w) ?([´¨˜ˇ])([A-Za-zı])",
                  lambda m: m[2].replace("ı", "i") + ACCENTS[m[1]], text)
    return unicodedata.normalize("NFC", " ".join(text.split()))


def count_letters(text):
    return sum(c.isalnum() for c in text)


def is_garbled(text):
    """Some PDFs hide which letters they use. Then the text is nonsense."""
    bad = sum(c == UNKNOWN_LETTER or unicodedata.category(c) in ("Co", "Cn") for c in text)
    return bad > 0.2 * max(len(text), 1)


def join_lines(lines, known_words=()):
    """Join lines into one text and repair words that were cut by a hyphen.

    A new line in the result means a new paragraph or a heading.
    """
    text, last = "", None
    for line in lines:
        new_style = last and (last["bold"] != line["bold"]
                              or abs(last["size"] - line["size"]) > 0.4)
        new_block = last and last["box"] != line["box"] and re.search(r"[.!?]$", text)
        last = line
        if new_style or new_block:
            text += "\n" + line["text"]
            continue
        cut = re.search(r"(\w+)-$", text)
        rest = re.match(r"[a-z]\w*", line["text"])
        if cut and rest and cut[1][-1].isalpha():
            # Keep the hyphen if the paper also writes it that way elsewhere.
            if f"{cut[1]}-{rest[0]}".lower() not in known_words:
                text = text[:-1]
            text += line["text"]
        else:
            text += (" " if text else "") + line["text"]
    return text


# --- Reading one page ---

def read_line(line, box):
    """Keep the words of a line, and how they look on the page."""
    letters = [c for c in line if isinstance(c, LTChar) and c.get_text().strip()]
    text = tidy(line.get_text())
    if not letters or not text:
        return None
    lead = ""  # the bold words at the start, such as "Limitations."
    for char in line:
        if isinstance(char, LTChar) and char.get_text().strip():
            if not BOLD.search(char.fontname):
                break
        lead += char.get_text()
    size, font = Counter((round(c.size, 1), c.fontname) for c in letters).most_common(1)[0][0]
    return {"text": text, "size": size, "font": font, "bold": bool(BOLD.search(font)),
            "lead": tidy(lead), "x0": line.x0, "x1": line.x1, "top": line.y1,
            "bottom": line.y0, "box": box, "margin": False}


def join_numbers(lines):
    """Put a loose heading number back: '1.' and 'INTRODUCTION'."""
    result = []
    for line in lines:
        last = result[-1] if result else None
        if (last and re.fullmatch(r"(\d+(\.\d+)*|[IVX]+)\.?", last["text"])
                and abs(last["bottom"] - line["bottom"]) < 3
                and 0 <= line["x0"] - last["x1"] < 40):
            line = {**line, "text": f"{last['text']} {line['text']}", "x0": last["x0"]}
            result.pop()
        result.append(line)
    return result


def join_fragments(lines):
    """Some lines are stretched so much that their last words come loose.

    Put these words back, but never join two columns.
    """
    starts = Counter(round(line["x0"] / 3) for line in lines)
    result = []
    for piece in lines:
        home = None
        if len(piece["text"].split()) <= 3 and starts[round(piece["x0"] / 3)] < 4:
            home = next((line for line in result
                         if abs(line["bottom"] - piece["bottom"]) < 1
                         and line["size"] == piece["size"] and line["box"] != piece["box"]
                         and 0 <= piece["x0"] - line["x1"] < 14), None)
        if home:
            home.update(text=f"{home['text']} {piece['text']}", x1=piece["x1"])
        else:
            result.append(piece)
    return result


def look_inside(items):
    """List everything on a page, including things inside figures."""
    for item in items:
        yield item
        if isinstance(item, LTFigure):
            yield from look_inside(item)


def page_state(lines, layout, has_content):
    """Decide if a page has text, is blank, or is only a picture."""
    text = " ".join(line["text"] for line in lines)
    letters = count_letters(text)
    inside = list(look_inside(layout))
    area = max(layout.width * layout.height, 1)
    picture = max((i.width * i.height / area for i in inside if isinstance(i, LTImage)),
                  default=0)
    drawings = sum(isinstance(i, LTCurve) for i in inside)

    if is_garbled(text):
        return UNREADABLE, "the letters are stored in a way that cannot be read"
    if picture >= MOST_OF_PAGE:
        if letters < STAMP_LETTERS:
            return PICTURE, None
        return TEXT, ("a picture covers this page. If it is a scan, "
                      "the text behind it may contain mistakes")
    if letters >= FEW_LETTERS:
        return TEXT, None
    if picture > 0.05 or drawings > 50:
        return PICTURE, None
    if letters or has_content:
        return (TEXT, "almost no text on this page") if letters else (
            UNREADABLE, "the page has content, but no text could be read")
    return BLANK, "this page is blank"


class PageReader:
    """Turns PDF pages into lines of text."""

    def __init__(self):
        self.tools = PDFResourceManager()

    def lay_out(self, page, all_texts):
        device = PDFPageAggregator(self.tools, laparams=LAParams(all_texts=all_texts))
        PDFPageInterpreter(self.tools, device).process_page(page)
        return device.get_result()

    def read(self, page, number):
        layout = self.lay_out(page, False)
        outside = sum(len(i.get_text()) for i in layout if isinstance(i, LTTextBox))
        if outside < FEW_LETTERS and any(isinstance(i, LTChar) for i in look_inside(layout)):
            layout = self.lay_out(page, True)  # the whole page is inside a "figure"

        boxes = [i for i in look_inside(layout) if isinstance(i, LTTextBox)]
        lines = [read_line(line, n) for n, box in enumerate(boxes) for line in box]
        lines = join_fragments(join_numbers([line for line in lines if line]))
        commands = b" ".join(stream_value(s).get_data() for s in page.contents)
        has_content = bool(re.search(rb"\b(Tj|TJ|Do)\b", commands))
        state, note = page_state(lines, layout, has_content)
        height = layout.y1 or 1
        for line in lines:
            line["edge"] = line["bottom"] > 0.88 * height or line["top"] < 0.12 * height
        return {"number": number, "state": state, "note": note,
                "lines": [] if state in (PICTURE, UNREADABLE) else lines, "text": ""}


def failed_page(number, why, state=NOT_READ):
    return {"number": number, "state": state, "note": why, "lines": [], "text": ""}


# --- Reading the whole file ---

def mark_margins(pages):
    """Mark lines that repeat at the top or bottom, such as journal names."""
    def shape(line):
        return re.sub(r"\d+", "#", line["text"]).lower()

    seen = Counter(s for p in pages for s in {shape(li) for li in p["lines"] if li["edge"]})
    for page in pages:
        for line in page["lines"]:
            line["margin"] = line["edge"] and (
                seen[shape(line)] >= 3 or shape(line).strip("-–— ") in ("#", "page #"))


def get_words(pages):
    """All words with a hyphen in the paper, such as 'follow-up'."""
    return {w.lower() for p in pages for line in p["lines"]
            for w in re.findall(r"\w+-\w+", line["text"])}


def read_file_info(document):
    """Read the details saved inside the file. These are often wrong."""
    info = {}
    for part in document.info:
        for key, value in part.items():
            value = resolve1(value)
            if isinstance(value, bytes):
                info[str(key)] = tidy(decode_text(value))
    try:
        xmp = stream_value(document.catalog["Metadata"]).get_data().decode("utf-8", "ignore")
        info["xmp"] = xmp
    except Exception:  # most files have no such part, and it is not needed
        pass
    return info


def open_pdf(file, path):
    """Open the file, or explain why that is not possible."""
    size = os.path.getsize(path)
    if size == 0:
        raise PdfProblem("the file is empty")
    if size > MAX_FILE_MB * 1024 * 1024:
        raise PdfProblem(f"the file is larger than {MAX_FILE_MB} MB")
    if b"%PDF-" not in file.read(1024):
        raise PdfProblem("this is not a PDF file, or its beginning is damaged")
    try:
        document = PDFDocument(PDFParser(file))
        pages = list(PDFPage.create_pages(document))
    except PDFPasswordIncorrect:
        raise PdfProblem("the file is locked with a password. If you are allowed to, "
                         "save a copy without the password and use that") from None
    except Exception as error:  # a damaged file can fail in many ways
        raise PdfProblem(f"the file is damaged ({type(error).__name__})") from error
    if not pages:
        raise PdfProblem("the file is damaged or has no pages")
    return document, pages


def missing_parts(file, document, found):
    """Look for signs that part of the file is gone."""
    problems = []
    file.seek(0, os.SEEK_END)
    file.seek(max(file.tell() - 4096, 0))
    if b"%%EOF" not in file.read():
        problems.append("the end of the file is missing, so pages may be missing too")
    try:
        promised = resolve1(document.catalog["Pages"])["Count"]
    except Exception:
        promised = None
    if isinstance(promised, int) and promised != found:
        problems.append(f"the file says it has {promised} pages, but {found} were found")
    return problems


def describe_pages(numbers):
    """Write page numbers shortly: 1-3, 7."""
    groups = []
    for n in sorted(numbers):
        if groups and n == groups[-1][-1] + 1:
            groups[-1].append(n)
        else:
            groups.append([n])
    return ", ".join(str(g[0]) if len(g) == 1 else f"{g[0]}-{g[-1]}" for g in groups)


def judge(pages, problems):
    """Decide how complete the reading is. Any doubt means it is not full."""
    by_state = {}
    for page in pages:
        by_state.setdefault(page["state"], []).append(page["number"])
    for state in (PICTURE, UNREADABLE, NOT_READ):
        if state in by_state:
            count = len(by_state[state])
            problems.append(f"{count} of {len(pages)} pages: {state} "
                            f"(page {describe_pages(by_state[state])})")
    unclear = [p["number"] for p in pages if UNKNOWN_LETTER in p["text"]]
    if unclear:
        count = sum(p["text"].count(UNKNOWN_LETTER) for p in pages)
        problems.append(f"symbols that could not be read: {count}. They are shown as "
                        f"{UNKNOWN_LETTER} (page {describe_pages(unclear)})")
    if TEXT not in by_state:
        if PICTURE in by_state:
            return NEEDS_OCR
        if set(by_state) == {BLANK}:
            problems.append("all pages are blank")
        return FAILED
    return PARTIAL if problems else FULL


def read_pdf(path, name=None):
    """Read one PDF. This never crashes on a bad file: it reports the problem."""
    paper = {"filename": name or os.path.basename(path), "sha256": None,
             "state": FAILED, "problems": [], "notes": [], "page_count": None,
             "pages": [], "file_info": {}}
    try:
        with open(path, "rb") as file:
            paper["sha256"] = hashlib.file_digest(file, "sha256").hexdigest()
            file.seek(0)
            document, found = open_pdf(file, path)
            paper["page_count"] = len(found)
            paper["file_info"] = read_file_info(document)
            paper["problems"] = missing_parts(file, document, len(found))
            paper["pages"] = read_pages(found)
    except PdfProblem as problem:
        paper["problems"].append(str(problem))
        return paper
    except OSError as error:
        paper["problems"].append(f"the file could not be opened ({type(error).__name__})")
        return paper

    pages = paper["pages"]
    mark_margins(pages)
    words = paper["words"] = get_words(pages)
    for page in pages:
        page["text"] = join_lines([li for li in page["lines"] if not li["margin"]], words)
    paper["state"] = judge(pages, paper["problems"])
    notes = {}
    for page in pages:
        if page["note"]:
            notes.setdefault(page["note"], []).append(page["number"])
    paper["notes"] = [f"page {describe_pages(n)}: {note}" for note, n in notes.items()]
    return paper


def read_pages(found):
    """Read each page. One bad page does not stop the others."""
    reader, pages, start = PageReader(), [], time.monotonic()
    for number, page in enumerate(found, 1):
        if number > MAX_PAGES:
            pages.append(failed_page(number, f"only the first {MAX_PAGES} pages are read"))
        elif time.monotonic() - start > TIME_LIMIT:
            pages.append(failed_page(number, "reading took too long"))
        else:
            try:
                pages.append(reader.read(page, number))
            except Exception as error:  # damaged pages can fail in many ways
                pages.append(failed_page(number, f"page error ({type(error).__name__})"))
    return pages
