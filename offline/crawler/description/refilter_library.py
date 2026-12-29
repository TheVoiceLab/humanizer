"""Re-apply the description filter to the saved library without downloading or re-parsing pages.

    python offline/crawler/description/refilter_library.py

Drops snippets the current is_commentary() rule rejects, renumbers them, removes pages left
empty, and rebuilds library/description/index.json.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crawl_descriptionari import LIBRARY, SITE, is_commentary  # noqa: E402


def main() -> int:
    removed = 0
    index: dict[str, dict] = {}
    for f in sorted(LIBRARY.glob("*/*.json")):
        record = json.loads(f.read_text(encoding="utf-8"))
        kept = [s for s in record["snippets"] if not is_commentary(s["text"])]
        removed += len(record["snippets"]) - len(kept)
        if not kept:
            f.unlink()
            continue
        for i, s in enumerate(kept, 1):
            s["n"] = i
        record["snippets"] = kept
        f.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        folder = f.parent.name
        index.setdefault(folder, {"book": record["book"], "pages": {}})["pages"][f.stem] = {
            "title": record["title"], "snippets": len(kept), "words": sum(s["words"] for s in kept)}
    total = sum(p["snippets"] for b in index.values() for p in b["pages"].values())
    summary = {
        "source": SITE, "author": "Angela Abraham",
        "note": "Private reference library. The writing belongs to its author; do not republish.",
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "books": len(index), "pages": sum(len(b["pages"]) for b in index.values()), "snippets": total,
        "by_book": {k: {"book": v["book"], "pages": len(v["pages"]),
                        "snippets": sum(p["snippets"] for p in v["pages"].values())} for k, v in sorted(index.items())},
        "index": index,
    }
    (LIBRARY / "index.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"removed {removed} non-description snippets; library now {total} snippets, "
          f"{summary['pages']} pages, {summary['books']} books")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
