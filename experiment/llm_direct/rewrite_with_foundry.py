"""Style-transfer rewriter using Azure AI Foundry (copied from hope_in_steps/writing, adapted).

Rewrites a SOURCE text in the style of a SAMPLE text. The prompts contain nothing specific
to a particular story: all calibration (vocabulary level, rare-word examples, names, numbers,
section breaks) is measured from the two input files.

Differences from the original:
  - Strict vocabulary: the rare-word rate AND the unique rare-word rate are required targets,
    measured and revised like sentence structure (the original treated rare words as optional).
  - Up to --max-revisions targeted revisions (default 2); the version closest to SAMPLE is kept.
  - Defaults point at this folder: responses-to-love.txt (SAMPLE), the-lights-out-there.txt
    (SOURCE), model gpt-6-luna, output luna.txt.

Flow:
  1. Rewrite: one call that rebuilds SOURCE in SAMPLE's style, with SAMPLE's measured profile.
  2. Measure locally: sentence structure (length, spread, short/long share), paragraphing,
     word density, rare-word rate, unique rare-word rate.
  3. Revise while any measure is outside tolerance, listing exactly what is off.

Definitions (proper nouns excluded):
  rare word              a word with zipf frequency < 3.5 (wordfreq), i.e. under ~3 per million
  rare-word rate         rare word occurrences / all words
  unique rare-word rate  distinct rare words / all words

Settings: FOUNDRY_API_KEY, FOUNDRY_OPENAI_ENDPOINT from experiment/.env if present, else from
hope_in_steps/writing/.env.

Examples (run from the repository root):
  python experiment/rewrite_with_foundry.py                                   # luna -> luna.txt
  python experiment/rewrite_with_foundry.py --model DeepSeek-V4-Pro --output experiment/deepseek.txt
"""
from __future__ import annotations

import argparse
import difflib
import os
import re
import sys
import textwrap
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI
from wordfreq import zipf_frequency

HERE = Path(__file__).resolve().parent
ENV_FILE = next((p for p in (HERE / ".env",
                             Path(r"C:\Users\minru\PycharmProjects\hope_in_steps\hope_in_steps\writing\.env"))
                 if p.is_file()), HERE / ".env")

DEFAULT_OPENAI_ENDPOINT = "https://asr-research.openai.azure.com/openai/v1/"
DEFAULT_MODEL = "gpt-6-luna"

RARE_ZIPF = 3.5            # "rare" = under about 3 occurrences per million words of English
MAX_SAME_WORDING = 0.85    # above this, the result is still mostly SOURCE's own wording
MIN_LENGTH_RATIO = 0.97    # a rewrite may be slightly shorter (one exact word can replace a phrase)

# How far a measure may be from SAMPLE before the revision call is used for it.
# Each entry: (metric key, tolerance, kind) where kind "abs" compares raw values and
# "rel" compares as a fraction of SAMPLE's value.
TOLERANCES = [
    ("avg sentence length (words)", 0.15, "rel"),
    ("sentence-length spread (std dev)", 0.25, "rel"),
    ("short sentences (<=8 words)", 0.08, "abs"),
    ("long sentences (>=25 words)", 0.05, "abs"),
    ("sentences per paragraph", 0.35, "rel"),
    ("lexical density (content words)", 0.04, "abs"),
    ("rare-word rate", 0.15, "rel"),
    ("unique rare-word rate", 0.15, "rel"),
]

# ---------------------------------------------------------------------------------------------
# Prompts. General: they describe the task, never a particular story. Placeholders in {braces}
# are filled from measurements of SAMPLE and SOURCE.
# ---------------------------------------------------------------------------------------------

