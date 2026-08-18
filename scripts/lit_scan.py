#!/usr/bin/env python3
"""lit-scan: multi-source academic literature search with relevance ranking.

Queries OpenAlex, arXiv, Crossref, Semantic Scholar and NBER, merges and
deduplicates the results, and ranks them with a transparent composite score
tuned for economics research.

Run  python lit_scan.py --help  for usage.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, timedelta

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "1.0"
TODAY = date.today()
CURRENT_YEAR = TODAY.year
MAILTO = os.environ.get("LIT_SCAN_MAILTO", "").strip()
USER_AGENT = "lit-scan/%s (mailto:%s)" % (VERSION, MAILTO or "anonymous")
S2_KEY = os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "").strip()

DEFAULT_SOURCES = ["openalex", "arxiv", "crossref"]
ALL_SOURCES = ["openalex", "arxiv", "crossref", "s2", "nber"]

DEFAULT_WEIGHTS = {
    "text": 0.45,
    "field": 0.15,
    "cites": 0.15,
    "recency": 0.15,
    "venue": 0.10,
}

# ---------------------------------------------------------------------------
# Venue prestige tables (lowercase substrings matched against venue names)
# ---------------------------------------------------------------------------

TOP5 = [
    "american economic review", "econometrica", "journal of political economy",
    "quarterly journal of economics", "review of economic studies",
]

TOP_FIELD = [
    "american economic journal", "review of economics and statistics",
    "journal of labor economics", "journal of labour economics",
    "journal of the european economic association", "journal of human resources",
    "journal of public economics", "journal of monetary economics",
    "journal of development economics", "journal of econometrics",
    "journal of finance", "journal of financial economics",
    "review of financial studies", "rand journal of economics",
    "journal of economic literature", "journal of economic perspectives",
    "economic journal", "journal of urban economics",
    "journal of international economics", "journal of economic growth",
    "management science", "journal of law and economics", "journal of law, economics",
    "quantitative economics", "theoretical economics", "journal of economic theory",
]

GOOD_JOURNAL = [
    "labour economics", "labor economics", "european economic review",
    "journal of applied econometrics", "economics letters",
    "journal of economic behavior", "journal of population economics",
    "oxford bulletin of economics", "scandinavian journal of economics",
    "journal of economic geography", "industrial and labor relations review",
    "ilr review", "world development", "economic policy", "journal of regional science",
    "regional science and urban economics", "research policy", "small business economics",
    "journal of business & economic statistics", "review of economic dynamics",
    "international economic review", "economic inquiry", "oxford economic papers",
    "journal of economic surveys", "nature human behaviour", "science", "nature",
    "proceedings of the national academy of sciences", "plos one",
]

WORKING_PAPER = [
    "national bureau of economic research", "nber", "cepr",
    "centre for economic policy research", "iza", "institute of labor economics",
    "cesifo", "bank for international settlements", "international monetary fund",
    "imf working", "world bank", "oecd", "federal reserve", "european central bank",
    "bank of england", "statistics norway", "discussion paper", "working paper",
]

PREPRINT = [
    "arxiv", "ssrn", "social science research network", "preprint", "osf",
    "researchgate", "econstor", "biorxiv", "socarxiv",
]

# ---------------------------------------------------------------------------
# Field detection
# ---------------------------------------------------------------------------

ECON_OPENALEX_FIELDS = {"economics, econometrics and finance"}
ECON_ADJACENT_FIELDS = {
    "business, management and accounting", "decision sciences", "social sciences",
    "mathematics", "computer science", "psychology",
}

ECON_CONCEPTS = {
    "economics", "labour economics", "labor economics", "macroeconomics",
    "microeconomics", "econometrics", "economic growth", "monetary economics",
    "public economics", "development economics", "industrial organization",
    "international economics", "financial economics", "economic geography",
    "unemployment", "wage", "labor market", "human capital", "labour market",
}

ECON_VOCAB = [
    "wage", "wages", "earnings", "labor market", "labour market", "employment",
    "unemployment", "worker", "workers", "firm", "firms", "productivity",
    "elasticity", "equilibrium", "welfare", "gdp", "inflation", "occupation",
    "occupational", "human capital", "inequality", "income", "hiring", "vacancies",
    "job", "jobs", "displacement", "reallocation", "matching", "search model",
    "difference-in-differences", "instrumental variable", "shift-share",
    "identification", "counterfactual", "returns to", "panel data", "registry data",
    "establishment", "task content", "skill", "skills", "labor demand", "labour demand",
]

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for", "from",
    "how", "in", "into", "is", "it", "its", "of", "on", "or", "the", "their",
    "this", "to", "was", "were", "what", "when", "which", "with", "we", "using",
    "use", "used", "new", "study", "paper", "role", "based", "between", "across",
    "over", "under", "about", "can", "has", "have", "not", "but", "than", "that",
    "there", "these", "they", "our", "also", "more", "most", "such", "may",
}

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\-']*")

# Multi-word names that should also count as their common abbreviation, so a
# query for "AI exposure" matches a paper titled "Artificial Intelligence and ...".
PHRASE_ALIASES = {
    "artificial intelligence": "ai",
    "generative artificial intelligence": "genai",
    "generative ai": "genai",
    "large language model": "llm",
    "large language models": "llm",
    "machine learning": "ml",
    "natural language processing": "nlp",
    "general purpose technology": "gpt",
    "difference in differences": "did",
    "difference-in-differences": "did",
    "instrumental variable": "iv",
    "information and communication technology": "ict",
    "total factor productivity": "tfp",
    "vocational education and training": "vet",
    "small and medium enterprises": "sme",
}


def log(msg):
    print(msg, file=sys.stderr)


def norm_space(s):
    return re.sub(r"\s+", " ", (s or "")).strip()


def tokenize(text):
    return [t for t in TOKEN_RE.findall((text or "").lower()) if len(t) > 1]


def content_tokens(text):
    return [t for t in tokenize(text) if t not in STOPWORDS]


def stem(token):
    """Conservative plural/possessive stripper - enough to match wage/wages."""
    t = token.rstrip("'")
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 4 and t.endswith("sses"):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        return t[:-1]
    return t


def norm_title(title):
    t = (title or "").lower()
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def norm_doi(doi):
    if not doi:
        return ""
    d = str(doi).strip().lower()
    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", d)
    d = re.sub(r"^doi:\s*", "", d)
    return d.strip()


def http_get(url, headers=None, timeout=45, retries=3, backoff=2.0):
    """GET with retry/backoff. Returns bytes, or None on permanent failure."""
    hdr = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        hdr.update(headers)
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last = "HTTP %s" % e.code
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(backoff * (attempt + 1))
                continue
            break
        except Exception as e:
            last = "%s: %s" % (type(e).__name__, e)
            if attempt < retries - 1:
                time.sleep(backoff * (attempt + 1))
                continue
            break
    log("  ! request failed (%s): %s" % (last, url[:110]))
    return None


def http_json(url, headers=None, timeout=45, retries=3):
    raw = http_get(url, headers=headers, timeout=timeout, retries=retries)
    if raw is None:
        return None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Record container
# ---------------------------------------------------------------------------

def blank_record():
    return {
        "title": "", "abstract": "", "authors": [], "year": None, "date": "", "venue": "",
        "venue_type": "", "doi": "", "url": "", "citations": 0, "type": "",
        "topics": [], "fields": [], "sources": [], "arxiv_cat": "", "is_oa": False,
        "openalex_id": "", "s2_fields": [],
    }


def iso_date(value):
    """Normalise assorted date shapes to YYYY-MM-DD, or '' if unusable."""
    if not value:
        return ""
    if isinstance(value, (list, tuple)):
        parts = list(value) + [1, 1]
        try:
            return "%04d-%02d-%02d" % (int(parts[0]), int(parts[1]), int(parts[2]))
        except Exception:
            return ""
    s = str(value).strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return m.group(0)
    m = re.match(r"(\d{4})-(\d{2})$", s)
    if m:
        return s + "-01"
    m = re.match(r"^(\d{4})$", s)
    if m:
        return s + "-01-01"
    m = re.match(r"([A-Za-z]+)\s+(\d{4})", s)
    if m:
        months = ["january", "february", "march", "april", "may", "june", "july",
                  "august", "september", "october", "november", "december"]
        try:
            mi = months.index(m.group(1).lower()) + 1
            return "%s-%02d-01" % (m.group(2), mi)
        except ValueError:
            return ""
    return ""


def date_ordinal(rec):
    """Sortable key for a record's date; falls back to the year."""
    d = rec.get("date") or ""
    if d:
        return d
    y = rec.get("year")
    return "%04d-01-01" % int(y) if y else "0000-00-00"


