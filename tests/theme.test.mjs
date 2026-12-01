import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, readdirSync} from 'node:fs';
import {THEMES, BASE_THEME, DEFAULT_THEME, cleanTheme, withTheme, MODES, DEFAULT_MODE, cleanMode, shownMode, withMode, fliesAcross, skyTop} from '../src/features/theme/model.js';

const read = name => readFileSync(new URL(`../${name}`, import.meta.url), 'utf8');
// Themes that need a data-palette attribute: every theme but the plain :root one.
const others = THEMES.map(t => t.id).filter(id => id !== BASE_THEME);

test('unknown or missing themes fall back to the default', () => {
  for (const bad of [undefined, null, '', 'docket', 'GRANITE', 3, ['granite'], {}]) assert.equal(cleanTheme(bad), DEFAULT_THEME);
  for (const {id} of THEMES) assert.equal(cleanTheme(id), id);
});

test('setting a theme keeps remembered filters, and a filter save keeps the theme', () => {
  const filters = {query: 'water', topic: 'Energy'};
  assert.deepEqual(withTheme({filters}, 'ranch'), {filters, theme: 'ranch'});
  assert.deepEqual(withTheme(null, 'granite'), {theme: 'granite'});
  assert.deepEqual(withTheme(['x'], 'nope'), {theme: DEFAULT_THEME});
  const app = read('src/core/location.js');
  assert.match(app, /writeJson\(prefsKey,\{\.\.\.keptPrefs\(\),filters:pickFilters\(state\)(,scope:state\.scope)?\}\)/);
});

test('the pre-paint script in index.html knows every non-default theme', () => {
  const html = read('index.html');
  const list = html.match(/\.theme;if\((\[[^\]]*\])\.indexOf\(t\)/);
  assert.ok(list, 'pre-paint theme script not found');
  assert.deepEqual(JSON.parse(list[1].replaceAll("'", '"')), others);
  assert.ok(html.includes("localStorage.getItem('tx-bill-atlas-prefs-v1')"));
  // A reader with no saved (or an unknown) theme gets the default before first paint; a saved base theme keeps none.
  assert.ok(html.includes(`else if(t!=='${BASE_THEME}')d.dataset.palette='${DEFAULT_THEME}';`));
});

test('the first-paint browser-bar colour is the default theme’s sidebar colour', () => {
  const css = read('src/styles.css');
  const block = css.match(new RegExp(`:root\\[data-palette="${DEFAULT_THEME}"\\]\\{([^}]*)\\}`));
  const nav = block?.[1].match(/--nav-bg:(#[0-9a-f]{6})/i)?.[1];
  assert.ok(nav, `no light --nav-bg for ${DEFAULT_THEME}`);
  assert.ok(read('index.html').includes(`<meta name="theme-color" content="${nav}">`));
  // The share and redirect pages built by build_feeds.py (modules in scripts/atlas/feeds/) use the same colour.
  assert.ok(read('scripts/atlas/feeds/site.py').includes(`THEME_COLOR = "${nav}"`));
  const feeds = ['scripts/build_feeds.py', ...readdirSync(new URL('../scripts/atlas/feeds/', import.meta.url), {recursive: true})
    .filter(f => f.endsWith('.py')).map(f => `scripts/atlas/feeds/${f.replaceAll('\\', '/')}`)];
  for (const f of feeds) assert.ok(!read(f).includes('name="theme-color" content="#'), f);
});

test('styles.css has a palette for every non-default theme and none for removed ones', () => {
  const css = read('src/styles.css');
  const blocks = [...css.matchAll(/:root\[data-palette="([a-z-]+)"\]\{/g)].map(m => m[1]);
  assert.deepEqual(blocks, others);
});

test('light or dark: a choice wins, Match device follows the device, anything else is Light', () => {
  assert.equal(DEFAULT_MODE, 'light');
  assert.deepEqual(MODES.map(m => m.id), ['light', 'dark', 'system']);
  assert.deepEqual(['dark', 'system', 'nope', null].map(cleanMode), ['dark', 'system', 'light', 'light']);
  assert.deepEqual([shownMode('system', true), shownMode('system', false), shownMode('light', true), shownMode('dark', false), shownMode('x', true), shownMode(undefined, true)],
    ['dark', 'light', 'light', 'dark', 'light', 'light']);
  const filters = {topic: 'Taxes'};
  assert.deepEqual(withTheme(withMode({filters}, 'dark'), 'ranch'), {filters, mode: 'dark', theme: 'ranch'});
  assert.deepEqual(withMode(['x'], 'nope'), {mode: 'light'});
});

test('the pre-paint script shows light unless the reader chose Dark, or Match device on a dark device', () => {
  const html = read('index.html');
  assert.match(html, /var m=p\.mode;if\(m==='system'\)try\{m=matchMedia\('\(prefers-color-scheme: dark\)'\)\.matches\?'dark':'light'\}catch\(e\)\{m='light'\}d\.dataset\.mode=m==='dark'\?'dark':'light'/);
  // Storage is read inside its own try, so a blocked localStorage still sets a mode (light).
  assert.match(html, /try\{p=JSON\.parse\(localStorage\.getItem\('tx-bill-atlas-prefs-v1'\)\|\|'null'\)\|\|\{\}\}catch\(e\)\{\}/);
});

test('every theme has dark base tokens, and dark mode sets color-scheme', () => {
  const css = read('src/styles.css');
  const dark = [...css.matchAll(/:root\[data-mode="dark"\]\[data-palette="([a-z-]+)"\]\{([^}]*)\}/g)];
  assert.deepEqual(dark.map(m => m[1]), others);
  for (const [, id, body] of dark)
    for (const token of ['--bg', '--surface', '--ink', '--muted', '--line', '--accent', '--accent-ink', '--nav-bg', '--nav-ink', '--mark'])
      assert.ok(body.includes(`${token}:`), `${id} dark is missing ${token}`);
  assert.match(css, /:root\[data-mode="dark"\]\{color-scheme:dark;/);
});

test('the warbler flies only for the warbler theme, and never under reduced motion', () => {
  assert.equal(fliesAcross('warbler', false), true);
  assert.equal(fliesAcross('warbler', true), false);
  // A page load flies once per browser session; picking the theme always flies.
  assert.equal(fliesAcross('warbler', false, {picked: false, flewThisSession: false}), true);
  assert.equal(fliesAcross('warbler', false, {picked: false, flewThisSession: true}), false);
  assert.equal(fliesAcross('warbler', false, {picked: true, flewThisSession: true}), true);
  assert.equal(fliesAcross('warbler', true, {picked: true}), false);
  for (const id of [...THEMES.map(t => t.id).filter(id => id !== 'warbler'), 'nope', undefined]) assert.equal(fliesAcross(id, false), false, id);
  assert.match(read('src/styles.css'), /\.warbler-sky\{position:fixed;inset:0;overflow:hidden;pointer-events:none/);
});

test('a warbler from the theme dot flies between 10% and 80% down the screen', () => {
  assert.equal(skyTop(0), 10);
  assert.equal(skyTop(1), 80);
  assert.equal(skyTop(0.5), 45);
  for (const odd of [-1, 2, NaN, undefined]) assert.ok(skyTop(odd) >= 10 && skyTop(odd) <= 80, String(odd));
  assert.match(read('index.html'), /<button type="button" class="theme-dot" id="warbler-dot"/);
});
