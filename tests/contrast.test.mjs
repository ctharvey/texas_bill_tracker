import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {THEMES, BASE_THEME} from '../src/features/theme/model.js';

// Static WCAG contrast pass over the theme tokens in styles.css (issue #32): every palette, light and dark.
// The full per-element pass needs a browser and runs in the E2E suite; this keeps the token pairs honest.
const css = readFileSync(new URL('../src/styles.css', import.meta.url), 'utf8');
const block = sel => {
  const m = css.match(new RegExp(sel.replace(/[[\]"().]/g, '\\$&') + '\\{([^}]*)\\}'));
  return m ? Object.fromEntries([...m[1].matchAll(/--([\w-]+):([^;]+)/g)].map(([, k, v]) => [k, v.trim()])) : {};
};
const full = h => { h = h.replace('#', ''); return h.length === 3 ? [...h].map(c => c + c).join('') : h; };
const rgb = h => [0, 2, 4].map(i => parseInt(full(h).slice(i, i + 2), 16));
const lum = h => { const [r, g, b] = rgb(h).map(c => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
// color-mix(in srgb, a p%, b)
const mix = (a, b, p) => '#' + rgb(a).map((x, i) => Math.round(x * p + rgb(b)[i] * (1 - p)).toString(16).padStart(2, '0')).join('');

const themes = [];
for (const {id} of THEMES) for (const dark of [false, true]) {
  const pal = id === BASE_THEME ? '' : `[data-palette="${id}"]`;
  const t = {...block(':root'), ...(pal ? block(`:root${pal}`) : {}), ...(dark ? block(':root[data-mode="dark"]') : {}), ...(dark && pal ? block(`:root[data-mode="dark"]${pal}`) : {})};
  themes.push({name: `${id} ${dark ? 'dark' : 'light'}`, t, dark});
}

test('every palette has its colour tokens in light and dark', () => {
  assert.equal(themes.length, THEMES.length * 2);
  for (const {name, t} of themes) for (const k of ['bg', 'surface', 'ink', 'muted', 'accent', 'accent-ink', 'nav-bg', 'nav-ink'])
    assert.match(t[k] ?? '', /^#[0-9a-f]{3,6}$/i, `${name} --${k}`);
});

test('text tokens reach 4.5:1 on the backgrounds they sit on', () => {
  const pairs = [['ink', 'bg'], ['ink', 'surface'], ['muted', 'bg'], ['muted', 'surface'], ['accent', 'bg'], ['accent', 'surface'], ['accent-ink', 'accent'], ['nav-ink', 'nav-bg']];
  for (const {name, t} of themes) for (const [fg, bg] of pairs)
    assert.ok(ratio(t[fg], t[bg]) >= 4.5, `${name}: --${fg} on --${bg} is ${ratio(t[fg], t[bg]).toFixed(2)}`);
});

test('accent text stays readable on accent tints (chips, selected filters, near-me rows)', () => {
  for (const {name, t} of themes) for (const p of [0.09, 0.12]) {
    const r = ratio(t.accent, mix(t.accent, t.surface, p));
    assert.ok(r >= 4.5, `${name}: accent on a ${p * 100}% accent tint is ${r.toFixed(2)}`);
  }
});

test('soft secondary text and the sidebar count pass in every theme', () => {
  assert.match(css, /\.agency-row \.hits small\{[^}]*color:color-mix\(in srgb,var\(--ink\) 70%,var\(--surface\)\)/);
  assert.match(css, /\.bill-row-caption\{[^}]*color:color-mix\(in srgb,var\(--ink\) 70%,var\(--surface\)\)/);
  assert.match(css, /\.companion-row small\{[^}]*color:var\(--muted\)/);
  assert.match(css, /\.nav-count\{[^}]*color:color-mix\(in srgb,var\(--nav-ink\) 90%,var\(--nav-bg\)\);background:color-mix\(in srgb,var\(--nav-ink\) 16%,var\(--nav-bg\)\)/);
  for (const {name, t} of themes) {
    const soft = mix(t.ink, t.surface, 0.70);
    for (const bg of ['bg', 'surface']) assert.ok(ratio(soft, t[bg]) >= 4.5, `${name}: 70% ink on --${bg} is ${ratio(soft, t[bg]).toFixed(2)}`);
    const count = ratio(mix(t['nav-ink'], t['nav-bg'], 0.9), mix(t['nav-ink'], t['nav-bg'], 0.16));
    assert.ok(count >= 4.5, `${name}: sidebar count is ${count.toFixed(2)}`);
  }
});

test('the watched star reaches 3:1 as an icon in light mode', () => {
  assert.match(css, /\.watch-button\[aria-pressed=true\]\{color:var\(--gold\)\}\.watch-button:hover\{color:(#[0-9a-f]{6})\}/);
  const hover = css.match(/\.watch-button:hover\{color:(#[0-9a-f]{6})\}/)[1];
  for (const {name, t, dark} of themes) if (!dark) for (const c of [t.gold, hover])
    assert.ok(ratio(c, t.surface) >= 3, `${name}: star ${c} is ${ratio(c, t.surface).toFixed(2)}`);
});