def is_future_dated(rec, grace_days):
    """True if the record claims a date implausibly far in the future.

    Publisher metadata routinely carries typos - date-sorted queries surface
    works stamped 2030, 2077, even 2121. A grace window still admits genuine
    early-online articles assigned to a forthcoming issue.
    """
    d = date_ordinal(rec)
    if d == "0000-00-00":
        return False
    try:
        y, m, dd = (int(x) for x in d.split("-"))
        rec_date = date(y, max(1, m), max(1, dd))
    except Exception:
        return False
    return (rec_date - TODAY).days > grace_days


def parse_query_terms(query):
    """Split a query into free tokens and quoted phrases."""
    phrases = [p.lower().strip() for p in re.findall(r'"([^"]+)"', query) if p.strip()]
    rest = re.sub(r'"[^"]*"', " ", query)
    tokens = content_tokens(rest)
    for p in phrases:
        tokens.extend(content_tokens(p))
    seen, uniq = set(), []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq, phrases


def plain_query(query):
    return norm_space(query.replace('"', " "))


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

def openalex_abstract(inv_index):
    if not inv_index:
        return ""
    positions = []
    for word, idxs in inv_index.items():
        for i in idxs:
            positions.append((i, word))
    positions.sort()
    return norm_space(" ".join(w for _, w in positions))[:4000]


def fetch_openalex(query, n, since, until, since_date=None, until_date=None,
                   sort="relevance", extra_filter=None, **kw):
    out = []
    per_page = min(200, max(25, n))
    filters = []
    if since_date:
        filters.append("from_publication_date:%s" % since_date)
    elif since:
        filters.append("from_publication_date:%d-01-01" % since)
    if until_date:
        filters.append("to_publication_date:%s" % until_date)
    elif until:
        filters.append("to_publication_date:%d-12-31" % until)
    if extra_filter:
        filters.append(extra_filter)
    params = {
        "per_page": str(min(per_page, 200)),
        "select": ("id,doi,title,display_name,publication_year,publication_date,"
                   "cited_by_count,type,primary_location,authorships,topics,concepts,"
                   "abstract_inverted_index,open_access,primary_topic"),
    }
    if query:
        params["search"] = plain_query(query)
    if sort == "date":
        params["sort"] = "publication_date:desc"
    if filters:
        params["filter"] = ",".join(filters)
    if MAILTO:
        params["mailto"] = MAILTO
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    data = http_json(url)
    if not data or "results" not in data:
        return out
    for w in data["results"][:n]:
        r = blank_record()
        r["title"] = norm_space(w.get("title") or w.get("display_name") or "")
        if not r["title"]:
            continue
        r["abstract"] = openalex_abstract(w.get("abstract_inverted_index"))
        r["authors"] = [a.get("author", {}).get("display_name", "")
                        for a in (w.get("authorships") or [])][:12]
        r["year"] = w.get("publication_year")
        r["date"] = iso_date(w.get("publication_date"))
        loc = w.get("primary_location") or {}
        src = loc.get("source") or {}
        r["venue"] = norm_space(src.get("display_name") or src.get("host_organization_name") or "")
        r["venue_type"] = src.get("type") or ""
        r["doi"] = norm_doi(w.get("doi"))
        r["url"] = loc.get("landing_page_url") or (
            "https://doi.org/" + r["doi"] if r["doi"] else w.get("id", ""))
        r["citations"] = int(w.get("cited_by_count") or 0)
        r["type"] = w.get("type") or ""
        r["openalex_id"] = (w.get("id") or "").rsplit("/", 1)[-1]
        r["is_oa"] = bool((w.get("open_access") or {}).get("is_oa"))
        for t in (w.get("topics") or [])[:4]:
            r["topics"].append(t.get("display_name", ""))
            fld = (t.get("field") or {}).get("display_name")
            if fld:
                r["fields"].append((fld.lower(), float(t.get("score") or 0)))
        for c in (w.get("concepts") or [])[:8]:
            r["topics"].append(c.get("display_name", ""))
        r["sources"] = ["openalex"]
        out.append(r)
    return out


def fetch_crossref(query, n, since, until, since_date=None, until_date=None,
                   sort="relevance", **kw):
    out = []
    params = {"query.bibliographic": plain_query(query), "rows": str(min(n, 100)),
              "select": "DOI,title,abstract,author,issued,container-title,type,"
                        "is-referenced-by-count,URL,subject"}
    filt = []
    if since_date:
        filt.append("from-pub-date:%s" % since_date)
    elif since:
        filt.append("from-pub-date:%d-01-01" % since)
    if until_date:
        filt.append("until-pub-date:%s" % until_date)
    elif until:
        filt.append("until-pub-date:%d-12-31" % until)
    if sort == "date":
        params["sort"] = "published"
        params["order"] = "desc"
    if filt:
        params["filter"] = ",".join(filt)
    if MAILTO:
        params["mailto"] = MAILTO
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
    data = http_json(url)
    if not data:
        return out
    for it in (data.get("message", {}).get("items") or [])[:n]:
        r = blank_record()
        title = it.get("title") or []
        r["title"] = norm_space(title[0] if title else "")
        if not r["title"]:
            continue
        abs_raw = it.get("abstract") or ""
        r["abstract"] = norm_space(re.sub(r"<[^>]+>", " ", abs_raw))[:4000]
        r["authors"] = [norm_space("%s %s" % (a.get("given", ""), a.get("family", "")))
                        for a in (it.get("author") or [])][:12]
        parts = (it.get("issued") or {}).get("date-parts") or [[None]]
        r["year"] = parts[0][0] if parts and parts[0] else None
        if parts and parts[0] and parts[0][0]:
            r["date"] = iso_date(parts[0])
        ct = it.get("container-title") or []
        r["venue"] = norm_space(ct[0] if ct else "")
        r["doi"] = norm_doi(it.get("DOI"))
        r["url"] = it.get("URL") or ("https://doi.org/" + r["doi"] if r["doi"] else "")
        r["citations"] = int(it.get("is-referenced-by-count") or 0)
        r["type"] = it.get("type") or ""
        r["topics"] = [s for s in (it.get("subject") or [])][:6]
        r["sources"] = ["crossref"]
        out.append(r)
    return out


