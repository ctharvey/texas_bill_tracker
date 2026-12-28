"""Build the pinned caselaw citation index bundle.

Inputs are pinned Caselaw Access Project corpora of published Texas opinions plus a pinned law
snapshot of the current statute sections. Every decision file is matched against the snapshot
with the Phase 1 reader (atlas.caselaw.parse) and the identity rules (atlas.caselaw.recodified).
Decisions that are the same case -- explicit same-decision-as relations inside a corpus, or a
shared citation, decision date and case name across corpora -- are merged into one decision, and
each (decision, section) pair is counted once.

The bundle is a pure function of its inputs: no timestamps, sorted keys, fixed separators, so a
rebuild over identical inputs is byte-identical and keeps the same release_id, and may overwrite
the existing bundle in place. The operational report written next to the bundle is the only
timestamped artifact.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import multiprocessing
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from atlas.caselaw import parse as cp, recodified as cr

BUNDLE_FORMAT = "texas-bill-caselaw-v1"
LICENSE = ("CC0 1.0 (Lexifina arrangement; CAP bulk data CC0; "
           "judicial opinions are not copyrightable)")
LAW_CODES = [
    "AG", "AL", "BC", "BO", "CP", "CR", "ED", "EL", "ES", "FA", "FI", "GV", "HS", "HR",
    "IN", "LA", "LG", "NR", "OC", "PW", "PE", "PR", "SD", "TX", "TN", "UT", "WA", "CN",
]
COURT_DISPLAY = {"Court of Criminal Appeals of Texas": "Texas Court of Criminal Appeals"}
STATUS_RANK = {"ok": 0}
PRECISION_RANK = {"day": 0, "month": 1, "year": 2, "unknown": 3}
COVERAGE_RE = re.compile(r"(\d+) published decisions")
DATE_RE = re.compile(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?")

# Worker-global identity resolver, installed by _run_tasks (in process) or _worker_init (pool).
_WORKER: dict[str, cr.IdentityResolver] = {}


@dataclass(frozen=True)
class CorpusSpec:
    """One pinned input corpus: display name, checkout path, and pinned commit sha."""

    name: str
    path: Path
    sha: str


class BuildError(Exception):
    """A build could not be completed; the message is printed by the CLI."""


class InventoryError(BuildError):
    """A corpus does not contain the decision files its coverage label declares."""


@dataclass(frozen=True)
class BuildResult:
    """Where the finished bundle and its operational report were written."""

    release_id: str
    bundle_dir: Path
    report_path: Path


@dataclass
class _Plan:
    """One corpus ready for processing: spec, inventory, relations, dates, and file list."""

    spec: CorpusSpec
    expected: int
    relations: list[tuple[str, str]]
    dates: dict[str, tuple[str | None, str]]
    rel_paths: list[str]


def _dump(obj) -> bytes:
    """Canonical bundle JSON: sorted keys, tight separators, no trailing newline."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _dump_pretty(obj) -> bytes:
    """Pretty JSON for the operational report."""
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _source_sha256(filename: str) -> str:
    """sha256 of a matcher source file shipped next to this script."""
    path = Path(__file__).resolve().parent / "atlas" / "caselaw" / filename
    return _sha256(path.read_bytes())


def _without_release_id(doc: dict) -> dict:
    return {key: value for key, value in doc.items() if key != "release_id"}


def compute_release_id(index_doc: dict, section_docs: dict[str, dict]) -> str:
    """First 16 hex chars of the sha256 over the canonical release payload.

    The index document (without its release_id) is hashed first, then every section document
    (without its release_id) in filename order, each preceded by its filename.
    """
    digest = hashlib.sha256()
    digest.update(_dump(_without_release_id(index_doc)))
    for name in sorted(section_docs):
        digest.update(name.encode("utf-8"))
        digest.update(_dump(_without_release_id(section_docs[name])))
    return digest.hexdigest()[:16]