REWRITE_INSTRUCTIONS = """
You are an expert literary editor performing style transfer.

You receive two texts:
- SAMPLE: the style reference. Study it closely: its narrative point of view and tense,
  sentence length and variety, sentence architecture, paragraphing, rhythm, punctuation
  habits, how it renders dialogue, density of concrete sensory detail, use of imagery and
  figurative language, emotional register, and its vocabulary level.
- SOURCE: the text to rewrite. It supplies all of the content.

Produce SOURCE's complete content written the way SAMPLE's author would write it. The goal
is prose that reads more naturally and more vividly than SOURCE: alive with specific,
concrete, sensory detail, never stiff, padded, or overwritten.

STYLE PROFILE, measured from the texts (match SAMPLE's column):
{profile}

CONTENT: keep all of it
1. Keep every event, action, fact, person, place, object, number, date, sequence, piece of
   dialogue, and emotional beat in SOURCE, in the same order. Do not summarize, condense,
   skip, or merge anything away.
2. Keep names and proper nouns exactly as SOURCE spells them.
3. Keep SOURCE's section-break lines (such as #, ***, or ---) exactly, each on its own line
   between blank lines, where they are. Do not replace them with SAMPLE's kind of section
   headings, and do not drop them.
4. Do not invent facts, events, people, memories, motives, or outcomes. You may render what
   SOURCE describes more vividly and concretely, but every image must be grounded in
   something SOURCE contains.
5. Keep the meaning of every spoken line. Present dialogue the way SAMPLE presents it.

STYLE: transform all of it
1. Rebuild every sentence in SAMPLE's manner. Returning SOURCE's sentences unchanged or
   lightly edited is a failure. Only dialogue, quoted text, and very short fragments may
   keep their original wording.
2. Keep SOURCE's tense and point of view exactly. If SOURCE is told in the past tense, the
   rewrite stays in the past tense, even if SAMPLE uses the present. Take only SAMPLE's
   sentence structure, style and vocabulary level, never its tense.
3. Match SAMPLE's sentence variation: its average sentence length, how widely lengths vary,
   and its share of short and long sentences (see the profile). Vary length deliberately,
   setting short sentences against long ones, as SAMPLE does. Match how clauses are built and
   joined, and SAMPLE's punctuation.
4. Match SAMPLE's paragraphing (sentences per paragraph in the profile): if SAMPLE writes in
   full paragraphs and SOURCE in fragments, build paragraphs; keep short standalone lines
   only where SAMPLE would use them.
5. Match SAMPLE's word density (lexical density in the profile): as much concrete, specific
   content per sentence, with no filler, and SAMPLE's level of sensory detail and imagery.
6. Read every sentence back as a reader would. It must sound natural and vivid in context.

VOCABULARY: a required target (see the profile)
- Match SAMPLE's rare-word rate ({sample_rate}; SOURCE is {source_rate}) and its unique
  rare-word rate ({sample_unique}; SOURCE is {source_unique}). A rare word here is one used
  less than about 3 times per million words of English. The unique rate counts each distinct
  rare word once, so reach the target with many different exact words, not one word repeated.
- SAMPLE's own uncommon words show its level: {sample_examples}.
- Get there with exact, concrete verbs, nouns and adjectives that fit the sense and register,
  the way SAMPLE does. Never use a word in the wrong sense or let a sentence read as a
  thesaurus swap.
- Do not copy SAMPLE's distinctive phrases or images. Use its level, not its words.

OUTPUT
Return only the complete rewritten text, with no title, preface, notes, or Markdown.
""".strip()

REVISE_INSTRUCTIONS = """
You are an expert literary editor revising a style-transfer rewrite.

You receive SAMPLE (the style reference), SOURCE (the original text), and DRAFT (SOURCE
rewritten in SAMPLE's style). DRAFT has been measured against SAMPLE:

{profile}

These measures are still off and must be fixed:
{fixes}

Revise DRAFT so every measure moves to SAMPLE's value:
- Sentence length and variation: combine or split sentences as needed, so the mix of short
  and long sentences matches SAMPLE. Do not just swap words inside the existing sentences.
- Paragraphing: regroup sentences into paragraphs of SAMPLE's typical size.
- Vocabulary (required): move the rare-word rate and the unique rare-word rate to SAMPLE's
  values with exact, concrete words at SAMPLE's level ({sample_examples}). Raise the unique
  rate with different words, not repeats. Replace any rare word that is used in the wrong
  sense or sounds forced with a better-fitting one.
- Word density: tighten filler or add concrete detail grounded in SOURCE, as SAMPLE does.

Keep all of SOURCE's content: every event, fact, person, name, number, sequence, spoken
line's meaning, emotional beat, and section-break line. Use SOURCE to check nothing is lost.
Do not invent anything SOURCE does not support. Keep SOURCE's tense and point of view exactly; never switch to SAMPLE's tense.

Return only the complete revised text, with no notes or Markdown.
""".strip()

# ---------------------------------------------------------------------------------------------
# Measurements taken from the input texts
# ---------------------------------------------------------------------------------------------

WORD_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")
BREAK_RE = re.compile(r"^\s*[^\w\s]{1,10}\s*$")  # a line of only symbols, like #, ***, ---


def _base(word: str) -> str:
    """Drop a possessive ending: Leon's / Leon’s -> Leon."""
    return re.sub(r"['’]s$", "", word)


