"""Download every description snippet on descriptionari.com, organised by the site's books.

Usage (from the humanizer folder):
    python offline/crawler/description/crawl_descriptionari.py            # all books
    python offline/crawler/description/crawl_descriptionari.py --limit 3  # quick test

How the site is organised (from its menu and page map):
  book contents pages   e.g. "The Transport Book" (quotes-transport-book-contents)
     -> writing pages   e.g. "Trains" (quotes-trains)
          <h1> title, <h3> section headings, <h3>/<h4> "Example One:" ... each followed by the
          snippet's <p> paragraphs.

Output, one JSON file per writing page (nothing else goes into the library):
  library/description/<book>/<page>.json
      {book, title, url, author, written, snippets: [{n, label, section, text, words}]}
  library/description/index.json     books -> pages -> snippet counts

Fetched HTML is cached in the system temp folder (not the library) so re-runs don't
re-download. One request at a time, 2 seconds apart, robots.txt respected.
The writing belongs to its author (Angela Abraham): private reference only, never republish.
"""
from __future__ import annotations

import argparse
import html as htmllib
import json
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.robotparser import RobotFileParser

import httpx

ROOT = Path(__file__).resolve().parents[3]                 # humanizer/
LIBRARY = ROOT / "library" / "description"
CACHE = Path(tempfile.gettempdir()) / "descriptionari-cache"
SITE = "https://www.descriptionari.com/"
USER_AGENT = "EssayDoctorResearchCrawler/1.0 (personal reference library; one request at a time)"
PAUSE = 2.0
START_PAGE = "quotes-trains"   # any page: every page embeds the site's full page map
SKIP_BOOKS = {"quotes-the-quiet-archive"}  # PDF card set built from other books' snippets

EXAMPLE = re.compile(r"^(Example\s+[\w-]+|Description\s+[\w-]+)\s*:?$", re.I)
FOOTER = re.compile(r"Descriptionari\.com: Home of|DESCRIPTIONARI\.COM|Inspiring creative writing books|"
                    r"^Back to \"|^Go to \"|^Next\b.*Previous|^Written (by|in)\b|^Visit our bookstore|"
                    r"^Creative Writing on .* by |^Author:", re.I)


class Fetcher:
    def __init__(self) -> None:
        self.client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=60)
        self.robots = RobotFileParser(SITE + "robots.txt")
        self.robots.read()
        self.last = 0.0
        CACHE.mkdir(parents=True, exist_ok=True)

    def page(self, slug: str) -> str:
        cached = CACHE / f"{slug}.html"
        if cached.exists() and cached.stat().st_size > 1000:
            return cached.read_text(encoding="utf-8")
        url = SITE + slug
        if not self.robots.can_fetch(USER_AGENT, url):
            raise PermissionError(f"robots.txt does not allow {url}")
        wait = PAUSE - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        r = self.client.get(url)
        self.last = time.monotonic()
        r.raise_for_status()
        cached.write_text(r.text, encoding="utf-8")
        return r.text


