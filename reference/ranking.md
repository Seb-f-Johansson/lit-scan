# lit-scan ranking reference

How the 0-100 score is built, and how to bend it. Read this when a ranking looks
wrong, or when a query needs a different notion of "good fit".

```
score = 100 * ( w_text*text + w_field*field + w_cites*cites + w_recency*recency + w_venue*venue )
        / sum(weights)
```

Defaults: `text 0.45, field 0.15, cites 0.15, recency 0.15, venue 0.10`.
Override any subset with `--weights text=0.6,recency=0.3`; unnamed weights keep
their defaults, and the total is renormalised, so weights need not sum to 1.

## 1. `text` — query fit (default 0.45)

Field-weighted BM25 (`k1=1.5`, `b=0.75`) over a synthetic document:

| Field | Weight |
|---|---|
| title | 3.0 |
| abstract | 1.0 |
| venue + topics/concepts | 0.7 |

On top of plain BM25:

- **Coverage factor** `0.15 + 0.85 * coverage^0.75`, where coverage is the share
  of distinct query terms the record hits. Matching 3 of 5 terms costs ~27% of
  the score. This is what keeps a paper that repeats one query word from beating
  a paper that addresses the whole question.
- **Phrase bonus** — `"quoted phrase"` in the title adds 22%, in the abstract
  10%, capped at +50% total. Use quotes for anything that must travel together
  (`"shift-share"`, `"large language model"`).
- **Length floor** — effective document length is floored at half the pool
  average. Without this, Crossref records that arrive with no abstract win on
  term density alone, purely for being short.
- **Stemming** — conservative plural stripping both sides (`wages`→`wage`,
  `firms`→`firm`, `economies`→`economy`). Not a full stemmer: `automation` and
  `automate` stay distinct.
- **Aliases** — multi-word names also count as their abbreviation, so a query for
  `AI` matches "Artificial Intelligence" in a title. Covered: artificial
  intelligence→ai, generative ai→genai, large language model→llm, machine
  learning→ml, NLP, GPT, DiD, IV, ICT, TFP. Extend `PHRASE_ALIASES` in the script
  to add more.
- **Normalisation** — raw BM25 is divided by the 99th percentile of the pool and
  capped at 1.0. So `text` is *relative to the other results in that run*. A 1.00
  means "best match in this pool", not "perfect match". Never compare `text`
  across runs.

## 2. `field` — is this the right literature (default 0.15)

Maximum (not sum) over independent signals, so one strong signal is enough:

| Signal | Score |
|---|---|
| OpenAlex topic field = "Economics, Econometrics and Finance" | 0.85-1.00 |
| Venue in the top-5 or top field-journal list | 1.00 |
| Semantic Scholar `fieldsOfStudy` includes Economics | 0.90 |
| arXiv primary category `econ.*` | 0.95 |
| Venue contains nber/cepr/iza/cesifo/imf/world bank | 0.85 |
| OpenAlex concept in the econ concept set | 0.80 |
| arXiv `q-fin.*` | 0.70 |
| Adjacent OpenAlex field (business, decision sciences, social sciences) | 0.40-0.60 |
| Econ vocabulary hits in title+abstract | up to 0.65 (0.09 each) |
| arXiv `cs.*` / `stat.*` | 0.30 |

`--field any` sets this to 1.0 for everything. `--field <keyword>` matches that
keyword against venue, topics, fields and categories (0.95) or the title/abstract
(0.70).

`--field-min 0.6` turns it into a hard filter — useful when a query pulls in
medical or management-science work that shares vocabulary with labour economics.

Known limitation: an economics paper with no OpenAlex topic metadata and a
neutral venue falls back to the vocabulary signal and lands around 0.3-0.5. This
is why enrichment runs before scoring; if a record still scores low on `field`
despite being obviously economics, its metadata is thin, not its content.

## 3. `cites` — impact, age-adjusted (default 0.15)

```
cpy = citations / max(1, current_year - publication_year + 1)
cites = min(1, log1p(cpy) / log1p(p90(cpy across the pool)))
```

Per-year rather than raw, so a 2025 paper with 20 citations beats a 2005 paper
with 60. Log-scaled against the pool's 90th percentile, so one runaway classic
does not flatten everything else to zero. A brand-new paper scores 0 here by
construction — that is what `recency` is for.

Citation counts come from OpenAlex/Crossref/S2 and are systematically **lower
than Google Scholar's**, which counts theses, slides and preprint copies. Use
them for relative ordering, never quote them as the citation count.

## 4. `recency` (default 0.15)

