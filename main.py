import requests


def search_papers(query):
    url = "https://api.crossref.org/works"

    params = {
        "query": query,
        "rows": 5
    }

    try:
        response = requests.get(url, params=params, timeout=20)
        response.raise_for_status()

        papers = response.json()["message"]["items"]

        for i, paper in enumerate(papers, 1):
            title = paper.get("title", ["Untitled"])[0]
            authors = paper.get("author", [])
            year = paper.get("published", {}).get(
                "date-parts", [[None]]
            )[0][0]
            doi = paper.get("DOI", "Not available")

            print(f"\n{i}. {title}")
            print(f"Year: {year or 'Unknown'}")
            print(f"DOI: {doi}")

            if authors:
                print("Authors:", ", ".join(
                    a.get("family", "") for a in authors
                ))

    except requests.RequestException as error:
        print("Search error:", error)


if __name__ == "__main__":
    topic = input("Enter research topic: ")
    search_papers(topic)
