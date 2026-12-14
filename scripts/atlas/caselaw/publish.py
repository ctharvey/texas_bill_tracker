"""Publish a validated caselaw index bundle into the public live tree.

The private side keeps one bundle per release under <input>/bundles/<release_id> plus an
`active` pointer file naming the release that should be public. Publishing validates the
pointed-at bundle, copies it into <live>/caselaw (index.json, releases/<id>/manifest.json and
sections, status.json), and withdraws the public copy when the pointer disappears, the bundle
stops validating, or the live law snapshot stops matching the release. Every swap goes through
a temp name and os.replace, so the public index.json never points at a missing or incomplete
release; a crashed run leaves only .staging-*/.index-*.tmp leftovers, which the next run
removes.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

BUNDLE_FORMAT = "texas-bill-caselaw-v1"
STATUS_FORMAT = "texas-bill-caselaw-status-v1"
LAW_CODES = [
    "AG", "AL", "BC", "BO", "CP", "CR", "ED", "EL", "ES", "FA", "FI", "GV", "HS", "HR",
    "IN", "LA", "LG", "NR", "OC", "PW", "PE", "PR", "SD", "TX", "TN", "UT", "WA", "CN",
]
EXPECTED_CORPORA = (
    ("united-states-texas-caselaw", "f29ae865ae7f5043351600b014db071409dad965"),
    ("united-states-texas-appellate-caselaw", "0b2f1e69d0ddf5e82f14b1408053e5d4b4fd63fb"),
)
RETENTION_SECONDS = 7 * 86400
RELEASE_ID_RE = re.compile(r"[0-9a-f]{16}")


def _dump(obj) -> bytes:
    """Canonical JSON: sorted keys, tight separators, no trailing newline."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _random_hex() -> str:
    return os.urandom(6).hex()


def _iso(timestamp: float) -> str:
    return dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).isoformat()


def _parse_timestamp(text) -> float | None:
    """Seconds since the epoch for a stored ISO stamp, or None when unusable."""
    if not isinstance(text, str) or not text:
        return None
    try:
        stamp = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.timestamp()


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _parse_json(data: bytes | None):
    if data is None:
        return None
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _read_json_object(path: Path) -> dict | None:
    doc = _parse_json(_read_bytes(path))
    return doc if isinstance(doc, dict) else None


def _remove(path: Path) -> None:
    """Delete a file, symlink, or directory tree."""
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
    else:
        shutil.rmtree(path)


