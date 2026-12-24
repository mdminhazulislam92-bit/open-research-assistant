"""Find the parts of a paper: title, authors, sections, DOI and PMID.

Papers are not all built the same way. A part that cannot be found is
reported as "not found". It is never guessed from other text.
"""
import re
from collections import Counter

from merge import normalize_doi, simple_letters
from pdf_reader import count_letters, join_lines

SECTIONS = {
    "abstract": {"abstract", "structured abstract", "summary"},
    "introduction": {"introduction"},
    "background": {"background", "literature review", "review of the literature",
                   "related work", "related works", "previous work",
                   "theoretical background", "theoretical framework"},
    "methods": {"methods", "method", "methodology", "material", "materials", "patients",
                "participants", "subjects", "research methods", "research methodology",
                "research design", "study design", "experimental procedures",
                "experimental section", "experimental", "online methods", "star methods"},
    "results": {"results", "result", "findings", "main results",
                "experimental results", "simulation results"},
    "discussion": {"discussion", "general discussion", "discussions"},
    "conclusion": {"conclusion", "conclusions", "concluding remarks"},
    "limitations": {"limitations", "limitation", "study limitations",
                    "limitations of the study", "limitations of this study",
                    "strengths and limitations", "limitations and strengths",
                    "strengths and limitations of the study",
                    "strengths and limitations of this study", "strengths and weaknesses"},
    "references": {"references", "bibliography", "literature cited", "works cited",
                   "reference list", "notes and references"},
}
SECTION_NAMES = list(SECTIONS)
MAIN = {"introduction", "methods", "results", "discussion", "references"}

# "Conclusions and future work" is still a conclusion.
EXTRA_WORDS = {"future work", "future directions", "future research", "implications",
               "recommendations", "notes", "analysis", "perspectives", "outlook", "summary"}

# These words are a heading only together with "methods".
ONLY_WITH_METHODS = {"material", "materials", "patients", "participants", "subjects", "experimental"}

# Parts we do not keep, but they show that the part before them has ended.
OTHER_STARTS = (
    "acknowledg", "funding", "conflict of interest", "conflicts of interest",
    "competing interest", "declaration", "author contribution", "authors contribution",
    "data availability", "availability of data", "supplement", "supporting information",
    "appendix", "appendices", "abbreviations", "keywords", "key words", "ethic",
    "additional information", "additional files", "disclosure", "financial support",
    "author information", "publisher s note", "open access",
)
# In front of these words, a heading may share a line with its text.
SAME_LINE = re.compile(
    r"^(abstract|summary|keywords|key words|index terms)\s*(?:[:.—–]|-\s)\s*(?=\w)", re.I)

NUMBER = re.compile(r"^((?:\d{1,2}(?:\.\d{1,2})*)|[IVX]{1,5}|[A-H](?=[.)]))[.):]?\s+(?=\S)")
ABSTRACT_PAGES = 3      # an abstract is near the start, after any cover page
LONGEST_ABSTRACT = 600  # words. Longer ones probably include other text.

DOI = re.compile(r"\b10\.\d{4,9}/[^\s\ufffd\"<>|{}\[\]]+", re.I)
PMID = re.compile(r"\b(?:PMID|PubMed ID)\s*:?\s*(\d{5,8})\b", re.I)
ARXIV = re.compile(r"\barXiv\s*:\s*(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})", re.I)


# --- Finding headings ---

def split_number(text):
    """'2.1 Study design' becomes ('2.1', 'Study design')."""
    if re.fullmatch(r"(\w )+\w", text.strip()):  # some print "A B S T R A C T"
        text = text.replace(" ", "")
    match = NUMBER.match(text)
    return (match[1], text[match.end():]) if match else (None, text)


def heading_words(text):
    """The plain words of a heading, ready to compare."""
    return " ".join(re.sub(r"[^\w/&,]+", " ", simple_letters(text)).split())


