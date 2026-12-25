"""Section identity: whether an as-written citation key is the current provision today.

Rules (Phase 0/0b evidence in the plan Audit Record): only explicit/Constitution forms can be
eligible (D8); a citation must land in the pinned law-copy snapshot, not be a simultaneous
duplicate, not belong to a recodified-away family (CR 42.12 -> Chapter 42A, CR 46.02 -> 46B,
CR 45 -> 45A, ...), and not predate its code's present numbering. Reused numbers (Penal Code
46.06, renumbered 1994-09-01 in the ch. 900 sweep) need context validation or stay unknown.
A mapping stated in the opinion itself ("(now Tex. Gov't Code section 508.150(b))") wins.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
from dataclasses import dataclass
from typing import Iterable

from atlas.caselaw.parse import CODE_ANY, CitationHit

# Present-numbering start per code, from official chapter-1 history PDFs (tcss.legis.texas.gov,
# fetched 2026-12-10/11; FA: Acts 1973 63rd Leg. ch. 543/544; ED: Acts 1995 74th Leg. ch. 260
# recodification eff. 1995-05-30; ES: Acts 2013 eff. 2014-01-01; IN: 2001 recodification acts).
CODE_START: dict[str, dt.date] = {
    "AG": dt.date(1981, 9, 1), "AL": dt.date(1977, 9, 1), "BC": dt.date(1967, 9, 1),
    "BO": dt.date(2006, 1, 1), "CP": dt.date(1985, 9, 1), "CR": dt.date(1966, 1, 1),
    "ED": dt.date(1995, 5, 30), "EL": dt.date(1986, 1, 1), "ES": dt.date(2014, 1, 1),
    "FA": dt.date(1974, 1, 1), "FI": dt.date(1997, 9, 1), "GV": dt.date(1985, 9, 1),
    "HS": dt.date(1989, 9, 1), "HR": dt.date(1979, 9, 1), "IN": dt.date(2001, 9, 1),
    "LA": dt.date(1993, 9, 1), "LG": dt.date(1987, 9, 1), "NR": dt.date(1977, 9, 1),
    "OC": dt.date(1999, 9, 1), "PW": dt.date(1975, 9, 1), "PE": dt.date(1974, 1, 1),
    "PR": dt.date(1984, 1, 1), "SD": dt.date(2005, 4, 1), "TX": dt.date(1982, 1, 1),
    "TN": dt.date(1995, 9, 1), "UT": dt.date(1997, 9, 1), "WA": dt.date(1971, 8, 30),
    "CN": dt.date(1876, 1, 1),
}

# Penal Code ch. 46 sweep: Acts 1993, 73rd Leg. ch. 900, Sec. 1.01, eff. 1994-09-01
# (official PE.46 history). Old number -> current number it became.
PE46_RENUMBER_EFF = dt.date(1994, 9, 1)
PE46_RENUMBERED_FROM = {
    "46.04": "46.03", "46.05": "46.04", "46.06": "46.05", "46.07": "46.06",
    "46.08": "46.07", "46.09": "46.08", "46.10": "46.09", "46.11": "46.10",
}
_PE46_OLD_WORDS = ("prohibited weapon", "short-barrel", "short barreled", "machine gun",
                   "switchblade", "knuckles", "chemical dispensing", "illegal firearm")
_PE46_CURRENT_WORDS = ("unlawful transfer", "sells, rents, leases", "loans, or gives a handgun",
                       "younger than 18", "location-restricted knife", "intentionally or knowingly sells")

# As-written keys verified absent from the 2026-12-10 law snapshot (recodified away or repealed).
DEAD_KEYS = frozenset({
    "CR 42.12", "CR 46.02", "CR 45.06", "CR 45.50", "CR 45.52", "CR 20.21", "CR 31.03", "CR 13.17",
    "FA 5.01", "GV 531.077", "GV 531.102", "GV 60.152", "TX 191.1443",
})
DEAD_PREFIXES = ("TX 159.", "TX 211.")  # whole chapters absent from the snapshot

# Simultaneous duplicates in the pinned snapshot (same key enacted twice, generated_at
# 2026-12-11T03:21:35Z, listing sha256 A7CEB31F...): attribution is impossible, always unknown.
DUPLICATE_KEYS = frozenset([
    "AG 165.022",
    "AG 59.016",
    "AL 43.01",
    "AL 43.04",
    "BC 121.001",
    "BC 121.002",
    "BC 121.003",
    "BC 121.051",
    "BC 121.052",
    "BC 121.053",
    "BC 121.054",
    "BC 121.101",
    "BC 121.102",
    "BC 17.56",
    "BO 1.056",
    "BO 11.203",
    "BO 9.105",
    "CN 3.49-d-14",
    "CN 3.49-d-16",
    "CN 3.49-n",
    "CN 8.1-n",
    "CP 100B.001",
    "CP 100B.002",
    "CP 100B.003",
    "CP 122.001",
    "CR 2A.001",
    "ED 26.0025",
    "ED 51.904",
    "ED 51.954",
    "ED 51.957",
    "ED 61.026",
    "ED 61.070",
    "EL 62.005",
    "EL 66.0021",
    "EL 85.033",
    "EL 85.071",
    "EL 87.021",
    "EL 87.022",
    "EL 87.103",
    "EL 87.104",
    "EL 87.1231",
    "ES 1101.103",
    "ES 1101.104",
    "ES 1102.002",
    "ES 1202.152",
    "ES 1202.1521",
    "ES 1357.003",
    "FA 264.191",
    "FA 264.192",
    "FA 264.193",
    "FA 264.194",
    "FA 264.195",
    "FA 264.196",
    "FI 156.2041",
    "GV 1251.051",
    "GV 1251.052",
    "GV 2054.2591",
    "GV 2054.701",
    "GV 2054.702",
    "GV 2054.703",
    "GV 2054.704",
    "GV 2054.705",
    "GV 2158.301",
    "GV 2252.002",
    "GV 2308.102",
    "GV 24.127",
    "GV 30.00310",
    "GV 324.0085",
    "GV 403.701",
    "GV 403.702",
    "GV 403.703",
    "GV 403.704",
    "GV 403.705",
    "GV 411.0097",
    "GV 411.551",
    "GV 411.552",
    "GV 411.553",
    "GV 411.554",
    "GV 411.555",
    "GV 411.556",
    "GV 411.557",
    "GV 411.558",
    "GV 420.009",
    "GV 426.001",
    "GV 426.002",
    "GV 43.101",
    "GV 43.177",
    "GV 442.301",
    "GV 442.302",
    "GV 442.303",
    "GV 46.002",
    "GV 485.023",
    "GV 485.025",
    "GV 490.104",
    "GV 662.089",
    "GV 662.117",
    "GV 772.00791",
    "GV 772.013",
    "HR 42.0448",
    "HR 42.0449",
    "HS 113.0251",
    "HS 171.006",
    "HS 242.301",
    "HS 242.302",
    "HS 242.303",
    "HS 242.304",
    "HS 242.305",
    "HS 242.306",
    "HS 242.307",
    "HS 242.308",
    "HS 242.309",
    "HS 242.310",
    "HS 242.311",
    "HS 242.312",
    "HS 242.313",
    "HS 242.314",
    "HS 242.315",
    "HS 242.316",
    "HS 242.317",
    "HS 242.318",
    "HS 242.319",
    "HS 242.320",
    "HS 242.321",
    "HS 242.322",
    "HS 245.004",
    "HS 328.001",
    "HS 328.002",
    "HS 328.003",
    "HS 491.001",
    "HS 491.051",
    "HS 491.052",
    "HS 491.053",
    "HS 491.054",
    "HS 491.055",
    "HS 491.056",
    "HS 491.057",
    "HS 491.101",
    "HS 491.102",
    "HS 491.103",
    "HS 491.151",
    "HS 713.008",
    "HS 763.001",
    "HS 763.002",
    "HS 763.003",
    "HS 771.0751",
    "IN 1652.059",
    "IN 2210.0081",
    "IN 2210.1052",
    "IN 524.001",
    "IN 524.002",
    "IN 524.003",
    "LA 302.0064",
    "LA 410.032",
    "LA 412.012",
    "LA 412.0121",
    "LA 412.0122",
    "LA 412.0123",
    "LG 143.0051",
    "LG 180.011",
    "LG 211.0011",
    "LG 211.051",
    "LG 211.052",
    "LG 211.053",
    "LG 211.054",
    "LG 211.055",
    "LG 211.056",
    "LG 211.057",
    "LG 580.003",
    "NR 89.049",
    "NR 91.101",
    "NR 91.1011",
    "OC 1301.258",
    "OC 155.006",
    "OC 1701.273",
    "OC 204.1563",
    "OC 2302.101",
    "OC 455.152",
    "OC 505.507",
    "OC 51.551",
    "OC 51.552",
    "OC 51.553",
    "OC 565.003",
    "OC 651.456",
    "PE 32.56",
    "PW 31.028",
    "PW 31.050",
    "PW 31.051",
    "PW 31.055",
    "PW 89.005",
    "SD 3814.108",
    "SD 4013.0901",
    "SD 7202.002",
    "SD 7202.003",
    "SD 8026A.0101",
    "SD 8026A.0102",
    "SD 8026A.0103",
    "SD 8026A.0104",
    "SD 8251.005",
    "SD 9206.004",
    "TN 222.1045",
    "TN 225.082",
    "TN 225.243",
    "TN 225.244",
    "TN 225.246",
    "TN 225.249",
    "TN 225.250",
    "TN 547.752",
    "TN 682.001",
    "TX 152.094",
    "TX 41.415",
    "TX 42.22",
    "UT 36.216",
    "WA 16.404",
    "WA 26.131",
    "WA 67.011",
])


@dataclass(frozen=True)
class Resolution:
    key: str | None
    reason: str


def _interval(decided: dt.date, precision: str) -> tuple[dt.date, dt.date]:
    if precision == "month":
        last = calendar.monthrange(decided.year, decided.month)[1]
        return decided.replace(day=1), decided.replace(day=last)
    if precision == "year":
        return dt.date(decided.year, 1, 1), dt.date(decided.year, 12, 31)
    return decided, decided


def _now_mapping(hit: CitationHit) -> str | None:
    """Successor bound by the parser to this exact citation: '(now Tex. Gov't Code section 508.150(b))'.

    P2 fix 2: the mapping is carried on the hit (now_key) only when the '(now ...)'
    immediately follows that citation. A '(now ...)' merely visible in a later hit's
    trailing window must not remap the later hit.
    """
    return hit.now_key


def _former_marker(hit: CitationHit) -> bool:
    """'former <Code...> <ref>' immediately before the citation (narrow window on purpose)."""
    idx = hit.window.find(hit.text)
    if idx < 0:
        return False
    prefix = hit.window[max(0, idx - 48):idx]
    m = re.search(r"\bformer(?:ly)?\b(.*)$", prefix, re.I)
    if not m:
        return False
    tail = m.group(1)
    if "." in tail or "!" in tail or "?" in tail:
        return False
    return bool(re.fullmatch(r"(\s+(?:the\s+|Tex\.?\s*|Texas\s+)?[\w.'&\-]+(?:\s+[\w.'&\-]+){0,3}\s*)", tail))


class IdentityResolver:
    """Resolve hits against a snapshot key set (None = no snapshot filter, dead/dup rules still apply)."""

    def __init__(self, eligible_keys: Iterable[str] | None = None):
        self._canon = {k.upper(): k for k in eligible_keys} if eligible_keys is not None else None
        self._dup = {k.upper() for k in DUPLICATE_KEYS}
        self._dead = {k.upper() for k in DEAD_KEYS}

    def _check_key(self, key: str) -> Resolution:
        upper = key.upper()
        if upper in self._dup:
            return Resolution(None, "simultaneous_duplicate")
        if upper in self._dead or any(upper.startswith(p) for p in DEAD_PREFIXES):
            return Resolution(None, "recodified_dead")
        if self._canon is not None:
            canon = self._canon.get(upper)
            return Resolution(canon, "eligible" if canon else "not_in_snapshot")
        return Resolution(key, "eligible")

    def resolve(self, hit: CitationHit, decided: dt.date | None = None,
                precision: str = "day") -> Resolution:
        if hit.form not in ("explicit", "constitution"):
            return Resolution(None, f"form:{hit.form}")
        mapped = _now_mapping(hit)
        if mapped:
            return self._check_key(mapped)
        if hit.key is None:
            return Resolution(None, "no_key")
        checked = self._check_key(hit.key)
        if checked.key is None:
            return checked
        lo = hi = None
        if decided is not None:
            lo, hi = _interval(decided, precision)
            start = CODE_START.get(hit.code or "")
            if start is not None:
                if hi < start:
                    return Resolution(None, "pre_code")
                if lo < start <= hi:
                    return Resolution(None, "date_straddles_code_start")
        if hit.former or _former_marker(hit):
            # Parser-carried former marker (v5 fix 4) or legacy window heuristic.
            return Resolution(None, "former_numbering")
        if hit.code == "PE" and hit.number in PE46_RENUMBERED_FROM:
            if decided is not None and lo is not None and hi is not None:
                if hi < PE46_RENUMBER_EFF:
                    return Resolution(None, "pe46_old_provision")
                if lo < PE46_RENUMBER_EFF:
                    return Resolution(None, "pe46_ambiguous_date")
            window = hit.window.lower()
            if any(w in window for w in _PE46_OLD_WORDS):
                return Resolution(None, "pe46_old_provision_context")
            if any(w in window for w in _PE46_CURRENT_WORDS):
                return checked
            return Resolution(None, "pe46_ambiguous_context")
        return checked