def proper_nouns(text: str) -> set[str]:
    """Words that only ever appear capitalized and not just at the start of a sentence."""
    lower_seen = {_base(w).lower() for w in WORD_RE.findall(text) if w[0].islower()}
    found = set()
    for m in WORD_RE.finditer(text):
        w = _base(m.group())
        if not w[0].isupper() or w.lower() in lower_seen or w in ("I",):
            continue
        before = text[:m.start()].rstrip()
        if before and before[-1] not in ".!?\"“”:\n" and not before.endswith("#"):
            found.add(w)
    return found


def _words(text: str, exclude: set[str]) -> list[str]:
    ex = {e.lower() for e in exclude}
    return [w.lower() for w in WORD_RE.findall(text) if w.lower().split("'")[0] not in ex
            and w.lower().split("’")[0] not in ex]


def rare_rate(text: str, exclude: set[str]) -> float:
    """Share of words (excluding proper nouns) that are uncommon in English."""
    words = _words(text, exclude)
    return sum(zipf_frequency(w, "en") < RARE_ZIPF for w in words) / len(words) if words else 0.0


def unique_rare_rate(text: str, exclude: set[str]) -> float:
    """Distinct uncommon words (excluding proper nouns) per word of text."""
    words = _words(text, exclude)
    return len({w for w in words if zipf_frequency(w, "en") < RARE_ZIPF}) / len(words) if words else 0.0


def rare_examples(text: str, exclude: set[str], n: int = 25) -> str:
    """The sample's own uncommon words, most distinctive first."""
    seen, out = set(), []
    for w in sorted(set(_words(text, exclude)), key=lambda w: zipf_frequency(w, "en")):
        f = zipf_frequency(w, "en")
        if 1.5 <= f < RARE_ZIPF and len(w) > 3 and w not in seen:  # skip typos/very obscure
            seen.add(w)
            out.append(w)
    return ", ".join(out[:n])


FUNCTION_WORDS = set("""
a an the and or but nor so yet for of in on at to from by with without about above below over
under into onto out up down off through between among around after before during since until
while as than then there here this that these those it its i me my mine we us our you your he
him his she her they them their what which who whom whose when where why how if because though
although whether not no all any each every some such both either neither one other another is
am are was were be been being have has had do does did will would shall should can could may
might must just very too also only even still again ever never now
""".split())


def _sentences(paragraph: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?…])[\"”’]?\s+", paragraph) if WORD_RE.search(s)]


def paragraphs(text: str) -> list[str]:
    """Split into paragraphs whether a text separates them with blank lines or puts one
    paragraph per line. A line that ends mid-sentence is treated as wrapped and joined."""
    paras, current = [], []
    for line in text.splitlines():
        s = line.strip()
        # A heading: a short standalone line without end punctuation (title, author, section
        # name). It isn't a sentence, so it is left out of the measurements.
        if (s and not current and not re.search(r"[.!?…:;,\"”’)—-]$", s) and len(s.split()) <= 6
                and not BREAK_RE.match(s)):
            continue
        if not s or BREAK_RE.match(s):
            if current:
                paras.append(" ".join(current))
                current = []
            continue
        current.append(s)
        if re.search(r"[.!?…:][\"”’)]*$", s):  # sentence ends at the line end: paragraph ends
            paras.append(" ".join(current))
            current = []
    if current:
        paras.append(" ".join(current))
    return paras


def style_profile(text: str, exclude: set[str]) -> dict[str, float]:
    """Measurable features of a text's style."""
    paras = paragraphs(text)
    sentences = [s for p in paras for s in _sentences(p)]
    lengths = [len(WORD_RE.findall(s)) for s in sentences] or [0]
    n = len(lengths)
    mean = sum(lengths) / n
    sd = (sum((x - mean) ** 2 for x in lengths) / n) ** 0.5
    words = [w.lower() for w in WORD_RE.findall(text)]
    return {
        "avg sentence length (words)": mean,
        "sentence-length spread (std dev)": sd,
        "short sentences (<=8 words)": sum(x <= 8 for x in lengths) / n,
        "long sentences (>=25 words)": sum(x >= 25 for x in lengths) / n,
        "sentences per paragraph": n / max(1, len(paras)),
        "lexical density (content words)": sum(w not in FUNCTION_WORDS for w in words) / max(1, len(words)),
        "rare-word rate": rare_rate(text, exclude),
        "unique rare-word rate": unique_rare_rate(text, exclude),
    }