def _arxiv_query_strings(query, cats):
    """Build a strict query and a looser fallback (arXiv has no optional-term boosting)."""
    terms, phrases = parse_query_terms(query)
    free = [t for t in terms if not any(t in p for p in phrases)]
    # longest tokens are the most distinctive ones in practice
    strict_free = sorted(free, key=len, reverse=True)[:3]
    strict_bits = ['all:"%s"' % p for p in phrases]
    if strict_free:
        strict_bits.append("(" + " AND ".join('all:"%s"' % t for t in strict_free) + ")")
    loose_bits = ['all:"%s"' % p for p in phrases]
    if free:
        loose_bits.append("(" + " OR ".join('all:"%s"' % t for t in free[:10]) + ")")
    if not strict_bits:
        strict_bits = loose_bits = ['all:"%s"' % plain_query(query)]
    if not loose_bits:
        loose_bits = strict_bits

    def finish(bits):
        s = " AND ".join(bits)
        if cats:
            s = "(%s) AND (%s)" % (s, " OR ".join("cat:%s" % c for c in cats))
        return s

    return finish(strict_bits), finish(loose_bits)


def fetch_arxiv(query, n, since, until, since_date=None, until_date=None,
                sort="relevance", categories=None, **kw):
    out = []
    cats = categories if categories is not None else ["econ.*", "q-fin.*", "cs.CY", "stat.AP"]
    strict, loose = _arxiv_query_strings(query, cats)
    # arXiv supports a real submission-date range, which is server-side and
    # therefore trustworthy - unlike publisher-supplied publication dates.
    window = ""
    if since_date or until_date or since or until:
        lo = (since_date or ("%d-01-01" % since) if (since_date or since) else "1991-01-01")
        hi = (until_date or ("%d-12-31" % until) if (until_date or until) else TODAY.isoformat())
        window = " AND submittedDate:[%s0000 TO %s2359]" % (
            lo.replace("-", ""), hi.replace("-", ""))
    root = None
    for search in ([strict, loose] if strict != loose else [strict]):
        params = {"search_query": search + window, "max_results": str(min(n, 100)),
                  "sortBy": ("submittedDate" if sort == "date" else "relevance"),
                  "sortOrder": "descending"}
        url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)
        raw = http_get(url, headers={"Accept": "application/atom+xml"})
        if raw is None:
            continue
        try:
            cand = ET.fromstring(raw)
        except Exception:
            continue
        root = cand
        if len(cand.findall("{http://www.w3.org/2005/Atom}entry")) > 0:
            break
    if root is None:
        return out
    ns = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    for e in root.findall("a:entry", ns):
        r = blank_record()
        r["title"] = norm_space((e.findtext("a:title", "", ns)))
        if not r["title"]:
            continue
        r["abstract"] = norm_space(e.findtext("a:summary", "", ns))[:4000]
        r["authors"] = [norm_space(a.findtext("a:name", "", ns))
                        for a in e.findall("a:author", ns)][:12]
        pub = e.findtext("a:published", "", ns)
        r["date"] = iso_date(pub)
        try:
            r["year"] = int(pub[:4])
        except Exception:
            r["year"] = None
        if since and r["year"] and r["year"] < since:
            continue
        if until and r["year"] and r["year"] > until:
            continue
        prim = e.find("arxiv:primary_category", ns)
        r["arxiv_cat"] = prim.get("term") if prim is not None else ""
        r["venue"] = "arXiv (%s)" % r["arxiv_cat"] if r["arxiv_cat"] else "arXiv"
        r["venue_type"] = "repository"
        r["url"] = e.findtext("a:id", "", ns)
        doi = e.findtext("arxiv:doi", "", ns)
        r["doi"] = norm_doi(doi)
        r["type"] = "preprint"
        r["is_oa"] = True
        r["topics"] = [c.get("term") for c in e.findall("a:category", ns) if c.get("term")]
        r["sources"] = ["arxiv"]
        out.append(r)
    return out[:n]


def fetch_s2(query, n, since, until, since_date=None, until_date=None,
             sort="relevance", **kw):
    out = []
    fields = ("title,abstract,year,venue,publicationVenue,citationCount,fieldsOfStudy,"
              "externalIds,authors,openAccessPdf,publicationTypes,url")
    params = {"query": plain_query(query), "limit": str(min(n, 100)), "fields": fields}
    if since or until:
        params["year"] = "%s-%s" % (since or "", until or "")
    url = "https://api.semanticscholar.org/graph/v1/paper/search?" + urllib.parse.urlencode(params)
    hdr = {"x-api-key": S2_KEY} if S2_KEY else None
    data = http_json(url, headers=hdr, retries=4)
    if not data or "data" not in data:
        log("  ! semantic scholar unavailable (rate limited without an API key) - skipping")
        return out
    for p in data["data"][:n]:
        r = blank_record()
        r["title"] = norm_space(p.get("title") or "")
        if not r["title"]:
            continue
        r["abstract"] = norm_space(p.get("abstract") or "")[:4000]
        r["authors"] = [a.get("name", "") for a in (p.get("authors") or [])][:12]
        r["year"] = p.get("year")
        pv = p.get("publicationVenue") or {}
        r["venue"] = norm_space(pv.get("name") or p.get("venue") or "")
        r["venue_type"] = (pv.get("type") or "")
        ext = p.get("externalIds") or {}
        r["doi"] = norm_doi(ext.get("DOI"))
        r["url"] = p.get("url") or ("https://doi.org/" + r["doi"] if r["doi"] else "")
        r["citations"] = int(p.get("citationCount") or 0)
        r["s2_fields"] = [f for f in (p.get("fieldsOfStudy") or []) if f]
        r["topics"] = list(r["s2_fields"])
        types = p.get("publicationTypes") or []
        r["type"] = (types[0].lower() if types else "")
        r["sources"] = ["s2"]
        out.append(r)
    return out


def fetch_nber(query, n, since, until, since_date=None, until_date=None,
               sort="relevance", **kw):
    out = []
    q = urllib.parse.quote(plain_query(query))
    url = ("https://www.nber.org/api/v1/working_page_listing/contentType/"
           "working_paper/_/_/search?page=1&perPage=%d&q=%s&sortBy=public_date"
           "&sortDirection=DESC" % (min(n, 100), q))
    data = http_json(url)
    if not data or "results" not in data:
        return out
    for it in data["results"][:n]:
        r = blank_record()
        r["title"] = norm_space(re.sub(r"<[^>]+>", " ", it.get("title") or ""))
        if not r["title"]:
            continue
        r["abstract"] = norm_space(re.sub(r"<[^>]+>", " ", it.get("abstract") or ""))[:4000]
        r["authors"] = [norm_space(re.sub(r"<[^>]+>", " ", a))
                        for a in (it.get("authors") or [])][:12]
        r["date"] = iso_date(it.get("displaydate") or "")
        m = re.search(r"(19|20)\d{2}", it.get("displaydate") or "")
        r["year"] = int(m.group(0)) if m else None
        if since and r["year"] and r["year"] < since:
            continue
        if until and r["year"] and r["year"] > until:
            continue
        r["venue"] = "NBER Working Paper"
        r["venue_type"] = "repository"
        r["type"] = "working paper"
        path = it.get("url") or it.get("path") or ""
        r["url"] = ("https://www.nber.org" + path) if path.startswith("/") else path
        r["sources"] = ["nber"]
        out.append(r)
    return out


