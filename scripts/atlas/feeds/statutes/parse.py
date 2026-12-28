"""Reading which statute sections and chapters a bill's text changes."""
from __future__ import annotations

import json
from pathlib import Path
import re


# ---------------------------------------------------------------------------------------------------------------
# Statute index: which sections of Texas law each bill amends, adds or repeals, with the text it quotes.
# It lives here because the data unit fetches only sync_ftp.py and this file from main on every run.
STATUTE_FORMAT = "texas-bill-statutes-v1"
STATUTE_SECTION_FORMAT = "texas-bill-statute-section-v1"
KIND_LETTER = {"amend": "m", "add": "n", "repeal": "r"}  # In the index: amends, new section, repeals.
# Bill-text names -> statutes.capitol.texas.gov abbreviations (each checked against a real section there).
CODE_ABBR = {
    "Agriculture Code": "AG", "Alcoholic Beverage Code": "AL", "Business and Commerce Code": "BC",
    "Business Organizations Code": "BO", "Civil Practice and Remedies Code": "CP", "Code of Criminal Procedure": "CR",
    "Education Code": "ED", "Election Code": "EL", "Estates Code": "ES", "Family Code": "FA", "Finance Code": "FI",
    "Government Code": "GV", "Health and Safety Code": "HS", "Human Resources Code": "HR", "Insurance Code": "IN",
    "Labor Code": "LA", "Local Government Code": "LG", "Natural Resources Code": "NR", "Occupations Code": "OC",
    "Parks and Wildlife Code": "PW", "Penal Code": "PE", "Property Code": "PR", "Special District Local Laws Code": "SD",
    "Tax Code": "TX", "Transportation Code": "TN", "Utilities Code": "UT", "Water Code": "WA",
}
CODE_NAME = {abbr: name for name, abbr in CODE_ABBR.items()}
# Every code that has law pages: the 27 statutory codes (which also drive the bill parser) and the Constitution.
LAW_NAME = {**CODE_NAME, "CN": "Texas Constitution"}
# Codes whose sections are indexed even when no bill changes them (#60): the on-demand page drops its noindex and the
# laws sitemap lists every section in the copy. Started with the most-searched codes; widen after Search Console shows
# how crawlers and searches take them (candidates: CR, ED).
SEARCH_CODES = ("PE", "FA", "TN", "PR")


def law_path(code: str, number: str) -> str:
    """The site path of a section or chapter key's page: "law/PE/46.06", "law/PE/46". A Constitution section is
    "law/CN/<article>/<section>" (law/CN/8/1-b): its numbers start again in every article."""
    return f"law/CN/{number.replace('.', '/', 1)}" if code == "CN" and "." in number else f"law/{code}/{number}"


def official_law_url(code: str, number: str) -> str:
    """statutes.capitol.texas.gov for a section or chapter, as the app's officialStatuteUrl. The Constitution has no
    search-form address; its article files carry an anchor per section ("CN.8.htm#8.1-b")."""
    chapter = number.split(".")[0]
    if code == "CN":
        return f"https://statutes.capitol.texas.gov/Docs/CN/htm/CN.{chapter}.htm" + (f"#{number}" if "." in number else "")
    if "." not in number:
        return f"https://statutes.capitol.texas.gov/?tab=1&code={code}&chapter={code}.{chapter}"
    return f"https://statutes.capitol.texas.gov/?tab=1&code={code}&chapter={code}.{chapter}&artSec={number}"


def chapter_name(code: str, chapter: str) -> str:
    """"Penal Code Chapter 46"; the Constitution's chapters are its articles: "Texas Constitution, Article 8"."""
    return f"Texas Constitution, Article {chapter}" if code == "CN" else f"{LAW_NAME.get(code, code)} Chapter {chapter}"
