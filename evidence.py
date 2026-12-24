"""Keep every finding tied to the page of the PDF that it came from.

There are three kinds of evidence, and they are never mixed up:

- QUOTE: the exact words of the paper.
- FACT: a value, such as "n = 120", found by a fixed rule inside a quote.
- INTERPRETATION: an explanation written by an AI. It must name its quotes.

A quote or fact can only be made if its words really are on that page.
"""
import re
from dataclasses import dataclass

QUOTE = "Direct quotation"
FACT = "Extracted fact"
INTERPRETATION = "AI-generated interpretation (not the paper's own words)"

ENDINGS_THAT_ARE_NOT = r"(?<!\bal\.)(?<!\bvs\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bcf\.)" \
    r"(?<!\bFig\.)(?<!\bFigs\.)(?<!\bEq\.)(?<!\bRef\.)(?<!\bNo\.)(?<!\bDr\.)(?<!\bca\.)" \
    r"(?<!\b[A-Z]\.)"
SENTENCE_END = re.compile(r"\n+|(?<=[.!?])" + ENDINGS_THAT_ARE_NOT + r"\s+(?=[A-Z0-9(\[“\"'])")

NUMBER = r"[-−–]?\d+(?:[.·]\d+)?"
# In the PDFs of some journals, "=" is stored as "¼". We show what the PDF says.
FACT_RULES = {
    "sample size": re.compile(r"\b[nN]\s*[=¼]\s*\d+(?:[,\s]\d{3})*\b"),
    "p-value": re.compile(r"\b[pP]\s*(?:-?\s?value\s*)?(?:[=¼<>≤≥]|of)\s*0?[.·]\d+"),
    "95% confidence interval": re.compile(
        rf"95\s?%\s*(?:CI|confidence interval)s?\s*[:=,]?\s*[\[(]?\s*{NUMBER}\s*"
        rf"(?:to|,|;|-|–|−)\s*{NUMBER}"),
}


class EvidenceError(ValueError):
    """The words are not on that page, so this cannot be used as evidence."""


@dataclass(frozen=True)  # frozen: it cannot be changed after it was checked
class Evidence:
    kind: str
    text: str
    filename: str = None
    page: int = None
    file_id: str = None   # fingerprint of the PDF, in case two files share a name
    section: str = None
    name: str = None      # for a fact: what the value is, such as "sample size"
    value: str = None
    support: tuple = ()   # for an interpretation: the quotes and facts behind it

    def cite(self):
        """The source, such as [smith.pdf, page 3]."""
        if self.support:
            return " ".join(dict.fromkeys(e.cite() for e in self.support))
        return f"[{self.filename}, page {self.page}]"


def squash(text):
    """Ignore spaces and hyphens, which change when a line ends."""
    return re.sub(r"[\s\-\u00ad\u2010]+", "", text or "")


def find_page(paper, number):
    page = next((p for p in paper["pages"] if p["number"] == number), None)
    if page is None:
        raise EvidenceError(f"{paper['filename']} has no page {number}")
    return page


def make_quote(paper, number, text, section=None):
    """Make a quote, after checking that these words are on this page."""
    words = squash(text)
    if not words or words not in squash(find_page(paper, number)["text"]):
        raise EvidenceError(f"these words are not on page {number} of {paper['filename']}")
    return Evidence(QUOTE, " ".join(text.split()), paper["filename"], number,
                    paper["sha256"], section)


def make_fact(paper, number, name, value, sentence, section=None):
    """Make a fact. The value must be inside a sentence that is on the page."""
    quote = make_quote(paper, number, sentence, section)
    if not squash(value) or squash(value) not in squash(sentence):
        raise EvidenceError(f"'{value}' is not in the sentence")
    return Evidence(FACT, quote.text, quote.filename, number, quote.file_id, section,
                    name, " ".join(value.split()))


def make_interpretation(text, support):
    """Label an AI's explanation. It is refused without quotes or facts."""
    support = tuple(support)
    if not text.strip():
        raise EvidenceError("the interpretation is empty")
    if not support or any(e.kind not in (QUOTE, FACT) for e in support):
        raise EvidenceError("an interpretation needs quotes or facts from a paper")
    return Evidence(INTERPRETATION, text.strip(), support=support)


def is_supported(evidence, papers):
    """Check evidence again, against the pages of the papers."""
    if evidence.kind == INTERPRETATION:
        return bool(evidence.support) and all(is_supported(e, papers) for e in evidence.support)
    for paper in papers:
        if paper["sha256"] == evidence.file_id and paper["filename"] == evidence.filename:
            try:
                make_quote(paper, evidence.page, evidence.text)
            except EvidenceError:
                return False
            return evidence.kind == QUOTE or squash(evidence.value) in squash(evidence.text)
    return False


def show(evidence):
    """Turn evidence into text that always says what it is and where it is from."""
    if evidence.kind == FACT:
        return (f"{FACT} - {evidence.name}: {evidence.value} {evidence.cite()}\n"
                f"    from: \"{evidence.text}\"")
    if evidence.kind == QUOTE:
        return f"{QUOTE}: \"{evidence.text}\" {evidence.cite()}"
    return f"{INTERPRETATION}: {evidence.text} Based on: {evidence.cite()}"


# --- Finding evidence ---

def split_sentences(text):
    return [s.strip() for s in SENTENCE_END.split(text) if s.strip()]


def sentences(paper, skip=("references",)):
    """Go through a paper, sentence by sentence: page, section, sentence.

    A sentence that continues on the next page is given as two parts, so that
    each part has the right page number.
    """
    places = {}
    for name, section in paper.get("sections", {}).items():
        for passage in section["passages"]:
            for s in split_sentences(passage["text"]):
                places.setdefault((passage["page"], squash(s)), name)
    for page in paper["pages"]:
        for s in split_sentences(page["text"]):
            section = places.get((page["number"], squash(s)))
            if section not in skip:
                yield page["number"], section, s


def find_quotes(paper, words):
    """Find the sentences that contain these words."""
    pattern = re.compile(r"\b" + r"\s+".join(map(re.escape, words.split())), re.I)
    return [make_quote(paper, number, s, section)
            for number, section, s in sentences(paper) if pattern.search(s)]


def find_facts(paper):
    """Find sample sizes, p-values and confidence intervals."""
    facts = []
    for number, section, s in sentences(paper):
        for name, rule in FACT_RULES.items():
            for match in rule.finditer(s):
                fact = make_fact(paper, number, name, match[0], s, section)
                if fact not in facts:
                    facts.append(fact)
    return facts