def enrich_from_openalex(records, max_lookups=100):
    """Fill in abstracts, citations and topics for records that arrived thin.

    Crossref and NBER often return no abstract and no subject metadata, which
    starves both the text score and the field score. OpenAlex can supply both,
    and accepts up to 50 DOIs per request, so this costs very few calls.
    """
    need = [r for r in records
            if r.get("doi") and (not r.get("abstract") or not r.get("fields"))
            and "openalex" not in r.get("sources", [])]
    if not need:
        return 0
    need = need[:max_lookups]
    by_doi = {norm_doi(r["doi"]): r for r in need}
    filled = 0
    dois = list(by_doi.keys())
    for i in range(0, len(dois), 50):
        batch = dois[i:i + 50]
        params = {
            "filter": "doi:" + "|".join(batch),
            "per_page": "50",
            "select": ("doi,title,publication_year,cited_by_count,type,primary_location,"
                       "authorships,topics,concepts,abstract_inverted_index,open_access"),
        }
        if MAILTO:
            params["mailto"] = MAILTO
        data = http_json("https://api.openalex.org/works?" + urllib.parse.urlencode(params))
        if not data or "results" not in data:
            continue
        for w in data["results"]:
            tgt = by_doi.get(norm_doi(w.get("doi")))
            if tgt is None:
                continue
            extra = blank_record()
            extra["abstract"] = openalex_abstract(w.get("abstract_inverted_index"))
            extra["citations"] = int(w.get("cited_by_count") or 0)
            loc = w.get("primary_location") or {}
            src = loc.get("source") or {}
            extra["venue"] = norm_space(src.get("display_name")
                                        or src.get("host_organization_name") or "")
            extra["venue_type"] = src.get("type") or ""
            extra["type"] = w.get("type") or ""
            extra["year"] = w.get("publication_year")
            extra["authors"] = [a.get("author", {}).get("display_name", "")
                                for a in (w.get("authorships") or [])][:12]
            for t in (w.get("topics") or [])[:4]:
                extra["topics"].append(t.get("display_name", ""))
                fld = (t.get("field") or {}).get("display_name")
                if fld:
                    extra["fields"].append((fld.lower(), float(t.get("score") or 0)))
            for c in (w.get("concepts") or [])[:8]:
                extra["topics"].append(c.get("display_name", ""))
            extra["sources"] = ["openalex"]
            merge_into(tgt, extra)
            filled += 1
    return filled


def resolve_titles(titles, limit_each=1):
    """Look up a list of paper titles on OpenAlex and return full records.

    This is the bridge for results harvested from Google Scholar (which has no
    API): paste the titles in, get them resolved to real metadata and scored by
    the same ranker as everything else.
    """
    out = []
    for t in titles:
        t = norm_space(t)
        if not t:
            continue
        params = {"filter": "title.search:%s" % t[:250], "per_page": str(limit_each),
                  "select": ("id,doi,title,display_name,publication_year,cited_by_count,type,"
                             "primary_location,authorships,topics,concepts,"
                             "abstract_inverted_index,open_access")}
        if MAILTO:
            params["mailto"] = MAILTO
        data = http_json("https://api.openalex.org/works?" + urllib.parse.urlencode(params))
        results = (data or {}).get("results") or []
        if not results:
            r = blank_record()
            r["title"] = t
            r["sources"] = ["unresolved"]
            out.append(r)
            continue
        w = results[0]
        r = blank_record()
        r["title"] = norm_space(w.get("title") or w.get("display_name") or t)
        r["abstract"] = openalex_abstract(w.get("abstract_inverted_index"))
        r["authors"] = [a.get("author", {}).get("display_name", "")
                        for a in (w.get("authorships") or [])][:12]
        r["year"] = w.get("publication_year")
        loc = w.get("primary_location") or {}
        src = loc.get("source") or {}
        r["venue"] = norm_space(src.get("display_name")
                                or src.get("host_organization_name") or "")
        r["venue_type"] = src.get("type") or ""
        r["doi"] = norm_doi(w.get("doi"))
        r["url"] = loc.get("landing_page_url") or (
            "https://doi.org/" + r["doi"] if r["doi"] else w.get("id", ""))
        r["citations"] = int(w.get("cited_by_count") or 0)
        r["type"] = w.get("type") or ""
        r["is_oa"] = bool((w.get("open_access") or {}).get("is_oa"))
        for tp in (w.get("topics") or [])[:4]:
            r["topics"].append(tp.get("display_name", ""))
            fld = (tp.get("field") or {}).get("display_name")
            if fld:
                r["fields"].append((fld.lower(), float(tp.get("score") or 0)))
        for c in (w.get("concepts") or [])[:8]:
            r["topics"].append(c.get("display_name", ""))
        r["sources"] = ["title-lookup"]
        out.append(r)
    return out


SOURCE_FUNCS = {
    "openalex": fetch_openalex,
    "crossref": fetch_crossref,
    "arxiv": fetch_arxiv,
    "s2": fetch_s2,
    "nber": fetch_nber,
}


# ---------------------------------------------------------------------------
# Merge and deduplicate
# ---------------------------------------------------------------------------

def merge_into(base, other):
    if len(other.get("abstract", "")) > len(base.get("abstract", "")):
        base["abstract"] = other["abstract"]
    base["citations"] = max(base.get("citations", 0), other.get("citations", 0))
    if not base.get("doi") and other.get("doi"):
        base["doi"] = other["doi"]
        base["url"] = base.get("url") or other.get("url")
    if len(other.get("authors", [])) > len(base.get("authors", [])):
        base["authors"] = other["authors"]
    base_is_pre = is_preprint_venue(base.get("venue", ""))
    other_is_pre = is_preprint_venue(other.get("venue", ""))
    if (not other_is_pre and base_is_pre) or (not base.get("venue") and other.get("venue")):
        base["venue"] = other["venue"]
        base["venue_type"] = other.get("venue_type") or base.get("venue_type")
        base["type"] = other.get("type") or base.get("type")
    if other.get("year") and (not base.get("year") or other["year"] < base["year"]):
        base["year"] = base.get("year") or other["year"]
    base["topics"] = list(dict.fromkeys(base.get("topics", []) + other.get("topics", [])))
    base["fields"] = base.get("fields", []) + other.get("fields", [])
    base["s2_fields"] = list(dict.fromkeys(base.get("s2_fields", []) + other.get("s2_fields", [])))
    base["arxiv_cat"] = base.get("arxiv_cat") or other.get("arxiv_cat")
    base["is_oa"] = base.get("is_oa") or other.get("is_oa")
    base["openalex_id"] = base.get("openalex_id") or other.get("openalex_id")
    for s in other.get("sources", []):
        if s not in base["sources"]:
            base["sources"].append(s)
    return base


def is_preprint_venue(venue):
    v = (venue or "").lower()
    return any(p in v for p in PREPRINT)


def record_key(r):
    d = norm_doi(r.get("doi"))
    if d:
        return "doi:" + d
    t = norm_title(r.get("title"))
    return "ti:" + t[:120]


def dedupe(records):
    by_key = {}
    by_title = {}
    for r in records:
        k = record_key(r)
        if k in by_key:
            merge_into(by_key[k], r)
            continue
        tkey = norm_title(r.get("title"))[:120]
        if tkey and tkey in by_title:
            merge_into(by_title[tkey], r)
            by_key[k] = by_title[tkey]
            continue
        by_key[k] = r
        if tkey:
            by_title[tkey] = r
    out, seen = [], set()
    for r in by_key.values():
        rid = id(r)
        if rid in seen:
            continue
        seen.add(rid)
        out.append(r)
    return out


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def doc_fields(r):
    title = r.get("title", "")
    abstract = r.get("abstract", "")
    meta = " ".join([r.get("venue", "")] + list(r.get("topics", []))[:10])
    return title, abstract, meta


