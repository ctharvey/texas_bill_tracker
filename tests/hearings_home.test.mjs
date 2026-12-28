import test from 'node:test';
import assert from 'node:assert/strict';
import {state} from '../src/core/state.js';
import {visitKey} from '../src/core/storage.js';
import {chicagoDate} from '../src/taxonomy.js';
import {buildUrl} from '../src/prefs.js';
import {atTime} from '../scripts/build_agent.mjs';

const FORMAT = 'texas-bill-today-v1';
const NOW = '2026-11-12T18:00:00Z';
const TODAY = chicagoDate(NOW);
assert.equal(TODAY, '2026-11-12');

const bill = (id, day = '', extra = {}) => ({
  id, number: id.replace(/^([A-Z]+)/, '$1 '), title: `Relating to ${id}.`, subjects: [], author: 'Smith',
  chamber: id.startsWith('H') ? 'House' : 'Senate',
  actions: day ? ['Filed'] : [], action_dates: day ? [day] : [], last_action: 'Filed', last_action_date: day,
  ...extra,
});

const meet = (id, time = '', extra = {}) => ({id, code: `M${id}`, time, time_note: '', room: 'E1.030', notice_url: '', ...extra});
const hbill = (id, kind = 'hearing', posted = '2026-11-10') => ({id, kind, posted});
const group = ({chamber = 'House', date, committee = '', meetings = [], bills = []}) => ({chamber, date, committee, meetings, bills});
const schedule = hearings => ({format: FORMAT, hearings, placements: []});

const DEFAULTS = {
  bills: [], watch: new Set(), follow: [], roster: null, searches: [], schedule: null,
  lunaUpdates: null, lunaPending: false, todayTopic: '', sharedMode: null, sharedList: null, sharedSyncKey: null,
};
const STATE_KEYS = Object.keys(DEFAULTS);

function withState(patch, draw) {
  const saved = Object.fromEntries(STATE_KEYS.map(k => [k, state[k]]));
  for (const [k, v] of Object.entries(patch)) state[k] = v;
  try { return draw(); } finally {
    for (const k of STATE_KEYS) {
      if (saved[k] === undefined) delete state[k];
      else state[k] = saved[k];
    }
  }
}

function withVisit(value, draw) {
  const real = globalThis.localStorage, store = new Map();
  if (value !== null) store.set(visitKey, JSON.stringify(value));
  globalThis.localStorage = {
    getItem: k => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: k => store.delete(k),
  };
  try { return draw(); } finally {
    if (real === undefined) delete globalThis.localStorage;
    else globalThis.localStorage = real;
  }
}

let modules = 0;
async function freshMarkup() {
  modules += 1;
  const {homeMarkup} = await import(`../src/features/home/view.js?case=${modules}`);
  return homeMarkup;
}

async function render(patch, {visit = null, now = NOW} = {}) {
  const homeMarkup = await freshMarkup();
  return withState({...DEFAULTS, ...patch}, () => withVisit(visit, () => atTime(now, () => homeMarkup())));
}

function cardHtml(html, order) {
  const found = html.match(new RegExp(`<section class="home-card home-o${order}">[\\s\\S]*?<\\/section>`));
  assert.ok(found, `home-o${order} card`);
  return found[0];
}
const cardIds = card => [...card.matchAll(/data-bill-id="([^"]+)"/g)].map(m => m[1]);
const cardNotes = card => [...card.matchAll(/<span class="compact-note">([^<]*)<\/span>/g)].map(m => m[1]);

test('no schedule: null and undefined draw the same markup, with the old hearings card and tile intact', async () => {
  const bills = [bill('HB1', TODAY, {hearing: 'scheduled'}), bill('HB2', TODAY)];
  const undefinedSchedule = await render({bills, schedule: undefined});
  const nullSchedule = await render({bills, schedule: null});
  assert.equal(undefinedSchedule, nullSchedule);
  const hearings = cardHtml(nullSchedule, 4);
  assert.match(hearings, /<h2>Upcoming hearings <span>1<\/span><\/h2>/);
  assert.deepEqual(cardIds(hearings), ['HB1']);
  assert.ok(!hearings.includes('No hearings are scheduled yet'));
  const href = buildUrl('all', {outlook: 'Scheduled'});
  assert.ok(nullSchedule.includes(`<a class="stat-tile" href="${href}"><strong>1</strong><span>hearing scheduled</span></a>`));

  const empty = await render({bills: [], schedule: null});
  assert.ok(cardHtml(empty, 4).includes('No hearings are scheduled yet. Committees post them once the session is under way.'));
  assert.ok(empty.includes('<div class="stat-tile"><strong>0</strong><span>hearings scheduled</span></div>'));
});