_CODE_RE = re.compile("(" + "|".join(sorted(map(re.escape, CODE_ABBR), key=len, reverse=True)) + ")")
SECTION_NUM = re.compile(r"\d+[A-Z]?(?:\.\d+[A-Z]?)+")      # 48.160, 42A.054, 2051.151; never a bare "1"
# Constitution keys are "CN <article>.<section>" (arabic article; the section keeps the official case): CN 8.1-b.
CN_ARTICLE = r"[1-9][0-9]?"
CN_SECTION = r"[0-9]+[A-Za-z]?(?:-[A-Za-z0-9]+)*"
CN_NUMBER = CN_ARTICLE + r"\." + CN_SECTION
STATUTE_KEY = re.compile(r"CN " + CN_NUMBER + r"|(?!CN )[A-Z]{2} " + SECTION_NUM.pattern)
_SUBSECTION = re.compile(r"\(([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\)")
# A list after "Section(s)": "123.001(b) and (c) and 126.001(b)", "1.01, 1.02(a), and 1.03".
_LIST = r" ((?:(?:[0-9A-Z.]+|\([A-Za-z0-9-]+\))(?:\([A-Za-z0-9-]+\))*(?:, and |, | and )?)+)"
_VERB = re.compile(r",? (?:is|are) (?:hereby )?(amended|repealed|added|reenacted|transferred|redesignated|renumbered)\b")
_HEADER = re.compile(r"^(?:Sec|Art)\. (" + SECTION_NUM.pattern + r")\.")
_ONLY_HEADING = re.compile(r"^The headings? (?:to|of) ")
_OTHER_LAW = re.compile(r"Acts of the|Revised Statutes|Vernon's|Constitution|General Appropriations|\(H\.B\.|\(S\.B\.")
_REPEALER = re.compile(r"^(?:The following|Effective [^,]+, the following)[^:]*(?:is|are) repealed")
_TAGS = re.compile(r"</?(?:ins|del)>")
_HEADING_LINE = re.compile(r"^### ")


def plain_text(markdown_line: str) -> str:
    """The bill text line without ins/del tags or Markdown escapes (both versions merged)."""
    return re.sub(r"\s+", " ", re.sub(r"\\(.)", r"\1", _TAGS.sub("", markdown_line))).strip()


def _numbers(text: str) -> list[str]:
    """Section numbers in a list such as "21.0031(b), 21.004, and 21.005(a) and (c)"; subsections are dropped."""
    return [m.group(0) for m in SECTION_NUM.finditer(_SUBSECTION.sub("", text))]


def _subsections(text: str) -> list[str]:
    return [m.group(1) for m in _SUBSECTION.finditer(text)]


# Joint resolutions amending the Texas Constitution: "Section 1(g), Article VIII, Texas Constitution, is amended",
# "Article III, Texas Constitution, is amended by amending Section 1 and adding Sections 1A and 1B".
_CN_PATH = re.compile(r"\bArticle ([IVX]+), (?:the )?Texas Constitution\b")
_CN_UNIT = re.compile(r"\bSections? ((?:(?:[0-9][0-9A-Za-z-]*|\([A-Za-z0-9-]+\))(?:\([A-Za-z0-9-]+\))*"
                      r"(?:, and |, | and )?)+)")
_CN_TOKEN = re.compile(r"(?<![A-Za-z0-9-])" + CN_SECTION + r"(?![A-Za-z0-9-])")
_CN_HEADER = re.compile(r"^Sec\. (" + CN_SECTION + r")\.")
_ROMAN = {"I": 1, "V": 5, "X": 10}


def _roman(text: str) -> int | None:
    """"VIII" -> 8; None unless it is an article number the Constitution has (1 to 17)."""
    values = [_ROMAN[c] for c in text]
    total = sum(-v if i + 1 < len(values) and v < values[i + 1] else v for i, v in enumerate(values))
    return total if 1 <= total <= 17 else None


def _cn_clause(path: str, rest: str, action: str, out: dict) -> dict | None:
    """The Constitution reading of a clause, or None when it does not name "Article <Roman>, Texas Constitution".
    Targets are "<article>.<section>"; `adds` lists the sections a clause both amends and adds."""
    named = _CN_PATH.search(path)
    article = _roman(named.group(1)) if named else None
    if not article:
        return None

    def sections(text: str) -> list[str]:
        return [f"{article}.{n}" for m in _CN_UNIT.finditer(text)
                for n in _CN_TOKEN.findall(_SUBSECTION.sub("", m.group(1)))]

    before = path[:named.start()]
    targets, subs, adds = sections(before), _subsections(before), []
    for piece in re.split(r"\b(?=(?:amending|adding) )", rest):
        verb, _, text = piece.strip().partition(" ")
        if verb == "amending":
            targets += sections(text)
        elif verb == "adding":
            adds += sections(text)
        if re.match(r"(?:Subsections?|Subdivisions?) ", text):
            subs += _subsections(text)
    targets, adds = list(dict.fromkeys(targets)), [n for n in dict.fromkeys(adds) if n not in targets]
    out = {**out, "code": "CN"}
    if action == "repealed":
        return {**out, "kind": "repeal" if targets else "chapter", "targets": targets, "subsections": subs}
    if action == "added":
        return {**out, "kind": "add" if targets else "chapter", "targets": targets}
    if targets:
        return {**out, "kind": "amend", "targets": targets, "adds": adds, "subsections": list(dict.fromkeys(subs))}
    if adds:
        return {**out, "kind": "add", "targets": adds, "adds": []}
    return {**out, "kind": "chapter"}