FIELD_WEIGHTS = {"title": 3.0, "abstract": 1.0, "meta": 0.7}


def build_text_scores(records, query):
    """Field-weighted BM25 with phrase and coverage adjustments, scaled to [0,1]."""
    terms, phrases = parse_query_terms(query)
    if not terms:
        return {id(r): 0.0 for r in records}, terms, phrases

    terms = [stem(t) for t in terms]
    seen_t, uniq_t = set(), []
    for t in terms:
        if t not in seen_t:
            seen_t.add(t)
            uniq_t.append(t)
    terms = uniq_t

    docs = []
    for r in records:
        title, abstract, meta = doc_fields(r)
        counts = {}
        for fname, text in (("title", title), ("abstract", abstract), ("meta", meta)):
            w = FIELD_WEIGHTS[fname]
            low = (text or "").lower()
            for tok in tokenize(text):
                s = stem(tok)
                counts[s] = counts.get(s, 0.0) + w
            for phrase, alias in PHRASE_ALIASES.items():
                if phrase in low:
                    counts[alias] = counts.get(alias, 0.0) + w * low.count(phrase)
        length = sum(counts.values())
        docs.append((r, counts, length, (title or "").lower(), (abstract or "").lower()))

    n_docs = len(docs)
    avgdl = sum(d[2] for d in docs) / max(1, n_docs)
    df = {t: 0 for t in terms}
    for _, counts, _, _, _ in docs:
        for t in terms:
            if counts.get(t, 0) > 0:
                df[t] += 1

    k1, b = 1.5, 0.75
    # Records that arrive without an abstract (common from Crossref) are very short,
    # and BM25 length normalisation would reward them for term density they have not
    # earned. Floor the effective length so title-only records cannot outrank a full
    # record purely by being short.
    len_floor = 0.5 * avgdl
    raw = {}
    adj = {}
    for r, counts, length, low_title, low_abs in docs:
        length = max(length, len_floor)
        s = 0.0
        hits = 0
        for t in terms:
            f = counts.get(t, 0.0)
            if f <= 0:
                # tolerate stem-ish partial matches at a discount
                f = sum(v for k, v in counts.items() if len(t) > 4 and k.startswith(t[:max(4, len(t) - 2)])) * 0.4
                if f <= 0:
                    continue
            else:
                hits += 1
            idf = math.log(1.0 + (n_docs - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * length / max(1e-9, avgdl)))
        bonus = 0.0
        for p in phrases:
            if p in low_title:
                bonus += 0.22
            elif p in low_abs:
                bonus += 0.10
        # Matching every query term matters more than matching one of them often.
        adj[id(r)] = min(1.0, (0.15 + 0.85 * ((hits / float(len(terms))) ** 0.75))
                         * (1.0 + min(0.5, bonus)))
        raw[id(r)] = s

    vals = sorted(raw.values())
    if not vals or vals[-1] <= 0:
        return {k: 0.0 for k in raw}, terms, phrases
    idx = max(0, int(round(0.99 * (len(vals) - 1))))
    ref = vals[idx] or vals[-1]
    # Normalise BM25 within the pool, THEN apply coverage. Applying coverage
    # first lets the best of a weak pool normalise back up to 1.00 even when it
    # misses half the query; this way only a full-coverage best match reaches 1.
    # Clamp the normalised BM25 to 1.0 *before* applying coverage, otherwise a
    # doc scoring above the 99th percentile absorbs the coverage penalty and
    # still clamps to 1.00.
    return ({k: min(1.0, v / ref) * adj[k] for k, v in raw.items()}, terms, phrases)


def field_score(r, target="economics"):
    """How well the record sits in the target field, 0-1."""
    if target in ("any", "", None):
        return 1.0
    signals = [0.0]
    venue = (r.get("venue", "") or "").lower()

    if target == "economics":
        for fname, fscore in r.get("fields", []):
            if fname in ECON_OPENALEX_FIELDS:
                signals.append(0.85 + 0.15 * min(1.0, fscore))
            elif fname in ECON_ADJACENT_FIELDS:
                signals.append(0.40 + 0.20 * min(1.0, fscore))
        topics_low = [t.lower() for t in r.get("topics", [])]
        if any(t in ECON_CONCEPTS for t in topics_low):
            signals.append(0.80)
        if any("econom" in t for t in topics_low):
            signals.append(0.75)
        if any(f.lower() == "economics" for f in r.get("s2_fields", [])):
            signals.append(0.90)
        if any(v in venue for v in TOP5 + TOP_FIELD):
            signals.append(1.0)
        if any(v in venue for v in GOOD_JOURNAL):
            signals.append(0.85)
        if any(v in venue for v in ["nber", "cepr", "iza", "cesifo", "economic",
                                    "econometric", "statistics norway", "imf", "world bank"]):
            signals.append(0.85)
        cat = (r.get("arxiv_cat") or "").lower()
        if cat.startswith("econ"):
            signals.append(0.95)
        elif cat.startswith("q-fin"):
            signals.append(0.70)
        elif cat.startswith("cs.") or cat.startswith("stat."):
            signals.append(0.30)
        blob = ((r.get("title", "") + " " + r.get("abstract", "")) or "").lower()
        vocab_hits = sum(1 for w in ECON_VOCAB if w in blob)
        signals.append(min(0.65, 0.09 * vocab_hits))
    else:
        needle = target.lower()
        hay = " ".join([venue] + [t.lower() for t in r.get("topics", [])] +
                       [f.lower() for f, _ in r.get("fields", [])] +
                       [f.lower() for f in r.get("s2_fields", [])] +
                       [(r.get("arxiv_cat") or "").lower()])
        if needle in hay:
            signals.append(0.95)
        blob = (r.get("title", "") + " " + r.get("abstract", "")).lower()
        if needle in blob:
            signals.append(0.70)
    return max(signals)


def venue_score(r):
    v = (r.get("venue", "") or "").lower()
    typ = (r.get("type", "") or "").lower()
    if not v:
        return 0.40
    if any(x in v for x in TOP5):
        return 1.00
    if any(x in v for x in TOP_FIELD):
        return 0.85
    if any(x in v for x in GOOD_JOURNAL):
        return 0.68
    if any(x in v for x in PREPRINT):
        return 0.38
    if any(x in v for x in WORKING_PAPER):
        return 0.58
    if typ in ("journal-article", "article") or (r.get("venue_type") == "journal"):
        return 0.50
    return 0.42


def percentile(sorted_vals, q):
    if not sorted_vals:
        return 0.0
    i = max(0, min(len(sorted_vals) - 1, int(round(q * (len(sorted_vals) - 1)))))
    return sorted_vals[i]


def build_citation_scores(records):
    cpy = {}
    for r in records:
        yr = r.get("year") or CURRENT_YEAR
        age = max(1.0, CURRENT_YEAR - yr + 1)
        cpy[id(r)] = (r.get("citations") or 0) / age
    vals = sorted(cpy.values())
    ref = percentile(vals, 0.90)
    if ref <= 0:
        return {k: 0.0 for k in cpy}, cpy
    denom = math.log1p(ref)
    return {k: min(1.0, math.log1p(v) / denom) for k, v in cpy.items()}, cpy


