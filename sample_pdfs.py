"""Make small PDFs for the tests. The papers in them are invented.

A PDF is written here by hand, so the tests know exactly what is on each page.
"""
from io import BytesIO

from pypdf import PdfReader, PdfWriter

WIDTH, HEIGHT = 612, 792
BODY, HEADING, TITLE = 10, 14, 18


def text(words, size=BODY, bold=False, x=72, gap=None):
    """One line of text on a page."""
    return {"words": words, "size": size, "bold": bold, "x": x, "gap": gap or size * 1.4}


def heading(words):
    return text(words, HEADING, bold=True, gap=30)


def scan():
    """A picture that fills the page, like a scanned page."""
    return {"scan": True}


def draw(lines):
    """Turn lines into the drawing commands of a PDF page."""
    commands, y = [], HEIGHT - 110
    for line in lines:
        if "scan" in line:
            commands.append(f"q {WIDTH} 0 0 {HEIGHT} 0 0 cm /Im1 Do Q")
            continue
        if "y" in line:
            y = line["y"]
        else:
            y -= line["gap"]
        words = line["words"].replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        font = "F2" if line["bold"] else "F1"
        commands.append(f"BT /{font} {line['size']} Tf {line['x']} {y:.1f} Td ({words}) Tj ET")
    return "\n".join(commands).encode("latin-1")


def make_pdf(pages, title=None):
    """Build a PDF. 'pages' is a list with a list of lines for each page."""
    objects = [None, None,
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
               b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /BitsPerComponent 8 "
               b"/ColorSpace /DeviceGray /Length 1 >>\nstream\n\x80\nendstream",
               f"<< /Title ({title or ''}) >>".encode()]
    kids = []
    for lines in pages:
        content = draw(lines)
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}] "
            f"/Contents {len(objects)} 0 R /Resources << /Font << /F1 3 0 R /F2 4 0 R >> "
            "/XObject << /Im1 5 0 R >> >> >>".encode())
        kids.append(f"{len(objects)} 0 R")
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()

    data, places = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    data += b"".join(b"%010d 00000 n \n" % place for place in places)
    return data + (b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                   % (len(objects) + 1, start))


def lock(data, password):
    """Protect a PDF with a password."""
    writer = PdfWriter(clone_from=PdfReader(BytesIO(data)))
    writer.encrypt(password, algorithm="AES-256")
    result = BytesIO()
    writer.write(result)
    return result.getvalue()


PAPER_TITLE = "Effects of walking on sleep quality in older adults"


def normal_paper(doi="10.1234/sleep.2020.1", title=PAPER_TITLE):
    """An invented paper of three pages, with every usual part."""
    return [
        [text(title, TITLE, bold=True),
         text("Anna Smith1, Peter Jones2 and Maria de Silva1", 11),
         text("1 Department of Health, Example University", 8),
         text(f"doi: {doi}", 8),
         heading("Abstract"),
         text("Methods: We asked 120 adults to walk every day."),
         text("Results: Sleep improved in the walking group."),
         heading("1. Introduction"),
         text("Poor sleep is common in older adults. Many people want simple help."),
         heading("2. Background"),
         text("Earlier trials were small and short.")],
        [heading("3. Methods"),
         text("We included 120 adults (n = 120) from two clinics."),
         text("The follow-up lasted twelve weeks."),
         heading("4. Results"),
         text("Sleep scores improved by 2.1 points (95% CI 1.2 to 3.0, p = 0.003)."),
         text("This sentence starts on page two and")],
        [text("ends on page three."),
         heading("5. Discussion"),
         text("Walking may help older adults to sleep."),
         heading("6. Limitations"),
         text("The study was short and was not blinded."),
         heading("7. Conclusion"),
         text("Daily walking was linked to better sleep."),
         heading("References"),
         text("1. Brown A. Sleep and age (n = 999). doi:10.9999/other.paper")],
    ]