def _fmt(key: str, v: float) -> str:
    return f"{v:.0%}" if ("sentences (" in key or "density" in key or "rate" in key) else f"{v:.1f}"


def profile_table(columns: dict[str, dict[str, float]]) -> str:
    names = list(columns)
    keys = list(next(iter(columns.values())))
    width = max(len(k) for k in keys)
    head = f"  {'':<{width}}  " + "  ".join(f"{n:>8}" for n in names)
    rows = [f"  {k:<{width}}  " + "  ".join(f"{_fmt(k, columns[n][k]):>8}" for n in names) for k in keys]
    return "\n".join([head, *rows])


def numbers_in(text: str) -> set[str]:
    return set(re.findall(r"\b\d[\d,.:/-]*\d\b|\b\d\b", text))


def break_lines(text: str) -> list[str]:
    return [l.strip() for l in text.splitlines() if BREAK_RE.match(l)]


# ---------------------------------------------------------------------------------------------
# Model calls and formatting
# ---------------------------------------------------------------------------------------------

def remove_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```[a-z]*\s*\n", "", text, flags=re.I)
    text = re.sub(r"\n```\s*$", "", text)
    return text.strip()


def model_call(client: OpenAI, model: str, instructions: str, user_input: str) -> str:
    """Responses API, falling back to Chat Completions for models that don't support it."""
    try:
        r = client.responses.create(model=model, instructions=instructions, input=user_input,
                                    max_output_tokens=32_000)
        text = r.output_text or ""
    except Exception as e:
        print(f"  Responses API unavailable for {model} ({type(e).__name__}); using Chat Completions.",
              flush=True)
        r = client.chat.completions.create(
            model=model, max_tokens=32_000,
            messages=[{"role": "system", "content": instructions}, {"role": "user", "content": user_input}])
        text = r.choices[0].message.content or ""
    text = remove_fences(re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I))
    if not text:
        raise RuntimeError("The model returned no text.")
    return text


def hard_wrap(text: str, width: int) -> str:
    """Wrap paragraphs at `width` without changing words; keep section-break lines; drop stray
    breaks at the very start or end."""
    # Give section-break lines their own block so wrapping never folds them into prose.
    text = "\n".join(f"\n{l.strip()}\n" if BREAK_RE.match(l) else l for l in text.splitlines())
    blocks = [" ".join(b.split()) for b in re.split(r"\n\s*\n", text) if b.strip()]
    while blocks and BREAK_RE.match(blocks[0]):
        blocks.pop(0)
    while blocks and BREAK_RE.match(blocks[-1]):
        blocks.pop()
    if width <= 0:
        return "\n\n".join(blocks) + "\n"
    return "\n\n".join(b if BREAK_RE.match(b) else
                       textwrap.fill(b, width, break_long_words=False, break_on_hyphens=False)
                       for b in blocks) + "\n"


# ---------------------------------------------------------------------------------------------
# Checks (all derived from SOURCE, nothing story-specific)
# ---------------------------------------------------------------------------------------------

def validate(source: str, result: str, target: float, names: set[str]) -> list[str]:
    problems = []
    if break_lines(result) != break_lines(source):
        problems.append(f"section breaks differ: source {len(break_lines(source))}, "
                        f"result {len(break_lines(result))}")
    s_words, r_words = len(source.split()), len(result.split())
    if r_words < s_words * MIN_LENGTH_RATIO:
        problems.append(f"much shorter than source ({r_words} vs {s_words} words)")
    same = difflib.SequenceMatcher(None, source.lower().split(), result.lower().split(),
                                   autojunk=False).ratio()
    if same > MAX_SAME_WORDING:
        problems.append(f"not rewritten: {same:.0%} of the wording matches the source")
    flat = " ".join(result.split())
    missing_names = sorted(n for n in names if n not in flat)
    if missing_names:
        problems.append(f"names missing: {', '.join(missing_names)}")
    missing_nums = sorted(numbers_in(source) - numbers_in(result))
    if missing_nums:
        problems.append(f"numbers missing: {', '.join(missing_nums)}")
    return problems


def _off(have: float, want: float, tol: float, kind: str) -> bool:
    gap = abs(have - want) / want if kind == "rel" and want else abs(have - want)
    return gap > tol


def style_gaps(result: dict[str, float], sample: dict[str, float]) -> list[str]:
    """Core style measures still outside tolerance, worded as instructions for the revision."""
    fixes = []
    for key, tol, kind in TOLERANCES:
        want, have = sample[key], result[key]
        if _off(have, want, tol, kind):
            direction = "raise" if have < want else "lower"
            fixes.append(f"- {key}: {_fmt(key, have)} now; {direction} it to about {_fmt(key, want)}.")
    return fixes