def which_sections(text):
    """Say which sections a heading means, such as 'Results and Discussion'."""
    words = heading_words(text)
    if not words or len(words.split()) > 8:
        return []
    if re.match(r"conclusions? (and|&) ", words):
        return ["conclusion"]
    for name, phrases in SECTIONS.items():
        if words in phrases and words not in ONLY_WITH_METHODS:
            return [name]
    parts = [p for p in re.split(r"\s*(?:,|/|&|\band\b)\s*", words) if p]
    names = []
    for part in parts:
        name = next((n for n, phrases in SECTIONS.items() if part in phrases), None)
        if name is None and part not in EXTRA_WORDS:
            return []
        if name and name not in names and part not in EXTRA_WORDS:
            names.append(name)
    return names if len(parts) > 1 and set(parts) - ONLY_WITH_METHODS - EXTRA_WORDS else []


def is_other_heading(text):
    words = heading_words(text)
    return words.startswith(OTHER_STARTS) and len(words.split()) <= 8


def body_size(lines):
    """The letter size used for most of the text."""
    sizes = Counter()
    for line in lines:
        sizes[line["size"]] += len(line["text"])
    return sizes.most_common(1)[0][0] if sizes else 0


def style(line):
    """How a heading looks. Headings of the same level look the same."""
    letters = [c for c in split_number(line["text"])[1] if c.isalpha()]
    capitals = bool(letters) and all(c.isupper() for c in letters)
    font = re.sub(r"^[A-Z]{6}\+", "", line["font"])
    return round(line["size"]), line["bold"], capitals, font


def common_font(lines):
    fonts = Counter()
    for line in lines:
        fonts[line["font"]] += len(line["text"])
    return fonts.most_common(1)[0][0] if fonts else None


def stands_out(line, body, alone):
    """A heading is bold, large, in capitals, numbered or set apart."""
    number, text = split_number(line["text"])
    return (line["bold"] or line["size"] > body * 1.05 or style(line)[2]
            or alone and text[:1].isupper() or number is not None)


def find_known_headings(lines, body):
    """Find headings with names we know."""
    font = common_font(lines)
    box_sizes = Counter((line["page"], line["box"]) for line in lines)
    found = []
    for i, line in enumerate(lines):
        text = split_number(line["text"])[1]
        # Some fonts do not say that they are bold, but they are still different.
        alone = box_sizes[line["page"], line["box"]] == 1 or line["font"] != font
        same_line = SAME_LINE.match(text)
        lead = "" if line["bold"] and line["lead"] == line["text"] else line["lead"]
        names, rest = which_sections(text), ""
        if names or is_other_heading(text):
            if not stands_out(line, body, alone):
                continue
        elif same_line:
            names, rest = which_sections(same_line[1]), text[same_line.end():]
        elif lead and re.search(r"[.:]$", lead) and which_sections(lead):
            names, rest = which_sections(lead), line["text"][len(lead):].strip()
        else:
            continue
        number = split_number(line["text"])[0]
        found.append({"index": i, "text": line["text"][:len(line["text"]) - len(rest)].strip(),
                      "names": names, "rest": rest, "style": style(line), "page": line["page"],
                      "depth": number.count(".") + 1 if number else None,
                      "numbered": bool(number and number[0].isdigit())})
    return found


def drop_abstract_parts(headings, lines):
    """Many abstracts have their own small 'Methods' and 'Results'.

    They belong to the abstract if the introduction, or the same heading,
    comes later.
    """
    start = next((i for i, h in enumerate(headings) if h["names"] == ["abstract"]), None)
    if start is None or headings[start]["page"] > ABSTRACT_PAGES or any(
            MAIN & set(h["names"]) for h in headings[:start]):
        return [h for h in headings if h["names"] != ["abstract"]]  # just a word
    headings = headings[:start + 1] + [
        h for h in headings[start + 1:] if h["names"] != ["abstract"]]
    last = start
    intro = next((i for i, h in enumerate(headings) if "introduction" in h["names"]), None)
    if intro is not None and start < intro and headings[intro]["page"] <= ABSTRACT_PAGES:
        # Other small headings, such as "Funding" in a side column, are kept.
        between = [h for h in headings[start + 1:intro] if not h["names"]]
        return headings[:start + 1] + between + headings[intro:]
    for i in range(start + 1, len(headings)):
        h = headings[i]
        words = sum(len(line["text"].split())
                    for line in lines[headings[start]["index"]:h["index"]])
        if words > LONGEST_ABSTRACT:
            break
        later = {n for x in headings[i + 1:] for n in x["names"]}
        if h["names"] and set(h["names"]) <= later:
            last = i
    return headings[:start + 1] + headings[last + 1:]