def parse_clause(clause: str) -> dict:
    """Classify one SECTION's opening sentence.

    Returns {"kind": amend|add|repeal|chapter|heading|repealer|other_law|none|unparsed, "code": abbr or None,
    "targets": [section numbers], "subsections": [...], "from_body": bool}. from_body means the section numbers
    come from the "Sec. N." headers in the body (a chapter or subchapter being added) or, for a repealer, from the
    listed items."""
    text = plain_text(clause).replace(" & ", " and ")
    out = {"kind": "none", "code": None, "targets": [], "subsections": [], "from_body": False}
    if _REPEALER.match(text):
        code = _CODE_RE.search(text)
        return {**out, "kind": "repealer", "code": CODE_ABBR[code.group(1)] if code else None, "from_body": True}
    verb = _VERB.search(text)
    if not verb:
        return out
    path, rest, action = text[:verb.start()], text[verb.end():].strip(), verb.group(1)
    codes = list(_CODE_RE.finditer(path))
    # A clause naming a code changes that code, even when it cites the Constitution ("Section 11.13(n), Tax Code, as
    # authorized by Section 1-b, Article VIII, Texas Constitution, is amended").
    constitution = None if codes else _cn_clause(path, rest, action, out)
    if constitution:
        return constitution
    if not codes:
        return {**out, "kind": "other_law" if _OTHER_LAW.search(text) else "unparsed"}
    code = CODE_ABBR[codes[-1].group(1)]
    before = path[:codes[-1].start()]
    out["code"] = code
    if _ONLY_HEADING.match(before) and not re.match(r"^The headings? (?:to|of) (?:Section|Article)", before):
        return {**out, "kind": "heading"}  # Chapter, subchapter or title headings: no section to track.
    # Code of Criminal Procedure: articles are the sections ("Section 1(c), Article 46.04" keys to Article 46.04).
    unit = r"Articles?" if code == "CR" else r"Sections?"
    named = [m for m in re.finditer(r"\b" + unit + _LIST, before)]
    targets = [n for m in named for n in _numbers(m.group(1))]
    subs = _subsections(before)
    if action == "repealed":
        return {**out, "kind": "repeal" if targets else "chapter", "targets": targets, "subsections": subs}
    if action == "added":
        return {**out, "kind": "add" if targets else "chapter", "targets": targets, "from_body": not targets}
    adding = re.match(r"by (?:amending [^,]*?(?:and )?)?adding (Sections?|Articles?|Subsections?|Subdivisions?|Subchapters?|Chapters?|Subtitles?|Titles?|Parts?) ([^,]*?)(?: to read|,|$)", rest)
    if targets:
        amending = re.search(r"by amending ((?:Subsections?|Subdivisions?) [^,]*?)(?: and adding|,| to read|$)", rest)
        if amending:
            subs += _subsections(amending.group(1))
        if adding and adding.group(1)[:6] in ("Subsec", "Subdiv"):
            subs += _subsections(adding.group(2))
        return {**out, "kind": "amend", "targets": targets, "subsections": list(dict.fromkeys(subs))}
    if adding and adding.group(1).startswith(("Section", "Article")):
        return {**out, "kind": "add", "targets": _numbers(adding.group(2))}
    if adding:
        return {**out, "kind": "add", "from_body": True}  # A new chapter or subchapter: its sections are in the body.
    return {**out, "kind": "chapter"}


