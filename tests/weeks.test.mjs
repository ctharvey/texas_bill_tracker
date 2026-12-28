// Weekly pages (#65): addresses, and the page and list the app draws from live/weeks/.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {isWeek, weekPath, weekLabel, WEEK_MATCH} from '../src/core/weeks.js';
import {parseLocation, buildUrl} from '../src/prefs.js';
import {routeForView} from '../src/core/routes.js';
import {state} from '../src/core/state.js';
import {weekMarkup, weekListMarkup, weekTitle, validWeek} from '../src/features/week/view.js';

const tick = async () => { for (let i = 0; i < 8; i++) await new Promise(r => setTimeout(r, 0)); };

test('a week is named by its Monday, the same as the data run names it', () => {
  for (const [week, label] of JSON.parse(readFileSync(new URL('./fixtures/weeks.json', import.meta.url), 'utf8')).labels) {
    assert.ok(isWeek(week), week);
    assert.equal(weekLabel(week), label);
    assert.ok(new RegExp(WEEK_MATCH).test(weekPath(week)));
  }
  for (const bad of ['2027-01-12', '2027-02-30', '2027-1-4', '1999-01-04', 'x', '', null]) assert.equal(isWeek(bad), false, String(bad));
  assert.equal(routeForView('week').match, WEEK_MATCH);
});

test('a week address round-trips; a date that is no Monday is the not-found week view', () => {
  const p = parseLocation('/week/2027-01-11', '');
  assert.equal(p.view, 'week');
  assert.equal(p.week, '2027-01-11');
  assert.equal(buildUrl('week', {}, {week: '2027-01-11'}), '/week/2027-01-11');
  const none = parseLocation('/week/2027-01-12', '');
  assert.equal(none.view, 'week');
  assert.equal(none.week, null);
});

test('the page groups the week by topic; the list links every week; missing and failed files are told apart', async () => {
  const saved = {view: state.view, bills: state.bills, weekKey: state.weekKey};
  const week = {format: 'texas-bill-week-v1', week: '2027-01-11', end: '2027-01-17', open: false, previous: '2027-01-04', next: null,
    filed_count: 1, moved_count: 1, filed: [['Other', ['HB2']]], moved: [['Water', [['HB1', 'Referred to Natural Resources', '2027-01-13']]]]};
  const files = {'2027-01-11': week, index: {format: 'texas-bill-weeks-v1', weeks: [['2027-01-11', '2027-01-17', 1, 1], ['bad', '', 1, 1]]}};
  const real = globalThis.fetch, warn = console.warn;
  console.warn = () => {};
  globalThis.fetch = async url => {
    const name = /live\/weeks\/(.+)\.json$/.exec(String(url))[1];
    if (name === '2027-01-25') return {ok: false, status: 500};
    return files[name] ? {ok: true, status: 200, json: async () => files[name]} : {ok: false, status: 404};
  };
  try {
    state.view = 'home';  // No redraws.
    const bill = (id, title) => ({id, number: id.replace('HB', 'HB '), title, caption: title, topics: [], agencies: [], actions: ['Filed'], last_action: 'Filed'});
    state.bills = [bill('HB1', 'Relating to water.'), bill('HB2', 'Relating to roads.')];
    state.weekKey = '2027-01-11';
    assert.equal(weekTitle(), 'Texas bills, Jan 11 to 17, 2027');
    assert.match(weekMarkup(), /Loading the week/);
    await tick();
    const html = weekMarkup();
    assert.match(html, /1 bill was filed and 1 moved forward this week/);
    assert.match(html, /<h3>Moved forward <span class="near-count">1<\/span><\/h3><h4>Water/);
    assert.match(html, /Relating to water\./);
    assert.match(html, /Referred to Natural Resources, Jan 13/);
    assert.match(html, /<h3>Filed[\s\S]*Relating to roads\./);
    assert.match(html, /href="\/week\/2027-01-04">← The week before/);
    assert.doesNotMatch(html, /The week after/);

    assert.equal(weekListMarkup(), '', 'nothing until the list is here');
    await tick();
    const list = weekListMarkup();
    assert.match(list, /href="\/week\/2027-01-11">Jan 11 to 17, 2027<\/a><small>1 bill filed · 1 moved forward/);
    assert.equal((list.match(/<li/g) || []).length, 1, 'a row that names no week is left out');

    state.weekKey = '2027-01-18'; weekMarkup(); await tick();
    assert.match(weekMarkup(), /data-not-found/);
    state.weekKey = '2027-01-25'; weekMarkup(); await tick();
    assert.doesNotMatch(weekMarkup(), /data-not-found/, 'a failed load is not a missing week');
    state.weekKey = null;
    assert.match(weekMarkup(), /data-not-found/);
    assert.equal(validWeek({...week, moved: [['Water', ['HB1']]]}), false);
  } finally {
    globalThis.fetch = real; console.warn = warn;
    Object.assign(state, saved);
  }
});