def _load_snapshot(snapshot_dir: Path) -> tuple[list[str], list[tuple[str, bytes]]]:
    """Eligible section keys plus the raw (code, index.json bytes) pairs of the snapshot.

    A key is eligible when its code is not SD, it appears exactly once across the snapshot, and
    it is neither a simultaneous duplicate nor a recodified-away key (case-insensitively, the
    way IdentityResolver compares keys).
    """
    spelling: dict[str, str] = {}
    code_of: dict[str, str] = {}
    counts: Counter[str] = Counter()
    raw: list[tuple[str, bytes]] = []
    for code in LAW_CODES:
        index_path = snapshot_dir / code / "index.json"
        if not index_path.is_file():
            raise BuildError(f"law snapshot {snapshot_dir} is missing {code}/index.json")
        data = index_path.read_bytes()
        raw.append((code, data))
        try:
            doc = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BuildError(f"law snapshot {code}/index.json is unreadable: {exc}") from exc
        chapters = doc.get("chapters") if isinstance(doc, dict) else None
        if not isinstance(chapters, dict):
            raise BuildError(f"law snapshot {code}/index.json has no chapters object")
        for chapter, body in chapters.items():
            sections = body.get("sections") if isinstance(body, dict) else None
            if not isinstance(sections, list):
                continue
            for entry in sections:
                section = entry[0] if isinstance(entry, list) and entry else None
                if not isinstance(section, str):
                    continue
                key = f"CN {chapter}.{section}" if code == "CN" else f"{code} {section}"
                upper = key.upper()
                counts[upper] += 1
                spelling.setdefault(upper, key)
                code_of.setdefault(upper, code)
    duplicates = {key.upper() for key in cr.DUPLICATE_KEYS}
    dead = {key.upper() for key in cr.DEAD_KEYS}
    prefixes = tuple(prefix.upper() for prefix in cr.DEAD_PREFIXES)
    eligible = []
    for upper, count in counts.items():
        if count != 1 or code_of[upper] == "SD":
            continue
        if upper in duplicates or upper in dead or any(upper.startswith(p) for p in prefixes):
            continue
        eligible.append(spelling[upper])
    return sorted(eligible), raw


def _snapshot_sha256(pairs: list[tuple[str, bytes]]) -> str:
    digest = hashlib.sha256()
    for code, data in sorted(pairs):
        digest.update(code.encode("utf-8"))
        digest.update(data)
    return digest.hexdigest()


def _corpus_coverage(corpus_dir: Path, name: str) -> int:
    """Declared decision count from corpus.json ("N published decisions")."""
    path = corpus_dir / "corpus.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InventoryError(f"corpus {name}: corpus.json is missing or unparseable: {exc}") from exc
    coverage = doc.get("coverage") if isinstance(doc, dict) else None
    if not isinstance(coverage, str):
        raise InventoryError(f"corpus {name}: corpus.json has no coverage string")
    match = COVERAGE_RE.match(coverage)
    if match is None:
        raise InventoryError(f"corpus {name}: unreadable coverage label {coverage!r}")
    return int(match.group(1))


def _read_tsv_rows(corpus_dir: Path, filename: str) -> list[list[str]]:
    """Tab-separated data rows of a corpus TSV (header skipped); [] when the file is absent."""
    try:
        text = (corpus_dir / filename).read_text(encoding="utf-8")
    except OSError:
        return []
    rows = []
    for line in text.splitlines()[1:]:
        cells = line.split("\t")
        if cells and cells[0].strip():
            rows.append(cells)
    return rows


def _read_relations(corpus_dir: Path) -> list[tuple[str, str]]:
    """(path, target) pairs of same-decision-as rows."""
    relations = []
    for cells in _read_tsv_rows(corpus_dir, "decision-relations.tsv"):
        if len(cells) < 3 or cells[1].strip() != "same-decision-as":
            continue
        if cells[0].strip() and cells[2].strip():
            relations.append((cells[0].strip(), cells[2].strip()))
    return relations


def _read_dates(corpus_dir: Path) -> dict[str, tuple[str | None, str]]:
    """rel path -> (decided as given or None, precision)."""
    dates: dict[str, tuple[str | None, str]] = {}
    for cells in _read_tsv_rows(corpus_dir, "decision-dates.tsv"):
        if len(cells) < 3:
            continue
        dates[cells[0].strip()] = (cells[1].strip() or None, cells[2].strip() or "unknown")
    return dates


def _scan_decisions(corpus_dir: Path) -> list[str]:
    """Sorted rel paths of decisions/**/*.md; every other directory is ignored."""
    root = corpus_dir / "decisions"
    if not root.is_dir():
        return []
    return sorted(path.relative_to(corpus_dir).as_posix()
                  for path in root.rglob("*.md") if path.is_file())