def drop_contents_list(headings, lines):
    """Some papers start with a list of contents. Those are not the real parts."""
    def repeats(i):
        words = heading_words(split_number(headings[i]["text"])[1])
        return any(heading_words(split_number(h["text"])[1]) == words
                   for h in headings[i + 1:])

    for page in {h["page"] for h in headings}:
        listed = [i for i, h in enumerate(headings) if h["page"] == page and repeats(i)]
        if len(listed) >= 3:
            part = lines[headings[listed[0]]["index"]:headings[listed[-1]]["index"]]
            if len(part) < 5 * len(listed):
                headings = [h for i, h in enumerate(headings) if i not in listed]
    return headings


def find_headings(lines):
    """Find the headings, and decide which ones are main headings."""
    body = body_size(lines)
    known = drop_contents_list(find_known_headings(lines, body), lines)
    known = drop_abstract_parts(known, lines)
    main = [h for h in known if MAIN & set(h["names"]) and (h["depth"] or 1) == 1]
    if not main:
        return known, None

    looks = Counter(h["style"] for h in main)
    top = max(looks, key=lambda s: (looks[s], s[0], s[1]))
    result = []
    for h in known:
        twins = [x for x in main if set(x["names"]) & set(h["names"])
                 and x["style"] == top and x is not h]
        if h["style"] != top and twins and MAIN & set(h["names"]):
            continue  # for example the word "Results" inside a table
        # Parts such as "Conclusion" may be small headings inside the discussion.
        h["main"] = (h["depth"] or 1) == 1 and (
            h["style"] == top or not h["names"]
            or bool((MAIN | {"abstract"}) & set(h["names"])))
        result.append(h)

    # Other headings that look the same, such as "Model architecture".
    size, bold, capitals, _ = top
    if bold or capitals or size > body * 1.05:
        numbered = sum(h["numbered"] for h in main) > len(main) / 2
        taken = {h["index"] for h in result}
        first = min(taken)
        for i, line in enumerate(lines):
            number, text = split_number(line["text"])
            if (i > first and i not in taken and style(line) == top
                    and 3 < count_letters(text) and len(text.split()) <= 14
                    and (not numbered or number and "." not in number)):
                if i - 1 in taken and not number and i - 1 not in {h["index"] for h in main}:
                    taken.add(i)  # second line of a long heading
                    continue
                taken.add(i)
                result.append({"index": i, "text": line["text"], "names": [], "rest": "",
                               "style": top, "page": line["page"], "main": True})
    return sorted(result, key=lambda h: h["index"]), top


# --- Collecting the sections ---

def make_passages(lines, words):
    """Join lines into passages. A passage never crosses to another page."""
    passages = []
    for page in dict.fromkeys(line["page"] for line in lines):
        text = join_lines([line for line in lines if line["page"] == page], words)
        if text:
            passages.append({"page": page, "text": text})
    return passages


def find_sections(paper):
    """Return the sections that were found, the other headings and doubts."""
    lines = [{**line, "page": page["number"]} for page in paper["pages"]
             for line in page["lines"] if not line["margin"]]
    headings, _ = find_headings(lines)
    sections, others, doubts = {}, [], []

    for n, h in enumerate(headings):
        if not h["names"]:
            others.append({"text": h["text"], "page": h["page"]})
            continue
        # A main part ends at the next main heading. A small part ends at any heading.
        is_main = h.get("main", True)
        end = next((x["index"] for x in headings[n + 1:]
                    if x.get("main", True) or not is_main), len(lines))
        part = lines[h["index"] + 1:end]
        if not is_main:  # stop at the next small heading that looks the same
            stop = next((i for i, line in enumerate(part) if not h["rest"] and h["style"][1]
                         and style(line) == h["style"] and len(line["text"].split()) <= 10),
                        len(part))
            part = part[:stop]
        if "abstract" in h["names"]:
            part = skip_side_column(h, headings[n + 1:], lines) or cut_abstract(part)
        if h["rest"]:
            part = [{**lines[h["index"]], "text": h["rest"]}, *part]

        passages = make_passages(part, paper.get("words", ()))
        if "abstract" in h["names"] and sum(
                len(p["text"].split()) for p in passages) > LONGEST_ABSTRACT:
            doubts.append("the end of the abstract is unclear, "
                          "so it may include other text")
        for name in h["names"]:
            section = sections.setdefault(name, {"headings": [], "passages": []})
            section["headings"].append({"text": h["text"], "page": h["page"]})
            section["passages"] += passages
    main_pages = [sections[name]["headings"][0]["page"] for name in
                  ("introduction", "methods", "results", "discussion") if name in sections]
    if len(main_pages) == 4 and len(set(main_pages)) == 1 and len(paper["pages"]) > 3:
        doubts.append(f"all main headings are on page {main_pages[0]}, so they may come "
                      "from a table and not from the paper's own sections")
    for name, section in list(sections.items()):
        if not section["passages"]:
            doubts.append(f"the heading '{section['headings'][0]['text']}' was found, "
                          "but no text after it")
            del sections[name]
    return sections, others, doubts