def distance(result: dict[str, float], sample: dict[str, float], source: dict[str, float]) -> float:
    """How far a text is from SAMPLE, each measure scaled by SOURCE's own distance from SAMPLE
    (0 = identical to SAMPLE, about 1 per measure = no closer than SOURCE). All measures,
    including both rare-word rates, count equally."""
    total = 0.0
    for key, tol, kind in TOLERANCES:
        # Scale by SOURCE's gap, but never below the tolerance: where SOURCE already matches
        # SAMPLE (e.g. both 3% long sentences), a tiny gap must not dominate the total.
        allowed = tol * abs(sample[key]) if kind == "rel" else tol
        span = max(abs(source[key] - sample[key]), allowed) or 1.0
        total += abs(result[key] - sample[key]) / span
    return total


# ---------------------------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------------------------

MODELS = ["gpt-6-luna", "gpt-6.2-sol", "DeepSeek-V4-Pro"]
OUTPUT_NAMES = {"gpt-6-luna": "rewrite.luna", "gpt-6.2-sol": "rewrite.sol",
                "DeepSeek-V4-Pro": "rewrite.deepseek"}


def arguments() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sample", type=Path, default=HERE / "responses-to-love.txt", help="style reference")
    p.add_argument("--source", type=Path, default=HERE / "the-lights-out-there.txt", help="text to rewrite")
    p.add_argument("--models", nargs="+", default=MODELS,
                   help=f"Foundry deployments to run in parallel (default: {' '.join(MODELS)})")
    p.add_argument("--max-revisions", type=int, default=2,
                   help="targeted revisions per model while measures are off (0 = one call only)")
    p.add_argument("--width", type=int, default=80, help="wrap width; 0 = no wrapping")
    p.add_argument("--name", default=None,
                   help="output prefix: --name elon writes elon.luna.txt, elon.sol.txt, elon.deepseek.txt "
                        "(default: rewrite.luna, rewrite.sol, rewrite.deepseek)")
    args = p.parse_args()
    global OUTPUT_PREFIX
    OUTPUT_PREFIX = args.name
    return args


OUTPUT_PREFIX = None


def output_for(model: str) -> Path:
    short = OUTPUT_NAMES.get(model, f"rewrite.{model}").split(".", 1)[1]
    if OUTPUT_PREFIX:
        return HERE / f"{OUTPUT_PREFIX}.{short}.txt"
    return HERE / OUTPUT_NAMES.get(model, f"rewrite.{model}")


def fill(template: str, **values: str) -> str:
    for k, v in values.items():
        template = template.replace("{" + k + "}", v)
    return template


def better(new: tuple, old: tuple) -> bool:
    """(distance, problems) pairs: fewer content problems wins, then the smaller distance."""
    return (len(new[1]), new[0]) < (len(old[1]), old[0])


def run_model(model: str, client: OpenAI, sample: str, source: str, ctx: dict, args) -> dict:
    """Rewrite with one model, revise up to --max-revisions times, save the closest version."""
    def log(msg: str) -> None:
        print(f"[{model}] {msg}", flush=True)

    sp, srcp, excluded, names = ctx["sample_profile"], ctx["source_profile"], ctx["excluded"], ctx["names"]
    output = output_for(model)

    log("call 1: rewriting…")
    text = hard_wrap(model_call(client, model, fill(REWRITE_INSTRUCTIONS, **ctx["values"]),
                                f"<SAMPLE>\n{sample}\n</SAMPLE>\n\n<SOURCE>\n{source}\n</SOURCE>"),
                     args.width)
    prof = style_profile(text, excluded)
    best = (text, prof, validate(source, text, 0.0, names))
    log(f"  distance {distance(prof, sp, srcp):.2f} (source {distance(srcp, sp, srcp):.2f}); "
        f"{len(style_gaps(prof, sp))} measures off; content: {'; '.join(best[2]) or 'pass'}")

    for n in range(1, args.max_revisions + 1):
        text, prof, problems = best
        fixes = style_gaps(prof, sp) + [
            f"- {p}. Rebuild far more of the sentences in SAMPLE's manner; do not copy SOURCE's wording."
            if p.startswith("not rewritten") else f"- content: {p}; restore it from SOURCE."
            for p in problems]
        if not fixes:
            break
        log(f"call {n + 1}: revising {len(fixes)} items:\n    " + "\n    ".join(fixes))
        revised = hard_wrap(model_call(
            client, model,
            fill(REVISE_INSTRUCTIONS, fixes="\n".join(fixes),
                 profile=profile_table({"SAMPLE": sp, "DRAFT": prof}),
                 sample_examples=ctx["values"]["sample_examples"]),
            f"<SAMPLE>\n{sample}\n</SAMPLE>\n\n<SOURCE>\n{source}\n</SOURCE>\n\n<DRAFT>\n{text}\n</DRAFT>"),
            args.width)
        r_prof = style_profile(revised, excluded)
        r_problems = validate(source, revised, 0.0, names)
        d_old, d_new = distance(prof, sp, srcp), distance(r_prof, sp, srcp)
        keep = better((d_new, r_problems), (d_old, problems))
        log(f"  revision distance {d_new:.2f} (was {d_old:.2f}); content: {'; '.join(r_problems) or 'pass'}; "
            f"{'kept' if keep else 'discarded'}")
        if keep:
            best = (revised, r_prof, r_problems)

    text, prof, problems = best
    output.write_text(text, encoding="utf-8")
    log(f"saved {len(text.split()):,} words to {output.name}")
    return {"model": model, "output": output, "profile": prof, "problems": problems,
            "distance": distance(prof, sp, srcp), "remaining": style_gaps(prof, sp)}