def _split_body(body: list[str], targets: list[str], from_body: bool, code: str | None = None) -> dict[str, list[str]]:
    """Assign body paragraphs to sections by their "Sec. N." / "Art. N." headers. For the Constitution (code "CN")
    a header "Sec. 26." in an Article 8 resolution is the target "8.26", matched without case."""
    parts: dict[str, list[str]] = {}
    current = targets[0] if len(targets) == 1 and not from_body else None
    by_lower = {t.lower(): t for t in targets}
    for line in body:
        if code == "CN":
            header = _CN_HEADER.match(plain_text(line))
            article = targets[0].split(".")[0] if targets else ""
            if header and f"{article}.{header.group(1)}".lower() in by_lower:
                current = by_lower[f"{article}.{header.group(1)}".lower()]
            if current is not None:
                parts.setdefault(current, []).append(line)
            continue
        header = _HEADER.match(plain_text(line))
        if header and (from_body or header.group(1) in targets):
            current = header.group(1)
        if current is not None:
            parts.setdefault(current, []).append(line)
    return parts


def _repealed_items(body: list[str], code: str | None) -> list[tuple[str, str]]:
    found = []
    for line in body:
        text = plain_text(line).replace(" & ", " and ")
        named = _CODE_RE.search(text)
        item_code = CODE_ABBR[named.group(1)] if named else code
        unit = "Articles?" if item_code == "CR" else "Sections?"
        for m in re.finditer(r"\b" + unit + _LIST, text):
            found += [(item_code, n) for n in _numbers(m.group(1)) if item_code]
    return found


def bill_statutes(markdown: str) -> tuple[dict[str, dict], int]:
    """({key: {kind, subsections, partial, paragraphs}}, unparsed clause count) for one bill text."""
    lines = [line for line in markdown.split("\n") if line.strip()]
    sections: dict[str, dict] = {}
    unparsed = 0
    rank = {"amend": 3, "add": 2, "repeal": 1}

    def note(code: str, number: str, kind: str, subs: list[str], paragraphs: list[str]):
        key = f"{code} {number}"
        if not STATUTE_KEY.fullmatch(key) or len(number) > 16:  # CN keys too: "CN 8.1-b"
            return
        entry = sections.setdefault(key, {"kind": kind, "subsections": [], "partial": True, "paragraphs": []})
        if rank[kind] > rank[entry["kind"]]:
            entry["kind"] = kind
        if kind == "amend":
            entry["partial"] = entry["partial"] and bool(subs)
            entry["subsections"] = list(dict.fromkeys(entry["subsections"] + subs))
        elif kind == "add":
            entry["partial"] = False
        entry["paragraphs"] += paragraphs

    i = 0
    while i < len(lines):
        if not _HEADING_LINE.match(lines[i]) or i + 1 >= len(lines):
            i += 1
            continue
        clause = lines[i + 1]
        end = i + 2
        while end < len(lines) and not _HEADING_LINE.match(lines[end]):
            end += 1
        body = lines[i + 2:end]
        parsed = parse_clause(clause)
        kind = parsed["kind"]
        if kind == "unparsed":
            unparsed += 1
        elif kind == "repealer":
            for code, number in _repealed_items(body, parsed["code"]):
                note(code, number, "repeal", [], [])
        elif kind == "repeal":
            for number in parsed["targets"]:
                note(parsed["code"], number, "repeal", parsed["subsections"], [])
        elif kind in ("amend", "add"):
            adds = parsed.get("adds", [])  # Constitution only: sections a clause adds besides the ones it amends.
            parts = _split_body(body, parsed["targets"] + adds, parsed["from_body"], parsed["code"])
            numbers = list(parts) if parsed["from_body"] else parsed["targets"]
            for number in numbers:
                note(parsed["code"], number, kind, parsed["subsections"] if kind == "amend" else [], parts.get(number, []))
            for number in adds:
                note(parsed["code"], number, "add", [], parts.get(number, []))
        i = end
    return sections, unparsed


# Whole chapters a bill repeals, amends, adds or names. Not part of live/statutes/ (sections only); the review reads it.
CHAPTER_RANK = {"repeal": 4, "amend": 3, "add": 2, "cited": 1}
_CHAPTER_LIST = re.compile(r"\bChapters? ((?:\d+[A-Z]?(?:, and |, or |, | and | or )?)+)")
_CHAPTER_NUM = re.compile(r"\d+[A-Z]?")
_OTHER_CODE_AFTER = re.compile(r"^,? (?:of )?(?:the )?" + _CODE_RE.pattern)


