import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, readdirSync} from 'node:fs';
import {billRow, billRows} from '../src/features/bills/row.js';

const bill = {id: 'HB5', number: 'HB 5', chamber: 'House', title: 'Relating to <roads>.', topics: ['Transportation', 'Taxes', 'Education', 'Housing'],
  agencies: [{id: 'txdot'}], last_action: '11/10/2026 H Filed', last_action_date: '2026-11-10'};
const words = html => html.replace(/<[^>]+>/g, '|').split('|').map(x => x.trim()).filter(Boolean);

test('a row shows number, title and at most three topics; a filed bill needs no action tag', () => {
  assert.deepEqual(words(billRow(bill)), ['HB 5', 'Relating to &lt;roads&gt;.', 'Transportation', 'Taxes', 'Education']);
  assert.doesNotMatch(billRow(bill), /ai-badge|bill-row-caption/);
});

test('with a Luna line the row leads with it, marks it AI and keeps the caption as the link', () => {
  const html = billRow({...bill, headline: 'Would fund "roads".'});
  assert.match(html, /bill-row-brief">Would fund &quot;roads&quot;\.<\/span> <span class="ai-badge"/);
  assert.match(html, /<p class="bill-row-caption"[^>]*><a class="bill-title-link"/);
  assert.equal(html.match(/bill-title-link/g).length, 1);
});

test('an action replaces the last-action tag; places are escaped, member links are kept', () => {
  const moved = {...bill, last_action: '11/12/2026 H Referred to Transportation', last_action_date: '2026-11-12'};
  assert.match(billRow(moved), /<span class="tag">Referred/);
  const html = billRow(moved, {action: 'Referred, Nov 12', by: '<a href="/member/A1">Doe</a>', who: ['<b>Rep. Doe</b> · Author'], places: ['<Waco>'], agencies: true});
  assert.match(html, /<span class="row-action">Referred, Nov 12<\/span><span class="row-by">by <a href="\/member\/A1">Doe<\/a><\/span><span class="row-who"><b>/);
  assert.match(html, /row-place">&lt;Waco&gt;/);
  assert.match(html, /class="tag agency"/);
  assert.doesNotMatch(html, /<span class="tag">Referred/);
});

test('rows sit in one frame, and no list draws its own row again (#31)', () => {
  assert.equal(billRows([]), '');
  assert.equal(billRows(['a', 'b']), '<div class="bill-rows">ab</div>');
  const root = new URL('../src/features/', import.meta.url), own = [];
  for (const dir of readdirSync(root)) for (const file of readdirSync(new URL(`${dir}/`, root)))
    if (/<article class="[^"]*row"/.test(readFileSync(new URL(`${dir}/${file}`, root), 'utf8'))) own.push(`${dir}/${file}`);
  assert.deepEqual(own.sort(), ['bills/row.js', 'home/view.js']);
});