def _plan_corpora(corpora: list[CorpusSpec],
                  limit_paths: dict[str, list[str]] | None) -> list[_Plan]:
    """Read corpus metadata and decide which files each corpus contributes to the build."""
    plans = []
    for spec in corpora:
        expected = _corpus_coverage(spec.path, spec.name)
        limited = limit_paths.get(spec.name) if limit_paths else None
        if limited is not None:
            rel_paths = sorted(set(limited))
        else:
            rel_paths = _scan_decisions(spec.path)
            if len(rel_paths) != expected:
                raise InventoryError(
                    f"corpus {spec.name}: coverage declares {expected} published decisions "
                    f"but {len(rel_paths)} decision files are present")
        plans.append(_Plan(spec, expected, _read_relations(spec.path),
                           _read_dates(spec.path), rel_paths))
    return plans


def _split_front_matter(text: str) -> tuple[dict, str]:
    """(front-matter dict, body) of a decision file; {} when there is no front matter."""
    lines = text.split("\n")
    if not lines or lines[0].rstrip("\r") != "---":
        return {}, text
    end = None
    for index in range(1, len(lines)):
        if lines[index].rstrip("\r") == "---":
            end = index
            break
    if end is None:
        return {}, text
    meta: dict = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if not sep:
            continue
        raw = value.strip()
        try:
            meta[key.strip()] = json.loads(raw)
        except json.JSONDecodeError:
            meta[key.strip()] = raw
    return meta, "\n".join(lines[end + 1:])


def _find_h1(body: str) -> str | None:
    """First line of the body starting '# ' (the case name), or None."""
    for line in body.split("\n"):
        if line.startswith("# "):
            return line[2:].strip()
    return None


def _meta_str(meta: dict, key: str) -> str | None:
    value = meta.get(key)
    return value if isinstance(value, str) and value else None


def _meta_citations(meta: dict) -> list[str]:
    value = meta.get("citations")
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _precision_of(decided: str | None) -> str:
    if decided is None:
        return "unknown"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", decided):
        return "day"
    if re.fullmatch(r"\d{4}-\d{2}", decided):
        return "month"
    if re.fullmatch(r"\d{4}", decided):
        return "year"
    return "unknown"


def _decided_precision(raw, date_row: tuple[str | None, str] | None) -> tuple[str | None, str]:
    """(decided string or None, precision) for one file; a dates.tsv row overrides front matter."""
    decided = raw.strip() if isinstance(raw, str) else None
    if date_row is None:
        return decided or None, _precision_of(decided or None)
    return date_row[0], date_row[1]


def _period_start(decided: str | None, precision: str) -> dt.date | None:
    """First day of the decided period, or None when the date carries no information."""
    if not decided or precision not in ("day", "month", "year"):
        return None
    match = DATE_RE.fullmatch(decided)
    if match is None:
        return None
    year, month, day = int(match.group(1)), int(match.group(2) or 1), int(match.group(3) or 1)
    if precision == "month":
        day = 1
    elif precision == "year":
        month = day = 1
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _blank_record(corpus_name: str, rel_path: str, status: str) -> dict:
    return {"corpus": corpus_name, "path": rel_path, "status": status, "citations": [],
            "h1": None, "court": None, "decided": None, "precision": "unknown",
            "reporter": None, "keys": [], "forms": {}, "reasons": {}, "unmatched": {}}


def _worker_init(eligible_keys) -> None:
    """Pool initializer: build the identity resolver once per worker process."""
    _WORKER["resolver"] = cr.IdentityResolver(eligible_keys)