_SESSION_LAW_AFTER = re.compile(r"^,? ?(?:\([HS]\.|Acts\b|of the Acts\b)")  # "Chapter 377 (H.B. 5), Acts of ..."
_PART_BEFORE = re.compile(r"(?:\b(?:Subchapters?|Subsections?|Subtitles?|Titles?|Parts?|Articles?) [0-9A-Z-]+"
                          r"(?:(?:, and |, or |, | and | or )[0-9A-Z-]+)*, |\bprovisions of (?:the )?)$")
_PART_AFTER = re.compile(r"^,? (?:Subchapters?|Subsections?|Parts?|Articles?) [0-9A-Z-]+")


def _chapter_refs(text: str, default_code: str | None, whole: bool = False) -> list[tuple[str, str, bool]]:
    """(code, chapter, part) for each "Chapter N" list in a line: the code named right after the list, else the
    default (an unqualified chapter in a code's own text is that code's chapter). `part` is True when the list names
    only part of the chapter ("Subchapter T, Chapter 403"). Session-law chapters ("Chapter 377 (H.B. 5), Acts of the
    88th Legislature") are not code chapters and are skipped."""
    found = []
    for m in _CHAPTER_LIST.finditer(text):
        listed = re.sub(r"(?:, and |, or |, | and | or )$", "", m.group(1))
        after = text[m.start(1) + len(listed):]
        if _SESSION_LAW_AFTER.match(after):
            continue
        part = bool(_PART_BEFORE.search(text[:m.start()]) or _PART_AFTER.match(after))
        after = _PART_AFTER.sub("", after)  # "Chapter 29, Subchapter J, Education Code"
        named = _OTHER_CODE_AFTER.match(after)
        code = CODE_ABBR[named.group(1)] if named else default_code
        if code:
            found += [(code, n.upper(), part) for n in _CHAPTER_NUM.findall(listed)]
    return found


def bill_chapters(markdown: str) -> dict[str, str]:
    """{"GV 2271": repeal|amend|add|cited} for the chapters one bill text repeals, amends or adds as a whole, or
    names: a SECTION clause on a chapter ("Chapter 2271, Government Code, is repealed"), the items of a repealer list
    ("The following chapters of the Government Code are repealed: (1) Chapter 2271; ..."), and "Chapter N" in an
    amended or added section's text (that code's chapter unless another code is named)."""
    lines = [line for line in markdown.split("\n") if line.strip()]
    chapters: dict[str, str] = {}

    def note(code: str, number: str, kind: str):
        key = f"{code} {number}"
        if CHAPTER_RANK[kind] > CHAPTER_RANK.get(chapters.get(key, ""), 0):
            chapters[key] = kind

    i = 0
    while i < len(lines):
        if not _HEADING_LINE.match(lines[i]) or i + 1 >= len(lines):
            i += 1
            continue
        end = i + 2
        while end < len(lines) and not _HEADING_LINE.match(lines[end]):
            end += 1
        clause, body = plain_text(lines[i + 1]).replace(" & ", " and "), lines[i + 2:end]
        parsed = parse_clause(lines[i + 1])
        kind, code = parsed["kind"], parsed["code"]
        if kind == "repealer":
            for line in body:
                for item_code, number, part in _chapter_refs(plain_text(line).replace(" & ", " and "), code):
                    note(item_code, number, "amend" if part else "repeal")
        elif code and code != "CN" and kind in ("chapter", "amend", "add", "repeal"):  # "Chapter N" is never an article.
            verb = _VERB.search(clause)
            path = clause[:verb.start()] if verb else clause
            action = {"repealed": "repeal", "added": "add"}.get(verb.group(1) if verb else "", "amend")
            for item_code, number, part in _chapter_refs(path, code):
                note(item_code, number, "amend" if part and action == "repeal" else action)
            adding = re.search(r"\badding Chapters? ([0-9A-Z, and]+)", clause[verb.end():] if verb else "")
            for number in _CHAPTER_NUM.findall(adding.group(1)) if adding else []:
                note(code, number.upper(), "add")
            if kind != "repeal":
                for line in body:
                    proposed = plain_text(re.sub(r"\\\[<del>.*?</del>\\\]|<del>.*?</del>", "", line))
                    for item_code, number, _ in _chapter_refs(proposed, code):
                        note(item_code, number, "cited")
        i = end
    return chapters


