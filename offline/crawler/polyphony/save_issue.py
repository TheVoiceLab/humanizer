"""Save the non-poetry pieces of Polyphony Lit issues into library/polyphony/<genre>/.

    python offline/crawler/polyphony/save_issue.py vol-15-fall copy-of-vol-15-fall vol-15-spring-index

Only the issue contents pages named on the command line are opened (one request each, a
pause between; cached in the temp folder). Each contents page embeds the full entry rows:
title, author, school, location, genre, award, the piece's text ("work"), and editorial and
judge praise, so the individual piece pages are not needed.

Polyphony's robots.txt blocks AI crawlers: open only issues the user picked, never the whole site.
Author bios are not kept (the writers are high-school students).
"""
from __future__ import annotations

import html as htmllib
import json
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]                  # humanizer/
LIBRARY = ROOT / "library" / "polyphony"
CACHE = Path(tempfile.gettempdir()) / "polyphony-cache"
SITE = "https://www.polyphonylit.org/"
USER_AGENT = "Mozilla/5.0 (user-requested page view; one page at a time)"
PAUSE = 3.0
GENRES = {"fiction": "fiction", "creative nonfiction": "nonfiction", "nonfiction": "nonfiction",
          "non-fiction": "nonfiction", "hybrid": "hybrid", "poetry": "poetry"}

_last = [0.0]


def fetch(page: str) -> str:
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{page}.html"
    if f.exists() and f.stat().st_size > 1000:
        return f.read_text(encoding="utf-8")
    wait = PAUSE - (time.monotonic() - _last[0])
    if wait > 0:
        time.sleep(wait)
    r = httpx.get(SITE + page, headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=60)
    _last[0] = time.monotonic()
    r.raise_for_status()
    f.write_text(r.text, encoding="utf-8")
    return r.text


def text_of(fragment) -> str:
    if not isinstance(fragment, str):
        return ""
    t = re.sub(r"<br\s*/?>", "\n", fragment)
    t = re.sub(r"</p\s*>|</h\d\s*>|</li\s*>", "\n\n", t)
    t = htmllib.unescape(re.sub(r"<[^>]+>", "", t)).replace("\u200b", "").replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", t)


def paragraphs(fragment) -> list[str]:
    """Paragraphs of a piece, one per <p> (or per line break inside one long paragraph)."""
    out = []
    for block in re.split(r"\n\s*\n", text_of(fragment)):
        lines = [l.strip() for l in block.split("\n") if l.strip()]
        if lines:
            out.extend(lines)
    return out


def flat(fragment) -> str | None:
    t = re.sub(r"\s+", " ", text_of(fragment)).strip()
    return t or None


def issue_title(html: str) -> str:
    m = re.search(r"<h1\b[^>]*>(.*?)</h1>", html, flags=re.S)
    t = re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip() if m else ""
    return re.sub(r"\s*Table of Contents\s*$", "", t, flags=re.I).replace(" | ", ", ")


def rows(html: str) -> list[dict]:
    """The issue's entry rows from the page's embedded data."""
    dec, found = json.JSONDecoder(), {}
    for m in re.finditer(r'"rows":\[', html):
        try:
            data, _ = dec.raw_decode(html, m.end() - 1)
        except ValueError:
            continue
        for row in data if isinstance(data, list) else []:
            if isinstance(row, dict) and row.get("title") and row.get("author"):
                found.setdefault(row.get("_id") or (row["title"], row["author"]), row)
    return sorted(found.values(), key=lambda r: (not isinstance(r.get("pageOrder"), int), r.get("pageOrder") or 0))


def genre_label(row: dict) -> str | None:
    for key in ("cnf", "genre"):
        if isinstance(row.get(key), str) and row[key].strip():
            return row[key].strip()
    return None


def award_text(row: dict) -> str | None:
    """Award wording only (some rows keep a badge image link or the school in these fields)."""
    parts = []
    for k in ("cas", "award", "seal"):
        p = flat(row.get(k))
        if p and not p.startswith("wix:") and re.search(r"award|winner|runner|honou?rable|contest|prize", p, re.I):
            parts.append(re.sub(r"\s*(Winner|Runner-Up|Honou?rable Mention)", r" \1", p).strip())
    return "; ".join(dict.fromkeys(parts)) or None


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "untitled"


def piece(row: dict, issue: str, page: str) -> dict:
    link = next((v for k, v in row.items() if re.fullmatch(r"link-[\w-]+-title", k) and isinstance(v, str)), None)
    label = genre_label(row)
    paras = paragraphs(row.get("work"))
    inspired = None
    if paras and re.match(r"(Inspired by|After)\b", paras[0]) and len(paras[0].split()) < 15:
        inspired = paras.pop(0)
    return {
        "title": row["title"].strip(),
        "author": row["author"].replace("\xa0", " ").strip(),
        "location": (row.get("location") or "").strip() or None,
        "school": (row.get("school") or "").strip() or None,
        "genre": GENRES.get((label or "").lower(), "unknown"),
        "form": label,
        "genre_source": "Polyphony Lit's own genre label." if label else "Not labelled.",
        "award": award_text(row),
        "inspired_by": inspired,
        "publication": "Polyphony Lit",
        "issue": issue,
        "url": SITE + (link or page).lstrip("/"),
        "downloaded": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rights": "Copyright belongs to the author. Private reference only; do not republish or reuse the text.",
        "paragraphs": paras,
        "editorial_praise": flat(row.get("editorial")),
        "judge_praise": flat(row.get("judges")),
    }


def main(pages: list[str]) -> int:
    grand = 0
    for page in pages:
        try:
            html = fetch(page)
        except httpx.HTTPError as e:
            print(f"== {page}: could not open ({type(e).__name__})")
            continue
        issue, entries = issue_title(html), rows(html)
        prose = [r for r in entries if (genre_label(r) or "").lower() != "poetry"]
        print(f"== {page}: {issue} | {len(entries)} entries, {len(prose)} not poetry")
        for row in prose:
            p = piece(row, issue, page)
            if not p["paragraphs"]:
                print(f"   no text found: {p['title']}")
                continue
            out = LIBRARY / p["genre"] / f"{slug(p['title'])}.json"
            if out.exists() and json.loads(out.read_text(encoding="utf-8")).get("author") != p["author"]:
                out = out.with_name(f"{slug(p['title'])}-{slug(p['author'])}.json")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(p, indent=2, ensure_ascii=False), encoding="utf-8")
            words = sum(len(x.split()) for x in p["paragraphs"])
            grand += 1
            print(f"   {p['genre']:10s} {p['title']} — {p['author']}: {words} words{'  [' + p['award'] + ']' if p['award'] else ''}")
    print(f"DONE: saved {grand} pieces")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    raise SystemExit(main(sys.argv[1:]))
