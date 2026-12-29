"""Measurable features of a piece of writing, computed by program (no AI).

Shared by the offline indexer and the runtime search, so a library piece and a query essay
are measured the same way. Everything here is counting and arithmetic: exact, free, instant.
The meaning layer (summary, themes, techniques) is added separately by an AI call.

A "piece" is either plain text or a list of paragraphs. Section-break paragraphs made only of
symbols (#, ***, ---) are ignored.
"""
from __future__ import annotations

import re

WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")
BREAK = re.compile(r"^\s*[^\w\s]{1,10}\s*$")           # a line of only symbols, e.g. # or ***
SENT_SPLIT = re.compile(r"(?<=[.!?…])[\"”’)]?\s+")

FIRST = {"i", "me", "my", "mine", "we", "us", "our", "ours"}
SECOND = {"you", "your", "yours", "yourself", "yourselves"}
THIRD = {"he", "him", "his", "she", "her", "hers", "they", "them", "their", "theirs"}

FUNCTION = set("""a an the and or but nor so yet for of in on at to from by with without about above
below over under into onto out up down off through between among around after before during since
until while as than then there here this that these those it its i me my we you he she they is am are
was were be been being have has had do does did will would shall should can could may might must not
no all any each every some such both either neither one other another if because though although
whether only even still again ever never now just very too also""".split())


def paragraphs(piece) -> list[str]:
    if isinstance(piece, list):
        paras = [str(p).strip() for p in piece]
    else:
        text = str(piece)
        if "\n\n" in text:
            paras = [p.strip() for p in re.split(r"\n\s*\n", text)]
        else:
            # Single block (e.g. pasted text): treat each line as a paragraph, so
            # sentences-per-paragraph stays meaningful.
            paras = [l.strip() for l in text.splitlines()]
    return [p for p in paras if p and not BREAK.match(p)]


def sentences(text: str) -> list[str]:
    return [s for s in SENT_SPLIT.split(text) if WORD.search(s)]


def _band(value: float, low: float, high: float) -> str:
    return "none" if value <= low else "heavy" if value >= high else "light"


def measure(piece) -> dict:
    """All the program-computed features of one piece."""
    paras = paragraphs(piece)
    text = "\n".join(paras)
    words = WORD.findall(text)
    n_words = len(words) or 1
    lower = [w.lower() for w in words]

    sents = [s for p in paras for s in sentences(p)]
    lengths = [len(WORD.findall(s)) for s in sents] or [0]
    n_sent = len(lengths)
    mean = sum(lengths) / n_sent
    sd = (sum((x - mean) ** 2 for x in lengths) / n_sent) ** 0.5

    quoted = sum(len(WORD.findall(q)) for q in re.findall(r"[“\"]([^”\"]*)[”\"]", text))
    dialogue_share = quoted / n_words

    first = sum(w in FIRST for w in lower) / n_words
    second = sum(w in SECOND for w in lower) / n_words
    third = sum(w in THIRD for w in lower) / n_words
    pov = max([("first", first), ("second", second), ("third", third)], key=lambda x: x[1])[0]

    past = sum(w.endswith("ed") for w in lower) + sum(
        w in {"was", "were", "had", "did", "said", "came", "went", "saw", "told", "felt", "knew"} for w in lower)
    pres = sum(w in {"is", "are", "am", "do", "does", "has", "say", "says", "comes", "come", "see", "feel", "know"}
               for w in lower)
    past_share = past / (past + pres) if (past + pres) else 0.5

    content = sum(w not in FUNCTION for w in lower) / n_words
    short = sum(x <= 8 for x in lengths) / n_sent
    long = sum(x >= 25 for x in lengths) / n_sent

    # Form tags that rules can decide confidently.
    monologue = dialogue_share < 0.02 and first + second > 0.04        # one voice, little quoted speech
    second_person = second >= 0.03 and second > first                   # sustained "you" address
    section_divided = _has_section_breaks(piece)

    return {
        "words": len(words),
        "length_band": "flash" if len(words) < 700 else "short" if len(words) < 1500 else "long",
        "avg_sentence": round(mean, 2),
        "sentence_sd": round(sd, 2),
        "short_sentence_share": round(short, 3),
        "long_sentence_share": round(long, 3),
        "sentences_per_paragraph": round(n_sent / max(1, len(paras)), 2),
        "lexical_density": round(content, 3),
        "dialogue_share": round(dialogue_share, 3),
        "dialogue_band": _band(dialogue_share, 0.02, 0.12),
        "pov": pov,
        "pov_shares": {"first": round(first, 3), "second": round(second, 3), "third": round(third, 3)},
        "second_person_address": second_person,
        "past_share": round(past_share, 3),
        "tense": "past" if past_share >= 0.6 else "present" if past_share <= 0.4 else "mixed",
        "monologue": monologue,
        "section_divided": section_divided,
        "paragraphs": len(paras),
    }


def _has_section_breaks(piece) -> bool:
    if isinstance(piece, list):
        return any(BREAK.match(str(p).strip()) for p in piece)
    return any(BREAK.match(l.strip()) for l in str(piece).splitlines())


# Features compared as scaled distances at search time, with how much each normally varies
# across the library (filled in by the indexer from the actual library; these are fallbacks).
STYLE_KEYS = ["avg_sentence", "sentence_sd", "short_sentence_share", "sentences_per_paragraph",
              "lexical_density"]
STYLE_SPREAD_FALLBACK = {"avg_sentence": 4.0, "sentence_sd": 3.0, "short_sentence_share": 0.15,
                         "sentences_per_paragraph": 2.0, "lexical_density": 0.05}


if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path

    for path in sys.argv[1:]:
        text = Path(path).read_text(encoding="utf-8")
        print(path)
        print(json.dumps(measure(text), indent=2, ensure_ascii=False))
