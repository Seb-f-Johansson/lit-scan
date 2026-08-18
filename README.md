# lit-scan

Multi-source academic literature search with a transparent relevance score,
packaged as a [Claude Code](https://claude.com/claude-code) skill. Tuned for
economics by default, works for any field.

Searches **OpenAlex**, **arXiv**, **Crossref**, **Semantic Scholar** and the
**NBER** working-paper feed in one pass, deduplicates across them, and ranks
everything with a five-component score you can inspect and tune.

- **No API keys, no dependencies.** Python 3.8+ standard library only.
- **Explainable ranking.** Every result breaks down into text fit, field fit,
  age-adjusted citations, recency and venue tier.
- **Built for tracking a literature over time**, not just one-off lookups:
  saved topic profiles, a seen-cache so digests surface only genuinely new work,
  and a date-first sourcing mode for fast-moving fields.
- **Works standalone too** — it is an ordinary CLI script; Claude Code is
  optional.

## Why not Google Scholar?

Google Scholar has no public API and blocks automated access — you hit a CAPTCHA
within a few programmatic requests, with a real risk of a temporary IP block. So
lit-scan runs on APIs that are stable, free, and expose *better* structured
metadata than Scholar does (topic fields, open-access status, citation counts,
resolvable DOIs).

Scholar remains reachable when you specifically need it: `--scholar-url` prints
the equivalent Scholar query to open by hand, and `--rank-titles` takes titles
you copied out of a Scholar page and scores them through the same ranker after
resolving each against OpenAlex.

---

## Installation

### Requirements

- Python 3.8 or newer, on your `PATH` as `python` or `python3`
- Internet access (all sources are public HTTP APIs)
- No `pip install` step — the script imports only the standard library

Check your Python:

```bash
python --version
```

### Option 1 — as a Claude Code skill, for every project (recommended)

Claude Code discovers skills in `~/.claude/skills/`. Clone the repo directly to
the name `lit-scan`:

```bash
git clone https://github.com/Seb-f-Johansson/lit-scan.git ~/.claude/skills/lit-scan
```

On **Windows PowerShell**:

```powershell
git clone https://github.com/Seb-f-Johansson/lit-scan.git "$env:USERPROFILE\.claude\skills\lit-scan"
```

The directory name must be `lit-scan` and `SKILL.md` must sit at its root.
Start a new Claude Code session and ask for something like *"find recent papers
on AI and labour markets"* — the skill triggers on its own. You can also invoke
it by name.

### Option 2 — as a project-local skill

Use this when the skill should travel with one repository and be shared with
collaborators through version control:

```bash
cd /path/to/your/project
git clone https://github.com/Seb-f-Johansson/lit-scan.git .claude/skills/lit-scan
rm -rf .claude/skills/lit-scan/.git    # keep it as plain files, not a submodule
```

Project skills override user-level ones of the same name.

### Option 3 — no Claude Code, just the CLI

The script has no dependency on Claude Code:

```bash
git clone https://github.com/Seb-f-Johansson/lit-scan.git
cd lit-scan
python scripts/lit_scan.py "AI exposure occupational mobility" --since 2024 --limit 10
```

### Option 4 — download without git

Grab the ZIP from the repository's **Code → Download ZIP** button, unpack it, and
rename the extracted `lit-scan-main` folder to `lit-scan` inside
`~/.claude/skills/`.

### Updating

```bash
cd ~/.claude/skills/lit-scan && git pull
```

Your saved profiles and seen-cache live outside the repo (see
[State](#state-and-privacy)), so updating never touches them.

### Uninstalling

```bash
rm -rf ~/.claude/skills/lit-scan     # the skill
rm -rf ~/.claude/lit-scan            # profiles and seen-cache, if you want them gone too
```

---

## Setup (optional but recommended)

Set a contact email. OpenAlex and Crossref route requests carrying one into a
faster, more reliable "polite" pool:

```bash
# macOS / Linux — add to ~/.bashrc or ~/.zshrc
export LIT_SCAN_MAILTO="you@example.com"
```

```powershell
# Windows — persists for new shells
setx LIT_SCAN_MAILTO "you@example.com"
```

Optional: set `SEMANTIC_SCHOLAR_API_KEY` to enable the `s2` source reliably.
Without a key Semantic Scholar rate-limits aggressively, so it is not in the
default source list. Get a free key from
[Semantic Scholar](https://www.semanticscholar.org/product/api).

---

## Usage

### A first search

```bash
python scripts/lit_scan.py "AI exposure occupational mobility" --since 2024 --limit 10 --explain
```

`--explain` prints the score breakdown per paper — use it whenever the ranking
itself matters.

Quote phrases that must travel together:

```bash
python scripts/lit_scan.py '"shift-share" instrument labor demand' --since 2023
```

### Only the latest work

By default each source returns *its own* relevance ranking and `--since` filters
afterwards, so a fast-moving topic can come back full of well-cited older papers.
`--latest` changes what gets fetched, not just what survives:

```bash
python scripts/lit_scan.py '"generative AI" labor market' --latest --limit 10
```

That queries every source newest-first, restricts to the last 6 months, and
scores with a 6-month half-life. The pieces are independently controllable:

| Flag | Controls | Notes |
|---|---|---|
| `--sort relevance\|date` | what enters the pool | `date` queries sources newest-first |
| `--order score\|date` | display order | `date` gives a strict chronology |
| `--months N`, `--since-date` | the window | day-granular, unlike year-only `--since` |

**Date sorting needs a sanity guard, and it is on by default.** Publisher
metadata is full of date typos. They are harmless under relevance sorting but
catastrophic under date sorting, where they get promoted straight to the top.
Here is a real date-sorted query with the guard disabled:

```
1. The Role of Attachment Styles ... in Predicting Women's Emotional Divorce (2121)
2. We Cannot Cede Control of Weapons to Artificial Intelligence (2077)
3. Title Pending 94702 (2035)
```

Records dated more than `--max-future-days` ahead (default 120, which still
admits genuine forthcoming-issue articles) are dropped and the count logged.
This typically removes **30–50% of a date-sorted pool**.

Expect preprints: genuinely new work is working papers, so `--latest` skews to
arXiv, SSRN and OSF with zero citations by construction.

### Tracking a literature over time

Save a profile per topic, then sweep them all:

```bash
python scripts/lit_scan.py --add-profile ai-exposure '"AI exposure" occupations labor' --since 2024
python scripts/lit_scan.py --add-profile ai-frontier '"generative AI" labor' --months 4
python scripts/lit_scan.py --list-profiles

# the recurring sweep — every profile, only papers never seen before
python scripts/lit_scan.py --digest --new-only --mark-seen --limit 8
```

`--mark-seen` records every record *retrieved*, not just those displayed, so the
next `--new-only` run surfaces genuine new arrivals instead of replaying the
backlog. A starter set is in [`profiles.example.json`](profiles.example.json) —
copy it to your state directory as `profiles.json` to use it.

### Citation chasing and export

```bash
# what cites this paper
python scripts/lit_scan.py --cited-by 10.1086/705716 "occupational mobility" --since 2024

# straight to BibTeX (journal articles become @article, working papers @techreport)
python scripts/lit_scan.py "task-based automation wages" --limit 10 --format bib --out refs.bib
```

Formats: `md` (default), `json`, `csv`, `bib`.

### Narrowing a noisy query

```bash
python scripts/lit_scan.py "AI adoption firms" --require "registry" --exclude "survey" --field-min 0.6
```

`--require` / `--exclude` are hard substring filters on title+abstract, applied
before ranking. `--field-min` drops records below a field-fit threshold. Use
`--field any` to leave economics, or name another target such as
`--field sociology`.

Full option list: `python scripts/lit_scan.py --help`

---

## How the ranking works

Each record gets a 0–100 score, a weighted blend of five components (each 0–1):

| Component | Default weight | Measures |
|---|---|---|
| `text` | 0.45 | Field-weighted BM25 over title (×3), abstract and venue/topics. Rewards covering *all* query terms rather than one term repeatedly; phrase hits in the title get a bonus. |
| `field` | 0.15 | How well the record sits in the target field, from OpenAlex topic fields, venue, arXiv category, S2 fields and domain vocabulary. |
| `cites` | 0.15 | Citations **per year**, log-scaled against the pool's 90th percentile, so older papers do not win automatically. |
| `recency` | 0.15 | Exponential decay, 4-year half-life by default, computed from the exact date when available. |
| `venue` | 0.10 | Top-5 economics journals 1.00 → preprints 0.38. |

Override any subset; unnamed weights keep their defaults and the total is
renormalised:

```bash
--weights recency=0.35,cites=0.02,text=0.5 --half-life 1     # newest work
--weights cites=0.35,venue=0.20,recency=0.05 --half-life 10  # canonical references
```

`text` is normalised **within the result pool**, so it is a relative measure —
comparable within one run, not across runs.

Full detail, including the venue tiers, the deduplication rules and a debugging
guide: [`reference/ranking.md`](reference/ranking.md).

### Adapting it to another field

The economics tuning is data, not logic, and lives in plain lists at the top of
`scripts/lit_scan.py`:

- `TOP5`, `TOP_FIELD`, `GOOD_JOURNAL`, `WORKING_PAPER`, `PREPRINT` — venue tiers,
  matched as lowercase substrings against venue names
- `ECON_VOCAB`, `ECON_CONCEPTS`, `ECON_OPENALEX_FIELDS` — field-fit signals
- `PHRASE_ALIASES` — multi-word terms that should also match their abbreviation
  (so a query for `AI` matches "Artificial Intelligence")

Swapping the journal list for your own field's is the single highest-value
change. Pass `--field any` in the meantime to neutralise the economics prior.

---

## State and privacy

Profiles and the seen-cache are written to `.claude/lit-scan/` in the current
project if that directory exists, otherwise `~/.claude/lit-scan/`. Override with
`--state-dir`, or set `LIT_SCAN_HOME`.

They are deliberately **outside** the repository and covered by `.gitignore`, so
your research interests are not published when you fork or push. All queries go
to public scholarly APIs; nothing else is transmitted, and there is no telemetry.

## Limitations

- Citation counts come from OpenAlex/Crossref/Semantic Scholar and are
  systematically **lower than Google Scholar's**, which also counts theses,
  slides and preprint copies. Good for relative ordering; do not quote them.
- Coverage is strong for journals, arXiv and major working-paper series, weaker
  for books, chapters, non-English work and grey literature.
- Metadata errors are common upstream — wrong years, duplicate DOIs for the same
  preprint, truncated titles. Deduplication catches most, not all.
- The field score depends on metadata quality: a genuinely economics paper with
  thin OpenAlex topics and a neutral venue will score lower than it deserves.
- Ranking is lexical (BM25 + metadata priors), not semantic. It will not find a
  paper that phrases your concept in entirely different words.

## Contributing

Issues and pull requests welcome — particularly venue lists for other fields,
additional sources, and query-construction improvements.

## License

MIT — see [LICENSE](LICENSE).