def _latest_text(text_dir: Path, bill_id: str) -> tuple[dict, str] | None:
    try:
        index = json.loads((text_dir / bill_id / "index.json").read_text("utf-8"))
        versions = [v for v in index.get("versions", []) if isinstance(v, dict) and re.fullmatch(r"[A-Z0-9]{1,3}", str(v.get("code", "")))]
        if index.get("bill_id") != bill_id or not versions:
            return None
        version = versions[-1]
        return version, (text_dir / bill_id / f"{version['code']}.md").read_text("utf-8")
    except (OSError, ValueError, AttributeError):
        return None


def section_heading(paragraphs: list[str], current: bool = False, constitution: bool = False) -> str:
    """"Sec. 48.160. FUNDING FOR X." -> "FUNDING FOR X": the heading as the bill would write it, or with current=True
    as it reads now (insertions dropped, deletions kept). A Constitution section's header carries no article:
    "Sec. 1-b. HOMESTEADS."."""
    number = CN_SECTION if constitution else SECTION_NUM.pattern
    for line in paragraphs:
        if current:
            line = re.sub(r"\\[\[\]]", "", re.sub(r"<ins>.*?</ins>", "", line))
        else:
            line = re.sub(r"\\\[<del>.*?</del>\\\]|<del>.*?</del>", "", line)
        proposed = re.sub(r"\s+", " ", plain_text(line)).strip()
        m = re.match(r"^(?:Sec|Art)\. " + number + r"\.\s+([^a-z]{3,200}?)\.(?:\s|$)", proposed)
        if m:
            return m.group(1).strip()
    return ""


def section_headings(entries: list[dict], constitution: bool = False) -> tuple[str, dict[str, str]]:
    """(the section's heading, {adding bill: its own heading where it differs}).

    An existing section (any bill amends or repeals it) takes the current heading the first amending bill quotes, never
    an added section's: bills drafted separately can add unrelated sections under a number already in use. A section
    only bills add has a heading only when every bill gives it the same one."""
    adds = {e["bill"]: section_heading(e["paragraphs"], constitution=constitution) for e in entries if e["kind"] == "add"}
    if len(adds) < len(entries):
        heading = next((h for e in entries if e["kind"] != "add"
                        and (h := section_heading(e["paragraphs"], current=True, constitution=constitution))), "")
    else:
        found = set(adds.values())
        heading = found.pop() if len(found) == 1 else ""
    return heading, {bill: h for bill, h in adds.items() if h and h != heading}


CHAPTER_KEY = re.compile(r"[A-Z]{2} \d+[A-Z]?")
_CHAPTER_PREFIX = re.compile(r"^(?:CHAPTER|ARTICLE|SUBCHAPTER)\s+[0-9A-Za-z.\-]+?\.\s+", re.I)
CHAPTER_KIND = {"repeal": "r", "amend": "m", "add": "n"}  # "cited" chapters are never indexed.


def chapter_title(heading: str) -> str:
    """"CHAPTER 46. WEAPONS" -> "WEAPONS": the law copy's chapter heading without its number and trailing period."""
    return _CHAPTER_PREFIX.sub("", str(heading or "").strip()).strip().rstrip(".").strip()


def _open_law(law_dir: Path | None):
    """The law copy at law_dir, or None when it is absent or unreadable."""
    if law_dir is None or not (law_dir / "index.json").is_file():
        return None
    try:
        from law_context import LawCopy  # Imported here: law_context reads this module's statute parser.
        return LawCopy(law_dir)
    except (OSError, ValueError, ImportError):
        return None


def _law_chapter_title(law, code: str, chapter: str) -> str:
    if law is None:
        return ""
    try:
        found = law.chapter(code, chapter)
    except (OSError, ValueError, KeyError, AttributeError):
        return ""
    return chapter_title(found[1].get("heading") or "") if found else ""


def _bill_order(bill_id: str) -> tuple:
    return (bill_id[:2] != "HB", int(re.sub(r"\D", "", bill_id) or 0), bill_id)
