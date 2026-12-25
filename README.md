# Open Research Assistant

An open-source AI-powered research assistant designed to help researchers discover, analyse, and understand academic literature.

## Vision

To make academic research more accessible through AI-powered literature discovery, evidence analysis, and source-grounded answers.

## What Works Now

- Searches Crossref and PubMed with one topic.
- Adds Semantic Scholar details, such as citation counts, to papers already found.
- Joins copies of the same paper by DOI, then PMID, then title (the year or authors must also agree).
- Warns about retractions, corrections and expressions of concern.
- Reports when the databases disagree, and shows missing details as missing.
- Reads the text of research paper PDFs, several at a time, and finds their usual sections.
- Gives the file name and page number for every quote, and checks that the words really are on that page.
- Finds the sentences in your PDFs that fit a question best, and quotes them with their pages.
- Finds duplicate PDFs, and says when a PDF is locked, damaged, incomplete or needs OCR.

## How to Use

You need Python 3.11 or newer.

```
pip install -r requirements.txt
python main.py
```

Run the tests with `python -m unittest`.

### Read PDFs

1. Run `python upload_page.py`, open the link and choose your PDFs. This also works on a phone. You can also copy PDFs into the folder `papers`.
2. Stop the page with Ctrl+C.
3. Run one of these:

```
python read_papers.py
python read_papers.py --ask "Does walking improve sleep?"
python read_papers.py --find "sample size"
python read_papers.py --section methods
```

Add `--offline` to skip the online check. The PDFs and their text stay on your computer or Codespace. Only the DOI or PMID is sent to Crossref, PubMed and Semantic Scholar. The folder `papers` is not added to Git.

`--ask` is a word search, not an AI. It quotes the sentences that share the most words with your question, and does not write an answer. If nothing fits, it says so.

Every piece of evidence has one of three labels:

- **Direct quotation**: the words of the paper.
- **Extracted fact**: a number found by a fixed rule, shown with its sentence.
- **AI-generated interpretation**: an explanation that must name its quotes. No AI is connected yet, so the program does not make any.

### Optional settings

The program works without any keys. Set these as environment variables or GitHub Codespaces secrets. Never write keys in the code.

- `SEMANTIC_SCHOLAR_API_KEY`: should make Semantic Scholar searches more reliable (not yet tested with a key).
- `NCBI_EMAIL` and `NCBI_API_KEY`: identify you to PubMed and raise its request limit.

## Known Limits

- "No notice found" does not prove that a paper is reliable.
- **Semantic Scholar topic search has not yet been verified live.** Every live search tried so far (without a key) was refused, so this part has only been tested with sample replies.
- When that search is refused, the program looks up about 10 papers it already found, one by one. This has worked in live tests.
- PDF page numbers count from the first page of the file. The number printed on the page may be different.
- Scanned pages are reported, but not read. There is no OCR yet.
- Tables, equations and raised numbers can lose their layout. For example, 10 to the power of -3 may be shown as "10-3". Text inside pictures is not read.
- Sections are found by their headings. A section without a usual heading is reported as not found.
- `--ask` matches words, not meaning. It can miss a sentence that uses another word or a short form, such as "IDA" for "iron deficiency anaemia". It can also quote a sentence that does not answer the question. It is made for questions in English.
- Titles and authors read from a PDF are guesses until a database confirms them.
- Always check important details in the original paper.

## Data Sources

[Crossref](https://www.crossref.org) (including Retraction Watch data), [PubMed](https://pubmed.ncbi.nlm.nih.gov) and [Semantic Scholar](https://www.semanticscholar.org).

## Planned Features

- Analyse multiple research papers.
- Generate evidence-based answers.
- Provide citations and source references.
- Summarise research findings.
- Compare results across publications.

## Technology Stack

- Python
- LangChain
- LangGraph
- Large Language Models
- Academic Research APIs

## Development Roadmap

1. Build academic paper search.
2. Implement document processing.
3. Develop multi-paper analysis.
4. Integrate citation-based answers.
5. Build an interactive research interface.

## Open Source

Contributions, suggestions, and feedback are welcome.

## License

MIT License.
