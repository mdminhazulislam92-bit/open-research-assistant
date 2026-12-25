"""Answer a question with the paper's own words.

This is a search, not an AI. It looks for sentences that share words with your
question, gives each one a score, and quotes the best ones with their pages.
It never writes an answer of its own.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass

from evidence import make_quote, sentences, squash
from merge import simple_letters
from pdf_reader import FAILED, NEEDS_OCR
from reliability import CONCERN

BEST_PER_PAPER = 5
SHORTEST = 5  # with fewer real words, it is mostly a heading, a label or a row of numbers

# Words that say nothing about the subject of a question.
SMALL_WORDS = set("""
a about an and any are as at be been being but by can could did do does for from
had has have help helps how i if in into is it its may me might my of on or our paper papers
s should show shows so study studies such tell than that the their them there these they this
those to us was we were what when where whether which while who whom whose why will with would
you your not no
""".split())

# Endings to change, so "exercises" and "exercise" count as the same word.
PLURALS = (("sses", "ss"), ("ies", "y"), ("s", ""))
ENDINGS = (("ied", "y"), ("ing", ""), ("ed", ""), ("ment", ""), ("ion", ""), ("sis", "s"))


@dataclass(frozen=True)
class Match:
    """One quote, how well it fits, and which words of the question it has."""
    quote: object
    score: float
    found: tuple
    missing: tuple


def simplify(word):
    """Cut common endings: 'improved' and 'improvement' both become 'improv'.

    The result is only used to compare words. It is never shown.
    """
    if not word.endswith(("ss", "us", "is")):  # such as illness, virus, diagnosis
        for ending, new in PLURALS:
            if word.endswith(ending) and len(word) - len(ending) >= 3:
                word = word[:-len(ending)] + new
                break
    for ending, new in ENDINGS:
        # "ion" and "ment" also end short words, such as "station" and "cement".
        shortest = 5 if ending in ("ion", "ment") else 3
        if word.endswith(ending) and len(word) - len(ending) >= shortest:
            word = word[:-len(ending)] + new
            if ending in ("ing", "ed") and word[-1] == word[-2] and word[-1] not in "lsz":
                word = word[:-1]  # "stopped" becomes "stop"
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def words_of(text):
    """The words of a text, in lowercase and without 's."""
    text = re.sub(r"['’]s\b", "", simple_letters(text))
    return re.findall(r"\w+", re.sub(r"['’]", "", text))


def key_words(question):
    """The important words of a question: {simple form: word as it was asked}."""
    keys = {}
    for word in words_of(question):
        if word not in SMALL_WORDS:
            keys.setdefault(simplify(word), word)
    return keys


def words_needed(count):
    """How many of the question's words a sentence must have: at least half.

    One shared word is too little: "heart rate" is not about "heart failure".
    """
    return min(count, max(2, math.ceil(count / 2)))


def can_search(paper):
    return not paper["copy_of"] and paper["state"] not in (FAILED, NEEDS_OCR)


def collect(paper):
    """The sentences of one paper, without headings, the title, repeats and rows of numbers."""
    title = squash(((paper["title"] or {}).get("text") or "").casefold())
    seen, rows = set(), []
    for page, section, sentence in sentences(paper):
        text = squash(sentence.casefold())
        words = words_of(sentence)
        real = sum(len(word) > 1 and word.isalpha() for word in words)
        if real < SHORTEST or text in seen or text in title or len(title) > 20 and title in text:
            continue
        seen.add(text)
        rows.append((page, section, sentence, Counter(map(simplify, words)), len(words)))
    return rows


def ask(papers, question):
    """Find the sentences that fit the question best.

    Returns a list of (paper, matches), best paper first, and the words of the
    question that are in none of the papers.
    """
    keys = key_words(question)
    texts = [(paper, collect(paper)) for paper in papers if can_search(paper)]
    everything = [row for _, rows in texts for row in rows]
    total = len(everything)
    if not keys or not total:
        return [(paper, []) for paper, _ in texts], list(keys.values())

    average = sum(row[4] for row in everything) / total
    used_in = {key: sum(key in row[3] for row in everything) for key in keys}
    # A rare word tells us more than a common one, so it gets a bigger weight.
    weight = {key: math.log(1 + (total - n + 0.5) / (n + 0.5)) for key, n in used_in.items()}

    results = []
    for paper, rows in texts:
        matches = []
        for page, section, sentence, counts, length in rows:
            found = [key for key in keys if key in counts]
            if len(found) < words_needed(len(keys)):
                continue
            # This is the well-known BM25 formula. Repeating a word helps less
            # each time, and very long sentences lose a little.
            score = sum(weight[key] * counts[key] * 2.2 / (
                counts[key] + 1.2 * (0.25 + 0.75 * length / average)) for key in found)
            matches.append(Match(
                make_quote(paper, page, sentence, section), score,
                tuple(keys[key] for key in found),
                tuple(word for key, word in keys.items() if key not in found)))
        # More words of the question first, then the higher score.
        matches.sort(key=lambda m: (-len(m.found), -m.score, m.quote.page))
        results.append((paper, matches))

    def order(result):
        paper, matches = result
        best = matches[0] if matches else None
        return (best is None, paper["status"]["level"] >= CONCERN,  # questioned papers last
                -len(best.found) if best else 0, -best.score if best else 0)

    return sorted(results, key=order), [keys[key] for key, n in used_in.items() if n == 0]
