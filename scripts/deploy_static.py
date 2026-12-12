"""Publish public GitHub main atomically; run as the dedicated Linux site user."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path


ROOT = Path('/var/www/html/texas-bill-atlas')
STATE = Path('/var/lib/texas-bill-atlas')
REPOSITORY = STATE / 'repository.git'
# GitHub main is fetched here first. refs/heads/main, which the data, members and agent units run code from, moves
# only once that commit is published, so a refused commit never runs beside a site that is still on the old one.
CANDIDATE = 'refs/deploy/candidate'
# Published besides index.html and everything under src/. bills.json is the bundled fallback snapshot, validated below.
DATA_FILES = ('data/members.json', 'data/geo/districts.json', 'data/geo/house.json', 'data/geo/senate.json',
              'data/geo/counties.json', 'data/bills.json')
SNAPSHOT = 'data/bills.json'
KEEP_RELEASES = 10
ASSETS = 'assets'
# Days an assets/<digest>/ folder stays published after its release is replaced (#58): Googlebot renders pages well
# after fetching the HTML and was getting 404s on JS and CSS when only the previous release's folder was kept.
ASSET_DAYS = 30
PAGE_REFERENCES = ('./src/styles.css', './src/app.js')
# Stable URLs the app shell and its lazy-loaded code can rely on, unlike assets/<digest>/.
ENTRY_POINTS = ('app.css', 'boot.js')
# styles.css loads its fonts from fonts/ beside it, so /app.css needs the files of src/fonts/ at /fonts/.
FONTS = 'src/fonts/'
SHELL = 'shell.html'
# Slots scripts/pages.py fills to build a static page from the shell.
MARKERS = ('head', 'heading', 'content')
# Files under public/ are served from the site root (/favicon.ico, /social-card.png): stable URLs for browsers and
# link-preview crawlers, unlike assets/<digest>/. One level only, with names that cannot shadow the page or a folder.
PUBLIC = 'public/'
PUBLIC_NAME = re.compile(r'[a-z0-9][a-z0-9-]*\.(?:png|ico|svg|txt|webmanifest|json)')  # routes.json: the route list


def release_files(tracked) -> tuple[str, ...]:
    """The published files of a commit: index.html, every file under src/ and public/, and DATA_FILES.

    Listing src/ from the commit (not by name) is what lets code move between src/ folders without a deployer change."""
    tracked = set(tracked)
    missing = [name for name in ('index.html', *DATA_FILES) if name not in tracked]
    if missing:
        raise ValueError('Missing from the commit: ' + ', '.join(missing))
    public = sorted(name for name in tracked if name.startswith(PUBLIC))
    bad = [name for name in public if not PUBLIC_NAME.fullmatch(name[len(PUBLIC):])]
    if bad:
        raise ValueError('Unexpected file under public/: ' + ', '.join(bad))
    return ('index.html', *sorted(name for name in tracked if name.startswith('src/')), *public, *DATA_FILES)


def root_files(bundle: dict[str, bytes]) -> dict[str, bytes]:
    """Move public/<name> to <name> at the release root."""
    return {(name[len(PUBLIC):] if name.startswith(PUBLIC) else name): content for name, content in bundle.items()}


def commit_files(commit: str) -> list[str]:
    return [name.decode() for name in git('ls-tree', '-r', '-z', '--name-only', commit).split(b'\0') if name]


def require_assets(bundle: dict[str, bytes]) -> None:
    for name, content in bundle.items():
        if name != SNAPSHOT and not content.strip():
            raise ValueError('Empty application asset: ' + name)


def versioned_assets(bundle: dict[str, bytes]) -> tuple[str, dict[str, bytes]]:
    """Copy src/ to assets/<digest>/ and point index.html there, so the copy can be cached forever.

    The digest covers every module, so changing any import changes the folder; imports stay relative."""
    sources = sorted(name for name in bundle if name.startswith('src/'))
    digest = hashlib.sha256(b''.join(name.encode() + b'\0' + bundle[name] + b'\0' for name in sources)).hexdigest()[:16]
    files = {f'{ASSETS}/{digest}/{name[len("src/"):]}': bundle[name] for name in sources}
    index = bundle['index.html']
    for reference in PAGE_REFERENCES:
        quoted = f'"{reference}"'.encode()
        if index.count(quoted) != 1:
            raise ValueError('index.html must reference ' + reference + ' exactly once')
        index = index.replace(quoted, f'"./{ASSETS}/{digest}/{reference[len("./src/"):]}"'.encode())
    files['index.html'] = index
    return digest, files


def entry_points(bundle: dict[str, bytes], digest: str) -> dict[str, bytes]:
    """Publish app.css and boot.js at the root so the page has an address that never changes with a release.

    boot.js is a module that imports the current digest folder, so the browser follows it to the versioned code.
    The fonts go to /fonts/, where app.css's relative url(fonts/...) finds them (as styles.css does in its folder)."""
    fonts = {name[len('src/'):]: content for name, content in bundle.items() if name.startswith(FONTS)}
    return {'app.css': bundle['src/styles.css'], 'boot.js': f"import './{ASSETS}/{digest}/app.js';\n".encode(), **fonts}


