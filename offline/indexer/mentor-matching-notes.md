# Mentor-text matching: reasoning log

A record of how mentor matches were reasoned by hand, to guide the scoring system that will
be built later. The library is `library/essay` (opinion/news) and `library/polyphony`
(fiction, nonfiction, hybrid). Rule: find the best-fitting mentor text; do not judge quality.

## Method used for a match (manual, before the system exists)

1. **Measure the input locally** (no AI): word count, average sentence length and spread,
   share of short sentences, dialogue share (words inside quotes / total), pronoun shares
   (I/we, you, he/she/they), past-vs-present tense share.
2. **Theme keywords.** Count hits for topic families (e.g. ambulance/siren, illness, sibling,
   grandparent, Christmas/gift, child narrator, family care). Used as a cheap content proxy
   until embeddings exist.
3. **Shortlist** the pieces with the most theme families in common.
4. **Read the shortlist** and pick the one whose genre, situation, point of view, structure
   and rhythm a writer could most directly borrow from.
5. **State the differences** (tense, rhythm, dialogue) so the match is honest.

## Weighting intended for the system

- Hard filters first: genre family, mode (scene vs. argument). These are never relaxed.
- Then score 0-100: content ~45%, form (POV, structure) ~30%, style (sentence rhythm,
  paragraphing, density) ~25%. Absolute, not ranked against other candidates, so a weak
  library yields low scores.
- Bands: >=75 strong, 55-74 usable, <55 no good match (return the closest with what fell short).

---

## Case 1 — input: "The Lights Out There" (personal narrative, child narrator)

Input profile (measured): 1,119 words; avg sentence 8.9 words; spread 6.6; 58% short
sentences; dialogue 8%; first-person 7%, second-person 0.4%; past tense ~97%. Vignettes
split by `#`. Themes: ambulance/siren, illness (seizures), sibling (disabled brother Leon),
grandparents (Laolao/Laoye), Christmas, child narrator, heavy family care.

**Best match: polyphony/nonfiction/responses-to-love.json — Christine Baek. Strong (~80).**

Reasons:
- Same genre: first-person childhood creative nonfiction.
- Same central image: emergency lights on a child's bedroom wall ("red, white, and amber"
  vs "red, blue, then red again").
- Same situation family: a neighbour's death, Christmas gifts, a caregiver, illness, a
  grandmother, ending on a held hand in the dark.
- Same structure: vignettes across years, section-divided.
- Close length (1,119 vs 1,418 words).

Differences to flag to a writer:
- Tense: input is past; mentor is present ("When I am seven").
- Rhythm: input is very short-lined (avg 8.9, 58% short, ~1 sentence/line); mentor writes
  fuller paragraphs (avg 12.7, 24% short). Same density of sensory detail, though.
- Dialogue: input light (~8%); mentor none.

Backups considered:
- polyphony/nonfiction/our-brother.json (Elsa Lyons) — sibling memory, grandmother's
  funeral, recurring motif; but "I remember / You remember" structure and long sentences
  (avg ~21). Usable (~60).
- polyphony/nonfiction/words.json (Quinna Halim) — labelled family fragments, but centred
  on a father, no emergency/illness thread. Borderline (~55).
- Fiction (Mahjong Tiles, The Underground) excluded: input reads as true personal narrative,
  so genre filter removed them.

### Lesson for the scoring design (from Case 1)

A strict dialogue rule ("input has dialogue -> mentor must have dialogue") would have WRONGLY
excluded the best match: the input has ~8% dialogue and "responses to love" has none. Fix:
score dialogue in three bands (none / light / heavy) and only exclude when the two are at
opposite ends (none vs heavy). Light dialogue should not exclude a no-dialogue mentor, and
vice versa.

Other notes:
- Theme-keyword overlap found the right shortlist cheaply; worth keeping as a pre-filter
  even after embeddings are added.
- Tense should be a low weight / a note, not a filter: the best match differed in tense.
- "Same recurring-image / motif technique" (lights, a repeated gesture) was a strong signal
  of transferable craft; worth detecting explicitly.
