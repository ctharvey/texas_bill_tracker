"""Writing generated files only when their content changes, and reading a shell page's version."""
from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile


def write_if_changed(path: Path, text: str) -> bool:
    try:
        if path.read_text("utf-8") == text:
            return False
    except OSError:
        pass
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".feed-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return True


def _write_page(path: Path, page: str, url_path: str, changed: list[str] | None) -> bool:
    """write_if_changed for a shell page; url_path (relative to the site, "" for home) is added to `changed` when the
    page was written and its own part (page-version) is new or different: a new shell alone is not a change."""
    before = _page_version(path)
    if not write_if_changed(path, page):
        return False
    if changed is not None and (before is None or before != _page_version(page)):
        changed.append(url_path)
    return True


_PAGE_VERSION = re.compile(r'<meta name="page-version" content="([0-9a-f]+)">')


def _page_version(page: Path | str) -> str | None:
    """A shell page's page-version (a path is read first); None for a standalone page or an unreadable file."""
    try:
        text = page.read_text("utf-8") if isinstance(page, Path) else page
    except OSError:
        return None
    match = _PAGE_VERSION.search(text)
    return match.group(1) if match else None