def shell_page(index: bytes) -> bytes:
    """The un-versioned index.html with its stable entry points and slot markers, published as shell.html.

    scripts/pages.py fills the slots to build a static page; the markers are the contract between the two."""
    for name in MARKERS:
        for marker in (f'<!--{name}-->', f'<!--/{name}-->'):
            if index.count(marker.encode()) != 1:
                raise ValueError(f'index.html must contain {marker} exactly once')
    page = index
    for reference, stable in (('./src/styles.css', '/app.css'), ('./src/app.js', '/boot.js')):
        quoted = f'"{reference}"'.encode()
        if page.count(quoted) != 1:
            raise ValueError('index.html must reference ' + reference + ' exactly once')
        page = page.replace(quoted, f'"{stable}"'.encode())
    return page


def link_or_copy(source: str, target: str) -> None:
    """Hard-link an asset file (they are never changed in place), copying where the filesystem refuses."""
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def carry_recent_assets(current: Path, staging: Path, digest: str, now: float | None = None,
                        days: int = ASSET_DAYS) -> None:
    """Keep every assets/<digest>/ folder that stopped being live less than `days` ago.

    Google renders a page some time after it fetched the HTML, and a browser may still be loading the previous
    release when current switches, so both need the folder that page named. A folder's mtime is the time it stopped
    being live: the outgoing release's own folder is stamped now, and copytree keeps the stamp on later carries.
    Files are hard-linked, so a folder costs its bytes once however many releases keep it."""
    now = time.time() if now is None else now
    try:
        index = (current / 'index.html').read_text(encoding='utf-8')
    except OSError:
        return
    match = re.search(r'\./' + ASSETS + r'/([0-9a-f]{16})/app\.js', index)
    outgoing = match.group(1) if match else None
    try:
        folders = [p for p in (current / ASSETS).iterdir() if p.is_dir() and re.fullmatch(r'[0-9a-f]{16}', p.name)]
    except OSError:
        return
    for folder in folders:
        if folder.name == digest:
            continue
        if folder.name != outgoing and now - folder.stat().st_mtime > days * 86400:
            continue
        target = staging / ASSETS / folder.name
        shutil.copytree(folder, target, copy_function=link_or_copy)
        if folder.name == outgoing:
            os.utime(target, (now, now))


