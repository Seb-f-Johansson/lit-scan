---
name: lit-scan
description: Search the academic literature and rank results by how well they fit the query. Use when the user wants recent or relevant papers, asks "what's new on X", "find literature on X", "any recent work on X", wants to keep up with a field, check what cites a paper, build a reading list, or export BibTeX. Economics-tuned by default but works for any field. Covers OpenAlex, arXiv, Crossref, Semantic Scholar and NBER, and can rank titles harvested from Google Scholar.
---

# lit-scan

Multi-source literature search with a transparent relevance score. Built for
tracking an economics literature over time, not just one-off lookups.

## Why not Google Scholar directly

Google Scholar has no public API, and its HTML blocks automated access (CAPTCHA
after a few programmatic hits, with a real risk of a temporary IP block). So the
engine runs on APIs that are stable, free, and give *better* structured metadata
than Scholar exposes: OpenAlex (~250M works, topic/field labels), arXiv (econ.*
preprints, same-day), Crossref (publisher record of truth), Semantic Scholar,
and the NBER working-paper feed.

Scholar is still reachable two ways when it is specifically wanted — see
[Using Google Scholar anyway](#using-google-scholar-anyway).

## Setup

Run once per machine (optional but recommended — it moves OpenAlex and Crossref
into their faster, more reliable "polite" pools):

```bash
setx LIT_SCAN_MAILTO "you@example.com"
```

No API keys are needed. `SEMANTIC_SCHOLAR_API_KEY` is used if set; without it the
`s2` source is rate-limited and is left out of the default source list.

## Quickstart

The script lives at `~/.claude/skills/lit-scan/scripts/lit_scan.py`. The standard
invocation — top 10, full abstracts to summarise from, score breakdown:

```bash
python ~/.claude/skills/lit-scan/scripts/lit_scan.py "AI exposure occupational mobility" --since 2024 --limit 10 --full-abstract --explain
```

Then report the results as specified in
[Reporting results](#reporting-results-to-the-user-required-output-format) —
ten papers, each with a summary, followed by a synthesis.

Use `"quoted phrases"` inside the query for terms that must travel together:

```bash
python ~/.claude/skills/lit-scan/scripts/lit_scan.py '"shift-share" instrument labor demand' --since 2023 --explain
```

From PowerShell, use `$env:USERPROFILE\.claude\skills\lit-scan\scripts\lit_scan.py`.

## How the ranking works

Every record gets a 0-100 score, a weighted blend of five components (each 0-1):

| Component | Default weight | What it measures |
|---|---|---|
| `text` | 0.45 | Field-weighted BM25 over title (x3), abstract, venue/topics. Rewards covering *all* query terms, not one term repeatedly. Phrase hits in the title get a bonus. |
| `field` | 0.15 | How economics the record is — OpenAlex topic fields, venue, arXiv category, S2 fields, econ vocabulary. |
| `cites` | 0.15 | Citations **per year**, log-scaled against the 90th percentile of the result pool, so old papers don't automatically win. |
| `recency` | 0.15 | Exponential decay, 4-year half-life by default. |
| `venue` | 0.10 | Top-5 = 1.00, top field journals 0.85, good journals 0.68, NBER/CEPR/IZA/IMF 0.58, preprints 0.38. |

Always pass `--explain` when the ranking itself matters — it prints the component
breakdown per paper so a surprising rank can be diagnosed instead of guessed at.

Tune per query rather than trusting one profile:

```bash
# "what landed this month" - recency and text dominate, citations irrelevant
--weights recency=0.35,cites=0.02,text=0.5 --half-life 1

# "what is the established work here" - reward accumulated impact and outlet
--weights cites=0.35,venue=0.2,recency=0.05 --half-life 10
```

Full scoring detail, including tuning recipes: `reference/ranking.md`.

## Getting only the latest work

By default each source returns its *own* relevance ranking, and `--since` filters
that afterwards — so a fast-moving topic can come back full of well-cited 2019
papers. When only new work counts, switch the sourcing itself to newest-first:

```bash
# the preset: last 6 months, sources queried newest-first, 6-month half-life
python .../lit_scan.py '"AI exposure" labor market' --latest --limit 10 --full-abstract

# custom window
python .../lit_scan.py 'occupational mobility' --months 3 --sort date --limit 10

# a strict timeline rather than a ranking
python .../lit_scan.py 'AI employment' --months 3 --sort date --order date
```

The three controls are independent:

| Flag | Controls | Use when |
|---|---|---|
| `--sort relevance\|date` | what gets **into** the pool | `date` when the topic moves fast and old work crowds out new |
| `--order score\|date` | how results are **displayed** | `date` for a strict chronology; `score` (default) for best-of-recent |
| `--months N` / `--since-date` | the **window** | day-granular, unlike `--since` which is year-only |

`--latest` sets `--sort date`, a 6-month window and a 0.5-year half-life, but only
fills in what you did not set yourself — `--latest --months 12` works as expected.

**The future-date guard.** Publisher metadata is full of date typos, and they are
harmless under relevance sorting but catastrophic under date sorting: a raw
newest-first query returns works stamped 2035, 2077, even 2121, and they land at
the very top. Records dated more than `--max-future-days` (default 120) ahead are
dropped, and the count is logged. In practice this removes **30-50% of the pool**
on a date-sorted query. The 120-day grace admits genuine early-online articles
assigned to a forthcoming issue. `--allow-future` disables it — only useful for
inspecting the junk.

**Expect preprints.** Genuinely new work is working papers and preprints, so
`--latest` results skew to arXiv, SSRN, OSF and repository copies, with zero
citations by construction. That is the honest state of the frontier, not a bug —
but say so when reporting, and do not present an un-refereed preprint with the
same confidence as a published paper. Raise `--field-min` to about 0.7 to keep
the tail from filling with adjacent-field preprints.

## Staying current (the main use case)

Save a profile per topic once, then sweep them all on a schedule.

```bash
# define topics once
python .../lit_scan.py --add-profile ai-exposure '"AI exposure" occupations labor market' --since 2024
python .../lit_scan.py --add-profile occ-networks 'occupational mobility network transitions' --since 2023
python .../lit_scan.py --list-profiles

# the recurring sweep: every profile, only papers never seen before
python .../lit_scan.py --digest --new-only --mark-seen --limit 8 --explain

# a fast-moving topic: bake the window into the profile itself
python .../lit_scan.py --add-profile ai-frontier '"generative AI" labor' --months 4
```

Profiles store `months`, `since_date`, `sort` and `order` alongside `since`,
`field`, `require` and `exclude`, so a fast-moving topic can be date-sourced
while a slow one stays relevance-sourced in the same digest.

`--mark-seen` records **every record retrieved**, not only the ones displayed, so
the next `--new-only` run surfaces genuine new arrivals instead of re-showing the
backlog. Trade-off: a paper fetched but ranked below `--limit` today will not be
flagged NEW later. To re-examine ground already swept, just drop `--new-only`.

State lives in `.claude/lit-scan/` in the current project if that directory
exists, otherwise `~/.claude/lit-scan/` — `profiles.json` and `seen.json`.
Override with `--state-dir`.

## Other workflows

**What cites this paper** (forward citation chase):

```bash
python .../lit_scan.py --cited-by 10.1086/705716 "occupational mobility" --since 2024 --limit 20
```

**Build a BibTeX block for the paper** — journal articles become `@article`,
working papers `@techreport`:

```bash
python .../lit_scan.py "task-based automation wages" --since 2023 --limit 10 --format bib --out newrefs.bib
```

**Tighten a noisy query** — `--require` and `--exclude` are hard filters on
title+abstract, applied before ranking:

```bash
python .../lit_scan.py "AI adoption firms" --require "registry" --exclude "survey" --field-min 0.6
```

**Leave economics** — `--field any` neutralises the field score, or name another
target (`--field sociology`, `--field "computer science"`). Note that with
`--field economics` the arXiv source is restricted to econ/q-fin/cs.CY/stat.AP;
`--field any` searches all of arXiv.

**Formats** — `--format md` (default, for reading), `json` (for piping),
`csv` (for a spreadsheet), `bib`. Pair with `--out FILE`.

## Using Google Scholar anyway

When Scholar specifically is wanted — its own citation counts, its "cited by"
graph, or coverage of grey literature the APIs miss:

1. **Get the URL**: add `--scholar-url` to any search and it prints the
   equivalent Scholar query (plus the `&scisbd=1` date-sorted variant) for the
   user to open. Cheapest option, zero blocking risk.
2. **Read it in the browser and rank it**: open the Scholar URL with the browser
   tools (`mcp__Claude_Browser__navigate` then `get_page_text`), pull the result
   titles out of the page text, write them one-per-line to a file, then rank them
   with the same scorer:

   ```bash
   python .../lit_scan.py --rank-titles scholar_hits.txt "AI exposure occupational mobility" --explain
   ```

   Each title is resolved against OpenAlex for real metadata. Titles that cannot
   be resolved still appear, marked `src: unresolved`, and score near zero —
   check those by hand rather than assuming they are junk.

Do not write a scraper that hammers scholar.google.com; it will fail and may get
the user's IP blocked.

## Reporting results to the user (required output format)

**Always run with `--limit 10 --full-abstract --explain` and present the top 10
in chat, with a written summary of each paper.** The raw tool output is working
material, not the deliverable — never paste it back verbatim, and never reduce
the answer to a bare list of titles.

Write each entry in this shape:

```
**N. Title** (Year) — Score
Authors · *Venue* · N cites (N/yr)
Two to three sentences: what the paper does, the data or method, and what it
finds. Written from the retrieved abstract.
**Relevance:** one line on what it means for the user's current work — a result
to cite, a design to borrow, a claim that competes with theirs, or a null.
<link>
```

Then close with two or three sentences of synthesis across the ten: what the
cluster shows, where they disagree, what is missing. That synthesis is the part
that is actually worth reading.

Rules that matter:

- **Summarise only from the retrieved abstract.** If an entry says
  `[NO ABSTRACT RETRIEVED]`, say so plainly for that paper and describe only what
  the metadata supports — do not infer findings from the title. Fabricating a
  result is far worse than a short entry.
- **Never state a numeric finding** (an elasticity, a percentage, a coefficient)
  unless that number appears in the retrieved abstract.
- **Flag the weak entries rather than dressing them up.** If papers 7-10 are
  marginal, say "the tail is thin" and explain what is diluting the pool. A top
  score below ~55 across the board means nothing fit well; report that as the
  finding and suggest a reworded query.
- **Explain surprising ranks** using the `--explain` components. A paper riding
  high on `cites`+`venue` with weak `text` is a different recommendation from one
  with `text 1.00`, and the user should be told which they are looking at.
- **Order by relevance to the user's work, not by score**, when the two differ —
  but keep the score visible so the disagreement is auditable.

## Gotchas

- Sources fail independently and are logged to stderr (`! request failed`); the
  run continues with whatever returned. Check the `fetched:` line — if a source
  reports 0, the query may be too narrow rather than the source being down.
- Crossref and NBER often return no abstract; records with a DOI are backfilled
  from OpenAlex in one batched call before scoring (`--no-enrich` to skip).
- `--limit` controls display only; `--per-source` controls how much is fetched
  and therefore how good the pool is. Raise `--per-source` (to 100-200) for a
  thorough sweep, keep it low (20-30) for a quick look.
- The `text` score is normalised within the result pool, so it is a *relative*
  measure. Scores are comparable within a run, not across runs.
- Publication years from Crossref can run ahead of the calendar (early online
  release), which is why `recency` saturates at 1.0 rather than rewarding them.
  Genuinely impossible dates are dropped by the future-date guard — check the
  `dropped N record(s)` line, since a large count means that source's date
  metadata is unreliable for the query.
- `recency` uses the exact publication date when one is available and falls back
  to the year otherwise, so a sub-year `--half-life` only discriminates properly
  among records that carry full dates (arXiv and OpenAlex mostly do).
