// Status badges (#61): the app's "Embed or cite this bill" box, and the last-action types the badge shares with
// scripts/atlas/feeds/badges.py (tests/fixtures/last_actions.json; tests/test_badges.py reads the same cases).
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {lastActionInfo} from '../src/taxonomy.js';
import {embedSnippets, embedSection, badgeUrl} from '../src/features/embed/model.js';

const CASES = JSON.parse(readFileSync(new URL('./fixtures/last_actions.json', import.meta.url), 'utf8')).cases;

test('last-action types match the fixture the badge script is checked against', () => {
  for (const c of CASES) assert.equal(lastActionInfo({last_action: c.last_action}).key, c.key, c.last_action);
});

test('snippets: badge in a link, Markdown and a citation', () => {
  const s = embedSnippets({id: 'HB1', number: 'HB 1', caption: 'Relating to  the state budget.'});
  assert.equal(s.badge, 'https://billatlas.org/live/badge/HB1.svg');
  assert.equal(s.html, '<a href="https://billatlas.org/bill/HB1"><img src="https://billatlas.org/live/badge/HB1.svg" alt="HB 1 status on Texas Bill Atlas" height="20"></a>');
  assert.equal(s.markdown, '[![HB 1 status on Texas Bill Atlas](https://billatlas.org/live/badge/HB1.svg)](https://billatlas.org/bill/HB1)');
  assert.equal(s.citation, 'HB 1, Relating to the state budget, 90th Texas Legislature, Regular Session (2027). Texas Bill Atlas, https://billatlas.org/bill/HB1.');
});

test('an unexpected id gets no badge or box', () => {
  assert.equal(embedSnippets({id: '../x'}), null);
  assert.equal(embedSection({id: 'HB1"><script>'}), '');
  assert.equal(badgeUrl('SJR9'), 'https://billatlas.org/live/badge/SJR9.svg');
});

test('the box escapes snippets and carries no script or iframe', () => {
  const html = embedSection({id: 'SB2', number: 'SB 2', caption: 'Relating to <taxes> & "fees".'});
  assert.match(html, /<h3>Embed or cite this bill<\/h3>/);
  assert.match(html, /data-copy-embed="html"/);
  assert.match(html, /&lt;a href=&quot;https:\/\/billatlas.org\/bill\/SB2&quot;&gt;/);
  assert.match(html, /<img class="embed-badge" loading="lazy" src="\/live\/badge\/SB2\.svg"/);  // same origin, as the CSP needs
  assert.ok(!html.includes('<taxes>'));
  assert.ok(!/<script|<iframe/.test(html));
});