def clean(fragment: str) -> str:
    text = htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment)).replace("\u200b", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


AUDIO = re.compile(r"(?:[\w'’ .()-]+?\.m4a\s*)+0:00\s*/\s*0:00\s*", re.I)
INLINE_EXAMPLE = re.compile(r"((?:Example|Description)\s+[\w-]+)\s*:", re.I)


def blocks(html: str) -> list[tuple[str, str, int]]:
    """(tag, line, block number) for headings and paragraphs in page order.

    Paragraphs are split at <br> line breaks (some pages put several descriptions, each with
    a short label line, in one paragraph). Audio-player text is removed, and an inline
    "Example One:" becomes its own heading line."""
    body = re.sub(r"<script.*?</script>|<style.*?</style>|<svg.*?</svg>", " ", html, flags=re.S)
    out = []
    for b, m in enumerate(re.finditer(r"<(h[1-6]|p)\b[^>]*>(.*?)</\1>", body, flags=re.S)):
        tag = m.group(1)
        for raw in re.split(r"<br\s*/?>", m.group(2)):
            line = AUDIO.sub(" ", clean(raw)).strip()
            if not line or "Home - AR" in line:
                continue
            parts = INLINE_EXAMPLE.split(line)
            # parts: [before, label, after, label, after, ...]
            if parts[0].strip():
                out.append((tag, parts[0].strip(), b))
            for label, after in zip(parts[1::2], parts[2::2]):
                out.append(("example", label.strip(), b))
                if after.strip():
                    out.append(("p", after.strip(), b))
    return out


def page_map(html: str) -> dict[str, str]:
    """uri -> title for every page on the site."""
    return {uri: htmllib.unescape(title).strip()
            for _, title, uri in re.findall(r'"pageId":"(\w+)","title":"([^"]+)","pageUriSEO":"([^"]+)"', html)}


def book_pages(pages: dict[str, str]) -> dict[str, str]:
    """The book contents pages: titles like 'The Transport Book'."""
    return {uri: title for uri, title in pages.items()
            if re.search(r"\bbook\b", title, re.I) and uri.startswith("quotes-") and uri not in SKIP_BOOKS}


def links_from(html: str) -> list[str]:
    """Writing pages linked from the page body (not the shared menu), in order."""
    main = html.split("Inspiring creative writing books")[0]
    seen, out = set(), []
    for uri in re.findall(r'href="https://www\.descriptionari\.com/((?:quotes|story-starters)-[^"#?/]+)"', main):
        if uri not in seen:
            seen.add(uri)
            out.append(uri)
    return out


DATE = re.compile(r"^(January|February|March|April|May|June|July|August|September|October|November|December)"
                  r"\s+\d{1,2},?\s+(19|20)\d\d\.?$", re.I)
META = re.compile(r"^-{2,}.*-{2,}$|Creative Writing to Inspire|^Descriptionari\.com\b|^-+\s*Descriptionari|"
                  r"^Written (by|in)\b|^Creative Writing on\b.* by |^Visit our bookstore|^Author:|"
                  r"^Next\b.*Previous|^Back to \"|^Go to \"|\bMood writing is evocative\b|"
                  r"\bIn The [\w &]+ Book's pages\b", re.I)


# Teaching notes, analysis essays and lesson instructions: not descriptions.
COMMENTARY = re.compile(
    r"\b(Dickens|Kenneth Grahame|author(?:'s|’s)?|the reader|readers?|literary|analysis|analyse|analyze|"
    r"(?:imagery|personification|alliteration|symbolism|metaphor|simile|repetition|onomatopoeia) (?:is|are|means)|"
    r"literary devices?|KS\d|key stage|mixed[- ]ability|homeschool|classroom|teachers?|students?|pupils?|"
    r"mentor texts?|story starters?|this book|this page|we will|in this part|novel|protagonist|chapter|"
    r"writers? (?:can|should|will)|your writers|lesson|worksheet|Bwahaha)\b", re.I)


def is_commentary(text: str) -> bool:
    return bool(COMMENTARY.search(text)
                or re.search(r"(?m)^\s*(?:[•\-–*]|\d+[.)])\s", text)          # any bullet or numbered line
                or re.search(r"\b(prompt questions?|questions?:|discuss|write your own)\b", text, re.I))


def is_prose(line: str) -> bool:
    words = len(line.split())
    return words >= 15 or (words >= 8 and bool(re.search(r"[.!?…]['’\"”)]*$", line)))


def norm(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def extract(html: str) -> dict:
    """The page's description snippets.

    Handles the site's three layouts:
      A  "Example One:" headings, each followed by its paragraph(s)            (e.g. Trains)
      B  each snippet in its own heading, followed by a date heading           (e.g. Dawn)
      C  one paragraph holding several snippets, each under a short label line (e.g. The Dark)
    Preview carousels at the top repeat snippets from further down; duplicates are dropped."""
    items = blocks(html)
    title = next((t for tag, t, _ in items if tag == "h1"), "")
    written = next((m.group(0) for _, t, _ in items for m in [re.search(r"\bWritten\b.*?\b(?:19|20)\d\d", t, re.I)] if m), None)

    # Body: after the first <h1>, up to the site footer.
    start = next((i for i, (tag, _, _) in enumerate(items) if tag == "h1"), -1) + 1
    body = []
    for tag, line, b in items[start:]:
        if line.startswith("Descriptionari.com: Home of") or "DESCRIPTIONARI.COM" in line:
            break
        if tag != "example" and META.search(line):
            continue
        body.append((tag, line, b))

    has_examples = any(tag == "example" for tag, _, _ in body)
    lines_in_block: dict[int, int] = {}
    for _, _, b in body:
        lines_in_block[b] = lines_in_block.get(b, 0) + 1
    snippets: list[dict] = []
    section = label = None
    current = None   # the snippet still collecting paragraphs (layout A)
    verse: list[str] = []

    def flush_verse() -> None:
        nonlocal verse
        if len(verse) >= 3 and sum(len(v.split()) for v in verse) >= 20:
            snippets.append({"label": label, "section": section, "parts": ["\n".join(verse)], "date": None})
        verse = []

    for i, (tag, line, b) in enumerate(body):
        nxt = body[i + 1] if i + 1 < len(body) else None
        if tag == "example":
            flush_verse()
            current = {"label": line.title(), "section": section, "parts": [], "date": None}
            snippets.append(current)
            continue
        if DATE.match(line):
            flush_verse()
            if snippets:
                snippets[-1]["date"] = line.rstrip(".")
            current = None
            continue
        words = len(line.split())
        if has_examples:
            # Layout A: paragraphs belong to the latest example; headings start new sections.
            if tag.startswith("h") and words < 25:
                section, current = line, None
            elif current is not None:
                current["parts"].append(line)
            continue
        # Layouts B and C.
        followed_by_date = bool(nxt and DATE.match(nxt[1]))
        label_line = (words < 15 and not followed_by_date and nxt is not None and nxt[2] == b
                      and not DATE.match(nxt[1]) and len(nxt[1].split()) >= 2 * words and is_prose(nxt[1]))
        if label_line:
            flush_verse()
            label = line.rstrip(":")          # short label line for the snippet under it
        elif lines_in_block[b] >= 3 and words < 15 and not followed_by_date:
            verse.append(line)                # a poem: several short lines in one block
            if not (nxt and nxt[2] == b):
                flush_verse()
        elif is_prose(line) or followed_by_date:
            flush_verse()
            snippets.append({"label": label, "section": section, "parts": [line], "date": None})
            label = None
        elif tag.startswith("h"):
            flush_verse()
            section, label = line, None
        else:
            verse.append(line)
    flush_verse()

    # Clean up, drop empties and duplicates (including preview fragments of longer snippets).
    cooked = []
    for s in snippets:
        text = "\n".join(s["parts"]).strip() if "\n" in "".join(s["parts"]) else " ".join(s["parts"]).strip()
        if len(text.split()) >= 8 and not is_commentary(text):
            cooked.append({**s, "text": text, "key": norm(text)})
    result = []
    for s in sorted(cooked, key=lambda s: -len(s["key"])):           # longest first
        kept = next((r for r in result if s["key"] == r["key"] or (len(s["key"]) > 40 and s["key"] in r["key"])), None)
        if kept is None:
            result.append(s)
        elif s["key"] == kept["key"] or len(s["key"]) > 0.9 * len(kept["key"]):
            for field in ("label", "date", "section"):                  # keep details from either copy
                if not kept.get(field) and s.get(field):
                    kept[field] = s[field]
    order = {id(s): i for i, s in enumerate(cooked)}
    result.sort(key=lambda s: order[id(s)])                           # back to page order
    out = []
    for s in result:
        item = {"n": len(out) + 1, "label": s["label"], "section": s["section"], "text": s["text"],
                "words": len(s["text"].split())}
        if s.get("date"):
            item["date"] = s["date"]
        out.append(item)
    return {"title": title, "written": written, "snippets": out}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def book_name(title: str) -> str:
    """'The Seasons Book with Audio  (being adde' -> 'The Seasons Book'."""
    t = re.sub(r"\s*\(.*$|\s+with audio\b.*$|\s*-\s*audio\b.*$", "", title, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def book_folder(title: str) -> str:
    """'The Transport Book' -> 'transport', 'The Seasons Book with Audio (being added)' -> 'seasons'."""
    t = re.sub(r"\(.*?\)|\bwith audio\b|- audio|\baudio\b", "", title, flags=re.I)
    t = re.sub(r"^\s*the\s+|\s+book\b.*$", "", t, flags=re.I)
    return slug(t) or slug(title)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--limit", type=int, default=0, help="only this many writing pages (for testing)")
    args = p.parse_args()

    fetch = Fetcher()
    pages = page_map(fetch.page(START_PAGE))
    books = book_pages(pages)
    print(f"Site page map: {len(pages)} pages, {len(books)} books", flush=True)

    # Which writing pages each book lists.
    membership: dict[str, list[str]] = {}
    for uri, title in sorted(books.items(), key=lambda kv: kv[1]):
        listed = [u for u in links_from(fetch.page(uri)) if u not in books and u not in SKIP_BOOKS]
        folder = book_folder(title)
        print(f"  {title} -> {len(listed)} pages", flush=True)
        for u in listed:
            membership.setdefault(u, []).append(folder)
    book_titles = {book_folder(t): book_name(t) for t in books.values()}

    writing = [u for u in pages if u.startswith(("quotes-", "story-starters")) and u not in books and u not in SKIP_BOOKS]
    for u in writing:
        membership.setdefault(u, ["other"])
    todo = sorted(writing, key=lambda u: (membership[u][0], u))
    if args.limit:
        todo = todo[:args.limit]

    # Fresh library: JSON only. A folder Windows has locked (e.g. open in an editor) is left
    # empty rather than stopping the run.
    if LIBRARY.exists():
        shutil.rmtree(LIBRARY, ignore_errors=True)
        leftovers = [f for f in LIBRARY.rglob("*") if f.is_file()] if LIBRARY.exists() else []
        if leftovers:
            raise SystemExit(f"Couldn't clear {len(leftovers)} old file(s) in {LIBRARY}, e.g. {leftovers[0]}")
    LIBRARY.mkdir(parents=True, exist_ok=True)

    index: dict[str, dict] = {}
    total = 0
    for i, uri in enumerate(todo, 1):
        try:
            data = extract(fetch.page(uri))
        except (httpx.HTTPError, PermissionError) as e:
            print(f"  [{i}/{len(todo)}] {uri}: skipped ({type(e).__name__})", flush=True)
            continue
        folder = membership[uri][0]
        record = {
            "book": book_titles.get(folder, "Other"),
            "also_in": [book_titles.get(f, f) for f in membership[uri][1:]],
            "title": data["title"] or pages.get(uri, uri),
            "page_title": pages.get(uri),
            "url": SITE + uri,
            "author": "Angela Abraham",
            "written": data["written"],
            "downloaded": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "snippets": data["snippets"],
        }
        if not record["snippets"]:
            print(f"  [{i}/{len(todo)}] {uri}: no snippets found", flush=True)
            continue
        out = LIBRARY / folder / f"{uri}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        n = len(record["snippets"])
        total += n
        index.setdefault(folder, {"book": record["book"], "pages": {}})["pages"][uri] = {
            "title": record["title"], "snippets": n, "words": sum(s["words"] for s in record["snippets"])}
        print(f"  [{i}/{len(todo)}] {folder}/{uri}: {n} snippets", flush=True)

    summary = {
        "source": SITE, "author": "Angela Abraham",
        "note": "Private reference library. The writing belongs to its author; do not republish.",
        "downloaded": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "books": len(index), "pages": sum(len(b["pages"]) for b in index.values()), "snippets": total,
        "by_book": {k: {"book": v["book"], "pages": len(v["pages"]),
                        "snippets": sum(p["snippets"] for p in v["pages"].values())} for k, v in sorted(index.items())},
        "index": index,
    }
    (LIBRARY / "index.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"DONE: {total} snippets from {summary['pages']} pages in {summary['books']} books -> library/description", flush=True)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