# Server jobs, and the paths in main each one runs or reads. After a publish that changes any of them the deployer
# leaves a marker file named after the job in STATE/refresh; texas-bill-refresh.path (root) sees it and
# refresh_jobs.sh starts that job once, in this order. A prefix ending in '/' matches a whole folder.
JOB_INPUTS = {
    'members': ('scripts/sync_members.py', 'scripts/atlas/__init__.py', 'scripts/atlas/members.py',
                'scripts/atlas/paths.py', 'data/members_elect_2026.json'),
    'law': ('scripts/sync_law.py',),
    'data': ('scripts/sync_ftp.py', 'scripts/build_feeds.py', 'scripts/pages.py', 'scripts/page_head.py',
             'scripts/law_context.py', 'scripts/api/', 'scripts/atlas/', 'scripts/og_art/', 'scripts/og_art_alt.json',
             'data/census/'),
    # All of src/: build_agent.mjs renders the static home and Today pages with the site's own views, so a change to
    # any module they import leaves those pages stale until the job reruns (tests/test_deploy_refresh.py).
    'agent': ('scripts/build_agent.mjs', 'src/', 'data/geo/districts.json'),
    'og': ('scripts/build_og.mjs', 'scripts/og_card.mjs', 'scripts/og_warbler.mjs', 'scripts/og_art/',
           'package.json', 'package-lock.json'),
}


def jobs_for(changed: list[str]) -> list[str]:
    return [job for job, inputs in JOB_INPUTS.items()
            if any(path == item or (item.endswith('/') and path.startswith(item)) for path in changed for item in inputs)]


def main_commit() -> str | None:
    try:
        return git('rev-parse', '--verify', '--quiet', 'refs/heads/main^{commit}').decode().strip() or None
    except subprocess.CalledProcessError:
        return None


# The last commit whose refresh was requested (#35). It is written only after that commit's markers, so a crash
# anywhere between moving main and leaving the markers is repeated on the next run instead of lost: diffing from the
# old main would find nothing once main had moved. Markers are idempotent, so repeating a request does no harm.
REFRESH_BASE = 'refresh-base'
COMMIT = re.compile(r'[0-9a-f]{40}')


def refresh_base(fallback: str | None) -> str | None:
    """The commit to diff from. None (refresh every job) when the file is unreadable or holds no commit id.

    A missing file is the first run after this was released: the old main is used, as before, so the release does
    not rerun every job once. A missing main as well means an unknown history, and refreshes everything.
    """
    path = STATE / REFRESH_BASE
    try:
        text = path.read_text(encoding='ascii').strip()
    except FileNotFoundError:
        return fallback
    except (OSError, UnicodeDecodeError):
        return None
    return text if COMMIT.fullmatch(text) else None


def record_refresh_base(commit: str) -> None:
    """Remember commit as requested. Only the commit main now names is ever written, so the base can never move to
    a commit other than the published one, ahead of it or behind it."""
    if main_commit() != commit:
        print('Refresh base not moved: main is not', commit)
        return
    path = STATE / REFRESH_BASE
    try:
        if path.read_text(encoding='ascii').strip() == commit:
            return
    except (OSError, UnicodeDecodeError):
        pass
    try:
        temporary = path.with_name(f'.{REFRESH_BASE}.tmp')
        temporary.write_text(commit + '\n', encoding='ascii')
        os.replace(temporary, path)
    except OSError as error:
        print('Refresh base not recorded:', type(error).__name__)  # The next run requests the same jobs again.


def request_refresh(previous: str | None, commit: str) -> None:
    """Call after refs/heads/main moved to commit, so a job started from the marker runs the new code.

    previous is the last commit whose refresh was requested (refresh_base). The base moves to commit only once every
    marker is written; a failure leaves it, so the next two-minute run asks again.
    """
    if previous == commit:
        return
    try:
        changed = git('diff', '--name-only', previous, commit).decode().splitlines() if previous else None
    except subprocess.CalledProcessError:
        changed = None  # The old commit is unreadable: refresh everything rather than guess.
    jobs = list(JOB_INPUTS) if changed is None else jobs_for(changed)
    try:
        folder = STATE / 'refresh'
        folder.mkdir(mode=0o755, exist_ok=True)
        for job in jobs:
            (folder / job).touch()
    except OSError as error:
        print('Refresh request failed:', type(error).__name__)  # Never fail a publish; the hourly timers catch up.
        return
    print('Refresh requested:', ' '.join(jobs) or 'none')
    record_refresh_base(commit)


