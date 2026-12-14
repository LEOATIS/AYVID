"""Extract point-in-time supply-chain edges from SEC filings (stdlib only).

For each filer in a universe this lists its annual reports (10-K, 20-F; 10-Q
optionally) filed since a start date from the EDGAR submissions JSON,
downloads the primary document, strips HTML and runs three deterministic
extractors on the text:

(a) customer concentration: "Sales to Apple represented 22% of net revenue",
    "Apple accounted for 22%, 20% and 18% of revenue in fiscal 2020, 2019
    and 2018" (first figure = most recent year), "We depend on Apple for a
    substantial portion of our revenue" (named, unweighted).
    -> Edge(src=filer, dst=customer, relation="customer", weight=share).
    Unnamed customers ("Customer A", "one customer") are counted but never
    become edges; a named edge only appears when some filing names them.
(b) key / sole-source suppliers: "we rely on TSMC to manufacture ...",
    "sole source", "single source", "manufactured by", "limited number of
    suppliers" ... -> Edge(src=supplier, dst=filer, relation="supplier").
(c) competitors named in a Competition section, or anywhere in sentences
    like "our competitors include X, Y and Z" / "we compete with X"
    -> Edge(src=filer, dst=competitor, relation="competitor").

Names resolve to tickers through ``data_store/pit_graph/company_name_map.json``
(case-sensitive, word-bounded, longest alias first). Every edge keeps the
filing date, accession, document URL, form and a <=300-char excerpt.

Run (network; SEC fair-access: declared User-Agent, <5 req/s, raw files cached
outside the repo):

    python -m graph_intelligence.pit_extract \
        --universe data_store/pit_graph/universe.json \
        --cache "$AYVID_EDGAR_CACHE" --out data_store/supply_edges_pit.jsonl

``--offline`` re-runs extraction from the cache only.
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
NAME_MAP_PATH = REPO_ROOT / "data_store/pit_graph/company_name_map.json"
UNIVERSE_PATH = REPO_ROOT / "data_store/pit_graph/universe.json"
EDGES_OUT_PATH = REPO_ROOT / "data_store/supply_edges_pit.jsonl"

USER_AGENT = "AYVID Research research@ayvid.ai"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/{name}"
ARCHIVE_DOC_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
DEFAULT_FORMS = ("10-K", "20-F")
EXCERPT_MAX = 300
# /Archives/ documents are immutable and cached forever; everything else
# (submissions/CIK*.json, company_tickers.json) changes as companies file, so
# online runs refetch it once the cached copy is older than this.
MUTABLE_CACHE_TTL_S = 24 * 3600


# ── HTTP with cache + rate limit ───────────────────────────────────────────


class EdgarClient:
    """Minimal EDGAR fetcher: declared User-Agent, <= 1/min_interval req/s,
    every response cached on disk keyed by host/path (immutable /Archives/
    docs forever; submissions and ticker maps for MUTABLE_CACHE_TTL_S online)."""

    def __init__(
        self,
        cache_dir: Path,
        user_agent: str = USER_AGENT,
        min_interval: float = 0.25,
        offline: bool = False,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.user_agent = user_agent
        self.min_interval = min_interval
        self.offline = offline
        self._last = 0.0
        self.network_calls = 0
        cafile = os.environ.get("SSL_CERT_FILE")
        self._ctx = ssl.create_default_context(cafile=cafile if cafile else None)

    def cache_path(self, url: str) -> Path:
        u = urlparse(url)
        safe = re.sub(r"[^A-Za-z0-9._/-]", "_", u.path.lstrip("/"))
        return self.cache_dir / u.netloc / safe

    @staticmethod
    def is_immutable(url: str) -> bool:
        return urlparse(url).path.startswith("/Archives/")

    def _cache_fresh(self, url: str, path: Path) -> bool:
        if self.offline or self.is_immutable(url):
            return True
        return time.time() - path.stat().st_mtime < MUTABLE_CACHE_TTL_S

    def get(self, url: str) -> bytes:
        path = self.cache_path(url)
        cached = path.exists()
        if cached and self._cache_fresh(url, path):
            return path.read_bytes()
        if self.offline:
            raise FileNotFoundError(f"not cached (offline): {url}")
        try:
            body = self._fetch(url)
        except (urllib.error.URLError, OSError):
            if cached:  # stale beats nothing when SEC is unreachable
                return path.read_bytes()
            raise
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(body)
        tmp.replace(path)
        return body

    def _fetch(self, url: str) -> bytes:
        delay = 2.0
        for attempt in range(4):
            wait = self._last + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.network_calls += 1
            req = urllib.request.Request(
                url, headers={"User-Agent": self.user_agent, "Accept-Encoding": "gzip"}
            )
            try:
                with urllib.request.urlopen(req, timeout=60, context=self._ctx) as resp:
                    body = resp.read()
                    if resp.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                    return body
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise
        raise RuntimeError(f"unreachable: {url}")

    def get_json(self, url: str) -> dict:
        return json.loads(self.get(url).decode("utf-8"))


# ── Filing listing ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Filing:
    ticker: str
    cik: int
    form: str
    filed_at: date
    accession: str
    primary_doc: str

    @property
    def url(self) -> str:
        return ARCHIVE_DOC_URL.format(
            cik=self.cik, acc=self.accession.replace("-", ""), doc=self.primary_doc
        )


def ticker_cik_map(client: EdgarClient) -> dict[str, int]:
    data = client.get_json(TICKERS_URL)
    out: dict[str, int] = {}
    for row in data.values():
        out.setdefault(str(row["ticker"]).upper(), int(row["cik_str"]))
    return out


def _rows(block: dict) -> list[dict]:
    keys = ("form", "filingDate", "accessionNumber", "primaryDocument")
    cols = [block.get(k, []) for k in keys]
    return [dict(zip(keys, vals, strict=True)) for vals in zip(*cols, strict=True)]


def list_filings(
    client: EdgarClient,
    ticker: str,
    cik: int,
    forms: tuple[str, ...] = DEFAULT_FORMS,
    since: date = date(2015, 1, 1),
) -> list[Filing]:
    """Original (non-amended) filings of ``forms`` filed on/after ``since``."""
    sub = client.get_json(SUBMISSIONS_URL.format(name=f"CIK{cik:010d}.json"))
    rows = _rows(sub.get("filings", {}).get("recent", {}))
    for f in sub.get("filings", {}).get("files", []):
        if str(f.get("filingTo", "9999")) >= since.isoformat():
            rows += _rows(client.get_json(SUBMISSIONS_URL.format(name=f["name"])))
    seen: set[str] = set()
    out: list[Filing] = []
    for r in rows:
        if r["form"] not in forms or not r["primaryDocument"]:
            continue
        filed = date.fromisoformat(r["filingDate"])
        if filed < since or r["accessionNumber"] in seen:
            continue
        seen.add(r["accessionNumber"])
        out.append(Filing(ticker, cik, r["form"], filed, r["accessionNumber"], r["primaryDocument"]))
    out.sort(key=lambda f: (f.filed_at, f.accession))
    return out


# ── HTML -> text ───────────────────────────────────────────────────────────

_BLOCK_TAGS = {
    "p", "div", "br", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "article", "ul", "ol", "title", "center", "dd", "dt", "hr",
}
_SKIP_TAGS = {"script", "style", "head", "ix:header"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    """Visible text with one line per block element; whitespace collapsed."""
    if "<" not in raw[:5000] and "<html" not in raw.lower()[:5000]:
        text = raw
    else:
        p = _TextExtractor()
        p.feed(raw)
        p.close()
        text = "".join(p.parts)
    text = html.unescape(text).replace("\xa0", " ").replace("​", "")
    text = text.replace("’", "'").replace("‘", "'")
    text = text.replace("“", '"').replace("”", '"')
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in text.split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln or (out and out[-1]):
            out.append(ln)
    return "\n".join(out).strip()


_ABBREV = {
    "inc", "co", "corp", "ltd", "no", "nos", "u.s", "s.a", "n.v", "plc", "llc", "l.p", "mr",
    "ms", "dr", "st", "jr", "vs", "etc", "e.g", "i.e", "approx", "fig", "u.k", "s.p.a", "ag",
    "b.v", "co.,ltd", "j.p", "c.h", "j.b", "a.p",
}


def split_sentences(text: str, max_len: int = 1500) -> list[str]:
    """Sentences from block text; table-like fragments longer than max_len skipped."""
    out: list[str] = []
    for para in text.split("\n"):
        para = para.strip()
        if not para:
            continue
        start = 0
        for m in re.finditer(r"[.!?]\s+(?=[A-Z\"(])", para):
            words = para[start : m.start()].split()
            prev = words[-1].lower() if words else ""
            if prev.rstrip(".") in _ABBREV or len(prev) == 1:
                continue
            out.append(para[start : m.start() + 1].strip())
            start = m.end()
        out.append(para[start:].strip())
    return [s for s in out if s and len(s) <= max_len]


# ── Name resolution ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    name: str
    ticker: str | None


class NameResolver:
    def __init__(self, aliases: dict[str, str | None]) -> None:
        self.aliases = aliases
        names = sorted(aliases, key=lambda n: (-len(n), n))
        alt = "|".join(re.escape(n) for n in names)
        # Word-bounded; allow a trailing possessive. "Intel-based" still matches Intel.
        self._rx = re.compile(rf"(?<![A-Za-z0-9&])(?:{alt})(?![A-Za-z0-9])")

    @classmethod
    def from_file(cls, path: Path = NAME_MAP_PATH) -> NameResolver:
        return cls(json.loads(Path(path).read_text(encoding="utf-8"))["aliases"])

    def find(self, text: str) -> list[Mention]:
        out: list[Mention] = []
        for m in self._rx.finditer(text):
            name = m.group(0)
            # "(UPS)" style defined abbreviations are not company mentions.
            if (
                name.isupper()
                and len(name) <= 4
                and m.start() > 0
                and text[m.start() - 1] == "("
                and text[m.end() : m.end() + 1] == ")"
            ):
                continue
            out.append(Mention(m.start(), m.end(), name, self.aliases[name]))
        return out


# ── Extractors (pure functions over text) ──────────────────────────────────


@dataclass(frozen=True)
class Candidate:
    src: str
    dst: str
    relation: str
    weight: float | None
    excerpt: str
    matched_name: str
    rule: str


_PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s?(?:%|percent\b)")
_REV = r"(?:net revenues?|total revenues?|revenues?|net sales|total net sales|sales|net product sales|product revenues?)"
_PCT_OF_REV = re.compile(
    r"^\s*(?:(?:,|and|or)\s*\d{1,3}(?:\.\d+)?\s?(?:%|percent)\s*)*"
    r"(?:\s*,)?\s*(?:respectively,?\s*)?of\s+(?:our\s+|the\s+company's\s+|its\s+|the\s+|total\s+|"
    r"net\s+|consolidated\s+|gross\s+|worldwide\s+|fiscal\s+\d{4}\s+)*" + _REV + r"\b",
    re.I,
)
_NOT_REV_SHARE = re.compile(
    r"^\s*(?:,\s*)?(?:respectively,?\s*)?of\s+(?:our\s+|the\s+|total\s+|net\s+|gross\s+)*"
    r"(?:accounts receivable|receivables|purchases|inventor|cost of|shares|outstanding|"
    r"backlog|assets|the\s+\w+\s+segment)",
    re.I,
)
_REV_WORD = re.compile(_REV, re.I)
# A share-of-revenue verb ("Apple accounted for net sales of 45%") — without it
# a percentage near the word "revenue" is just as likely a growth rate.
_SHARE_CUE = re.compile(
    r"\b(?:accounted for|account for|accounts for|represent(?:ed|s|ing)?|comprised|constituted|made up)\b",
    re.I,
)
# "revenue increased 45%", "grew 45% year over year": a change, not a share.
_GROWTH_BEFORE = re.compile(
    r"\b(?:increased?|increases|increasing|decreased?|decreases|decreasing|grew|grow|grows|growth|"
    r"rose|rise|rises|fell|fall|falls|declined?|declines|declining|up|down)\b"
    r"(?:\s+(?:by|of|to|from|approximately|about|nearly|roughly|over|more than|almost))*\s*$",
    re.I,
)
_GROWTH_AFTER = re.compile(
    r"^\s*(?:year[- ]over[- ]year|y/y|yoy|sequentially|(?:increase|decrease|growth|decline|rise)\b)",
    re.I,
)


def _is_growth_pct(text: str, start: int, end: int) -> bool:
    return bool(_GROWTH_BEFORE.search(text[max(0, start - 40) : start])
                or _GROWTH_AFTER.match(text[end : end + 40]))
_CUST_CUE = re.compile(
    r"\b(?:accounted for|represented|comprised|constituted|made up|sales to|revenues? from|"
    r"net sales to|customers?)\b",
    re.I,
)
_NEGATION = re.compile(
    r"\bno (?:single |other |one |individual )?customers?\b|\bnone of (?:our|its) customers\b|"
    r"\bdid not have any (?:single )?customers?\b|\bno customer accounted\b|\bnot have any customer",
    re.I,
)
_UNNAMED = re.compile(
    r"\b(?:Customer [A-Z]\b|one customer|two customers|three customers|a single customer|"
    r"one of our customers|largest customer|an? (?:end )?customer)\b"
)
_DEPEND_REV = re.compile(
    r"\b(?:depend|depends|dependent|rely|relies|reliant|reliance)\s+(?:heavily\s+|substantially\s+|"
    r"significantly\s+)?(?:up)?on\b[^.;]{0,120}?\b(?:for|to generate)\b[^.;]{0,80}\b(?:revenues?|sales)\b",
    re.I,
)
_SUPPLY_CUE = re.compile(
    r"\b(?:rely|relies|relied|reliance|rel[yi]ing|depend|depends|depended|dependent|dependence)\s+"
    r"(?:heavily\s+|substantially\s+|exclusively\s+|primarily\s+|solely\s+)?(?:up)?on\b|"
    r"\bsole[- ]sourced?\b|\bsingle[- ]sourced?\b|\bsole (?:supplier|manufacturer|provider|source)|"
    r"\blimited number of (?:suppliers|sources|vendors|manufacturers|foundries|third[- ]party)|"
    r"\b(?:manufactured|fabricated|produced|assembled|supplied|built) (?:for us )?by\b|"
    r"\bfoundr(?:y|ies)\b|\bcontract manufactur|\boutsourc|"
    r"\b(?:key|principal|primary|main|major|significant) (?:suppliers?|vendors?)\b|"
    r"\bsuppliers?,? (?:such as|including|include)\b|\bwe (?:purchase|source|obtain|buy)\b",
    re.I,
)
_LIST_TAIL = r"\s*(?:[\w.&'-]+(?:\s+[\w.&'-]+){0,3}\s*(?:,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+))*$"
_NOT_SUPPLIER_PREFIX = re.compile(
    r"(?:\bfor|\bto|\bcustomers?,?(?: such as| including| like)?|\bcompetitors?,?"
    r"(?: such as| including)?|\bclients?(?: such as)?|\bsell(?:s|ing)? to|\bpartners? such as)"
    + _LIST_TAIL,
    re.I,
)
_NOT_COMPETITOR_PREFIX = re.compile(
    r"\b(?:customers?|suppliers?|partners?|vendors?),?(?: such as| including| like)?" + _LIST_TAIL,
    re.I,
)
_COMPETE_CUE = re.compile(
    r"\bcompet(?:e|es|ed|ing|itor|itors|ition|itive)\b", re.I
)
_STRONG_COMPETE = re.compile(
    r"\b(?:principal|primary|main|major|significant|key|current|direct)?\s*competitors\s+"
    r"(?:include|includes|included|are|consist of|such as|like|,)|\bcompete(?:s)?\s+"
    r"(?:directly\s+|primarily\s+|principally\s+|mainly\s+|with\s+companies\s+such\s+as\s+)?"
    r"(?:with|against)\b|\bcompetitors such as\b|\bcompetition from\b",
    re.I,
)
_COMPETITION_HEADING = re.compile(
    r"^(?:item\s+\d+[a-z]?\.?\s*)?(?:competition|competitive (?:environment|conditions|landscape|"
    r"position|factors)|competitors)\.?$",
    re.I,
)


def make_excerpt(sentence: str, anchor: int, limit: int = EXCERPT_MAX) -> str:
    s = sentence.strip()
    if len(s) <= limit:
        return s
    half = (limit - 6) // 2
    lo = max(0, anchor - half)
    hi = min(len(s), lo + limit - 6)
    lo = max(0, hi - (limit - 6))
    cut = s[lo:hi]
    if lo > 0:
        cut = "..." + cut[cut.find(" ") + 1 :] if " " in cut[:30] else "..." + cut
    if hi < len(s):
        cut = (cut[: cut.rfind(" ")] if " " in cut[-30:] else cut) + "..."
    return cut[:limit]


def _named(mentions: list[Mention], filer: str) -> list[Mention]:
    return [m for m in mentions if m.ticker and m.ticker != filer]


def _rev_pct_after(sentence: str, pos: int, stop: int) -> tuple[float, int] | None:
    """First percentage in sentence[pos:stop] that is a share of revenue."""
    window = sentence[pos:stop]
    for pm in _PCT.finditer(window):
        tail = window[pm.end() : pm.end() + 140]
        if _NOT_REV_SHARE.match(tail) or _is_growth_pct(window, pm.start(), pm.end()):
            continue
        before = window[: pm.start()]
        if _PCT_OF_REV.match(tail) or (_SHARE_CUE.search(before) and _REV_WORD.search(before)):
            val = float(pm.group(1))
            if 0 < val <= 100:
                return val / 100.0, pos + pm.start()
    return None


def _rev_pct_before(sentence: str, start: int, pos: int) -> tuple[float, int] | None:
    """'22% of our net revenue came from sales to Apple' style (pct precedes name)."""
    window = sentence[start:pos]
    found = None
    for pm in _PCT.finditer(window):
        tail = window[pm.end() :]
        if _is_growth_pct(window, pm.start(), pm.end()):
            continue
        if _PCT_OF_REV.match(tail) and re.search(
            r"\b(?:from|to|by|attributable to)\b[^%]{0,60}$", tail, re.I
        ):
            val = float(pm.group(1))
            if 0 < val <= 100:
                found = (val / 100.0, start + pm.start())
    return found


def extract_customers(text_or_sentences, filer: str, resolver: NameResolver):
    """Customer-concentration edges. Returns (candidates, unnamed_count)."""
    sentences = (
        split_sentences(text_or_sentences) if isinstance(text_or_sentences, str) else text_or_sentences
    )
    out: list[Candidate] = []
    unnamed = 0
    for s in sentences:
        has_pct = bool(_PCT.search(s))
        dep = _DEPEND_REV.search(s)
        if not (has_pct and _REV_WORD.search(s) and _CUST_CUE.search(s)) and not dep:
            continue
        if _NEGATION.search(s):
            continue
        # Pair over every recognised name (unlisted ones included) so that a
        # "respectively" list stays aligned; only listed tickers become edges.
        mentions = [m for m in resolver.find(s) if m.ticker != filer]
        if not any(m.ticker for m in mentions):
            if has_pct and _UNNAMED.search(s):
                unnamed += 1
            continue
        if _COMPETE_CUE.search(s) and not has_pct:
            continue
        paired: dict[int, tuple[float, int]] = {}
        if has_pct and re.search(r"\brespectively\b", s, re.I) and len(mentions) > 1:
            pcts = []
            for pm in _PCT.finditer(s, mentions[0].start):
                tail = s[pm.end() : pm.end() + 140]
                if not _NOT_REV_SHARE.match(tail):
                    pcts.append((float(pm.group(1)) / 100.0, pm.start()))
            if len(pcts) >= len(mentions) and _REV_WORD.search(s):
                for i, m in enumerate(mentions):
                    paired[i] = pcts[i]
        for i, m in enumerate(mentions):
            if m.ticker is None:
                continue
            got = paired.get(i)
            if got is None and has_pct:
                nxt = mentions[i + 1].start if i + 1 < len(mentions) else len(s)
                got = _rev_pct_after(s, m.end, min(nxt, m.end + 240))
                if got is None:
                    prev_end = mentions[i - 1].end if i > 0 else 0
                    got = _rev_pct_before(s, max(prev_end, m.start - 200), m.start)
            if got is not None:
                weight, anchor = got
                out.append(
                    Candidate(filer, m.ticker, "customer", round(weight, 4),
                              make_excerpt(s, anchor), m.name, "customer_pct")
                )
            elif dep and dep.start() <= m.start <= dep.end() + 40:
                out.append(
                    Candidate(filer, m.ticker, "customer", None,
                              make_excerpt(s, m.start), m.name, "customer_dependence")
                )
    return out, unnamed


_PRECEDING_OK = re.compile(r"sole|single|key|principal|primary|main|major|significant|suppliers?", re.I)


def _near_cue(cue: re.Match, m: Mention) -> bool:
    """Supplier names follow verb cues ("we rely on X", "manufactured by X");
    noun cues ("X is our sole source") may also follow the name."""
    if cue.start() <= m.start <= cue.end() + 200:
        return True
    return bool(_PRECEDING_OK.search(cue.group(0))) and cue.start() - 100 <= m.start < cue.start()


# "X is dependent upon us", "produced by us": the dependence runs the other way.
_CUE_POINTS_AT_FILER = re.compile(r"^\s*(?:us|the company|ourselves)\b", re.I)
_FIRST_PERSON = re.compile(r"\b(?:we|our|us|the company)\b", re.I)
# "manufactured by X" only says X supplies the filer when the thing made is
# the filer's ("our wafers are fabricated by X"), so the passive cue needs a
# first-person word just before it.
_PASSIVE_CUE = re.compile(r"(?:manufactured|fabricated|produced|assembled|supplied|built) ", re.I)


def _speaks_for_filer(sentence: str, mentions: list[Mention], filer: str) -> bool:
    """A supply sentence must be about the filer's own sourcing: it says
    we/our/us/the Company, or names the filer itself. "...the F-35 aircraft
    being produced by Lockheed Martin" in RTX's 10-K is about a customer's
    product, not about who supplies RTX."""
    return bool(_FIRST_PERSON.search(sentence)) or any(m.ticker == filer for m in mentions)


def extract_suppliers(text_or_sentences, filer: str, resolver: NameResolver) -> list[Candidate]:
    sentences = (
        split_sentences(text_or_sentences) if isinstance(text_or_sentences, str) else text_or_sentences
    )
    out: list[Candidate] = []
    for s in sentences:
        cues = [
            c for c in _SUPPLY_CUE.finditer(s)
            if not _CUE_POINTS_AT_FILER.match(s[c.end():])
            and (not _PASSIVE_CUE.match(c.group(0)) or _FIRST_PERSON.search(s[max(0, c.start() - 80):c.start()]))
        ]
        if not cues:
            continue
        if _DEPEND_REV.search(s) or (_PCT.search(s) and re.search(r"\bsales to\b", s, re.I)):
            continue  # customer dependence, handled by extract_customers
        if _COMPETE_CUE.search(s) and not re.search(r"sole[- ]source|single[- ]source", s, re.I):
            continue
        found = resolver.find(s)
        if not _speaks_for_filer(s, found, filer):
            continue
        seen: set[str] = set()
        for m in _named(found, filer):
            if m.ticker in seen:
                continue
            prefix = s[max(0, m.start - 60) : m.start]
            if _NOT_SUPPLIER_PREFIX.search(prefix):
                continue
            if not any(_near_cue(c, m) for c in cues):
                continue
            seen.add(m.ticker)
            out.append(
                Candidate(m.ticker, filer, "supplier", None, make_excerpt(s, m.start), m.name,
                          "supplier_cue")
            )
    return out


def competition_sections(text: str, max_chars: int = 8000) -> list[str]:
    lines = text.split("\n")
    sections: list[str] = []
    i = 0
    while i < len(lines):
        if _COMPETITION_HEADING.match(lines[i].strip()):
            buf: list[str] = []
            size = 0
            j = i + 1
            while j < len(lines) and size < max_chars:
                ln = lines[j].strip()
                is_heading = (
                    ln and len(ln) < 80 and not ln.endswith((".", ":", ";", ","))
                    and ln[:1].isupper() and size > 200
                )
                if is_heading:
                    break
                buf.append(ln)
                size += len(ln)
                j += 1
            sections.append("\n".join(buf))
            i = j
        else:
            i += 1
    return sections


def extract_competitors(text: str, filer: str, resolver: NameResolver) -> list[Candidate]:
    out: list[Candidate] = []
    in_section = {s for sec in competition_sections(text) for s in split_sentences(sec)}
    for s in split_sentences(text):
        if s in in_section:
            if not _COMPETE_CUE.search(s):
                continue
            rule = "competition_section"
        elif _STRONG_COMPETE.search(s):
            rule = "competitor_cue"
        else:
            continue
        for m in _named(resolver.find(s), filer):
            prefix = s[max(0, m.start - 40) : m.start]
            if _NOT_COMPETITOR_PREFIX.search(prefix):
                if not re.search(r"\bcompet", s[m.end : m.end + 60], re.I):
                    continue
            out.append(
                Candidate(filer, m.ticker, "competitor", None, make_excerpt(s, m.start), m.name, rule)
            )
    return out


def extract_from_text(text: str, filer: str, resolver: NameResolver) -> tuple[list[Candidate], int]:
    sentences = split_sentences(text)
    customers, unnamed = extract_customers(sentences, filer, resolver)
    cands = customers + extract_suppliers(sentences, filer, resolver)
    cands += extract_competitors(text, filer, resolver)
    # One candidate per (src, dst, relation) per filing: first weighted wins,
    # else first seen.
    best: dict[tuple[str, str, str], Candidate] = {}
    for c in cands:
        key = (c.src, c.dst, c.relation)
        cur = best.get(key)
        if cur is None or (cur.weight is None and c.weight is not None):
            best[key] = c
    return list(best.values()), unnamed


# ── Run over a universe ────────────────────────────────────────────────────


def edge_row(c: Candidate, f: Filing) -> dict:
    return {
        "src": c.src,
        "dst": c.dst,
        "relation": c.relation,
        "weight": c.weight,
        "filed_at": f.filed_at.isoformat(),
        "source_url": f.url,
        "accession": f.accession,
        "excerpt": c.excerpt,
        "form": f.form,
        "filer": f.ticker,
        "matched_name": c.matched_name,
        "rule": c.rule,
    }


def run(
    tickers: list[dict],
    client: EdgarClient,
    resolver: NameResolver,
    forms: tuple[str, ...] = DEFAULT_FORMS,
    since: date = date(2015, 1, 1),
    max_filings: int | None = None,
    log=print,
) -> tuple[list[dict], dict]:
    report: dict = {"filers": {}, "unresolved_cik": [], "errors": []}
    try:
        cik_map = ticker_cik_map(client)
    except Exception as exc:  # noqa: BLE001
        report["errors"].append(f"company_tickers.json: {exc}")
        cik_map = {}
    rows: list[dict] = []
    for entry in tickers:
        t = entry["ticker"]
        cik = entry.get("cik") or cik_map.get(t.upper().replace(".", "-"))
        if not cik:
            report["unresolved_cik"].append(t)
            log(f"[skip] {t}: no CIK")
            continue
        try:
            filings = list_filings(client, t, int(cik), forms, since)
        except Exception as exc:  # noqa: BLE001
            report["errors"].append(f"{t} submissions: {exc}")
            log(f"[error] {t}: {exc}")
            continue
        if max_filings:
            filings = filings[-max_filings:]
        stats = Counter()
        for f in filings:
            try:
                raw = client.get(f.url).decode("utf-8", errors="replace")
            except Exception as exc:  # noqa: BLE001
                report["errors"].append(f"{t} {f.accession}: {exc}")
                continue
            cands, unnamed = extract_from_text(html_to_text(raw), t, resolver)
            stats["filings"] += 1
            stats["unnamed_customer_sentences"] += unnamed
            for c in cands:
                stats[c.relation] += 1
                rows.append(edge_row(c, f))
        report["filers"][t] = dict(stats)
        log(f"[ok] {t}: {dict(stats)}")
    rows.sort(key=lambda r: (r["filed_at"], r["filer"], r["relation"], r["src"], r["dst"]))
    return rows, report


def write_jsonl(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".jsonl.part")
    with tmp.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=False) + "\n")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--universe", type=Path, default=UNIVERSE_PATH)
    ap.add_argument("--tickers", help="comma list; overrides --universe")
    ap.add_argument(
        "--cache",
        type=Path,
        default=Path(os.environ.get("AYVID_EDGAR_CACHE", Path.home() / ".cache/ayvid/edgar")),
        help="raw download cache, outside the repo (env AYVID_EDGAR_CACHE)",
    )
    ap.add_argument("--out", type=Path, default=EDGES_OUT_PATH)
    ap.add_argument("--forms", default=",".join(DEFAULT_FORMS))
    ap.add_argument("--since", default="2015-01-01")
    ap.add_argument("--max-filings", type=int, default=None)
    ap.add_argument("--offline", action="store_true", help="use cached downloads only")
    ap.add_argument("--report", type=Path, default=None, help="write run report JSON here")
    args = ap.parse_args(argv)

    if args.tickers:
        tickers = [{"ticker": t.strip(), "cik": None} for t in args.tickers.split(",") if t.strip()]
    else:
        tickers = json.loads(args.universe.read_text())["tickers"]
    client = EdgarClient(args.cache, offline=args.offline)
    rows, report = run(
        tickers, client, NameResolver.from_file(), tuple(args.forms.split(",")),
        date.fromisoformat(args.since), args.max_filings,
        log=lambda m: print(m, file=sys.stderr),
    )
    write_jsonl(rows, args.out)
    report["edges"] = len(rows)
    report["by_relation"] = dict(Counter(r["relation"] for r in rows))
    report["by_rule"] = dict(Counter(r["rule"] for r in rows))
    report["network_calls"] = client.network_calls
    if args.report:
        args.report.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "filers"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
