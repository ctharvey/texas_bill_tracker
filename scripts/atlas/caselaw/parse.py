"""Reading Texas statute citations in opinion text (the Phase 1 matcher).

Exact-form citations only, modelled on the lexifina US Code reader's discipline: a subsection in
parentheses is never a section, lists are enumerated with a hard bound, a trailing reporter-looking
number is not a section, and ranges keep only their ends in the data model (never expanded).
Forms classified here: explicit (Texas-qualified), constitution (CN), shortform (bare section sign
whose code is inherited from elsewhere in the decision), unqualified (code named with no Texas
qualifier in the citation sentence), range, chapter (whole-chapter refs), precode (Vernon/Revised
article forms and bare-integer article numbers), other (non-Texas). Eligibility under D8 is decided
in recodified.py; this module only reads what the text says, with the citation window attached.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from atlas.feeds.statutes.parse import CODE_ABBR

# Extra opinion-style forms per code, beyond the long names in CODE_ABBR. Patterns are regex fragments;
# a Texas/Vernon/V.T.C.A. prefix and an Ann./Annotated suffix are supplied by _CODE_ANY.
_EXTRA_FORMS = {
    "BC": [r"Bus\.?\s*&\s*Com\.?\s*Code", r"Business\s*&\s*Commerce\s*Code"],
    "BO": [r"Bus\.?\s*Org\.?\s*Code"],
    "CP": [r"Civ\.?\s*Prac\.?\s*&\s*Rem\.?\s*Code"],
    "CR": [r"Code\s+of\s+Crim\.?\s*Proc\.?", r"Tex\.?\s*Code\s+(?:Crim|Grim)\.?\s*(?:P|Proc)\.?",
           r"Code\s+Crim\.?\s*Proc\.?", r"V\.?A\.?C\.?\s*C\.?P\.?", r"C\.?C\.?P\.?"],
    "ED": [r"Educ\.?\s*Code"],
    "EL": [r"Elec\.?\s*Code"],
    "FA": [r"Fam\.?\s*Code"],
    "GV": [r"Gov['’]t\.?\s*Code"],
    "HS": [r"Health\s*&\s*Safety\s*Code"],
    "IN": [r"Ins\.?\s*Code"],
    "LA": [r"Lab\.?\s*Code"],
    "LG": [r"Loc\.?\s*Gov['’]t\.?\s*Code", r"Local\s*Gov['’]t\.?\s*Code"],
    "NR": [r"Nat\.?\s*Res\.?\s*Code"],
    "PE": [r"Pen\.?\s*Code", r"V\.?A\.?P\.?C\.?"],
    "PR": [r"Prop\.?\s*Code"],
    "TN": [r"Transp\.?\s*Code"],
    "UT": [r"Util\.?\s*Code"],
}
_PREFIX = r"(?:Texas\s+|Tex\.?\s*|Tejc\s*|Tcx\.?\s*|Vernon['’]s\s+(?:Annotated\s+)?(?:Texas\s+)?|[VY]\.?T\.?C\.?A\.?\s*,?\s*)?"
_SUFFIX = r"(?:\s+Ann\.?)?(?:\s+Annotated)?"
_CODE_ORDER = ["LG", "AG", "AL", "BC", "BO", "CP", "CR", "ED", "EL", "ES", "FA", "FI", "GV", "HS",
               "HR", "IN", "LA", "NR", "OC", "PW", "PE", "PR", "SD", "TX", "TN", "UT", "WA"]
CODE_NAME_BY_ABBR = {abbr: name for name, abbr in CODE_ABBR.items()}


def _code_group(abbr: str) -> str:
    alts = [re.escape(CODE_NAME_BY_ABBR[abbr])] + _EXTRA_FORMS.get(abbr, [])
    return f"(?P<{abbr}>{_PREFIX}(?:{'|'.join(alts)}){_SUFFIX})"


CODE_ANY = re.compile("|".join(_code_group(a) for a in _CODE_ORDER), re.I)
_QUAL_RE = re.compile(r"\bTexas\b|\bTex\.?(?=[\s.,])|\bTejc(?=[A-Z\s])|\bVernon\b|[VY]\.?T\.?C\.?A\.?|V\.?A\.?C\.?\s*C\.?P\.?|V\.?A\.?T\.?C\.?|V\.?A\.?P\.?C\.?", re.I)
_QUAL_MENTION_RE = re.compile(r"^\s*(?:Texas\b|Tejc|Tex\.?|Tcx\.?|Vernon|[VY]\.?T\.?C\.?A\.?|V\.?A\.?C\.?\s*C\.?P\.?|V\.?A\.?T\.?C\.?|V\.?A\.?P\.?C\.?)", re.I)
_TX_SPECIFIC = ("code of criminal procedure", "civil practice and remedies code",
                "business organizations code", "estates code",
                "special district local laws code", "parks and wildlife code")
_PRECODE_RE = re.compile(
    r"Vernon'?s\s+(?:Ann\.?\s*)?(?:P\.?C\.?|C\.?C\.?P\.?|Civil\s+Statutes|Complete\s+Texas\s+Statutes)"
    r"|Revised\s+(?:Civil\s+)?Statutes|Rev\.?\s*Stats?\.?|Paschal'?s\s+Digest|\bProbate\s+Code\b", re.I)
_OTHER_RE = re.compile(
    r"U\.?S\.?C\.?|United\s+States\s+Code|U\.?S\.?\s*Const|United\s+States\s+Constitution"
    r"|(?:Fifth|Sixth|Eighth|Fourteenth)\s+Amendment|\bCal\.|\bCalifornia\s+Penal\b|\bFla\.?\s*Stat", re.I)
_NOT_SECTION_RE = re.compile(r"\s{0,2}(?:U\.?S\.?C\.?|WL\b|[A-Z][A-Za-z]{0,7}\.|\s+(?:Stat|Cong|Fed|Pub)\b)")

_NUMCORE = r"\d+[A-Za-z]?(?:\.-?\d+[A-Za-z]?)*"
_TOKEN_RE = re.compile(r"-?\.?" + _NUMCORE)
_SIGN = r"(?:§§|§|(?i:Sections?|Secs?\.?|Articles?|Arts?\.?))"
_FIRST_RE = re.compile(_SIGN + r"\s*\.?\s*(-?\.?" + _NUMCORE + r")")
_SUBSEC_RE = re.compile(r"\s*\([^()]{1,20}\)")
_SEP_RE = re.compile(
    r"\s*(?P<sep>through|thru|to|\u2013|\u2014|(?:,|;)\s*(?:and\s+)?|and|or|&|-)?\s*(?:§§|§|(?i:Sections?|Secs?\.?|Articles?|Arts?\.?))?\s*"
    r"(?P<num>-?\.?" + _NUMCORE + r")", re.I)
# Article token: must end at a word boundary (no prefix truncation of Ixl/Vth/Y); OCR Il/Ill (capital I + lowercase l) = II/III.
_CNART = r"(?:(?-i:Ill?)|[IVX]{1,6}|\d{1,2})(?![A-Za-z])"
_CNSEC = r"(?:\d+|[lI]\d*)[A-Za-z]?(?:-[A-Za-z0-9]+)*"
_CN1_RE = re.compile(r"(?:Tex\.?\s*Const\.?|Texas\s+Constitution|Const\.?)\s*,?\s*(?:art\.?|article)\s+(" + _CNART + r")\s*,?\s*"
                     r"(?:§§?|Sec\.?|Section\.?)?\s*(" + _CNSEC + r")", re.I)
_CN2_RE = re.compile(r"(?:Art\.?|Article)\s+(" + _CNART + r")\s*,\s*(?:§\s*|Secs?\.?\s*|Sections?\s+)(" + _CNSEC + r")", re.I)
_CN3_RE = re.compile(r"(?:Sec\.?|Section)\s+(" + _CNSEC + r")\s*,\s*(?:Art\.?|Article)\s+(" + _CNART + r")\s*,?\s*(?:of|in)\s+(?:the\s+)?(?:Texas\s+)?Constitution\b", re.I)
_CN_CONT_RE = re.compile(r"\s*(?:and|,)\s*(?:\u00a7\u00a7?|Sec\.?|Section\.?)?\s*(\d+[A-Za-z]?(?:-[A-Za-z0-9]+)*)", re.I)
_CN_CONT_ART_RE = re.compile(r"\s*(?:and|,)\s*((?:art\.?|article)\s+(" + _CNART + r")\s*,?\s*(?:\u00a7\u00a7?|Sec\.?|Section\.?)?\s*(" + _CNSEC + r"))", re.I)
_CN_HIST_BEFORE_RE = re.compile(r"Const\.?(?:itution)?[^.]{0,40}\bof\s+(?:18|19)\d\d\b", re.I)
_CN_HIST_AFTER_RE = re.compile(r"\s+of\s+(?:18|19)\d\d\b", re.I)
_CN_RANGE_RE = re.compile(r"\s*(?:through|thru|to|\u2013|\u2014|-)\s*(?:\u00a7\u00a7?|Sec\.?|Section\.?)?\s*(" + _CNSEC + r")", re.I)
_CN_US_RE = re.compile(r"United\s+States\s+Constitution|U\.?S\.?\s*Const\.?(?:itution)?", re.I)
_CN_TX_RE = re.compile(r"Texas\s+Constitution|Tex\.?\s*Const\.?", re.I)
_ID_BLOCK_RE = re.compile(r"\bv\.\s|U\.?S\.?C\.?|United\s+States\s+Code|U\.?S\.?\s*Const\.?(?:itution)?|C\.?F\.?R\.?|\b\d+\s+(?:S\.W\.|U\.S\.|F\.2d|F\.3d|F\.4d|A\.2d|A\.3d|P\.2d|P\.3d)\b|Tex\.?\s*R\.?\s*(?:App|Civ|Crim)", re.I)
_CHAPTER_RE = re.compile(r"\bChapter\s+(\d+[A-Z]?)\b", re.I)
_ROMAN = {"I": 1, "V": 5, "X": 10}


def _roman(text: str) -> int | None:
    """VIII -> 8; None unless it is an article number the Texas Constitution has (1 to 17)."""
    if text.isdigit():
        value = int(text)
        return value if 1 <= value <= 17 else None
    if text in ("Il", "Ill"):  # OCR of II / III (capital I + lowercase l); no other remapping
        return len(text)
    if any(c not in _ROMAN for c in text.upper()):
        return None
    values = [_ROMAN[c] for c in text.upper()]
    total = sum(-v if i + 1 < len(values) and v < values[i + 1] else v for i, v in enumerate(values))
    return total if 1 <= total <= 17 else None


def _norm_num(token: str) -> str:
    """OCR hyphen inside a number (19.-02 -> 19.02); letter suffix case preserved."""
    return re.sub(r"\.-", ".", token)


@dataclass(frozen=True)
class CitationHit:
    code: str | None
    number: str | None
    form: str
    qualified: bool
    start: int
    end: int
    text: str
    window: str
    range_ends: tuple[str, str] | None = None
    now_key: str | None = None
    former: bool = False

    @property
    def key(self) -> str | None:
        return f"{self.code} {self.number}" if self.code and self.number else None


def strip_front_matter(text: str) -> str:
    """Opinion body only: drop leading YAML front matter and any CAP head-matter section."""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            text = text[end + 4:]
    cut = text.find("## CAP head matter")
    if cut >= 0:
        text = text[:cut]
    return text


def _flatten(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _window(flat: str, start: int, end: int) -> tuple[str, int]:
    lo = max(0, start - 160)
    return flat[lo:end + 100], lo


def _nearest_code(window: str, ref_lo: int, ref_hi: int):
    """(abbr, qualified_by_mention, distance, text, span_lo, span_hi) of the nearest code mention."""
    best = None
    for m in CODE_ANY.finditer(window):
        abbr = m.lastgroup
        if m.end() <= ref_lo:
            dist = ref_lo - m.end()
        elif m.start() >= ref_hi:
            dist = m.start() - ref_hi
        else:
            dist = 0
        if best is None or dist < best[2]:
            qual = bool(_QUAL_MENTION_RE.match(m.group(0))) or \
                any(s in m.group(0).lower() for s in _TX_SPECIFIC)
            best = (abbr, qual, dist, m.group(0), m.start(), m.end())
    return best


_ABBREV_WORDS = {"art", "sec", "tex", "no", "id", "u.s", "vol", "pp", "cir", "app", "crim", "grim",
                 "proc", "civ", "prac", "rem", "gov", "fam", "pen", "dr", "mr", "mrs", "st",
                 "transp", "educ", "elec", "lab", "util", "nat", "org", "bus", "com", "fin", "ins"}


def _is_boundary(flat: str, pos: int) -> bool:
    word = re.search(r"([A-Za-z.]+)$", flat[max(0, pos - 12):pos])
    if not word:
        return True
    raw = word.group(1)
    if "." in raw.rstrip(".") or len(raw.rstrip(".")) == 1:
        return False
    if raw.rstrip(".").isupper() and len(raw.rstrip(".")) <= 5:
        return False
    return raw.rstrip(".").lower() not in _ABBREV_WORDS


def _sentence_bounds(flat: str, start: int, end: int) -> tuple[int, int]:
    """Sentence containing the ref: bounded by . ! ? + space + capital, abbreviations excluded."""
    lo = max(0, start - 1200)
    b = lo
    for m in re.finditer(r"[.!?]\s+(?=[A-Z\"'(]|(?i:tex\.))", flat[lo:start + 1]):
        if _is_boundary(flat, lo + m.start()):
            b = lo + m.start() + 1
    hi = min(len(flat), end + 600)
    e = hi
    for m in re.finditer(r"[.!?](?=\s+(?:[A-Z\"'(]|(?i:tex\.))|\s*$)", flat[end:hi]):
        if _is_boundary(flat, end + m.start()):
            e = end + m.start() + 1
            break
    return b, e


_UCC_RE = re.compile(r"\bU\.\s?C\.\s?C\b\.?|\bUCC\b|Uniform\s+Commercial\s+Code", re.I)


def _quote_open_at_end(text: str) -> bool:
    """True when a double quotation opened in text is still unclosed at its end (G2)."""
    is_open = False
    for ch in text:
        if ch == "“":
            is_open = True
        elif ch == "”":
            is_open = False
        elif ch == '"':
            is_open = not is_open
    return is_open


def _ucc_blocks(text: str, ref_lo: int, ref_hi: int, nearest) -> bool:
    """G5: a U.C.C. mention between the chosen code mention and the ref, or nearer the ref."""
    if nearest is None:
        return False
    ms, me = nearest[4], nearest[5]
    for m in _UCC_RE.finditer(text):
        if m.start() >= ref_hi:
            udist = m.start() - ref_hi
        elif m.end() <= ref_lo:
            udist = ref_lo - m.end()
        else:
            continue
        if me <= ref_lo:
            between = m.start() >= me and m.end() <= ref_lo
            cdist = ref_lo - me
        else:
            between = m.start() >= ref_hi and m.end() <= ms
            cdist = ms - ref_hi
        if between or udist < cdist:
            return True
    return False


def _code_before(window: str, ref_lo: int):
    """Closest code mention entirely before ref_lo (directional, for Id. binding)."""
    best = None
    for m in CODE_ANY.finditer(window):
        if m.end() <= ref_lo and (best is None or m.end() > best[5]):
            qual = bool(_QUAL_MENTION_RE.match(m.group(0))) or \
                any(s in m.group(0).lower() for s in _TX_SPECIFIC)
            best = (m.lastgroup, qual, ref_lo - m.end(), m.group(0), m.start(), m.end())
    return best


def _code_after_bridge(window: str, ref_hi: int):
    """First code mention after ref_hi only when joined by a pure 'of/in the' bridge."""
    for m in CODE_ANY.finditer(window):
        if m.start() < ref_hi:
            continue
        gap = window[ref_hi:m.start()]
        if not re.fullmatch(r"\s*(?:of|in)\s+(?:the\s+)?", gap, re.I):
            return None
        qual = bool(_QUAL_MENTION_RE.match(m.group(0))) or \
            any(s in m.group(0).lower() for s in _TX_SPECIFIC)
        return (m.lastgroup, qual, m.start() - ref_hi, m.group(0), m.start(), m.end())
    return None


def _former_between(flat: str, lo: int, ref_start: int) -> bool:
    """True when 'former/formerly' governs this ref within the same local segment.

    Periods inside abbreviations (Tex., V.A.C.C.P.) do not end the segment; a real
    sentence boundary or an intervening citation token after 'former' does (P2 fix 4).
    """
    seg_lo = max(lo, ref_start - 90)
    tail = flat[seg_lo:ref_start]
    m = re.search(r"\bformer(?:ly)?\b", tail, re.I)
    if not m:
        return False
    after = tail[m.end():]
    if _FIRST_RE.search(after):
        return False
    for mm in re.finditer(r"([A-Za-z]+)[.!?]\s+(?=[A-Z])", after):
        if mm.group(1).lower() not in _ABBREV_WORDS:
            return False
    return True


def _now_inner_at(flat: str, end: int):
    """(inner_text, span_end) of a '(now ...)' directly attached at `end`, else None."""
    m = re.match(r"\s*(?:\s*\([^()]{1,20}\)\s*){0,3}\(now\s+([^)]{0,90})\)", flat[end:end + 160])
    if not m:
        return None
    span_end = end + m.end()
    if flat[span_end:span_end + 1] == ")":
        span_end += 1  # consume outer close of '(now ... (b))' nested-paren form
    return m.group(1), span_end


def _now_key_from_inner(inner: str, fallback_code: str | None) -> str | None:
    code = None
    cm = CODE_ANY.search(inner)
    if cm:
        code = cm.lastgroup
    nm = re.search(r"\u00a7\s*(\d+[A-Za-z0-9.\-]*)", inner) or re.search(r"(\d+\.\d+[A-Za-z]?)", inner)
    if not nm:
        return None
    code = code or fallback_code
    if not code:
        return None
    return f"{code} {nm.group(1).rstrip('.')}"


def _now_key_at(flat: str, end: int, fallback_code: str | None) -> str | None:
    """Bound '(now ...)' successor immediately following a citation at `end` (P2 fix 2).

    Only a successor directly attached to this citation binds; a '(now ...)' that merely
    sits inside the trailing window of a later hit must not remap that later hit.
    """
    got = _now_inner_at(flat, end)
    if not got:
        return None
    return _now_key_from_inner(got[0], fallback_code)


def _id_antecedent(hits: list[CitationHit], flat: str, ref_start: int):
    """Texas antecedent for an Id. continuation: the immediately preceding cited authority.

    Inheritance is allowed only when that authority is itself a confidently identified
    Texas citation (explicit/constitution, qualified) and no intervening case, federal,
    or rules authority sits between it and the Id. ref. Otherwise None (P2 fix 1).
    """
    prev = None
    for h in hits:
        if h.end <= ref_start and (prev is None or (h.end, h.start) > (prev.end, prev.start)):
            prev = h
    if prev is None or prev.code is None:
        return None
    if prev.form not in ("explicit", "constitution") or not prev.qualified:
        return None
    if ref_start - prev.end > 1200:
        return None  # v5: no inheritance across long stretches of prose
    between = flat[prev.end:ref_start]
    if _ID_BLOCK_RE.search(between):
        return None
    if re.search(r"#{1,3}\s|(?:^|[\.\?!]\s+)(?:OPINION|Majority|Dissent|Concurrence|Per\s+Curiam)\b", between, re.I):
        return None  # explicit context boundary ends the antecedent's reign
    return (prev.code, True, 0, prev.text, prev.start, prev.end)


def _constitution_hits(flat: str, window_of) -> list[CitationHit]:
    hits: list[CitationHit] = []
    taken: list[tuple[int, int]] = []
    for rx in (_CN1_RE, _CN2_RE, _CN3_RE):
        for m in rx.finditer(flat):
            if any(m.start() < te and m.end() > ts for ts, te in taken):
                continue
            if rx is _CN3_RE:
                article, sec_raw = _roman(m.group(2)), m.group(1)
            else:
                article, sec_raw = _roman(m.group(1)), m.group(2)
            if article is None:
                continue
            if _CN_HIST_BEFORE_RE.search(flat[max(0, m.start() - 90):m.start()]):
                continue
            if _CN_HIST_AFTER_RE.search(flat[m.end():m.end() + 24]):
                continue
            window, lo = window_of(flat, m.start(), m.end())
            # Jurisdiction attached to this article citation controls over any
            # other constitution reference elsewhere in the sentence (v5 fix 3).
            _after = flat[m.end():m.end() + 70]
            _before = flat[max(0, m.start() - 70):m.start()]
            us_attached = bool(re.match(r"\s*(?:,?\s*(?:of|in)\s+(?:the\s+)?(?:United\s+States|U\.?S\.?)\s+Constitution\b)", _after)) \
                or bool(re.search(r"(?:United\s+States\s+Constitution|U\.?S\.?\s*Const\.?(?:itution)?)\s*,?\s*$", _before))
            tx_attached = bool(re.match(r"\s*(?:,?\s*(?:of|in)\s+(?:the\s+)?Texas\s+Constitution\b)", _after)) \
                or bool(re.search(r"(?:Texas\s+Constitution|Tex\.?\s*Const\.?)\s*,?\s*$", _before))
            if us_attached and not tx_attached:
                continue
            former_flag = _former_between(flat, 0, m.start())
            if tx_attached:
                pass
            elif rx is _CN2_RE or rx is _CN3_RE:
                slo, shi = _sentence_bounds(flat, m.start(), m.end())
                sent = flat[slo:shi]
                sent_us = bool(_CN_US_RE.search(sent))
                sent_tx = bool(_CN_TX_RE.search(sent))
                if sent_us and not sent_tx:
                    continue  # explicitly stated jurisdiction in the sentence controls
                if not sent_tx:
                    antecedent = flat[max(0, m.start() - 200):m.start()]
                    if re.search(r"Constitution", sent, re.I):
                        # Bare 'the Constitution': local inference is permitted unless a
                        # competing (U.S./other-state) jurisdiction is explicit nearby.
                        if _CN_US_RE.search(antecedent):
                            continue
                        if re.search(r"[A-Z][a-z]+\s+Constitution", antecedent) \
                                and not _CN_TX_RE.search(antecedent):
                            continue
                    elif _CN_US_RE.search(antecedent) or not _CN_TX_RE.search(antecedent):
                        # No constitution word in sentence: Texas inference only from an
                        # unambiguous Texas antecedent with no intervening U.S. mention.
                        continue
            elif m.group(0).lower().lstrip().startswith("const"):
                slo, shi = _sentence_bounds(flat, m.start(), m.end())
                sent = flat[slo:shi]
                if _CN_US_RE.search(sent) and not _CN_TX_RE.search(sent):
                    continue
                if re.search(r"\bU\.?S\.?\b|\bUnited States\b", flat[slo:m.start()], re.I) \
                        and not _CN_TX_RE.search(sent):
                    continue
            if sec_raw and sec_raw[0] in "lI":
                sec_raw = "1" + sec_raw[1:]
            # Pending-standalone emission (P2 fix 4): a section is emitted as eligible
            # only once a following range separator is ruled out; ranges emit neither
            # endpoint (metadata preserved), standalone list items stay eligible.
            pending: tuple[int, str, int, int] | None = (article, sec_raw, m.start(), m.end())
            taken.append((m.start(), m.end()))

            def _emit_pending() -> None:
                nonlocal pending
                if pending is None:
                    return
                art, sec, ps, pe = pending
                pending = None
                hm = re.fullmatch(r"(\d+)-(\d+)", sec)
                if hm:
                    hits.append(CitationHit("CN", None, "range", True, ps, pe,
                                            flat[ps:pe], window,
                                            (f"{art}.{hm.group(1)}", f"{art}.{hm.group(2)}"),
                                            former=former_flag))
                else:
                    hits.append(CitationHit("CN", f"{art}.{sec}", "constitution", True, ps, pe,
                                            flat[ps:pe], window, former=former_flag))

            pos = m.end()
            current_article = article
            for _ in range(6):
                em = re.match(r"\s+et\s+seq\b\.?", flat[pos:pos + 14])
                if em and pending is not None:
                    art, sec, ps, _pe = pending
                    pending = None
                    hits.append(CitationHit("CN", None, "range", True, ps, pos + em.end(),
                                            flat[ps:pos + em.end()], window,
                                            (f"{art}.{sec}", f"{art}.{sec}"), former=former_flag))
                    taken.append((ps, pos + em.end()))
                    pos = pos + em.end()
                    continue
                rm = _CN_RANGE_RE.match(flat, pos)
                if rm and pending is not None:
                    endsec = rm.group(1)
                    if endsec and endsec[0] in "lI":
                        endsec = "1" + endsec[1:]
                    art, sec, ps, _pe = pending
                    pending = None
                    hits.append(CitationHit("CN", None, "range", True, ps, rm.end(),
                                            flat[ps:rm.end()], window,
                                            (f"{art}.{sec}", f"{art}.{endsec}")))
                    taken.append((ps, rm.end()))
                    pos = rm.end()
                    continue
                am = _CN_CONT_ART_RE.match(flat, pos)
                if am:
                    new_article = _roman(am.group(2))
                    if new_article is None:
                        break
                    sec2 = am.group(3)
                    if sec2 and sec2[0] in "lI":
                        sec2 = "1" + sec2[1:]
                    _emit_pending()
                    current_article = new_article
                    pending = (current_article, sec2, am.start(1), am.end(1))
                    taken.append((am.start(1), am.end(1)))
                    pos = am.end()
                    continue
                cm = _CN_CONT_RE.match(flat, pos)
                if not cm:
                    break
                sec2 = cm.group(1)
                if sec2 and sec2[0] in "lI":
                    sec2 = "1" + sec2[1:]
                _emit_pending()
                pending = (current_article, sec2, cm.start(1), cm.end(1))
                taken.append((cm.start(1), cm.end(1)))
                pos = cm.end()
            _emit_pending()
    return hits


def extract_citations(text: str) -> list[CitationHit]:
    """All citation-form hits in opinion body text (front matter stripped), in text order."""
    flat = _flatten(strip_front_matter(text))
    hits = _constitution_hits(flat, _window)
    taken = [(h.start, h.end) for h in hits]
    for m in re.finditer(r"\(now\s+[^)]{0,90}\)", flat):
        taken.append((m.start(), m.end()))

    def is_taken(s: int, e: int) -> bool:
        return any(s < te and e > ts for ts, te in taken)

    for m in _FIRST_RE.finditer(flat):
        if is_taken(m.start(), m.end()):
            continue
        first_tok = m.group(1)
        if first_tok.startswith("-") or first_tok.startswith("."):
            continue
        # Per-item scan (v5 fix 2): every list item keeps its own span; a range binds
        # only its start/end items and scanning CONTINUES after the range end;
        # a '(now ...)' attaches to the item it follows, then scanning continues.
        entries: list[dict] = []
        ranges: list[dict] = []
        now_spans: list[tuple[int, int]] = []
        cur: dict | None = {"tok": _norm_num(first_tok), "s": m.start(), "e": m.end(), "now": None}
        prev_tok = cur["tok"]
        scan_from = cur["e"]
        for _ in range(40):
            p = cur["e"] if cur is not None else scan_from
            while True:
                sm = _SUBSEC_RE.match(flat, p)
                if not sm:
                    break
                p = sm.end()
            if cur is not None:
                cur["e"] = p
            search_pos = p
            if cur is not None:
                got_now = _now_inner_at(flat, cur["e"])
                if got_now:
                    now_spans.append((cur["e"], got_now[1]))
                    if "." in cur["tok"]:
                        cur["now"] = got_now[0]
                    else:
                        # '(now ...)' after a bare subsection item binds to the last
                        # dotted section item of this citation (e.g. Art. 42.18, § 8 (...)).
                        prior = [e for e in entries if "." in e["tok"]]
                        if prior:
                            prior[-1]["now"] = got_now[0]
                        else:
                            cur["now"] = got_now[0]
                    search_pos = got_now[1]
                et = re.match(r"\s+et\s+seq\b\.?", flat[cur["e"]:cur["e"] + 14])
                if et:
                    ranges.append({"start_tok": cur["tok"], "end_tok": cur["tok"],
                                   "s": cur["s"], "e": cur["e"] + et.end(), "now": cur["now"]})
                    prev_tok = cur["tok"]
                    cur = None
                    search_pos = ranges[-1]["e"]
            if _NOT_SECTION_RE.match(flat, search_pos):
                break
            sm = _SEP_RE.match(flat, search_pos)
            if not sm or sm.group("num") is None:
                break
            sep_raw = (sm.group("sep") or "").strip().lower()
            sep_first = re.split(r"\s+", sep_raw)[0] if sep_raw else ""
            range_sep = sep_first in ("through", "thru", "to", "-", "\u2013", "\u2014")
            list_sep = sep_first in ("", ",", ";", "and", "or", "&")
            tok = sm.group("num")
            truncated = tok.startswith("-.") or tok.startswith(".")
            if cur is not None and range_sep:
                if truncated:
                    head = cur["tok"].rsplit(".", 1)[0] if "." in cur["tok"] else cur["tok"]
                    end_tok = _norm_num(head + tok.lstrip("-"))
                elif "." not in tok and "." in cur["tok"]:
                    end_tok = _norm_num(cur["tok"].rsplit(".", 1)[0] + "." + tok)
                else:
                    end_tok = _norm_num(tok)
                ranges.append({"start_tok": cur["tok"], "end_tok": end_tok,
                               "s": cur["s"], "e": sm.end(), "now": cur["now"]})
                prev_tok = end_tok
                cur = None
                scan_from = sm.end()
                continue
            if list_sep:
                if cur is not None:
                    entries.append(cur)
                    prev_tok = cur["tok"]
                if truncated:
                    head = prev_tok.rsplit(".", 1)[0] if "." in prev_tok else prev_tok
                    ntok = _norm_num(head + tok.lstrip("-"))
                else:
                    ntok = _norm_num(tok)
                cur = {"tok": ntok, "s": sm.start("num"), "e": sm.end("num"), "now": None}
                continue
            break
        if cur is not None:
            entries.append(cur)
        # Per-entry emission (v5 fix 2): each list item / range gets its own span,
        # sentence, code binding (directional for Id.), former flag, and (now) key.
        merged = [(e["s"], e["e"], "item", e) for e in entries] + \
                 [(r["s"], r["e"], "range", r) for r in ranges]
        _seen_toks: set[str] = set()
        for es, ee, kind, ent in sorted(merged, key=lambda x: x[0]):
            if kind == "item":
                if ent["tok"] in _seen_toks:
                    continue  # one emission per section within a single citation list
                _seen_toks.add(ent["tok"])
            window_text, lo = _window(flat, es, ee)
            slo, shi = _sentence_bounds(flat, es, ee)
            sent = flat[slo:shi]
            # Mask '(now ...)' spans: their code mentions belong to the attachment,
            # never to a neighboring list item's binding (v5 fix 2).
            if now_spans:
                _masked = list(sent)
                for _ns, _ne in now_spans:
                    for _i in range(max(_ns, slo), min(_ne, shi)):
                        _masked[_i - slo] = " "
                sent_code = "".join(_masked)
            else:
                sent_code = sent
            sref_lo, sref_hi = es - slo, ee - slo
            nearest = _nearest_code(sent_code, sref_lo, sref_hi)
            gap_qualified = False
            ucc_blocked = False
            if nearest is not None:
                ms, me = nearest[4], nearest[5]
                gap = sent_code[me:sref_lo] if me <= sref_lo else sent_code[sref_hi:ms]
                gap_qualified = bool(_QUAL_RE.search(gap))
                ucc_blocked = _ucc_blocks(sent_code, sref_lo, sref_hi, nearest)  # G5
            is_id_ref = bool(re.search(r"\bId\.\s*$", flat[max(0, es - 30):es], re.I))
            if is_id_ref:
                # Directional binding (v5 fix 1): a qualified pure-bridge mention
                # after the ref controls; otherwise the immediately preceding Texas
                # authority; otherwise a preceding in-sentence mention. A later
                # unrelated code mention never supplies the Id. code.
                bridge = _code_after_bridge(sent_code, sref_hi)
                inherited = _id_antecedent(hits, flat, es)
                before = _code_before(sent_code, sref_lo)
                nearest = None
                gap_qualified = False
                ucc_blocked = False
                if bridge is not None and bridge[1]:
                    nearest = bridge
                    gap_qualified = True
                elif inherited is not None:
                    nearest = inherited
                    gap_qualified = True
                elif before is not None:
                    nearest = before
                    gap_qualified = before[1] or bool(_QUAL_RE.search(sent_code[before[5]:sref_lo]))
                elif bridge is not None:
                    nearest = bridge
            elif nearest is None:
                # Quote fallback (non-Id.): 500-char reach so distant unrelated mentions
                # cannot win; a quote in the intervening text is required.
                elo = max(0, es - 500)
                ext = flat[elo:ee + 100]
                en = _nearest_code(ext, es - elo, ee - elo)
                if en is not None:
                    intervening = ext[en[5]:es - elo] if en[5] <= es - elo else ""
                    # G2: only while the quotation is still open at the ref.
                    if _quote_open_at_end(intervening):
                        nearest = en
                        gap_qualified = bool(_QUAL_RE.search(intervening)) or en[1]
                        ucc_blocked = _ucc_blocks(ext, es - elo, ee - elo, en)
            now_key = _now_key_from_inner(ent["now"], nearest[0] if nearest else None) if ent.get("now") else None
            is_supra = bool(re.match(r"(?:\s*\([^()]{1,20}\)\s*){0,3},?\s*supra\b", flat[ee:ee + 40]))
            former = _former_between(flat, slo, es)
            precode = bool(_PRECODE_RE.search(sent))
            if kind == "range":
                hits.append(CitationHit(nearest[0] if nearest else None, None, "range",
                                        bool(nearest and (nearest[1] or gap_qualified)) and not ucc_blocked,
                                        es, ee, flat[es:ee], window_text,
                                        (ent["start_tok"], ent["end_tok"]), now_key, former))
                continue
            tok = ent["tok"]
            if "." not in tok or precode:
                code = nearest[0] if nearest else None
                hits.append(CitationHit(code, tok, "precode", False, es, ee, flat[es:ee], window_text, None, now_key, former))
            elif nearest is None or is_supra:
                hits.append(CitationHit(None, tok, "shortform", False, es, ee, flat[es:ee], window_text, None, now_key, former))
            else:
                code, qual_by_mention = nearest[0], nearest[1]
                qualified = (qual_by_mention or gap_qualified) and not ucc_blocked
                if ucc_blocked:
                    form = "other"
                elif not qualified and _OTHER_RE.search(sent):
                    form = "other"
                elif not qualified:
                    form = "unqualified"
                else:
                    form = "explicit"
                hits.append(CitationHit(code, tok, form, qualified, es, ee, flat[es:ee], window_text, None, now_key, former))
    for m in _CHAPTER_RE.finditer(flat):
        if is_taken(m.start(), m.end()):
            continue
        window, lo = _window(flat, m.start(), m.end())
        slo, shi = _sentence_bounds(flat, m.start(), m.end())
        nearest = _nearest_code(flat[slo:shi], m.start() - slo, m.end() - slo)
        if nearest is None or nearest[2] > 80:
            continue
        hits.append(CitationHit(nearest[0], m.group(1), "chapter", bool(nearest[1]),
                                m.start(), m.end(), flat[m.start():m.end()], window))
    hits.sort(key=lambda h: (h.start, h.end))
    return hits


def extract_citations_from_copies(texts) -> list[CitationHit]:
    """Extract per reporter copy and concatenate hits (P2 fix 5).

    Copies of one decision (alternate reporters) must be parsed independently:
    concatenating raw texts lets a leading Id./shortform in one copy inherit a code
    from the tail of another copy. Callers union resolved keys per decision.
    """
    out: list[CitationHit] = []
    for text in texts:
        out.extend(extract_citations(text))
    return out