`0.5 ** (age_years / half_life)`, `--half-life` default 4 years. Age is computed
from the exact publication date when the record carries one, falling back to the
year. Missing both scores 0.35. Set `--half-life 1` for a "what landed recently"
sweep, `0.5` for a monthly digest, `10` for a literature review where a 2015
paper is still current.

Sub-year half-lives only discriminate properly among records with full dates.
arXiv and OpenAlex supply them reliably; Crossref often gives year only, and
those records will cluster at one recency value.

### Date-first sourcing

`recency` reweights a pool that was already chosen by relevance. It cannot
surface a paper the sources never returned. When the newest work is the point,
`--sort date` changes what is *fetched*: OpenAlex by `publication_date:desc`,
Crossref by `published desc`, arXiv by `submittedDate` with a real server-side
range filter. NBER is always newest-first; Semantic Scholar cannot sort by date
and only honours the year window.

`--order date` is separate — it controls display order, so you can fetch
newest-first but still rank by fit (the usual choice), or force a strict
chronology.

**The future-date guard is not optional at this stage.** Under relevance sorting
a mis-dated record is buried; under date sorting it is promoted to rank 1. Real
output from a date-sorted query with the guard disabled:

```
1. The Role of Attachment Styles ... in Predicting Women's Emotional Divorce (2121)
2. We Cannot Cede Control of Weapons to Artificial Intelligence (2077)
3. Title Pending 94702 (2035)
```

Records dated beyond `--max-future-days` (default 120) are dropped and counted in
the stderr log. Typical removal is 30-50% of a date-sorted pool. Lower the
threshold to ~30 to also exclude next-issue assignments; raise it if working in a
field that legitimately pre-registers publication dates far ahead.

## 5. `venue` (default 0.10)

| Tier | Score |
|---|---|
| AER, Econometrica, JPE, QJE, ReStud | 1.00 |
| AEJs, ReStat, JOLE, JEEA, JHR, JPubE, JME, JDE, JoE, JF, JFE, RFS, RAND, JEL, JEP, EJ, Management Science, ... | 0.85 |
| Labour Economics, EER, JAE, Economics Letters, JPopE, ILR Review, Research Policy, Nature/Science/PNAS, ... | 0.68 |
| NBER, CEPR, IZA, CESifo, IMF, World Bank, OECD, central banks, "working paper" | 0.58 |
| Journal article, otherwise unrecognised | 0.50 |
| Unknown / no venue | 0.40-0.42 |
| arXiv, SSRN, preprint servers | 0.38 |

Deliberately the smallest weight — it is a prior about quality, not evidence
about fit. Raise it (`--weights venue=0.25`) when building a citation list for a
paper; lower it to near zero when hunting for the newest work, since everything
genuinely new is a working paper.

The lists are plain Python lists at the top of `scripts/lit_scan.py`
(`TOP5`, `TOP_FIELD`, `GOOD_JOURNAL`, `WORKING_PAPER`, `PREPRINT`) — matched as
lowercase substrings against the venue name. Edit them freely; a field-specific
journal list is the single highest-value customisation.

## Deduplication

Records merge on normalised DOI first, then on normalised title (lowercased,
punctuation stripped, first 120 chars). On merge the result keeps the longest
abstract, the highest citation count, the longest author list, and prefers a
published venue over a preprint one — so the arXiv and journal versions of the
same paper collapse into one row that shows the journal.

The `src:` field in the output lists which sources contributed. Two or three
sources agreeing is a mild signal the metadata is trustworthy.

## Tuning recipes

```bash
# newest work, ignore impact entirely
--weights recency=0.35,cites=0.02,text=0.5 --half-life 1 --since 2025

# canonical references for a lit review
--weights cites=0.35,venue=0.20,recency=0.05,text=0.35 --half-life 10

# precision hunt: exact concept, nothing adjacent
'"complementarity adjusted" exposure' --require complementarity --field-min 0.7

# broad landscape scan across fields
--field any --weights field=0,text=0.55,recency=0.2 --per-source 150
```

## Debugging a bad ranking

1. Re-run with `--explain`. The component that is high on a bad result names the
   problem.
2. High `text` on an irrelevant paper → the query terms are too generic. Add a
   `"quoted phrase"` or a `--require` term.
3. Low `text` on a paper that should win → check the `fetched:` counts. If it was
   never retrieved, the ranker never saw it; raise `--per-source` or reword.
4. Good papers scoring low on `field` → thin metadata, not bad content. Lower the
   `field` weight for that query.
5. Nothing above ~50 → the literature may genuinely be thin. Report that rather
   than presenting the best of a bad pool as if it fit.