def recency_score(r, half_life):
    """Exponential decay. Uses the exact date when available so that a
    half-life shorter than a year (a 'what landed this month' sweep) can
    actually discriminate between records from the same year."""
    d = r.get("date")
    if d:
        try:
            y, m, dd = (int(x) for x in d.split("-"))
            age = max(0.0, (TODAY - date(y, max(1, m), max(1, dd))).days / 365.25)
            return 0.5 ** (age / max(0.02, half_life))
        except Exception:
            pass
    yr = r.get("year")
    if not yr:
        return 0.35
    age = max(0, CURRENT_YEAR - int(yr))
    return 0.5 ** (age / max(0.02, half_life))


def score_records(records, query, weights, field_target, half_life):
    text_scores, terms, phrases = build_text_scores(records, query)
    cite_scores, cpy = build_citation_scores(records)
    for r in records:
        comp = {
            "text": text_scores.get(id(r), 0.0),
            "field": field_score(r, field_target),
            "cites": cite_scores.get(id(r), 0.0),
            "recency": recency_score(r, half_life),
            "venue": venue_score(r),
        }
        total = sum(weights[k] * comp[k] for k in weights)
        r["_components"] = comp
        r["_cpy"] = cpy.get(id(r), 0.0)
        r["_score"] = round(100.0 * total / max(1e-9, sum(weights.values())), 1)
    records.sort(key=lambda x: (-x["_score"], -(x.get("year") or 0)))
    return records, terms, phrases


# ---------------------------------------------------------------------------
# State: profiles and the seen cache
# ---------------------------------------------------------------------------

def state_dir(explicit=None):
    if explicit:
        d = explicit
    elif os.environ.get("LIT_SCAN_HOME"):
        d = os.environ["LIT_SCAN_HOME"]
    else:
        local = os.path.join(os.getcwd(), ".claude", "lit-scan")
        d = local if os.path.isdir(local) else os.path.join(
            os.path.expanduser("~"), ".claude", "lit-scan")
    os.makedirs(d, exist_ok=True)
    return d


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def author_str(authors, limit=3):
    if not authors:
        return "n.a."
    a = [x for x in authors if x]
    if len(a) <= limit:
        return ", ".join(a)
    return ", ".join(a[:limit]) + " et al."


def snippet(text, terms, width=260):
    if not text:
        return ""
    low = text.lower()
    pos = -1
    for t in terms:
        p = low.find(t)
        if p >= 0 and (pos < 0 or p < pos):
            pos = p
    start = max(0, pos - 60) if pos > 0 else 0
    out = text[start:start + width].strip()
    if start > 0:
        out = "..." + out
    if start + width < len(text):
        out += "..."
    return out


def scholar_urls(query, since):
    q = urllib.parse.quote_plus(plain_query(query))
    base = "https://scholar.google.com/scholar?q=" + q
    if since:
        base += "&as_ylo=%d" % since
    return [base, base + "&scisbd=1"]


def format_md(records, meta, terms, explain, show_abstract=True, full_abstract=False):
    lines = []
    lines.append("# lit-scan: %s" % meta["query"])
    sub = "%s | %d unique records from %s | showing top %d" % (
        TODAY.isoformat(), meta["n_unique"], meta["source_summary"], len(records))
    if meta.get("since_date"):
        sub += " | since %s" % meta["since_date"]
    elif meta.get("since"):
        sub += " | since %d" % meta["since"]
    if meta.get("sort") == "date":
        sub += " | sourced newest-first"
    if meta.get("order") == "date":
        sub += " | ordered by date"
    lines.append("*%s*" % sub)
    lines.append("")
    lines.append("Score = %s (weights: %s), field target: %s" % (
        "0-100 composite",
        ", ".join("%s %.2f" % (k, v) for k, v in meta["weights"].items()),
        meta["field_target"]))
    lines.append("")
    for i, r in enumerate(records, 1):
        flag = " **NEW**" if r.get("_new") else ""
        lines.append("## %d. [%.0f] %s (%s)%s" % (
            i, r["_score"], r["title"], r.get("year") or "n.d.", flag))
        bits = [author_str(r.get("authors", []))]
        if r.get("date"):
            bits.append(r["date"])
        if r.get("venue"):
            bits.append("*%s*" % r["venue"])
        bits.append("%d cites (%.1f/yr)" % (r.get("citations", 0), r.get("_cpy", 0.0)))
        bits.append("src: %s" % "+".join(r.get("sources", [])))
        lines.append(" - ".join(bits))
        link = r.get("url") or ("https://doi.org/" + r["doi"] if r.get("doi") else "")
        if link:
            lines.append("<%s>" % link)
        if explain:
            c = r["_components"]
            lines.append("`text %.2f | field %.2f | cites %.2f | recency %.2f | venue %.2f`" % (
                c["text"], c["field"], c["cites"], c["recency"], c["venue"]))
        if show_abstract:
            lines.append("")
            if r.get("abstract"):
                lines.append(r["abstract"] if full_abstract
                             else snippet(r["abstract"], terms))
            else:
                lines.append("_[NO ABSTRACT RETRIEVED - do not summarise this paper "
                             "from its title alone; open the link to check it]_")
        lines.append("")
    return "\n".join(lines)


def format_csv(records):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["rank", "score", "text", "field", "cites_score", "recency", "venue_score",
                "title", "authors", "year", "venue", "citations", "cites_per_year",
                "doi", "url", "sources", "new"])
    for i, r in enumerate(records, 1):
        c = r["_components"]
        w.writerow([i, r["_score"], round(c["text"], 3), round(c["field"], 3),
                    round(c["cites"], 3), round(c["recency"], 3), round(c["venue"], 3),
                    r["title"], "; ".join(r.get("authors", [])), r.get("year") or "",
                    r.get("venue", ""), r.get("citations", 0), round(r.get("_cpy", 0), 2),
                    r.get("doi", ""), r.get("url", ""), "+".join(r.get("sources", [])),
                    int(bool(r.get("_new")))])
    return buf.getvalue()


def bib_key(r):
    first = (r.get("authors") or ["anon"])[0]
    last = re.sub(r"[^A-Za-z]", "", first.split()[-1] if first.split() else "anon").lower()
    yr = r.get("year") or "nd"
    word = ""
    for t in content_tokens(r.get("title", "")):
        word = re.sub(r"[^a-z]", "", t)
        if word:
            break
    return "%s%s%s" % (last or "anon", yr, word)


def format_bib(records):
    out = []
    used = set()
    for r in records:
        key = bib_key(r)
        k, n = key, 1
        while k in used:
            n += 1
            k = "%s%s" % (key, chr(ord("a") + n - 2))
        used.add(k)
        venue = r.get("venue", "")
        entry = "article" if r.get("type", "").startswith("journal") or (
            r.get("venue_type") == "journal") else "techreport"
        out.append("@%s{%s," % (entry, k))
        out.append("  title = {{%s}}," % r.get("title", ""))
        out.append("  author = {%s}," % " and ".join(r.get("authors", []) or ["Anonymous"]))
        if r.get("year"):
            out.append("  year = {%d}," % int(r["year"]))
        if venue:
            out.append("  %s = {%s}," % ("journal" if entry == "article" else "institution", venue))
        if r.get("doi"):
            out.append("  doi = {%s}," % r["doi"])
        if r.get("url"):
            out.append("  url = {%s}," % r["url"])
        out.append("}")
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Search driver
# ---------------------------------------------------------------------------