def _process_file(task) -> dict:
    """Match one decision file against the snapshot. Top-level so a Pool can pickle it."""
    corpus_name, corpus_dir, rel_path, date_row = task
    try:
        data = (corpus_dir / rel_path).read_bytes()
    except OSError:
        return _blank_record(corpus_name, rel_path, "unreadable")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return _blank_record(corpus_name, rel_path, "undecodable")
    meta, body = _split_front_matter(text)
    decided, precision = _decided_precision(meta.get("decided"), date_row)
    text_source = meta.get("text_source")
    status = "ok"
    if isinstance(text_source, str) and "head matter" in text_source.lower().replace("_", " "):
        status = "head_matter_only"
    record = {
        "corpus": corpus_name,
        "path": rel_path,
        "status": status,
        "citations": _meta_citations(meta),
        "h1": _find_h1(body),
        "court": _meta_str(meta, "court"),
        "decided": decided,
        "precision": precision,
        "reporter": _meta_str(meta, "reporter"),
        "keys": [],
        "forms": {},
        "reasons": {},
        "unmatched": {},
    }
    if status != "ok":
        return record
    resolver = _WORKER.get("resolver")
    if resolver is None:
        raise BuildError("identity resolver is not initialised for this worker")
    forms: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    unmatched: Counter[str] = Counter()
    keys: set[str] = set()
    for hit in cp.extract_citations(text):
        resolution = resolver.resolve(hit, _period_start(decided, precision), precision)
        forms[hit.form] += 1
        reasons[resolution.reason] += 1
        if resolution.key is not None:
            keys.add(resolution.key)
        elif resolution.reason == "not_in_snapshot" and hit.key:
            unmatched[hit.key] += 1
    record["keys"] = sorted(keys)
    record["forms"] = dict(forms)
    record["reasons"] = dict(reasons)
    record["unmatched"] = dict(unmatched)
    return record


def _worker_count(workers: int | None) -> int:
    if workers is None:
        workers = (os.cpu_count() or 2) - 1
    return max(1, workers)


def _tasks(plans: list[_Plan]) -> list[tuple]:
    return [(plan.spec.name, plan.spec.path, rel_path, plan.dates.get(rel_path))
            for plan in plans for rel_path in plan.rel_paths]


def _run_tasks(tasks: list[tuple], eligible: list[str], workers: int) -> list[dict]:
    """Process every task; identical output for any worker count (results are re-sorted later)."""
    if not tasks:
        return []
    if workers == 1:
        _WORKER["resolver"] = cr.IdentityResolver(eligible)
        return [_process_file(task) for task in tasks]
    with multiprocessing.Pool(workers, initializer=_worker_init, initargs=(eligible,)) as pool:
        return list(pool.imap(_process_file, tasks, chunksize=64))


def _norm_h1(h1: str) -> str:
    """Case name identity: lowercase, every non-alphanumeric run collapsed to one space."""
    return re.sub(r"[^a-z0-9]+", " ", h1.lower()).strip()


def _build_components(records: list[dict], plans: list[_Plan]) -> dict[tuple[str, str], list[dict]]:
    """Group records into decisions: union-find over (corpus name, rel path)."""
    parent: dict[tuple[str, str], tuple[str, str]] = {}

    def find(node):
        parent.setdefault(node, node)
        root = node
        while parent[root] != root:
            root = parent[root]
        while parent[node] != root:
            parent[node], node = root, parent[node]
        return root

    def union(left, right):
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    for record in records:
        find((record["corpus"], record["path"]))
    for plan in plans:
        for source, target in plan.relations:
            union((plan.spec.name, source), (plan.spec.name, target))
    groups: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
    for record in records:
        if not record["h1"] or not record["decided"] or not record["citations"]:
            continue
        norm = _norm_h1(record["h1"])
        for citation in record["citations"]:
            groups.setdefault((citation, record["decided"], norm), []).append(
                (record["corpus"], record["path"]))
    for members in groups.values():
        if len({node[0] for node in members}) < 2:
            continue  # same-corpus files are never merged by the cross-corpus rule
        # Every cross-corpus pair in the group is unioned; a star from one member gives the
        # same partition as unioning each cross-corpus pair (transitivity does the rest).
        anchor = members[0]
        for node in members[1:]:
            union(anchor, node)
    components: dict[tuple[str, str], list[dict]] = {}
    for record in records:
        components.setdefault(find((record["corpus"], record["path"])), []).append(record)
    return components


def _display_entry(members: list[dict], order: dict[str, int], specs: dict[str, CorpusSpec]) -> dict:
    """Deterministic display record for one decision: the best-ranked member file wins."""
    def rank(record: dict) -> tuple:
        return (STATUS_RANK.get(record["status"], 1),
                PRECISION_RANK.get(record["precision"], PRECISION_RANK["unknown"]),
                0 if record["h1"] else 1,
                order.get(record["corpus"], len(order)),
                record["path"])

    record = min(members, key=rank)
    spec = specs[record["corpus"]]
    citation = record["citations"][0] if record["citations"] else None
    return {
        "case_name": record["h1"] or citation,
        "citation": citation or Path(record["path"]).stem,
        "court": COURT_DISPLAY.get(record["court"], record["court"]),
        "decided": record["decided"],
        "precision": record["precision"],
        "url": f"https://github.com/lexifina/{spec.name}/blob/{spec.sha}/{record['path']}",
    }