def main() -> int:
    from concurrent.futures import ThreadPoolExecutor

    args = arguments()
    if not ENV_FILE.is_file():
        raise SystemExit(f"Settings file not found: {ENV_FILE}")
    load_dotenv(ENV_FILE, override=True)
    api_key = os.getenv("FOUNDRY_API_KEY", "").strip()
    if not api_key:
        raise SystemExit(f"FOUNDRY_API_KEY is empty in {ENV_FILE}.")
    endpoint = os.getenv("FOUNDRY_OPENAI_ENDPOINT", DEFAULT_OPENAI_ENDPOINT).strip().rstrip("/") + "/"

    sample = args.sample.read_text(encoding="utf-8")
    source = args.source.read_text(encoding="utf-8")
    if not sample.strip() or not source.strip():
        raise SystemExit("Both the sample and the source must contain text.")

    # Calibration measured from the inputs.
    names = proper_nouns(source)
    excluded = names | proper_nouns(sample)
    sp, srcp = style_profile(sample, excluded), style_profile(source, excluded)
    ctx = {
        "names": names, "excluded": excluded, "sample_profile": sp, "source_profile": srcp,
        "values": dict(sample_rate=f"{sp['rare-word rate']:.1%}", source_rate=f"{srcp['rare-word rate']:.1%}",
                       sample_unique=f"{sp['unique rare-word rate']:.1%}",
                       source_unique=f"{srcp['unique rare-word rate']:.1%}",
                       sample_examples=rare_examples(sample, excluded),
                       profile=profile_table({"SAMPLE": sp, "SOURCE": srcp})),
    }
    print(f"Sample: {args.sample.name}  Source: {args.source.name}  Models: {', '.join(args.models)}")
    print(f"Names kept from source: {', '.join(sorted(names)) or '(none)'}")
    print(profile_table({"SAMPLE": sp, "SOURCE": srcp}), flush=True)

    client = OpenAI(base_url=endpoint, api_key=api_key, timeout=600.0, max_retries=2)

    results, failures = [], {}
    with ThreadPoolExecutor(max_workers=len(args.models)) as pool:
        futures = {m: pool.submit(run_model, m, client, sample, source, ctx, args) for m in args.models}
        for m, f in futures.items():
            try:
                results.append(f.result())
            except Exception as e:
                failures[m] = f"{type(e).__name__}: {str(e)[:200]}"
                print(f"[{m}] FAILED: {failures[m]}", file=sys.stderr, flush=True)

    columns = {"SAMPLE": sp, "SOURCE": srcp}
    columns.update({OUTPUT_NAMES.get(r["model"], r["model"]).split(".")[-1].upper(): r["profile"] for r in results})
    print("\n" + profile_table(columns))
    for r in results:
        print(f"\n{r['output'].name}: distance {r['distance']:.2f}; content checks: "
              f"{'; '.join(r['problems']) or 'pass'}")
        for line in r["remaining"]:
            print(f"  still off {line[2:]}")
    for m, err in failures.items():
        print(f"\n{m}: failed ({err})")
    return 0 if results and not failures and not any(r["problems"] for r in results) else 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