def run_search(query, args):
    sources = args.sources
    per_source = args.per_source
    collected = []
    counts = []

    if getattr(args, "rank_titles", None):
        if args.rank_titles == "-":
            raw_titles = sys.stdin.read().splitlines()
        else:
            with open(args.rank_titles, "r", encoding="utf-8") as f:
                raw_titles = f.read().splitlines()
        titles = [re.sub(r"^\s*[-*\d.)\]]+\s*", "", t).strip()
                  for t in raw_titles if t.strip()]
        records = resolve_titles(titles)
        log("  resolved %d/%d titles via OpenAlex" % (
            sum(1 for r in records if "unresolved" not in r["sources"]), len(titles)))
        records = dedupe(records)
        records, terms, _ = score_records(records, query or " ".join(titles[:3]),
                                          args.weights, args.field, args.half_life)
        return records, terms, "title-lookup(%d)" % len(records)

    for s in sources:
        fn = SOURCE_FUNCS.get(s)
        if not fn:
            log("  ! unknown source: %s" % s)
            continue
        try:
            got = fn(query, per_source, args.since, args.until,
                     since_date=getattr(args, "since_date", None),
                     until_date=getattr(args, "until_date", None),
                     sort=getattr(args, "sort", "relevance"),
                     extra_filter=args.openalex_filter,
                     categories=(None if args.field == "economics" else []))
        except Exception as e:
            log("  ! %s failed: %s: %s" % (s, type(e).__name__, e))
            got = []
        counts.append("%s(%d)" % (s, len(got)))
        collected.extend(got)
    log("  fetched: %s" % ", ".join(counts))

    records = dedupe(collected)

    if not args.no_enrich and "openalex" in sources:
        filled = enrich_from_openalex(records)
        if filled:
            log("  enriched %d thin records from OpenAlex" % filled)
        records = dedupe(records)

    if not args.allow_future:
        before = len(records)
        records = [r for r in records if not is_future_dated(r, args.max_future_days)]
        dropped = before - len(records)
        if dropped:
            log("  dropped %d record(s) dated more than %d days in the future "
                "(publisher metadata errors)" % (dropped, args.max_future_days))

    if args.require:
        req = [w.lower() for w in args.require]
        records = [r for r in records
                   if all(w in (r.get("title", "") + " " + r.get("abstract", "")).lower()
                          for w in req)]
    if args.exclude:
        exc = [w.lower() for w in args.exclude]
        records = [r for r in records
                   if not any(w in (r.get("title", "") + " " + r.get("abstract", "")).lower()
                              for w in exc)]
    if args.since:
        records = [r for r in records if not r.get("year") or r["year"] >= args.since]
    if args.until:
        records = [r for r in records if not r.get("year") or r["year"] <= args.until]

    records, terms, _ = score_records(records, query, args.weights, args.field, args.half_life)

    if args.field_min > 0:
        records = [r for r in records if r["_components"]["field"] >= args.field_min]
    if args.min_score > 0:
        records = [r for r in records if r["_score"] >= args.min_score]
    if getattr(args, "order", "score") == "date":
        records.sort(key=lambda x: (date_ordinal(x), x["_score"]), reverse=True)
    return records, terms, ", ".join(counts)


def apply_seen(records, sdir, new_only, mark_seen, query_label):
    path = os.path.join(sdir, "seen.json")
    seen = load_json(path, {})
    for r in records:
        r["_new"] = record_key(r) not in seen
    if new_only:
        records = [r for r in records if r["_new"]]
    if mark_seen:
        stamp = TODAY.isoformat()
        for r in records:
            k = record_key(r)
            if k not in seen:
                seen[k] = {"first_seen": stamp, "title": r.get("title", "")[:200],
                           "query": query_label}
        save_json(path, seen)
    return records


def parse_weights(spec):
    w = dict(DEFAULT_WEIGHTS)
    if not spec:
        return w
    for part in spec.split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip().lower()
        if k in w:
            try:
                w[k] = float(v)
            except ValueError:
                pass
    return w