def _tally(components: dict[tuple[str, str], list[dict]], order: dict[str, int],
           specs: dict[str, CorpusSpec]) -> tuple[dict, dict[str, int], dict[str, list[dict]]]:
    """Per-component key sets, per-key decision counts, and per-key display entries."""
    component_keys: dict[tuple[str, str], set[str]] = {}
    counts: dict[str, int] = {}
    by_key: dict[str, list[dict]] = {}
    for root, members in components.items():
        keys = {key for record in members if record["status"] == "ok" for key in record["keys"]}
        component_keys[root] = keys
        if not keys:
            continue
        entry = _display_entry(members, order, specs)
        for key in sorted(keys):
            counts[key] = counts.get(key, 0) + 1
            by_key.setdefault(key, []).append(entry)
    return component_keys, counts, by_key


def _sorted_entries(entries: list[dict]) -> list[dict]:
    """Newest first by decided string (None last), ties by citation, case name, then url."""
    entries.sort(key=lambda entry: (entry["citation"], entry["case_name"] or "", entry["url"]))
    # Stable sort with reverse=True keeps the tie order above while flipping the date order.
    entries.sort(key=lambda entry: (entry["decided"] is not None, entry["decided"] or ""),
                 reverse=True)
    return entries


def _section_docs(counts: dict[str, int], by_key: dict[str, list[dict]],
                  list_cap: int) -> dict[str, dict]:
    """Section documents keyed by bare filename (release_id inserted later)."""
    docs: dict[str, dict] = {}
    for key, total in counts.items():
        if not total:
            continue
        code, number = key.split(" ", 1)
        docs[f"{code}-{number}.json"] = {
            "format": BUNDLE_FORMAT,
            "key": key,
            "total": total,
            "list_cap": list_cap,
            "decisions": _sorted_entries(by_key.get(key, []))[:list_cap],
        }
    return docs


def _coverage_label(corpora: list[CorpusSpec], records: list[dict], partial: bool) -> str:
    years = []
    for record in records:
        if record["status"] != "ok" or not record["decided"]:
            continue
        match = re.match(r"(\d{4})", record["decided"])
        if match:
            years.append(int(match.group(1)))
    span = f"{min(years)}-{max(years)}" if years else "unknown-unknown"
    names = ", ".join(spec.name for spec in corpora)
    label = (f"Published Texas opinions in {len(corpora)} pinned Caselaw Access Project "
             f"corpora ({names}), decided {span}")
    return f"PARTIAL BUILD (not for release): {label}" if partial else label


def _corpus_roots(components: dict[tuple[str, str], list[dict]]) -> dict[str, set]:
    """Corpus name -> set of component roots that include at least one of its files."""
    roots: dict[str, set] = {}
    for root, members in components.items():
        for record in members:
            roots.setdefault(record["corpus"], set()).add(root)
    return roots


def _manifest(release_id: str, plans: list[_Plan], snapshot_raw: list[tuple[str, bytes]],
              eligible: list[str], list_cap: int, bundle_files: dict[str, bytes],
              corpus_roots: dict[str, set]) -> dict:
    return {
        "format": BUNDLE_FORMAT,
        "release_id": release_id,
        "corpora": [{"name": plan.spec.name, "sha": plan.spec.sha,
                     "files": len(plan.rel_paths),
                     "decisions": len(corpus_roots.get(plan.spec.name, ()))} for plan in plans],
        "law_snapshot": {"sha256": _snapshot_sha256(snapshot_raw), "codes": len(snapshot_raw),
                         "eligible_keys": len(eligible)},
        "matcher": {"parse_sha256": _source_sha256("parse.py"),
                    "recodified_sha256": _source_sha256("recodified.py")},
        "license": LICENSE,
        "list_cap": list_cap,
        "files": {rel_path: {"sha256": _sha256(data), "bytes": len(data)}
                  for rel_path, data in sorted(bundle_files.items())},
    }


def _dir_snapshot(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_file()}