def skip_side_column(heading, later, lines):
    """Some journals print a column with small text next to the abstract.

    Its headings, such as "Funding", cut the abstract in two. Put it together
    again, without the small text.
    """
    body = body_size(lines)
    end = next((i for i, h in enumerate(later) if h["names"]), None)
    if end is None or not later[:end] or any(
            lines[h["index"]]["size"] > body * 0.9 for h in later[:end]):
        return None
    return [line for line in lines[heading["index"] + 1:later[end]["index"]]
            if line["size"] > body * 0.95]


def cut_abstract(lines):
    """End the abstract where a new block with another letter size begins."""
    if not lines:
        return lines
    size = body_size(lines[:5])
    for i, line in enumerate(lines[1:], 1):
        if line["box"] != lines[i - 1]["box"] and abs(line["size"] - size) > 0.4:
            return lines[:i]
    return lines


# --- Title, authors and identifiers ---

NOT_A_NAME = re.compile(
    r"universit|department|institut|school|college|hospital|laborator|centre|center|"
    r"faculty|division|street|avenue|road|abstract|received|accepted|published|journal|"
    r"correspond|corporation|company|\bgroup\b|email|e-mail|http|www\.|doi|copyright|©|@|volume|article|research|"
    r"open access|editor|author|citation|member|fellow|ieee|\b(of|for|in|on|the|to|by)\b", re.I)
NAME = re.compile(r"^(?:[A-Z][\w'’.-]*|de|da|del|di|van|von|der|den|la|le|bin|ibn|al-?\w*)"
                  r"(?: (?:[A-Z][\w'’.-]*|de|da|del|di|van|von|der|den|la|le|bin|ibn|al-?\w*)"
                  r"){1,4}$")


JOURNAL = re.compile(r"(the )?(\w+ )?(journal|annals|archives|proceedings|transactions) of\b",
                     re.I)


def first_page(paper):
    return next((p for p in paper["pages"] if p["lines"]), None)


def find_title(paper):
    """The title is normally the largest text on the first page."""
    page = first_page(paper)
    if not page:
        return None, []
    lines = page["lines"]
    stop = next((i for i, line in enumerate(lines)
                 if which_sections(line["text"]) or SAME_LINE.match(line["text"])), len(lines))
    groups = []
    for i, line in enumerate(lines):
        if groups and groups[-1][0]["size"] == line["size"] and (
                groups[-1][-1]["bold"] == line["bold"]) and groups[-1][-1]["i"] == i - 1:
            groups[-1].append({**line, "i": i})
        else:
            groups.append([{**line, "i": i}])
    body = body_size(lines)
    good = [g for g in groups if g[0]["size"] > body * 1.1 and len(g) <= 6
            and sum(len(line["text"].split()) for line in g) >= 4
            and not DOI.search(g[0]["text"]) and not JOURNAL.match(g[0]["text"])]
    # Before the abstract is best, but some journals print a cover page.
    early = [g for g in good if g[0]["i"] < stop] or good
    if not early:
        return None, []
    best = max(early, key=lambda g: g[0]["size"])
    text = " ".join(join_lines(best, paper.get("words", ())).split())
    title = {"text": text.rstrip(" *∗†‡"), "page": page["number"],
             "from": "the largest text on the page"}
    return title, lines[best[-1]["i"] + 1:max(stop, best[-1]["i"] + 1)]


