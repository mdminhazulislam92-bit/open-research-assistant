import requests


def format_authors(authors):
    """Turn Crossref's author list into one line of names."""
    names = []
    for a in authors:
        # People have a "family" name. Groups (e.g. WHO) only have a "name".
        name = a.get("family") or a.get("name")
        if name:
            names.append(name)
    return ", ".join(names) or "Not listed"


def search_papers(query):
    """Search Crossref for a topic and print up to 5 papers."""
    url = "https://api.crossref.org/works"

    params = {
        "query": query,
        "rows": 5
    }

    try:
        response = requests.get(url, params=params, timeout=20)
        response.raise_for_status()

        papers = response.json()["message"]["items"]

        if not papers:
            print("No papers found. Try different words.")
            return

        for i, paper in enumerate(papers, 1):
            # "or" also covers an empty list, which used to crash the program.
            title = (paper.get("title") or ["Untitled"])[0]
            year = paper.get("published", {}).get(
                "date-parts", [[None]]
            )[0][0]
            doi = paper.get("DOI")

            print(f"\n{i}. {title}")
            print(f"Authors: {format_authors(paper.get('author', []))}")
            print(f"Year: {year or 'Unknown'}")
            print(f"Link: https://doi.org/{doi}" if doi else "Link: Not available")

    except requests.RequestException as error:
        print("Search error:", error)


if __name__ == "__main__":
    topic = input("Enter research topic: ").strip()
    if topic:
        search_papers(topic)
    else:
        print("Please type a topic.")
