"""Shared vocabulary for the mentor index: the signals luna extracts from a piece, and the prompt.

Both the indexer (offline) and the search (runtime) import from here, so a library piece and an
input draft are described in exactly the same terms. All signals come from luna; no program
measurement is used.

Signals, in order of importance for matching:
  1. purpose and genre (plus fiction subgenre)
  2. person (point of view)
  3. content: tone, and how much of each building block (conversation, evidence, reasoning, ...)

Editing any list or the prompt changes PROMPT_VERSION's inputs, so the indexer re-profiles
automatically on its next run.
"""
from __future__ import annotations

import hashlib
import json

PURPOSES = ["narrative", "descriptive", "expository", "persuasive"]

GENRES = {
    "creative": ["short story", "flash fiction", "personal essay / memoir", "lyric essay",
                 "humor piece", "dramatic script", "novel excerpt", "hybrid"],
    "argumentative": ["opinion / op-ed", "persuasive essay", "open letter", "debate speech",
                      "critical essay / literary analysis", "book review", "film or arts review",
                      "letter to the editor"],
    "informational": ["news report", "feature", "profile", "explanatory essay"],
}
GENRE_GROUP = {g: group for group, gs in GENRES.items() for g in gs}
POETRY = "poetry"          # not handled: the search returns "unsupported" for poems

FICTION_SUBGENRES = ["realist", "science fiction", "fantasy", "magical realism", "historical",
                     "horror / thriller", "dystopian", "satire"]

PERSONS = ["1st", "2nd", "3rd", "mixed"]

TONES = ["tender", "ironic", "deadpan", "urgent", "elegiac", "playful", "angry", "earnest", "detached"]

LEVELS = ["none", "light", "heavy"]
CONTENT_BLOCKS = {
    "humor": "jokes, comic voice, absurdity",
    "conversation": "dialogue or conversational exchange, including one side of a conversation "
                    "or implied replies, with or without quote marks",
    "evidence": "data, statistics, cited sources, quotations from others, concrete examples offered as proof",
    "reasoning": "argument, explaining why, cause and effect, weighing positions",
    "action": "events shown as they happen, scene by scene",
    "description": "sensory detail, setting, appearance",
    "reflection": "inner thought, looking back, drawing meaning",
    "exposition": "background, summary, explanation of facts",
}

PROFILE_INSTRUCTIONS = """
You label a piece of writing for a mentor-text index. Another writer's draft will later be
matched to pieces written the same WAY. Describe how the piece is written, not what it is about.
Do not judge quality.

Return ONLY a JSON object, no prose, no markdown fences:
{
  "purpose": one of {purposes},
  "genre": one of {genres}, or "poetry" if the piece is a poem (verse with line breaks),
  "fiction_subgenre": one of {subgenres}, or null if the piece is not invented fiction,
  "person": one of {persons},
  "tone": [1 or 2 of {tones}],
  "content": {
{content_lines}
  },
  "representative": "2-4 consecutive sentences copied verbatim that best show how the piece is written"
}

Definitions:
- purpose: the main job of the piece. narrative tells a story; descriptive paints a person, place
  or thing; expository explains or informs; persuasive tries to convince.
- person: 1st = the narrator is "I" or "we" inside the story; 2nd = the text speaks to "you";
  3rd = an outside narrator uses he/she/they. Use "mixed" only if the piece truly switches.
- content: for each building block say how much of the piece is made of it:
  "none" = absent, "light" = present but minor, "heavy" = a main part of the piece.
{content_blocks}
""".strip()


def profile_prompt() -> str:
    genres = [g for gs in GENRES.values() for g in gs]
    lines = ",\n".join(f'    "{k}": one of {json.dumps(LEVELS)}' for k in CONTENT_BLOCKS)
    blocks = "\n".join(f"  - {k}: {v}" for k, v in CONTENT_BLOCKS.items())
    return (PROFILE_INSTRUCTIONS
            .replace("{purposes}", json.dumps(PURPOSES))
            .replace("{genres}", json.dumps(genres))
            .replace("{subgenres}", json.dumps(FICTION_SUBGENRES))
            .replace("{persons}", json.dumps(PERSONS))
            .replace("{tones}", json.dumps(TONES))
            .replace("{content_lines}", lines)
            .replace("{content_blocks}", blocks))


# Changes whenever the prompt or any list changes, so cached profiles from an older prompt are redone.
PROMPT_VERSION = hashlib.sha1(profile_prompt().encode("utf-8")).hexdigest()[:8]


def clean_profile(raw: dict) -> dict:
    """Keep only valid values from luna's JSON; anything off-list becomes None."""
    genres = set(GENRE_GROUP) | {POETRY}
    genre = raw.get("genre") if raw.get("genre") in genres else None
    sub = raw.get("fiction_subgenre") if raw.get("fiction_subgenre") in FICTION_SUBGENRES else None
    tone = [t for t in (raw.get("tone") or []) if t in TONES][:2]
    got = raw.get("content") if isinstance(raw.get("content"), dict) else {}
    content = {k: (got.get(k) if got.get(k) in LEVELS else None) for k in CONTENT_BLOCKS}
    rep = raw.get("representative")
    return {
        "purpose": raw.get("purpose") if raw.get("purpose") in PURPOSES else None,
        "genre": genre,
        "genre_group": GENRE_GROUP.get(genre) if genre != POETRY else POETRY,
        "fiction_subgenre": sub,
        "person": raw.get("person") if raw.get("person") in PERSONS else None,
        "tone": tone,
        "content": content,
        "representative": rep if isinstance(rep, str) else None,
    }
