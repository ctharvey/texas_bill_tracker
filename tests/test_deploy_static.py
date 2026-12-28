"""Versioned asset folders written by the static deployer."""
from pathlib import Path
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.modules.setdefault('fcntl', types.ModuleType('fcntl'))  # Linux-only lock; unused by these tests.
import deploy_static as deploy

INDEX = (b'<link rel="stylesheet" href="./src/styles.css">\n'
         b'<script type="module" src="./src/app.js"></script>\n')
# from '...', import '...' (side effect), export ... from '...', and import('...') with a literal path.
IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)['"](\.{1,2}/[^'"]+)['"]""")


def bundle(changes: dict[str, bytes] | None = None) -> dict[str, bytes]:
    files = {'index.html': INDEX, 'src/app.js': b"import {x} from './prefs.js';", 'src/prefs.js': b'export const x = 1;',
             'src/styles.css': b'body{}', 'data/bills.json': b'{}'}
    return files | (changes or {})


def page_modules(read) -> set[str]:
    """Every file the page loads: its two references, then each relative import, resolved against its own folder."""
    pending, seen = [ref[len('./'):] for ref in deploy.PAGE_REFERENCES], set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        if name.endswith('.js'):
            folder = posixpath.dirname(name)
            pending += [posixpath.normpath(posixpath.join(folder, m)) for m in IMPORT.findall(read(name))]
    return seen


def tracked_files() -> list[str]:
    out = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z'], capture_output=True, check=True).stdout
    return [name for name in out.decode().split('\0') if name]


class ShippedModuleTests(unittest.TestCase):
    def test_every_module_the_page_imports_is_published(self):
        # An import of anything the deployer does not publish 404s and the page never starts.
        published = set(deploy.release_files(tracked_files()))
        for name in page_modules(lambda n: (ROOT / n).read_text(encoding='utf-8')):
            self.assertIn(name, published, f'{name} is loaded by the page but would not be published')

    def test_crawl_follows_nested_folders_and_every_import_form(self):
        files = {'src/app.js': "import {a} from './features/x/view.js';\nimport './core/boot.js';",
                 'src/features/x/view.js': "export {b} from '../../core/state.js';\nconst m = import('./lazy.js');",
                 'src/core/boot.js': '', 'src/core/state.js': '', 'src/features/x/lazy.js': ''}
        self.assertEqual(page_modules(lambda n: files[n]), {'src/styles.css', *files})


class ReleaseFilesTests(unittest.TestCase):
    TRACKED = ['index.html', 'README.md', 'src/app.js', 'src/features/brackets/view.js', 'scripts/x.py', *deploy.DATA_FILES]

    def test_publishes_page_all_of_src_and_data(self):
        files = deploy.release_files(self.TRACKED)
        self.assertEqual(files[0], 'index.html')
        self.assertEqual(set(files), {'index.html', 'src/app.js', 'src/features/brackets/view.js', *deploy.DATA_FILES})
        self.assertNotIn('scripts/x.py', files)

    def test_refuses_a_commit_without_the_page_or_data(self):
        for gone in ('index.html', 'data/geo/house.json', deploy.SNAPSHOT):
            with self.subTest(gone=gone), self.assertRaises(ValueError):
                deploy.release_files([n for n in self.TRACKED if n != gone])

    def test_commit_listing_includes_nested_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in ('index.html', 'src/app.js', 'src/features/brackets/view.js'):
                (work / name).parent.mkdir(parents=True, exist_ok=True)
                (work / name).write_text('x', encoding='utf-8')
            git = ['git', '-C', tmp, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid']
            subprocess.run(git[:3] + ['init', '-q'], check=True)
            subprocess.run(git + ['add', '.'], check=True)
            subprocess.run(git + ['commit', '-qm', 'x'], check=True)
            saved, deploy.REPOSITORY = deploy.REPOSITORY, work / '.git'
            try:
                listed = deploy.commit_files('HEAD')
            finally:
                deploy.REPOSITORY = saved
        self.assertEqual(sorted(listed), ['index.html', 'src/app.js', 'src/features/brackets/view.js'])

    def test_refuses_an_empty_asset_but_not_the_validated_snapshot(self):
        deploy.require_assets(bundle({deploy.SNAPSHOT: b''}))
        with self.assertRaises(ValueError):
            deploy.require_assets(bundle({'src/features/brackets/view.js': b'  \n'}))


class VersionedAssetTests(unittest.TestCase):
    def test_copies_modules_and_points_the_page_at_them(self):
        digest, files = deploy.versioned_assets(bundle())
        self.assertRegex(digest, r'^[0-9a-f]{16}$')
        self.assertEqual(files[f'assets/{digest}/app.js'], b"import {x} from './prefs.js';")
        self.assertEqual(files[f'assets/{digest}/prefs.js'], b'export const x = 1;')
        self.assertEqual(files[f'assets/{digest}/styles.css'], b'body{}')
        self.assertNotIn(f'assets/{digest}/bills.json', files)
        page = files['index.html']
        self.assertIn(f'href="./assets/{digest}/styles.css"'.encode(), page)
        self.assertIn(f'src="./assets/{digest}/app.js"'.encode(), page)
        self.assertNotIn(b'./src/', page)

    def test_nested_modules_keep_their_folders(self):
        digest, files = deploy.versioned_assets(bundle({'src/features/brackets/view.js': b'export const v = 1;'}))
        self.assertEqual(files[f'assets/{digest}/features/brackets/view.js'], b'export const v = 1;')

    def test_any_module_change_changes_the_folder(self):
        first, _ = deploy.versioned_assets(bundle())
        second, _ = deploy.versioned_assets(bundle({'src/prefs.js': b'export const x = 2;'}))
        self.assertNotEqual(first, second)
        self.assertEqual(first, deploy.versioned_assets(bundle())[0])

    def test_refuses_a_page_without_exactly_one_reference(self):
        for page in (b'<script type="module" src="./src/app.js"></script>', INDEX + INDEX):
            with self.subTest(page=page[:40]), self.assertRaises(ValueError):
                deploy.versioned_assets(bundle({'index.html': page}))


class CarryRecentAssetsTests(unittest.TestCase):
    NOW = 2_000_000_000.0
    DAY = 86400

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.current, self.staging = self.root / 'current', self.root / 'staging'
        old, files = deploy.versioned_assets(bundle())
        for name, content in files.items():
            (self.current / name).parent.mkdir(parents=True, exist_ok=True)
            (self.current / name).write_bytes(content)
        self.old = old
        os.utime(self.current / 'assets' / old, (self.NOW - 400 * self.DAY,) * 2)  # live since long ago
        self.staging.mkdir()

    def retired(self, digest: str, days_ago: float) -> Path:
        folder = self.current / 'assets' / digest
        folder.mkdir(parents=True)
        (folder / 'app.js').write_bytes(b'old')
        os.utime(folder, (self.NOW - days_ago * self.DAY,) * 2)
        return folder

    def carry(self, digest: str = 'f' * 16, current: Path | None = None) -> None:
        deploy.carry_recent_assets(current or self.current, self.staging, digest, now=self.NOW)

    def test_keeps_the_previous_release_folder_and_stamps_when_it_was_replaced(self):
        self.carry()
        kept = self.staging / 'assets' / self.old
        self.assertEqual((kept / 'app.js').read_bytes(), b"import {x} from './prefs.js';")
        self.assertEqual(kept.stat().st_mtime, self.NOW)

    def test_keeps_folders_replaced_within_the_window_and_drops_older_ones(self):
        self.retired('a' * 16, deploy.ASSET_DAYS - 1)
        self.retired('b' * 16, deploy.ASSET_DAYS + 1)
        self.carry()
        kept = self.staging / 'assets' / ('a' * 16)
        self.assertEqual((kept / 'app.js').read_bytes(), b'old')
        self.assertEqual(kept.stat().st_mtime, self.NOW - (deploy.ASSET_DAYS - 1) * self.DAY)  # not restamped
        self.assertFalse((self.staging / 'assets' / ('b' * 16)).exists())

    def test_files_are_hard_linked_not_copied(self):
        self.carry()
        source = self.current / 'assets' / self.old / 'app.js'
        self.assertTrue(os.path.samefile(source, self.staging / 'assets' / self.old / 'app.js'))

    def test_skips_the_new_release_folder(self):
        self.retired('a' * 16, 1)
        self.carry('a' * 16)
        self.assertFalse((self.staging / 'assets' / ('a' * 16)).exists())
        self.assertTrue((self.staging / 'assets' / self.old).is_dir())

    def test_skips_the_live_folder_when_the_release_is_unchanged_and_a_first_release(self):
        self.carry(self.old)
        self.carry(current=self.root / 'missing')
        self.assertFalse((self.staging / 'assets').exists())


class PublicFilesTests(unittest.TestCase):
    def test_public_files_are_published_at_the_site_root(self):
        tracked = ['index.html', 'src/app.js', 'public/favicon.ico', 'public/social-card.png', *deploy.DATA_FILES]
        files = deploy.release_files(tracked)
        self.assertIn('public/social-card.png', files)
        moved = deploy.root_files({name: b'x' for name in files})
        self.assertIn('favicon.ico', moved)
        self.assertIn('social-card.png', moved)
        self.assertFalse(any(name.startswith('public/') for name in moved))

    def test_the_route_list_is_published_at_the_site_root(self):
        """SEO chunk 3: the gateway's route test and the E2E server read /routes.json."""
        files = deploy.release_files(['index.html', 'public/routes.json', *deploy.DATA_FILES])
        self.assertIn('routes.json', deploy.root_files({name: b'x' for name in files}))

    def test_unexpected_public_names_are_refused(self):
        for name in ('public/index.html', 'public/live', 'public/sub/x.png', 'public/.hidden.png', 'public/Assets.png'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                deploy.release_files(['index.html', name, *deploy.DATA_FILES])

    def test_only_woff2_files_are_accepted_under_fonts(self):
        for name in ('public/fonts/x.png', 'public/fonts/a/b.woff2', 'public/fonts/X.woff2', 'public/x.woff2'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                deploy.release_files(['index.html', name, *deploy.DATA_FILES])

    def test_the_fonts_the_stylesheet_names_are_the_ones_published(self):
        published = deploy.root_files({name: b'x' for name in deploy.release_files(tracked_files())})
        urls = set(re.findall(r'url\(([^)]+\.woff2)\)', (ROOT / 'src/styles.css').read_text(encoding='utf-8')))
        self.assertTrue(urls)
        self.assertEqual(urls, {'/' + name for name in published if name.startswith('fonts/')})

    def test_every_root_file_the_page_links_is_tracked_and_published(self):
        page = (ROOT / 'index.html').read_text(encoding='utf-8')
        published = {name[len('public/'):] for name in deploy.release_files(tracked_files()) if name.startswith('public/')}
        linked = set(re.findall(r'(?:href|content)="(?:https://billatlas\.org)?/([a-z0-9-]+\.(?:png|ico))"', page))
        self.assertEqual(linked, {'favicon.ico', 'icon.png', 'apple-touch-icon.png', 'social-card.png'})
        self.assertLessEqual(linked, published)
        for tag in ('og:title', 'og:description', 'og:url', 'og:image', 'og:site_name'):
            self.assertIn(f'property="{tag}"', page)
        self.assertIn('<meta name="twitter:card" content="summary_large_image">', page)
        self.assertIn('<link rel="canonical" href="https://billatlas.org/">', page)


class EntryPointTests(unittest.TestCase):
    def test_app_css_is_the_stylesheet_unchanged(self):
        files = deploy.entry_points(bundle(), 'a' * 16)
        self.assertEqual(files['app.css'], b'body{}')

    def test_boot_imports_the_digest_folders_app(self):
        files = deploy.entry_points(bundle(), 'abc123')
        self.assertEqual(files['boot.js'], b"import './assets/abc123/app.js';\n")

    def test_both_live_at_the_release_root_and_a_new_digest_changes_boot(self):
        first = deploy.entry_points(bundle(), 'a' * 16)
        second = deploy.entry_points(bundle(), 'b' * 16)
        self.assertEqual(set(first), {'app.css', 'boot.js'})
        self.assertEqual(set(second), {'app.css', 'boot.js'})
        self.assertNotEqual(first['boot.js'], second['boot.js'])
        self.assertEqual(first['app.css'], second['app.css'])


SHELL_INDEX = (b'<div class="page-heading"><div><!--heading--><h1>x</h1><!--/heading--></div></div>\n'
               b'<!--head--><title>x</title><!--/head-->\n' + INDEX
               + b'<section id="dynamic-content"><!--content--><!--/content--></section>\n')
SHELL_MARKERS = (b'<!--head-->', b'<!--/head-->', b'<!--heading-->', b'<!--/heading-->', b'<!--content-->', b'<!--/content-->')


class ShellPageTests(unittest.TestCase):
    def test_points_at_the_stable_entry_points(self):
        page = deploy.shell_page(SHELL_INDEX)
        self.assertIn(b'href="/app.css"', page)
        self.assertIn(b'src="/boot.js"', page)
        self.assertNotIn(b'./src/', page)
        self.assertNotIn(b'assets/', page)

    def test_refuses_a_missing_or_doubled_marker(self):
        for marker in SHELL_MARKERS:
            with self.subTest(marker=marker, state='missing'), self.assertRaises(ValueError):
                deploy.shell_page(SHELL_INDEX.replace(marker, b''))
            with self.subTest(marker=marker, state='doubled'), self.assertRaises(ValueError):
                deploy.shell_page(SHELL_INDEX + marker)

    def test_the_real_page_builds_a_shell(self):
        page = deploy.shell_page((ROOT / 'index.html').read_bytes())
        self.assertIn(b'href="/app.css"', page)
        self.assertIn(b'src="/boot.js"', page)
        for marker in SHELL_MARKERS:
            self.assertEqual(page.count(marker), 1)

    def test_shell_is_published_at_the_root(self):
        self.assertEqual(deploy.SHELL, 'shell.html')


if __name__ == '__main__':
    unittest.main()
