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

## How to Use

You need Python 3.10 or newer.

```
pip install -r requirements.txt
python main.py
```

Run the tests with `python -m unittest`.

### Optional settings

The program works without any keys. Set these as environment variables or GitHub Codespaces secrets. Never write keys in the code.

- `SEMANTIC_SCHOLAR_API_KEY`: should make Semantic Scholar searches more reliable (not yet tested with a key).
- `NCBI_EMAIL` and `NCBI_API_KEY`: identify you to PubMed and raise its request limit.

## Known Limits

- "No notice found" does not prove that a paper is reliable.
- **Semantic Scholar topic search has not yet been verified live.** Every live search tried so far (without a key) was refused, so this part has only been tested with sample replies.
- When that search is refused, the program looks up about 10 papers it already found, one by one. This has worked in live tests.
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