def build_parser():
    p = argparse.ArgumentParser(
        prog="lit_scan.py",
        description="Multi-source literature search with relevance ranking "
                    "(OpenAlex, arXiv, Crossref, Semantic Scholar, NBER).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""examples:
  python lit_scan.py "AI exposure occupational mobility" --since 2023 --limit 15
  python lit_scan.py "\\"shift-share\\" labor demand" --explain --format md
  python lit_scan.py --profile ai-exposure --new-only --mark-seen
  python lit_scan.py --digest --since 2025 --limit 8
  python lit_scan.py --cited-by 10.1257/aer.20161500 --limit 20
""")
    p.add_argument("query", nargs="?", default="", help='search query; use "quotes" for phrases')
    p.add_argument("--since", type=int, help="minimum publication year")
    p.add_argument("--until", type=int, help="maximum publication year")
    g = p.add_argument_group("recency / date-first sourcing")
    g.add_argument("--latest", action="store_true",
                   help="newest-work preset: query sources newest-first, restrict to the "
                        "last 6 months, and score with a 6-month half-life. Combine with "
                        "--months to change the window")
    g.add_argument("--months", type=int,
                   help="rolling window: only work published in the last N months")
    g.add_argument("--since-date", help="minimum publication date, YYYY-MM-DD")
    g.add_argument("--until-date", help="maximum publication date, YYYY-MM-DD")
    g.add_argument("--sort", choices=["relevance", "date"], default="relevance",
                   help="how each source is queried: by its own relevance ranking "
                        "(default) or newest-first. 'date' fills the pool with recent "
                        "work, which is what you want when the field moves fast")
    g.add_argument("--order", choices=["score", "date"], default="score",
                   help="final ordering: composite score (default) or strictly newest-first")
    g.add_argument("--max-future-days", type=int, default=120,
                   help="drop records dated more than N days ahead (default 120); "
                        "publisher metadata errors otherwise dominate date-sorted results")
    g.add_argument("--allow-future", action="store_true",
                   help="keep implausibly future-dated records instead of dropping them")
    p.add_argument("--limit", type=int, default=10, help="results to display (default 10)")
    p.add_argument("--per-source", type=int, default=60,
                   help="candidates fetched per source (default 60)")
    p.add_argument("--sources", default=",".join(DEFAULT_SOURCES),
                   help="comma list from %s (default %s)" % (
                       "/".join(ALL_SOURCES), ",".join(DEFAULT_SOURCES)))
    p.add_argument("--field", default="economics",
                   help="field target for the field score: economics, any, or a keyword")
    p.add_argument("--field-min", type=float, default=0.0,
                   help="drop records with field score below this (0-1)")
    p.add_argument("--min-score", type=float, default=0.0, help="drop records below this score")
    p.add_argument("--require", action="append", default=[],
                   help="term that must appear in title/abstract (repeatable)")
    p.add_argument("--exclude", action="append", default=[],
                   help="term that must NOT appear (repeatable)")
    p.add_argument("--weights", default="",
                   help="override weights, e.g. text=0.5,recency=0.25,cites=0.1")
    p.add_argument("--half-life", type=float, default=4.0,
                   help="recency half-life in years (default 4)")
    p.add_argument("--format", default="md", choices=["md", "json", "csv", "bib"])
    p.add_argument("--out", help="write output to a file instead of stdout")
    p.add_argument("--explain", action="store_true", help="show score components")
    p.add_argument("--no-abstract", action="store_true", help="omit abstract snippets")
    p.add_argument("--full-abstract", action="store_true",
                   help="print the whole abstract, not a snippet - use this when "
                        "writing per-paper summaries so they are grounded in real text")
    p.add_argument("--no-enrich", action="store_true",
                   help="skip the OpenAlex backfill of missing abstracts/topics")
    p.add_argument("--new-only", action="store_true", help="only records not seen before")
    p.add_argument("--mark-seen", action="store_true", help="record shown items in the seen cache")
    p.add_argument("--profile", help="run a saved profile")
    p.add_argument("--digest", action="store_true", help="run every saved profile")
    p.add_argument("--list-profiles", action="store_true")
    p.add_argument("--add-profile", nargs=2, metavar=("NAME", "QUERY"))
    p.add_argument("--del-profile", metavar="NAME")
    p.add_argument("--state-dir", help="where profiles.json and seen.json live")
    p.add_argument("--cited-by", metavar="DOI",
                   help="papers citing this DOI/OpenAlex id (OpenAlex only)")
    p.add_argument("--scholar-url", action="store_true",
                   help="also print equivalent Google Scholar URLs")
    p.add_argument("--openalex-filter", help="raw extra OpenAlex filter, e.g. type:article")
    p.add_argument("--rank-titles", metavar="FILE",
                   help="rank a list of titles (one per line, '-' for stdin) against QUERY; "
                        "use this to score results harvested from Google Scholar")
    return p


def resolve_openalex_id(ident):
    ident = ident.strip()
    if re.match(r"^[Ww]\d+$", ident):
        return "W" + ident.lstrip("Ww")
    doi = norm_doi(ident)
    if doi:
        data = http_json("https://api.openalex.org/works/doi:%s?select=id" % urllib.parse.quote(doi))
        if data and data.get("id"):
            return data["id"].rsplit("/", 1)[-1]
    return None


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    sdir = state_dir(args.state_dir)
    prof_path = os.path.join(sdir, "profiles.json")
    profiles = load_json(prof_path, {})

    if args.list_profiles:
        if not profiles:
            print("no profiles saved in %s" % prof_path)
        else:
            print("profiles in %s\n" % prof_path)
            for name, p in sorted(profiles.items()):
                print("  %-22s %s" % (name, p.get("query", "")))
                extras = {k: v for k, v in p.items() if k != "query" and v}
                if extras:
                    print("  %-22s   %s" % ("", json.dumps(extras)))
        return 0

    if args.add_profile:
        name, q = args.add_profile
        entry = {"query": q}
        if args.since:
            entry["since"] = args.since
        if args.field != "economics":
            entry["field"] = args.field
        if args.require:
            entry["require"] = args.require
        if args.exclude:
            entry["exclude"] = args.exclude
        if args.months:
            entry["months"] = args.months
        if args.since_date:
            entry["since_date"] = args.since_date
        if args.latest or args.sort != "relevance":
            entry["sort"] = "date"
        if args.order != "score":
            entry["order"] = args.order
        if args.latest and not args.months:
            entry["months"] = 6
        profiles[name] = entry
        save_json(prof_path, profiles)
        print("saved profile '%s' -> %s" % (name, prof_path))
        return 0

    if args.del_profile:
        if profiles.pop(args.del_profile, None) is None:
            print("no such profile: %s" % args.del_profile)
            return 1
        save_json(prof_path, profiles)
        print("deleted profile '%s'" % args.del_profile)
        return 0

    args.sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    explicit_weights = bool(args.weights)
    args.weights = parse_weights(args.weights)

    # --latest is a preset: it only fills in what the user did not set themselves.
    if args.latest:
        args.sort = "date"
        if not args.months and not args.since and not args.since_date:
            args.months = 6
        if args.half_life == 4.0:
            args.half_life = 0.5
        if not explicit_weights:
            args.weights = parse_weights("recency=0.30,cites=0.05,text=0.45,"
                                         "field=0.12,venue=0.08")
    if args.months:
        cutoff = TODAY - timedelta(days=int(round(args.months * 30.44)))
        if not args.since_date:
            args.since_date = cutoff.isoformat()
        args.since = args.since or cutoff.year

    jobs = []
    if args.digest:
        if not profiles:
            print("no profiles saved; add one with --add-profile NAME \"query\"")
            return 1
        for name, p in sorted(profiles.items()):
            jobs.append((name, p))
    elif args.profile:
        p = profiles.get(args.profile)
        if not p:
            print("no such profile: %s (see --list-profiles)" % args.profile)
            return 1
        jobs.append((args.profile, p))
    elif args.cited_by:
        wid = resolve_openalex_id(args.cited_by)
        if not wid:
            print("could not resolve %s on OpenAlex" % args.cited_by)
            return 1
        args.openalex_filter = "cites:%s" % wid
        args.sources = ["openalex"]
        jobs.append(("cited-by %s" % args.cited_by, {"query": args.query or ""}))
    elif args.rank_titles:
        jobs.append(("harvested titles", {"query": args.query}))
    elif args.query:
        jobs.append((None, {"query": args.query}))
    else:
        parser.print_help()
        return 1

    chunks = []
    for name, spec in jobs:
        job = argparse.Namespace(**vars(args))
        query = spec.get("query", "")
        for k in ("since", "until", "field", "require", "exclude", "half_life",
                  "months", "since_date", "until_date", "sort", "order"):
            if spec.get(k) is not None and k in spec:
                setattr(job, k, spec[k])
        if spec.get("months") and not spec.get("since_date"):
            cutoff = TODAY - timedelta(days=int(round(spec["months"] * 30.44)))
            job.since_date = cutoff.isoformat()
            job.since = cutoff.year
        if not getattr(job, "openalex_filter", None):
            job.openalex_filter = args.openalex_filter
        label = name or query
        log("> %s%s" % (label, (" [%s]" % query) if name and query else ""))
        records, terms, source_summary = run_search(query, job)
        n_unique = len(records)
        records = apply_seen(records, sdir, args.new_only, args.mark_seen, label)
        records = records[:args.limit]

        meta = {"query": label if not name else "%s - %s" % (name, query),
                "n_unique": n_unique, "source_summary": source_summary,
                "weights": args.weights, "field_target": job.field, "since": job.since,
                "since_date": getattr(job, "since_date", None),
                "sort": getattr(job, "sort", "relevance"),
                "order": getattr(job, "order", "score")}

        if args.format == "md":
            chunks.append(format_md(records, meta, terms, args.explain,
                                    show_abstract=not args.no_abstract,
                                    full_abstract=args.full_abstract))
            if args.scholar_url:
                chunks.append("Google Scholar equivalents:\n" +
                              "\n".join("- <%s>" % u for u in scholar_urls(query, job.since)) + "\n")
        elif args.format == "json":
            clean = []
            for r in records:
                d = {k: v for k, v in r.items() if not k.startswith("_")}
                d["score"] = r["_score"]
                d["components"] = {k: round(v, 3) for k, v in r["_components"].items()}
                d["cites_per_year"] = round(r.get("_cpy", 0), 2)
                d["new"] = bool(r.get("_new"))
                d.pop("fields", None)
                clean.append(d)
            chunks.append(json.dumps({"meta": {k: v for k, v in meta.items()},
                                      "results": clean}, indent=2, ensure_ascii=False))
        elif args.format == "csv":
            chunks.append(format_csv(records))
        elif args.format == "bib":
            chunks.append(format_bib(records))

    text = "\n\n".join(chunks)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        log("wrote %s (%d bytes)" % (args.out, len(text.encode("utf-8"))))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
