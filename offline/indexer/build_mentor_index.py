"""Build the mentor-text index from the library. Every signal comes from luna.

    python offline/indexer/build_mentor_index.py                 # new or changed pieces only
    python offline/indexer/build_mentor_index.py --rebuild       # re-label everything
    python offline/indexer/build_mentor_index.py --workers 6     # parallel luna calls (default 4)

For each JSON piece in library/essay and library/polyphony, luna returns the signals defined in
mentor_schema.py (purpose, genre, fiction subgenre, person, tone, content levels) plus a
representative snippet.

Output: library/index/mentor_index.json
Cache:  library/index/ai_cache/<text hash>-<prompt version>.json
A piece is sent to luna only if its text or the prompt changed, so adding new mentor texts
costs one call per new piece.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mentor_schema as ms             # noqa: E402
import luna                            # noqa: E402

ROOT = Path(__file__).resolve().parents[2]          # humanizer/
LIBRARY = ROOT / "library"
SOURCES = [LIBRARY / "essay", LIBRARY / "polyphony"]
OUT_DIR = LIBRARY / "index"
CACHE = OUT_DIR / "ai_cache"
FAILED = CACHE / "failed"


def pieces():
    for src in SOURCES:
        for f in sorted(src.rglob("*.json")):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if isinstance(d, dict) and isinstance(d.get("paragraphs"), list) and d["paragraphs"]:
                yield f, d


def piece_id(path: Path) -> str:
    return path.relative_to(LIBRARY).with_suffix("").as_posix()


def text_of(d: dict) -> str:
    return "\n\n".join(d["paragraphs"])


def cache_file(text: str) -> Path:
    h = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
    return CACHE / f"{h}-{ms.PROMPT_VERSION}.json"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rebuild", action="store_true", help="re-label every piece")
    p.add_argument("--workers", type=int, default=4, help="parallel luna calls")
    args = p.parse_args()

    CACHE.mkdir(parents=True, exist_ok=True)
    FAILED.mkdir(parents=True, exist_ok=True)

    all_pieces = [(piece_id(f), d) for f, d in pieces()]
    profiles, todo = {}, []
    for pid, d in all_pieces:
        cf = cache_file(text_of(d))
        if cf.exists() and not args.rebuild:
            profiles[pid] = json.loads(cf.read_text(encoding="utf-8"))
        else:
            todo.append((pid, d, cf))
    print(f"{len(all_pieces)} pieces: {len(profiles)} cached, {len(todo)} to label "
          f"(prompt {ms.PROMPT_VERSION}, model {luna.model_name()})", flush=True)

    failed = {}

    def work(item):
        pid, d, cf = item
        prof = luna.label(text_of(d), log=lambda m: print(f"  [{pid}] {m}", flush=True))
        cf.write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")
        return pid, prof

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(work, it): it for it in todo}
        for n, fut in enumerate(as_completed(futures), 1):
            pid, _, cf = futures[fut]
            try:
                _, prof = fut.result()
                profiles[pid] = prof
                print(f"  {n}/{len(todo)} labelled {pid}", flush=True)
            except luna.LunaError as e:
                failed[pid] = str(e)
                (FAILED / f"{cf.stem}.txt").write_text(e.raw or "(empty)", encoding="utf-8")
                print(f"  {n}/{len(todo)} FAILED {pid}: {e}", flush=True)

    index = {}
    for pid, d in all_pieces:
        if pid in profiles:
            index[pid] = {"id": pid, "title": d.get("title"), **profiles[pid]}

    meta = {"pieces": len(index), "model": luna.model_name(), "prompt_version": ms.PROMPT_VERSION,
            "failed": failed}
    (OUT_DIR / "mentor_index.json").write_text(
        json.dumps({"meta": meta, "pieces": index}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Indexed {len(index)} pieces -> {(OUT_DIR / 'mentor_index.json').relative_to(ROOT)}; "
          f"failed {len(failed)}: {sorted(failed)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
