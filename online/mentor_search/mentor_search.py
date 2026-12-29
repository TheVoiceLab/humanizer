"""Find the best-fitting mentor text for an input draft.

    from mentor_search import best_mentor
    result = best_mentor(open("draft.txt", encoding="utf-8").read())

    python online/mentor_search/mentor_search.py draft.txt

luna labels the draft with the same signals the library was labelled with (mentor_schema.py),
then this module compares the labels. No program measurement is used.

Signals and weights, in order of importance:
  genre  0.45  purpose 0.15, genre 0.20 (same group counts 0.4), fiction subgenre 0.10
  person 0.25  same 1.0, "mixed" vs anything 0.5
  content 0.30 tone overlap 25%, building-block levels (none/light/heavy) 75%

Score is absolute 0-100: >=75 strong, 55-74 usable, <55 no good match (the closest is still
reported). Poems are not handled and return band "unsupported".
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]                               # humanizer/
INDEX_FILE = ROOT / "library" / "index" / "mentor_index.json"
sys.path.insert(0, str(ROOT / "offline" / "indexer"))
import mentor_schema as ms             # noqa: E402
import luna                            # noqa: E402

WEIGHTS = {"purpose": 0.15, "genre": 0.20, "subgenre": 0.10, "person": 0.25,
           "tone": 0.30 * 0.25, "content": 0.30 * 0.75}
SAME_GROUP = 0.4
STRONG, USABLE = 75, 55
_LEVEL = {"none": 0, "light": 1, "heavy": 2}

_INDEX = None


def _load() -> dict:
    global _INDEX
    if _INDEX is None:
        _INDEX = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    return _INDEX


# ---- per-signal similarity, each 0..1 (None = signal not applicable, weight is redistributed) ---

def _purpose(q, c):
    return None if not (q["purpose"] and c["purpose"]) else float(q["purpose"] == c["purpose"])


def _genre(q, c):
    if not (q["genre"] and c["genre"]):
        return None
    if q["genre"] == c["genre"]:
        return 1.0
    return SAME_GROUP if q["genre_group"] == c["genre_group"] else 0.0


def _subgenre(q, c):
    a, b = q["fiction_subgenre"], c["fiction_subgenre"]
    if not a and not b:
        return None                       # neither is invented fiction: not applicable
    return float(a == b)                  # one fiction and one not, or different subgenres -> 0


def _person(q, c):
    a, b = q["person"], c["person"]
    if not (a and b):
        return None
    if a == b:
        return 1.0
    return 0.5 if "mixed" in (a, b) else 0.0


def _tone(q, c):
    a, b = set(q["tone"] or []), set(c["tone"] or [])
    return len(a & b) / len(a | b) if a and b else None


def _content(q, c):
    sims = []
    for k in ms.CONTENT_BLOCKS:
        a, b = q["content"].get(k), c["content"].get(k)
        if a in _LEVEL and b in _LEVEL:
            sims.append(1 - abs(_LEVEL[a] - _LEVEL[b]) / 2)
    return sum(sims) / len(sims) if sims else None


PARTS = {"purpose": _purpose, "genre": _genre, "subgenre": _subgenre, "person": _person,
         "tone": _tone, "content": _content}


def _score(q: dict, c: dict) -> tuple[float, dict]:
    parts = {k: f(q, c) for k, f in PARTS.items()}
    used = {k: v for k, v in parts.items() if v is not None}
    total_w = sum(WEIGHTS[k] for k in used)
    score = 100 * sum(WEIGHTS[k] * v for k, v in used.items()) / total_w if total_w else 0.0
    return round(score, 1), parts


def _band(score: float) -> str:
    return "strong" if score >= STRONG else "usable" if score >= USABLE else "no_match"


def _diff(q: dict, c: dict) -> dict:
    """Signal-by-signal comparison, for the internal reasoning record."""
    out = {k: {"draft": q[k], "mentor": c[k]} for k in ("purpose", "genre", "fiction_subgenre", "person", "tone")}
    out["content"] = {k: {"draft": q["content"].get(k), "mentor": c["content"].get(k)}
                      for k in ms.CONTENT_BLOCKS if q["content"].get(k) != c["content"].get(k)}
    return out


def best_mentor(text: str, top_k: int = 5, profile: dict | None = None) -> dict:
    """Label `text` with luna and return the best mentor. Pass `profile` to reuse a labelling."""
    index = _load()
    q = profile or luna.label(text)
    if q["genre"] == ms.POETRY:
        return {"match": None, "band": "unsupported", "reason": "poetry is not handled", "draft": q}

    ranked = sorted(((*_score(q, c), pid, c) for pid, c in index["pieces"].items()),
                    key=lambda r: -r[0])
    if not ranked:
        return {"match": None, "band": "no_match", "reason": "empty index", "draft": q}

    score, parts, pid, c = ranked[0]
    band = _band(score)
    return {
        "match": None if band == "no_match" else pid,
        "closest": pid,
        "title": c.get("title"),
        "score": score,
        "band": band,
        "parts": {k: (None if v is None else round(v, 2)) for k, v in parts.items()},
        "differences": _diff(q, c),
        "draft": q,
        "candidates": [{"id": p, "title": cc.get("title"), "score": s} for s, _, p, cc in ranked[:top_k]],
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    txt = Path(sys.argv[1]).read_text(encoding="utf-8")
    print(json.dumps(best_mentor(txt), indent=2, ensure_ascii=False))