def find_authors(lines, page):
    """Read names from the lines under the title. This is only a careful guess."""
    names = []
    for line in lines[:40]:
        if which_sections(split_number(line["text"])[1]):
            break  # the paper has started
        text = re.sub(r"[\d*†‡§¶#∗]+", ",", line["text"])
        text = re.sub(r",\s*(?:[a-z]\s*,\s*)*[a-z]?\s*(?=,|$)", ",", text)
        parts = [p.strip(" .,;") for p in re.split(r",|;|&|•|·|\band\b", text)]
        parts = [re.sub(r"\s*\b(?:MD|PhD|MSc|MPH|MBBS|FRCP|RN|BSc|MA|Dr|Prof)\b\.?", "", p)
                 for p in parts]
        parts = [p for p in parts if len(p) > 2]
        good = [p for p in parts if NAME.match(p) and not NOT_A_NAME.search(p)]
        if parts and len(good) == len(parts):
            names += [n for n in good if n not in names]
        elif names and not good:
            if "@" not in line["text"] and len(names) > 1:
                break  # the addresses have started
    return {"names": names, "page": page, "from": "the lines under the title"} if names else None


def clean_doi(text):
    """Remove punctuation that belongs to the sentence, not to the DOI."""
    text = re.sub(r"[.,;:'’”*]+$", "", text)
    while text.endswith(")") and text.count(")") > text.count("("):
        text = re.sub(r"[.,;:]+$", "", text[:-1])
    return normalize_doi(text)


def find_ids(paper, sections):
    """Find DOIs and PMIDs that may belong to this paper.

    The reference list is full of other papers' DOIs, so it is not used.
    """
    skip = {p["page"] for p in sections.get("references", {}).get("passages", [])}
    ids = {"doi": [], "pmid": [], "arxiv": []}

    def add(kind, value, where):
        if value and value not in [x["value"] for x in ids[kind]]:
            ids[kind].append({"value": value, "page": where})

    with_text = [p for p in paper["pages"] if p["lines"]]
    # Without a reference heading, the last page is probably the reference list.
    for page in with_text[:2] + (with_text[-1:] if skip else []):
        if page is not with_text[0] and page["number"] in skip:
            continue
        text = "\n".join(line["text"] for line in page["lines"])
        # A long DOI is often cut in two at the end of a line.
        text = re.sub(r"(\b10\.\d{4,9}/(?:\S*[./_-])?)\n(?=\S)", r"\1", text)
        for match in DOI.finditer(text):
            add("doi", clean_doi(match[0]), page["number"])
        for match in PMID.finditer(text):
            add("pmid", match[1], page["number"])
        if page is with_text[0]:
            for match in ARXIV.finditer(text):
                add("arxiv", match[1], page["number"])
    for value in paper["file_info"].values():
        for match in DOI.finditer(value):
            add("doi", clean_doi(match[0]), None)
    return ids


def says_retracted(paper):
    """Find a page where the publisher printed RETRACTED on the PDF."""
    references = paper["sections"].get("references", {}).get("passages", [])
    listed = {p["page"] for p in references}
    body = body_size([line for page in paper["pages"] for line in page["lines"]])
    for page in paper["pages"]:
        for line in page["lines"]:
            if page["number"] in listed and line["size"] < body * 1.3:
                continue  # it may be the title of another, retracted paper
            if re.match(r"(RETRACTED|WITHDRAWN)\b(?!\s+[a-z])", line["text"]) or re.match(
                    r"(retracted|withdrawn)( article)?\s*(:|$)", line["text"], re.I):
                return page["number"]
    return None


def add_structure(paper):
    """Add the title, authors, sections and identifiers to a paper."""
    paper["sections"], paper["other_headings"], doubts = find_sections(paper)
    paper["notes"] += doubts
    paper["title"], below = find_title(paper)
    page = first_page(paper)
    paper["authors"] = find_authors(below, page["number"]) if page else None
    paper["ids"] = find_ids(paper, paper["sections"])
    paper["retracted_page"] = says_retracted(paper)
    paper["missing"] = [name for name in SECTION_NAMES if name not in paper["sections"]]
    return paper