test('the upcoming hearings card words one meeting, two meetings, no meeting, no committee and a meeting kind', async () => {
  const bills = ['HB1', 'HB2', 'HB3', 'HB4', 'HB5'].map(id => bill(id));
  const s = schedule([
    group({date: '2027-03-11', committee: 'Public Education', meetings: [meet(1, '8:00 AM')], bills: [hbill('HB1')]}),
    group({date: '2026-11-20', committee: 'Ways and Means', meetings: [meet(2, '8:00 AM'), meet(3, '1:30 PM')], bills: [hbill('HB2')]}),
    group({date: '2026-11-21', committee: 'Appropriations', meetings: [], bills: [hbill('HB3')]}),
    group({date: '2026-11-22', committee: '', meetings: [meet(4, '9:00 AM')], bills: [hbill('HB4')]}),
    group({date: '2026-12-01', committee: 'Public Health', meetings: [meet(5, '10:00 AM')], bills: [hbill('HB5', 'meeting')]}),
  ]);
  const html = await render({bills, schedule: s});
  const card = cardHtml(html, 4);
  assert.deepEqual(cardNotes(card), [
    'Hearing Nov 20, House Ways and Means',
    'Hearing Nov 21, House Appropriations',
    'Hearing Nov 22, 9:00 AM, House',
    'Meeting Dec 1, 10:00 AM, House Public Health',
    'Hearing Mar 11, 8:00 AM, House Public Education',
  ]);
  assert.match(card, /<h2>Upcoming hearings <span>5<\/span><\/h2>/);
  assert.match(card, /href="\/today" data-view="today">Hearings by day/);
});

test('your bills come before the rest, each part by date and file order', async () => {
  const bills = ['HB1', 'HB2', 'HB3', 'HB4'].map(id => bill(id));
  const s = schedule([
    group({date: '2026-11-20', committee: 'A', meetings: [meet(1, '8:00 AM')], bills: [hbill('HB1'), hbill('HB2')]}),
    group({date: '2026-11-12', committee: 'B', meetings: [meet(2, '8:00 AM')], bills: [hbill('HB4'), hbill('HB3')]}),
  ]);
  const html = await render({bills, watch: new Set(['HB3']), schedule: s});
  assert.deepEqual(cardIds(cardHtml(html, 4)), ['HB3', 'HB4', 'HB1', 'HB2']);
});

test('the upcoming count is distinct bills; five rows show and the tile links to Today', async () => {
  const bills = ['HB1', 'HB2', 'HB3', 'HB4', 'HB5', 'HB6', 'HB7'].map(id => bill(id));
  const s = schedule([
    group({date: '2026-11-20', committee: 'A', meetings: [meet(1, '8:00 AM')], bills: [hbill('HB1'), hbill('HB2'), hbill('HB3')]}),
    group({date: '2026-11-21', committee: 'B', meetings: [meet(2, '8:00 AM')], bills: [hbill('HB4'), hbill('HB5'), hbill('HB6')]}),
    group({date: '2026-11-22', committee: 'C', meetings: [meet(3, '8:00 AM')], bills: [hbill('HB7'), hbill('HB1')]}),
  ]);
  const html = await render({bills, schedule: s});
  const card = cardHtml(html, 4);
  assert.match(card, /<h2>Upcoming hearings <span>7<\/span><\/h2>/);
  assert.deepEqual(cardIds(card), ['HB1', 'HB2', 'HB3', 'HB4', 'HB5']);
  assert.match(card, /href="\/today" data-view="today">Hearings by day/);
  assert.ok(html.includes('<a class="stat-tile" href="/today" data-view="today"><strong>7</strong><span>hearings scheduled</span></a>'));
});

test('a bill in two groups is listed once at its earliest group', async () => {
  const bills = [bill('HB1')];
  const s = schedule([
    group({date: '2026-11-20', committee: 'Later Committee', meetings: [meet(1, '9:00 AM')], bills: [hbill('HB1', 'hearing', '2026-11-10')]}),
    group({date: '2026-11-12', committee: 'Earlier Committee', meetings: [meet(2, '8:00 AM')], bills: [hbill('HB1', 'meeting', '2026-11-11')]}),
  ]);
  const html = await render({bills, schedule: s});
  const card = cardHtml(html, 4);
  assert.deepEqual(cardIds(card), ['HB1']);
  assert.deepEqual(cardNotes(card), ['Meeting Nov 12, 8:00 AM, House Earlier Committee']);
  assert.match(card, /<h2>Upcoming hearings <span>1<\/span><\/h2>/);
});