def _finalize(staging_dir: Path, final_dir: Path) -> None:
    """Atomically move the staged bundle into place (patched in tests to simulate failure)."""
    os.replace(staging_dir, final_dir)


def _write_staging(out_dir: Path, dir_name: str, bundle_files: dict[str, bytes]) -> None:
    """Write the bundle into a staging directory, then move it into place.

    An existing byte-identical bundle is reused; an existing different one is a BuildError. On
    any failure the staging directory is removed so out_dir is left without new entries.
    """
    staging = Path(tempfile.mkdtemp(dir=out_dir, prefix=".staging-"))
    try:
        for rel_path, data in sorted(bundle_files.items()):
            target = staging / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        final = out_dir / dir_name
        if final.exists():
            if final.is_dir() and _dir_snapshot(final) == _dir_snapshot(staging):
                shutil.rmtree(staging, ignore_errors=True)
                return
            raise BuildError(f"bundle {final} already exists with different content")
        _finalize(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _aggregate(records: list[dict]) -> tuple[Counter, Counter, Counter, dict[str, Counter]]:
    """Merged match counters and per-corpus status counts."""
    forms: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    unmatched: Counter[str] = Counter()
    statuses: dict[str, Counter[str]] = {}
    for record in records:
        forms.update(record["forms"])
        reasons.update(record["reasons"])
        unmatched.update(record["unmatched"])
        statuses.setdefault(record["corpus"], Counter())[record["status"]] += 1
    return forms, reasons, unmatched, statuses


def _report(started: float, release_id: str, partial: bool, workers: int, plans: list[_Plan],
            records: list[dict], components: dict, component_keys: dict,
            counts: dict[str, int], eligible: list[str], bundle_files: dict[str, bytes],
            section_docs: dict[str, dict]) -> dict:
    """Operational report: the only timestamped artifact of a build."""
    forms, reasons, unmatched, statuses = _aggregate(records)
    corpus_roots = _corpus_roots(components)
    has_hits = {root: bool(keys) for root, keys in component_keys.items()}
    corpora_report = {}
    for plan in plans:
        name = plan.spec.name
        seen = statuses.get(name, Counter())
        roots = corpus_roots.get(name, set())
        corpora_report[name] = {
            "sha": plan.spec.sha,
            "files_expected": plan.expected,
            "files_seen": len(plan.rel_paths),
            "ok": seen.get("ok", 0),
            "head_matter_only": seen.get("head_matter_only", 0),
            "undecodable": seen.get("undecodable", 0),
            "unreadable": seen.get("unreadable", 0),
            "components": len(roots),
            "components_with_hits": sum(1 for root in roots if has_hits.get(root)),
        }
    index_bytes = bundle_files["index.json"]
    section_sizes = {name: len(bundle_files[f"sections/{name}"]) for name in section_docs}
    biggest = max(section_sizes, key=lambda name: (section_sizes[name], name)) \
        if section_sizes else None
    payload = {
        "index_bytes": len(index_bytes),
        "index_gzip_bytes": len(gzip.compress(index_bytes, compresslevel=9, mtime=0)),
        "max_section_bytes": max(section_sizes.values(), default=0),
        "max_section_gzip_bytes": max(
            (len(gzip.compress(bundle_files[f"sections/{name}"], compresslevel=9, mtime=0))
             for name in section_docs), default=0),
        "max_section_key": section_docs[biggest]["key"] if biggest else None,
        "sections": len(section_docs),
    }
    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "build_seconds": round(time.monotonic() - started, 3),
        "release_id": release_id,
        "partial": partial,
        "workers": workers,
        "corpora": corpora_report,
        "decisions_total": len(components),
        "pairs_total": sum(counts.values()),
        "keys_with_hits": sum(1 for value in counts.values() if value),
        "eligible_keys": len(eligible),
        "hits_by_form": dict(forms),
        "resolution_reasons": dict(reasons),
        "top_unmatched": [[key, count] for key, count in unmatched.most_common(50)],
        "payload": payload,
    }