def git(*args: str) -> bytes:
    return subprocess.run(
        ['git', '--git-dir', str(REPOSITORY), *args], check=True, capture_output=True, timeout=120,
    ).stdout


def main() -> None:
    with (STATE / 'deploy.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not REPOSITORY.exists():
            subprocess.run(['git', 'init', '--bare', str(REPOSITORY)], check=True, timeout=30)
        git('fetch', '--depth=1', 'https://github.com/ctharvey/texas_bill_tracker.git', f'+refs/heads/main:{CANDIDATE}')
        commit = git('rev-parse', '--verify', f'{CANDIDATE}^{{commit}}').decode().strip()
        release = ROOT / 'releases' / commit
        current = ROOT / 'current'
        previous = refresh_base(main_commit())
        if current.is_symlink() and current.resolve() == release:
            git('update-ref', 'refs/heads/main', commit)  # also heals a crash between publishing and this update
            print('Already current:', commit)
            request_refresh(previous, commit)
            return
        bundle = {name: git('show', f'{commit}:{name}') for name in release_files(commit_files(commit))}
        snapshot = json.loads(bundle[SNAPSHOT])
        datetime.fromisoformat(snapshot['generated_at'].replace('Z', '+00:00'))
        bills = snapshot.get('bills', [])
        ids = [bill.get('id', '') for bill in bills]
        if (snapshot.get('session') != '90R' or snapshot.get('data_mode') != 'official-ftp'
                or len(bills) < 1000 or len(set(ids)) != len(ids)
                or not all(re.fullmatch(r'(?:HB|SB|HJR|SJR|HCR|SCR|HR|SR)\d{1,5}', key) for key in ids)):
            raise ValueError('Refusing incomplete, curated or invalid legislative snapshot')
        require_assets(bundle)
        original_index = bundle['index.html']  # versioned_assets replaces it; the shell keeps the src/ paths.
        digest, versioned = versioned_assets(bundle)
        bundle.update(versioned)
        bundle.update(entry_points(bundle, digest))
        bundle[SHELL] = shell_page(original_index)
        bundle = root_files(bundle)
        release.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='.staging-', dir=release.parent))
        try:
            staging.chmod(0o755)
            for name, content in bundle.items():
                path = staging / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                path.chmod(0o644)
            carry_recent_assets(current, staging, digest)
            # Server-written data (live/bills.json, live/luna/tags.json) outlives releases.
            (staging / 'live').symlink_to(Path('..') / '..' / 'live', target_is_directory=True)
            if not release.exists():
                staging.rename(release)
            link = ROOT / '.next'
            link.unlink(missing_ok=True)
            link.symlink_to(Path('releases') / commit, target_is_directory=True)
            os.replace(link, current)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
        git('update-ref', 'refs/heads/main', commit)
        print('Published:', commit, 'records:', len(bills), 'snapshot:', snapshot['generated_at'])
        request_refresh(previous, commit)
        prune(release.parent, current.resolve())


def prune(releases: Path, live: Path, keep: int = KEEP_RELEASES) -> None:
    # Called with the deploy lock held, so every .staging-* left is from a crashed run.
    try:
        for leftover in releases.glob('.staging-*'):
            shutil.rmtree(leftover, ignore_errors=True)
        built = sorted((p for p in releases.iterdir() if p.is_dir() and re.fullmatch(r'[0-9a-f]{40}', p.name)),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for old in built[keep:]:
            if old.resolve() != live:
                shutil.rmtree(old)
    except OSError as error:
        print('Release pruning skipped:', type(error).__name__)  # Never fail a successful publish.


if __name__ == '__main__':
    main()