test('a starred bill newly scheduled is shown in Your bills with Hearing set for on a first visit', async () => {
  const bills = [bill('HB1')];
  const s = schedule([
    group({date: '2026-11-20', committee: 'Public Education', meetings: [meet(1, '8:00 AM')], bills: [hbill('HB1', 'hearing', '2026-11-10')]}),
  ]);
  const html = await render({bills, watch: new Set(['HB1']), schedule: s}, {visit: null});
  const yours = cardHtml(html, 1);
  assert.match(yours, /<h2>Latest on your bills <span>1<\/span><\/h2>/);
  assert.deepEqual(cardIds(yours), ['HB1']);
  assert.deepEqual(cardNotes(yours), ['Hearing set for Nov 20, 8:00 AM, House Public Education']);
  assert.ok(html.includes('<a class="stat-tile" href="/today" data-view="today"><strong>1</strong><span>hearing scheduled</span></a>'));
});

test('a starred bill posted before the last visit is not shown as newly scheduled', async () => {
  const bills = [bill('HB1', '2026-10-01')];
  const s = schedule([
    group({date: '2026-11-20', committee: 'Public Education', meetings: [meet(1, '8:00 AM')], bills: [hbill('HB1', 'hearing', '2026-11-05')]}),
  ]);
  const html = await render({bills, watch: new Set(['HB1']), schedule: s}, {visit: {day: '2026-11-10', prev: null}});
  const yours = cardHtml(html, 1);
  assert.match(yours, /<h2>Since your last visit, Nov 10<\/h2>/);
  assert.deepEqual(cardIds(yours), []);
  assert.ok(yours.includes('No new actions on your 1 bill since Nov 10, 2026.'));
  assert.ok(!yours.includes('Hearing set for'));
});

test('a starred bill with a new hearing and a recent action appears once, with the hearing note and later sort day', async () => {
  const bills = [bill('HB1', '2026-11-12'), bill('HB2', '2026-11-11'), bill('HB3', '2026-11-11')];
  const s = schedule([
    group({date: '2026-11-20', committee: 'Public Education', meetings: [meet(1, '8:00 AM')], bills: [hbill('HB1', 'hearing', '2026-11-11')]}),
    group({date: '2026-11-21', committee: 'Ways and Means', meetings: [meet(2, '9:00 AM')], bills: [hbill('HB2', 'hearing', '2026-11-11')]}),
  ]);
  const html = await render({bills, watch: new Set(['HB1', 'HB2', 'HB3']), schedule: s}, {visit: {day: '2026-11-10', prev: null}});
  const yours = cardHtml(html, 1);
  assert.match(yours, /<h2>Since your last visit, Nov 10 <span>3<\/span><\/h2>/);
  assert.deepEqual(cardIds(yours), ['HB1', 'HB2', 'HB3']);
  assert.deepEqual(cardNotes(yours), [
    'Hearing set for Nov 20, 8:00 AM, House Public Education',
    'Hearing set for Nov 21, 9:00 AM, House Ways and Means',
    'Filed \u00b7 Nov 11',
  ]);
  assert.ok(!yours.includes('Filed \u00b7 Nov 12'));
});

test('a hostile committee name is escaped once in both cards', async () => {
  const hostile = '<img src=x onerror=alert(1)>';
  const bills = [bill('HB1')];
  const s = schedule([
    group({date: '2026-11-20', committee: hostile, meetings: [meet(1, '8:00 AM')], bills: [hbill('HB1')]}),
  ]);
  const html = await render({bills, watch: new Set(['HB1']), schedule: s}, {visit: null});
  assert.ok(!html.includes('<img'));
  assert.ok(!html.includes('&amp;lt;img'));
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.deepEqual(cardNotes(cardHtml(html, 4)), ['Hearing Nov 20, 8:00 AM, House &lt;img src=x onerror=alert(1)&gt;']);
  assert.deepEqual(cardNotes(cardHtml(html, 1)), ['Hearing set for Nov 20, 8:00 AM, House &lt;img src=x onerror=alert(1)&gt;']);
});

test('a schedule with only past hearings shows the no-hearings text', async () => {
  const bills = [bill('HB1')];
  const s = schedule([
    group({date: '2026-11-11', committee: 'Public Education', meetings: [meet(1, '8:00 AM')], bills: [hbill('HB1')]}),
  ]);
  const html = await render({bills, schedule: s});
  const card = cardHtml(html, 4);
  assert.ok(card.includes('No hearings are scheduled yet. Committees post them once the session is under way.'));
  assert.deepEqual(cardIds(card), []);
  assert.match(card, /<h2>Upcoming hearings<\/h2>/);
  assert.ok(html.includes('<div class="stat-tile"><strong>0</strong><span>hearings scheduled</span></div>'));
});
