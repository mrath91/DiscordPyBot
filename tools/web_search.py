import logging
from concurrent.futures import ThreadPoolExecutor

import requests
from bs4 import BeautifulSoup
from ddgs import DDGS

log = logging.getLogger(__name__)

# Sent with every page request. Sites are quicker to block requests that
# don't look like a current browser's, so these copy what Chrome sends.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# Page parts that are never the content: menus, scripts, cookie banners...
_NOISE_TAGS = ["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "iframe"]


def web_search(query: str, max_results: int = 5, snippet_chars: int = 500, timeout: float = 5) -> list[dict]:
    """
    Searches DuckDuckGo for query and returns up to max_results results, each
    {"title", "url", "snippet"}, best first. The snippet is the start of the
    page's own text, or DuckDuckGo's summary when the page can't be read
    (blocked, not HTML, too slow...). Empty if nothing was found.
    Blocks while it fetches: call it with asyncio.to_thread from async code.
    """
    if not query.strip():
        return []
    results = _search(query, max_results * 2)   # a few extra, to make up for results dropped below
    # ddgs picks a search engine per call, and some give relative redirect
    # links ("/go/v1/...") instead of real addresses: those can't be fetched
    # or shown, so only real http(s) links are kept
    results = [r for r in results if str(r.get("href", "")).startswith(("http://", "https://"))]
    results = results[:max_results]
    if not results:
        return []

    # Every page at once: one at a time, a few slow sites would take ages
    with ThreadPoolExecutor(max_workers=max(1, len(results))) as pool:
        page_texts = list(pool.map(lambda r: _page_text(r["href"], timeout), results))

    compiled_results = []
    for result, page_text in zip(results, page_texts):
        url = result["href"]
        snippet = page_text or _clean(result.get("body") or "")
        compiled_results.append({
            "title": result.get("title") or url,
            "url": url,
            "snippet": snippet[:snippet_chars],
        })
    return compiled_results


# Search engines to try, in order. ddgs scrapes each engine's web page, so
# any of them can fail on a given call (rate limits, a bot check). Yahoo was
# the most reliable in testing and gives real links; "auto" then tries every
# engine ddgs has. Names must be ones ddgs knows (as of ddgs 9.16: brave,
# duckduckgo, grokipedia, mojeek, startpage, wikipedia, yahoo): an unknown
# one only logs a warning and quietly falls back to "auto".
_BACKENDS = ("yahoo", "auto")


def _search(query: str, max_results: int) -> list[dict]:
    """ddgs's results for query, from the first backend that gives any; [] if none do."""
    for backend in _BACKENDS:
        try:
            results = DDGS().text(query, max_results=max_results, backend=backend)
        except Exception as e:
            # ddgs raises when every engine it tried failed or found nothing.
            # Expected now and then, so one line, not a traceback.
            log.info("Search backend %r failed for %r: %s", backend, query, e)
            continue
        if results:
            return results
    log.warning("Web search found nothing for %r", query)
    return []


def _page_text(url: str, timeout: float) -> str:
    """The readable text of the page at url, or "" if it can't be fetched or isn't HTML."""
    try:
        response = requests.get(url, headers=_HEADERS, timeout=timeout)
        response.raise_for_status()
    except requests.RequestException as e:
        log.info("Couldn't fetch %s: %s", url, e)
        return ""
    # PDFs, images and the like aren't HTML; their snippet comes from the search instead
    if "html" not in response.headers.get("Content-Type", ""):
        return ""

    soup = BeautifulSoup(response.text, "html.parser")
    for tag in soup(_NOISE_TAGS):
        tag.decompose()
    # The page's main content if it marks it, so the snippet isn't the site's menus
    main = soup.find("main") or soup.find("article") or soup.body or soup
    return _clean(main.get_text(separator=" "))


def _clean(text: str) -> str:
    """text with every run of spaces, tabs and newlines collapsed to one space."""
    return " ".join(text.split())

def scrape_page(url: str, timeout: float) -> str:
    return _page_text(url, timeout)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    for result in web_search("Who is the king of England?"):
        print(result)
    print(f"Scraping page: https://www.royal.uk/the-king\n\n")
    print(scrape_page("https://www.royal.uk/the-king", 5.0))