def build_bundle(corpora: list[CorpusSpec], snapshot_dir, out_dir,
                 *, workers: int | None = None, list_cap: int = 100,
                 limit_paths: dict[str, list[str]] | None = None) -> BuildResult:
    """Match every decision in `corpora` against the law snapshot and write the bundle.

    Raises BuildError (InventoryError for inventory mismatches) without touching `out_dir`
    when an input is unusable.
    """
    started = time.monotonic()
    corpora = list(corpora)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    eligible, snapshot_raw = _load_snapshot(Path(snapshot_dir))
    plans = _plan_corpora(corpora, limit_paths)
    workers = _worker_count(workers)
    records = _run_tasks(_tasks(plans), eligible, workers)
    order = {spec.name: index for index, spec in enumerate(corpora)}
    records.sort(key=lambda record: (order.get(record["corpus"], len(order)), record["path"]))
    components = _build_components(records, plans)
    component_keys, tallies, by_key = _tally(components, order, {s.name: s for s in corpora})
    counts = {key: tallies.get(key, 0) for key in eligible}
    partial = bool(limit_paths)
    index_doc = {
        "format": BUNDLE_FORMAT,
        "coverage_label": _coverage_label(corpora, records, partial),
        "partial": partial,
        "list_cap": list_cap,
        "counts": counts,
    }
    section_docs = _section_docs(counts, by_key, list_cap)
    release_id = compute_release_id(index_doc, section_docs)
    index_doc["release_id"] = release_id
    for doc in section_docs.values():
        doc["release_id"] = release_id
    bundle_files = {"index.json": _dump(index_doc)}
    for name, doc in section_docs.items():
        bundle_files[f"sections/{name}"] = _dump(doc)
    manifest = _manifest(release_id, plans, snapshot_raw, eligible, list_cap, bundle_files,
                         _corpus_roots(components))
    bundle_files["manifest.json"] = _dump(manifest)
    dir_name = f"partial-{release_id}" if partial else release_id
    _write_staging(out_dir, dir_name, bundle_files)
    report_path = out_dir / f"{'partial-' if partial else ''}{release_id}.report.json"
    report = _report(started, release_id, partial, workers, plans, records, components,
                     component_keys, counts, eligible, bundle_files, section_docs)
    report_path.write_bytes(_dump_pretty(report))
    print(f"caselaw index {release_id}: {sum(counts.values())} (decision, section) pairs over "
          f"{sum(1 for value in counts.values() if value)} of {len(eligible)} eligible keys "
          f"from {len(components)} decisions -> {out_dir / dir_name}")
    return BuildResult(release_id=release_id, bundle_dir=out_dir / dir_name,
                       report_path=report_path)


def _parse_corpus_arg(item: str) -> CorpusSpec:
    name, sep, rest = item.partition("=")
    path, at, sha = rest.rpartition("@")
    if not sep or not name or not at or not path or not sha:
        raise BuildError(f"--corpus must be NAME=PATH@SHA, got {item!r}")
    return CorpusSpec(name=name, path=Path(path), sha=sha)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: 0 on success, 2 with an `error: ...` line on BuildError."""
    parser = argparse.ArgumentParser(description="Build the caselaw citation index bundle.")
    parser.add_argument("--corpus", action="append", required=True, metavar="NAME=PATH@SHA",
                        help="pinned input corpus (repeatable)")
    parser.add_argument("--law-snapshot", required=True, metavar="DIR",
                        help="law snapshot directory holding <CODE>/index.json")
    parser.add_argument("--out-dir", required=True, metavar="DIR", help="output directory")
    parser.add_argument("--workers", type=int, default=None, metavar="N",
                        help="worker processes (default: cpu count - 1)")
    parser.add_argument("--list-cap", type=int, default=100, metavar="N",
                        help="maximum decisions listed per section (default: 100)")
    parser.add_argument("--limit-file", action="append", default=[], metavar="NAME=RELPATH",
                        help="restrict a corpus to one decision file (repeatable; partial build)")
    args = parser.parse_args(argv)
    try:
        corpora = [_parse_corpus_arg(item) for item in args.corpus]
        limit_paths: dict[str, list[str]] = {}
        for item in args.limit_file:
            name, sep, rel_path = item.partition("=")
            if not sep or not name or not rel_path:
                raise BuildError(f"--limit-file must be NAME=RELPATH, got {item!r}")
            limit_paths.setdefault(name, []).append(rel_path)
        build_bundle(corpora, Path(args.law_snapshot), Path(args.out_dir), workers=args.workers,
                     list_cap=args.list_cap, limit_paths=limit_paths or None)
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