def _atomic_write(path: Path, data: bytes, prefix: str) -> None:
    """Write through a temp file in the target directory, then os.replace it into place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f"{prefix}{_random_hex()}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, path)


def law_sha256(law_dir) -> str | None:
    """sha256 over the sorted (code, bytes) pairs of <law>/<CODE>/index.json.

    None when any of the 28 code files is missing or unreadable, which is incompatible with
    every release.
    """
    law_dir = Path(law_dir)
    pairs: list[tuple[str, bytes]] = []
    for code in LAW_CODES:
        data = _read_bytes(law_dir / code / "index.json")
        if data is None:
            return None
        pairs.append((code, data))
    digest = hashlib.sha256()
    for code, data in sorted(pairs):
        digest.update(code.encode("utf-8"))
        digest.update(data)
    return digest.hexdigest()


def _without_release_id(doc: dict) -> dict:
    return {key: value for key, value in doc.items() if key != "release_id"}


def compute_release_id(index_doc: dict, section_docs: dict[str, dict]) -> str:
    """First 16 hex chars of the sha256 over the canonical release payload.

    Identical to build_caselaw_index.compute_release_id: the index document without its
    release_id first, then every section document (release_id dropped, filename prefixed) in
    filename order.
    """
    digest = hashlib.sha256()
    digest.update(_dump(_without_release_id(index_doc)))
    for name in sorted(section_docs):
        digest.update(name.encode("utf-8"))
        digest.update(_dump(_without_release_id(section_docs[name])))
    return digest.hexdigest()[:16]


def _load_member(bundle_dir: Path, rel_path: str, problems: list[str]) -> dict | None:
    data = _read_bytes(bundle_dir / rel_path)
    if data is None:
        problems.append(f"{rel_path} is missing or unreadable")
        return None
    doc = _parse_json(data)
    if not isinstance(doc, dict):
        problems.append(f"{rel_path} is not a JSON object")
        return None
    return doc


def _section_filename(key: str) -> str | None:
    parts = key.split(" ", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return f"{parts[0]}-{parts[1]}.json"


def _present_files(bundle_dir: Path) -> set[str]:
    """Posix relpaths of the files a bundle actually ships: index.json plus sections/*.json."""
    present = {"index.json"}
    sections = bundle_dir / "sections"
    if sections.is_dir():
        present.update(f"sections/{path.name}" for path in sections.glob("*.json") if path.is_file())
    return present


def _corpus_problems(manifest: dict, expected_corpora) -> list[str]:
    raw = manifest.get("corpora")
    if not isinstance(raw, list):
        return ["manifest corpora is not a list"]
    pairs: list[tuple[str, str]] = []
    for entry in raw:
        if (isinstance(entry, dict) and isinstance(entry.get("name"), str)
                and isinstance(entry.get("sha"), str)):
            pairs.append((entry["name"], entry["sha"]))
        else:
            return ["manifest corpora has a malformed entry"]
    expected = tuple((name, sha) for name, sha in expected_corpora)
    if tuple(pairs) != expected:
        return [f"manifest corpora {pairs!r} does not match the pinned corpora {list(expected)!r}"]
    return []


def _file_problems(bundle_dir: Path, manifest: dict, present: set[str]) -> list[str]:
    files = manifest.get("files")
    if not isinstance(files, dict):
        return ["manifest files is not an object"]
    problems: list[str] = []
    listed = set(files)
    if listed != present:
        problems.append("manifest files do not match the bundle contents (on disk but unlisted: "
                        f"{sorted(present - listed)}, listed but absent: {sorted(listed - present)})")
    for rel_path in sorted(listed):
        entry = files[rel_path]
        if not isinstance(entry, dict):
            problems.append(f"manifest files[{rel_path}] is malformed")
            continue
        data = _read_bytes(bundle_dir / rel_path)
        if data is None:
            problems.append(f"{rel_path} is missing or unreadable")
            continue
        if entry.get("sha256") != _sha256(data):
            problems.append(f"{rel_path} sha256 mismatch")
        if entry.get("bytes") != len(data):
            problems.append(f"{rel_path} byte length mismatch")
    return problems


def _list_problems(name: str, doc: dict, index_doc: dict) -> list[str]:
    decisions = doc.get("decisions")
    if not isinstance(decisions, list):
        return [f"sections/{name} decisions is not a list"]
    problems: list[str] = []
    cap = doc.get("list_cap")
    if not isinstance(cap, int) or isinstance(cap, bool):
        cap = index_doc.get("list_cap")
    if isinstance(cap, int) and not isinstance(cap, bool) and len(decisions) > cap:
        problems.append(f"sections/{name} lists {len(decisions)} decisions over list_cap {cap}")
    total = doc.get("total")
    if isinstance(total, int) and not isinstance(total, bool) and len(decisions) > total:
        problems.append(f"sections/{name} lists {len(decisions)} decisions over total {total}")
    return problems


def _key_problems(index_doc: dict, sections: dict[str, dict]) -> list[str]:
    counts = index_doc.get("counts")
    if not isinstance(counts, dict):
        return ["index.json counts is not an object"]
    problems: list[str] = []
    expected_names: set[str] = set()
    for key, count in counts.items():
        if not isinstance(count, int) or isinstance(count, bool):
            problems.append(f"index.json counts[{key!r}] is not an integer")
            continue
        if count <= 0:
            continue
        filename = _section_filename(key)
        if filename is None:
            problems.append(f"index.json key {key!r} is malformed")
            continue
        expected_names.add(filename)
        doc = sections.get(filename)
        if doc is None:
            problems.append(f"no section file for key {key!r}")
            continue
        if doc.get("key") != key:
            problems.append(f"sections/{filename} key is {doc.get('key')!r}, expected {key!r}")
        if doc.get("total") != count:
            problems.append(f"sections/{filename} total is {doc.get('total')!r}, expected {count!r}")
    for name, doc in sorted(sections.items()):
        if name not in expected_names:
            problems.append(f"sections/{name} has no positive count in index.json")
        problems.extend(_list_problems(name, doc, index_doc))
    return problems


def validate_bundle(bundle_dir, expected_id=None,
                    expected_corpora=EXPECTED_CORPORA) -> list[str]:
    """Problems found in a bundle; an empty list means the bundle is publishable. Never raises."""
    bundle_dir = Path(bundle_dir)
    problems: list[str] = []
    index_doc = _load_member(bundle_dir, "index.json", problems)
    manifest = _load_member(bundle_dir, "manifest.json", problems)
    if index_doc is None or manifest is None:
        return problems
    if index_doc.get("format") != BUNDLE_FORMAT:
        problems.append(f"index.json format is {index_doc.get('format')!r}, expected {BUNDLE_FORMAT!r}")
    if manifest.get("format") != BUNDLE_FORMAT:
        problems.append(f"manifest.json format is {manifest.get('format')!r}, expected {BUNDLE_FORMAT!r}")
    if index_doc.get("partial") is not False:
        problems.append("index.json partial is not false")

    sections: dict[str, dict] = {}
    sections_dir = bundle_dir / "sections"
    if sections_dir.is_dir():
        for path in sorted(sections_dir.glob("*.json")):
            if path.is_file():
                doc = _load_member(bundle_dir, f"sections/{path.name}", problems)
                if doc is not None:
                    sections[path.name] = doc

    ids = [("index.json", index_doc.get("release_id")),
           ("manifest.json", manifest.get("release_id")),
           ("directory name", bundle_dir.name)]
    ids.extend((f"sections/{name}", doc.get("release_id")) for name, doc in sorted(sections.items()))
    if expected_id is not None:
        ids.append(("expected release id", expected_id))
    missing = sorted(label for label, value in ids if not isinstance(value, str) or not value)
    if missing:
        problems.append("release_id missing from " + ", ".join(missing))
    distinct = {value for _, value in ids if isinstance(value, str) and value}
    if len(distinct) > 1:
        problems.append("release ids disagree: "
                        + ", ".join(f"{label}={value!r}" for label, value in sorted(ids, key=lambda i: i[0])))

    problems.extend(_corpus_problems(manifest, expected_corpora))
    problems.extend(_file_problems(bundle_dir, manifest, _present_files(bundle_dir)))

    try:
        recomputed = compute_release_id(index_doc, sections)
    except (TypeError, ValueError) as exc:
        problems.append(f"release id could not be recomputed: {exc}")
        recomputed = None
    expected_release = expected_id if isinstance(expected_id, str) and expected_id \
        else index_doc.get("release_id")
    if recomputed is not None and recomputed != expected_release:
        problems.append(f"recomputed release id {recomputed!r} != {expected_release!r}")

    problems.extend(_key_problems(index_doc, sections))
    return problems


@dataclass(frozen=True)
class PublishResult:
    """Outcome of one publish run over the live tree."""

    state: str
    release_id: str | None
    changed: bool
    failure: bool
    message: str


def _read_pointer(input_dir: Path) -> str | None:
    """The stripped content of <input>/active, or None when disabled."""
    try:
        text = (input_dir / "active").read_text(encoding="utf-8")
    except OSError:
        return None
    return text.strip() or None


def _read_status(pub: Path) -> dict:
    status = _read_json_object(pub / "status.json")
    return status if status is not None else {}


def _public_release_id(pub: Path) -> str | None:
    doc = _read_json_object(pub / "index.json")
    if doc is None or not isinstance(doc.get("release_id"), str):
        return None
    return doc["release_id"]


def _manifest_law_sha(path: Path) -> str | None:
    manifest = _read_json_object(path)
    if manifest is None:
        return None
    snapshot = manifest.get("law_snapshot")
    if isinstance(snapshot, dict) and isinstance(snapshot.get("sha256"), str):
        return snapshot["sha256"]
    return None


def _law_compatible(release_sha: str | None, live_sha: str | None) -> bool:
    return release_sha is not None and release_sha == live_sha


def public_intact(pub, release_id: str) -> bool:
    """True when pub/index.json and pub/releases/<release_id> together hold a complete release."""
    pub = Path(pub)
    index_bytes = _read_bytes(pub / "index.json")
    index_doc = _parse_json(index_bytes)
    if index_bytes is None or not isinstance(index_doc, dict) or index_doc.get("release_id") != release_id:
        return False
    manifest = _read_json_object(pub / "releases" / release_id / "manifest.json")
    if manifest is None:
        return False
    files = manifest.get("files")
    if not isinstance(files, dict):
        return False
    for rel_path, entry in files.items():
        data = index_bytes if rel_path == "index.json" \
            else _read_bytes(pub / "releases" / release_id / rel_path)
        if data is None or not isinstance(entry, dict) or entry.get("sha256") != _sha256(data):
            return False
    return True


def _superseded_of(stored: dict) -> dict[str, str]:
    raw = stored.get("superseded")
    if not isinstance(raw, dict):
        return {}
    return {key: value for key, value in raw.items()
            if isinstance(key, str) and isinstance(value, str)}


def _cleanup_partials(pub: Path) -> None:
    """Remove staging dirs and index temp files left behind by a crashed run."""
    releases = pub / "releases"
    if releases.is_dir():
        for entry in releases.iterdir():
            if entry.name.startswith(".staging-"):
                _remove(entry)
    if pub.is_dir():
        for entry in pub.iterdir():
            if entry.name.startswith((".index-", ".status-")) and entry.name.endswith(".tmp"):
                _remove(entry)


def _write_status(pub: Path, stored: dict, *, state: str, active_release: str | None,
                  pointer: str | None, law_sha: str | None, error: str | None,
                  superseded: dict[str, str], now: float) -> bool:
    """Rewrite status.json when any field but changed_at differs; True when written."""
    doc = {
        "format": STATUS_FORMAT,
        "state": state,
        "active_release": active_release,
        "pointer": pointer,
        "law_sha256": law_sha,
        "error": error,
        "superseded": dict(sorted(superseded.items())),
        "changed_at": _iso(now),
    }
    old = {key: value for key, value in stored.items() if key != "changed_at"}
    new = {key: value for key, value in doc.items() if key != "changed_at"}
    if old == new:
        return False
    _atomic_write(pub / "status.json", _dump(doc), ".status-")
    return True


def _prune(pub: Path, current_id: str, superseded: dict[str, str],
           now: float) -> tuple[bool, dict[str, str]]:
    """Expire superseded releases; returns (anything removed, updated superseded map)."""
    releases = pub / "releases"
    kept: dict[str, str] = {}
    removed = False
    if releases.is_dir():
        for entry in sorted(releases.iterdir()):
            name = entry.name
            if name == current_id or name.startswith(".staging-") or not entry.is_dir():
                continue
            stamp = _parse_timestamp(superseded.get(name))
            if stamp is None:
                kept[name] = _iso(now)  # orphan: start its retention clock now
            elif now - stamp >= RETENTION_SECONDS:
                _remove(entry)
                removed = True
            else:
                kept[name] = superseded[name]
    return removed, kept


def _withdraw(pub: Path, *, live_sha: str | None, pointer: str | None, now: float,
              stored: dict, state: str, failure: bool, message: str) -> PublishResult:
    """Remove every public caselaw file, then record the withdrawal in status.json."""
    removed = False
    index_path = pub / "index.json"
    if index_path.exists():
        _remove(index_path)
        removed = True
    releases = pub / "releases"
    if releases.is_dir():
        for entry in sorted(releases.iterdir()):
            _remove(entry)
            removed = True
    wrote = _write_status(pub, stored, state=state, active_release=None, pointer=pointer,
                          law_sha=live_sha, error=message if failure else None,
                          superseded={}, now=now)
    return PublishResult(state, None, removed or wrote, failure, message)


def _release_payload(bundle_dir: Path) -> tuple[dict[str, bytes], bytes] | None:
    """(files published under releases/<id>/, index bytes), re-read and re-hashed against the
    manifest so a bundle changed after validation is never copied. None on any mismatch."""
    manifest_bytes = _read_bytes(bundle_dir / "manifest.json")
    manifest = _parse_json(manifest_bytes)
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict):
        return None
    payload: dict[str, bytes] = {"manifest.json": manifest_bytes}
    index_bytes = None
    for rel_path, entry in sorted(files.items()):
        data = _read_bytes(bundle_dir / rel_path)
        if data is None or not isinstance(entry, dict) or entry.get("sha256") != _sha256(data):
            return None
        if rel_path == "index.json":
            index_bytes = data
        else:
            payload[rel_path] = data
    if index_bytes is None:
        return None
    return payload, index_bytes


def _stage_payload(staging: Path, payload: dict[str, bytes]) -> None:
    for rel_path, data in sorted(payload.items()):
        target = staging / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _release_dir_intact(release_dir: Path, payload: dict[str, bytes]) -> bool:
    """True when release_dir already holds exactly the payload, so it can be reused."""
    if not release_dir.is_dir():
        return False
    actual: dict[str, bytes] = {}
    try:
        for path in sorted(release_dir.rglob("*")):
            if path.is_file():
                actual[path.relative_to(release_dir).as_posix()] = path.read_bytes()
    except OSError:
        return False
    return actual == payload


def _install_release_dir(releases: Path, final_dir: Path, payload: dict[str, bytes]) -> None:
    """Stage the release files and swap them in, replacing an existing incomplete dir."""
    staging = releases / f".staging-{final_dir.name}-{_random_hex()}"
    _stage_payload(staging, payload)
    stale = None
    if final_dir.exists():
        stale = releases / f".staging-old-{_random_hex()}"
        os.replace(final_dir, stale)
    try:
        os.replace(staging, final_dir)
    except BaseException:
        if stale is not None:
            try:
                os.replace(stale, final_dir)  # put the old release back where index.json points
            except OSError:
                pass
        raise
    if stale is not None:
        _remove(stale)


def _keep_current(pub: Path, release_id: str, pointer: str, live_sha: str | None,
                  stored: dict, now: float) -> PublishResult:
    removed, superseded = _prune(pub, release_id, _superseded_of(stored), now)
    _write_status(pub, stored, state="active", active_release=release_id, pointer=pointer,
                  law_sha=live_sha, error=None, superseded=superseded, now=now)
    return PublishResult("active", release_id, removed, False, "already current")


def _keep_broken(pub: Path, release_id: str, pointer: str, live_sha: str | None,
                 stored: dict, now: float, message: str) -> PublishResult:
    wrote = _write_status(pub, stored, state="error_kept", active_release=release_id,
                          pointer=pointer, law_sha=live_sha, error=message,
                          superseded=_superseded_of(stored), now=now)
    return PublishResult("error_kept", release_id, wrote, True, message)


def _install(pub: Path, law: Path, bundle_dir: Path, release_id: str, public_id: str | None,
             live_sha: str | None, stored: dict, now: float) -> PublishResult:
    loaded = _release_payload(bundle_dir)
    if loaded is None:
        return _withdraw(pub, live_sha=live_sha, pointer=release_id, now=now, stored=stored,
                         state="error_withdrawn", failure=True,
                         message="bundle files changed or vanished during publication")
    payload, index_bytes = loaded
    releases = pub / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    final_dir = releases / release_id
    if not _release_dir_intact(final_dir, payload):
        _install_release_dir(releases, final_dir, payload)
    _atomic_write(pub / "index.json", index_bytes, ".index-")
    if law_sha256(law) != live_sha:
        return _withdraw(pub, live_sha=live_sha, pointer=release_id, now=now, stored=stored,
                         state="law_mismatch", failure=True,
                         message="live law snapshot changed during publication")
    superseded = _superseded_of(stored)
    superseded.pop(release_id, None)
    if public_id is not None and public_id != release_id:
        superseded[public_id] = _iso(now)
    _, superseded = _prune(pub, release_id, superseded, now)
    _write_status(pub, stored, state="active", active_release=release_id, pointer=release_id,
                  law_sha=live_sha, error=None, superseded=superseded, now=now)
    return PublishResult("active", release_id, True, False, "published")


def publish(input_dir, live_dir, *, now: float | None = None,
            expected_corpora=EXPECTED_CORPORA) -> PublishResult:
    """Copy the pointed-at bundle into the public tree, or withdraw the public copy."""
    input_dir = Path(input_dir)
    live_dir = Path(live_dir)
    pub = live_dir / "caselaw"
    law = live_dir / "law"
    if now is None:
        now = time.time()
    live_sha = law_sha256(law)
    public_id = _public_release_id(pub)
    stored = _read_status(pub)
    pointer = _read_pointer(input_dir)
    _cleanup_partials(pub)

    if pointer is None:
        if not pub.exists():
            return PublishResult("disabled", None, False, False, "no input")
        return _withdraw(pub, live_sha=live_sha, pointer=None, now=now, stored=stored,
                         state="disabled", failure=False, message="no input")

    if pointer == public_id and public_intact(pub, public_id):
        if not _law_compatible(_manifest_law_sha(pub / "releases" / public_id / "manifest.json"),
                               live_sha):
            return _withdraw(pub, live_sha=live_sha, pointer=pointer, now=now, stored=stored,
                             state="law_mismatch", failure=True,
                             message="live law snapshot no longer matches the published release")
        return _keep_current(pub, public_id, pointer, live_sha, stored, now)

    bundle_dir = input_dir / "bundles" / pointer
    problems = (validate_bundle(bundle_dir, pointer, expected_corpora) if RELEASE_ID_RE.fullmatch(pointer)
                else [f"pointer {pointer!r} is not a 16-hex-digit release id"])
    if problems:
        if (public_id is not None and public_intact(pub, public_id)
                and _law_compatible(
                    _manifest_law_sha(pub / "releases" / public_id / "manifest.json"), live_sha)):
            return _keep_broken(pub, public_id, pointer, live_sha, stored, now, problems[0])
        return _withdraw(pub, live_sha=live_sha, pointer=pointer, now=now, stored=stored,
                         state="error_withdrawn", failure=True, message=problems[0])

    if not _law_compatible(_manifest_law_sha(bundle_dir / "manifest.json"), live_sha):
        return _withdraw(pub, live_sha=live_sha, pointer=pointer, now=now, stored=stored,
                         state="law_mismatch", failure=True,
                         message="bundle law snapshot does not match the live law snapshot")
    return _install(pub, law, bundle_dir, pointer, public_id, live_sha, stored, now)


def run_for_feeds(input_dir, live_dir, now: float | None = None) -> str | None:
    """Feed hook: a one-line report, or None when the run changed nothing and failed nowhere."""
    try:
        result = publish(input_dir, live_dir, now=now)
    except Exception as exc:  # the feed must never crash the data run
        return f"Caselaw: failed: {type(exc).__name__}: {exc}"
    if not result.changed and not result.failure:
        return None
    return f"Caselaw: {result.state} {result.release_id or '-'}: {result.message}"


def _print_problems(problems: list[str]) -> None:
    for problem in problems:
        print(f"problem: {problem}")


def _run_activate(input_dir: Path, release_id: str) -> int:
    problems = validate_bundle(input_dir / "bundles" / release_id, release_id)
    if problems:
        _print_problems(problems)
        return 1
    _atomic_write(input_dir / "active", release_id.encode("utf-8"), ".active-")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI: validate a bundle, move the activation pointer, or run one publish."""
    parser = argparse.ArgumentParser(description="Publish the caselaw index bundle to the live tree.")
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate", help="check a bundle and print any problems")
    validate.add_argument("bundle_dir", metavar="BUNDLE_DIR")
    activate = sub.add_parser("activate", help="point the private input at a validated release")
    activate.add_argument("--input", required=True, metavar="DIR")
    activate.add_argument("release_id", metavar="RELEASE_ID")
    disable = sub.add_parser("disable", help="clear the activation pointer")
    disable.add_argument("--input", required=True, metavar="DIR")
    publish_cmd = sub.add_parser("publish", help="run one publish against the live tree")
    publish_cmd.add_argument("--input", required=True, metavar="DIR")
    publish_cmd.add_argument("--live", required=True, metavar="DIR")
    args = parser.parse_args(argv)

    if args.command == "validate":
        problems = validate_bundle(Path(args.bundle_dir))
        _print_problems(problems)
        return 1 if problems else 0
    if args.command == "activate":
        return _run_activate(Path(args.input), args.release_id)
    if args.command == "disable":
        (Path(args.input) / "active").unlink(missing_ok=True)
        return 0
    result = publish(Path(args.input), Path(args.live))
    print(f"Caselaw: {result.state} {result.release_id or '-'}: {result.message}")
    return 1 if result.failure else 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    sys.exit(main())
