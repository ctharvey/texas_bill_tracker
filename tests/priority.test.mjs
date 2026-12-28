// The priority bills page (/priority-bills): the hand-edited lists keep their shape, and the page says plainly when a
// list is not announced yet, links a bill only once it is filed, and cites every announced list.
import test from 'node:test';
import assert from 'node:assert/strict';
import {LIST_KINDS, LIST_INFO, PRIORITY_SESSIONS} from '../src/features/priority/lists.js';
import {priorityMarkup} from '../src/features/priority/view.js';
import {parseStaticView, staticMatches} from '../src/core/static_page.js';
import {atTime} from '../scripts/build_agent.mjs';
import {sessionLabel} from '../src/features/home/rows.js';
import {parseLocation, buildUrl} from '../src/prefs.js';
import {state} from '../src/core/state.js';

const BILL_ID = /^(HB|SB|HJR|SJR|HCR|SCR|HR|SR)[1-9]\d{0,4}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

function withBills(bills, draw) {
  const saved = state.bills;
  state.bills = bills;
  try { return draw(); } finally { state.bills = saved; }
}

test('every list has its kind, and every announced list cites an official page', () => {
  assert.equal(PRIORITY_SESSIONS[0].session, '90R');
  for (const kind of LIST_KINDS) assert.ok(LIST_INFO[kind]?.name && LIST_INFO[kind].about && LIST_INFO[kind].timing, kind);
  for (const s of PRIORITY_SESSIONS) {
    assert.match(s.session, /^\d{2}R$/);
    assert.match(s.opens, DAY);
    assert.deepEqual(Object.keys(s.lists).sort(), [...LIST_KINDS].sort(), s.session);
    for (const [kind, list] of Object.entries(s.lists)) {
      if (list === null) continue;  // No official source for this list in this session.
      const where = `${s.session} ${kind}`;
      assert.ok(Array.isArray(list.items) && Array.isArray(list.sources), where);
      if (!list.announced) { assert.equal(list.items.length, 0, where); continue; }
      assert.match(list.announced, DAY, where);
      assert.ok(list.items.length && list.sources.length, where);
      for (const src of list.sources) {
        assert.match(src.date, DAY, where);
        assert.ok(src.title, where);
        assert.match(new URL(src.url).hostname, /\.texas\.gov$/, `${where}: sources are official state pages`);
      }
      for (const item of list.items) {
        assert.ok(item.label, where);
        if ('bill' in item) assert.match(item.bill, BILL_ID, where);
      }
      assert.equal(new Set(list.items.filter(i => i.bill).map(i => i.bill)).size, list.items.filter(i => i.bill).length, `${where}: no bill twice`);
    }
  }
});

test('before the lists are announced, the page says so for each of them', () => {
  const html = withBills([], () => atTime('2027-01-11T18:00:00Z', priorityMarkup));
  const current = PRIORITY_SESSIONS[0];
  if (LIST_KINDS.some(k => current.lists[k]?.announced)) return;  // Once one is announced this state is gone.
  assert.match(html, /data-priority-state="not-announced"/);
  assert.match(html, /have not been announced yet/);
  assert.match(html, /opens on Jan 12, 2027/);
  for (const kind of LIST_KINDS) assert.match(html, new RegExp(`data-list="${kind}" data-announced="false"`));
  assert.match(html, /SB 1 is not filed yet/);
  assert.match(withBills([], () => atTime('2027-01-12T18:00:00Z', priorityMarkup)), /opened on Jan 12, 2027/);
});

test('the heading line follows the session dates', () => {
  assert.deepEqual(['2027-01-11', '2027-01-12', '2027-05-31', '2027-06-01'].map(sessionLabel),
    ['PREFILING OPEN', 'IN SESSION', 'IN SESSION', 'SESSION ENDED']);
});

test('the last session is cited, and its bills link to their official history', () => {
  const html = withBills([], priorityMarkup);
  assert.match(html, /89th Legislature · 2025/);
  assert.match(html, /href="https:\/\/capitol\.texas\.gov\/BillLookup\/History\.aspx\?LegSess=89R&amp;Bill=SB1"/);
  assert.match(html, /href="https:\/\/www\.ltgov\.texas\.gov\/2025\/03\/13\//);
  assert.match(html, /href="https:\/\/gov\.texas\.gov\/news\/post\/governor-abbott-delivers-2025-state-of-the-state-address"/);
  assert.doesNotMatch(html, /href="\/bill\/SB1"/);  // A past session's SB 1 is not this session's SB 1.
});

test('a filed bill of this session links to its page', () => {
  const html = withBills([{id: 'SB1'}, {id: 'HB1'}], priorityMarkup);
  assert.match(html, /<a class="text-link" href="\/bill\/SB1">SB 1<\/a> is filed/);
  assert.match(html, /<a class="text-link" href="\/bill\/HB1">HB 1<\/a> is filed/);
});

test('once one list is out, it is dated and cited, and the others say they are not announced', () => {
  const lists = PRIORITY_SESSIONS[0].lists;
  const saved = {...lists};
  const empty = {announced: null, sources: [], items: []};
  Object.assign(lists, {speaker: empty, governor: empty, ltgov: {announced: '2027-01-29',
    sources: [{title: 'Sample', date: '2027-01-29', url: 'https://www.ltgov.texas.gov/x'}],
    items: [{bill: 'SB1', label: 'One'}, {bill: 'SB2', label: 'Two'}, {label: 'Three'}]}});
  try {
    const html = withBills([{id: 'SB1'}], priorityMarkup);
    assert.doesNotMatch(html, /data-priority-state="not-announced"/);
    assert.match(html, /Announced Jan 29, 2027/);
    assert.equal(html.match(/Not yet announced/g).length, 2);
    assert.match(html, /href="\/bill\/SB1">SB 1<\/a><\/strong><span>One<\/span>/);
    assert.match(html, /<strong>SB 2<\/strong><span>Two <small>\(not filed yet\)<\/small>/);
    assert.match(html, /<li>Three<\/li>/);
    assert.match(html, /href="https:\/\/www\.ltgov\.texas\.gov\/x"/);
  } finally { Object.assign(lists, saved); }
});

test('the page has its own address and static copy', () => {
  assert.equal(buildUrl('priority', {}), '/priority-bills');
  assert.equal(parseLocation('/priority-bills', '').view, 'priority');
  assert.equal(parseLocation('/priority-bills/', '').view, 'priority');
  const sv = parseStaticView('page:priority');
  assert.deepEqual(sv, {kind: 'page', key: 'priority'});
  assert.ok(staticMatches(sv, parseLocation('/priority-bills', '')));
});
