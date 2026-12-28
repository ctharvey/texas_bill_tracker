import test from 'node:test';
import assert from 'node:assert/strict';
import {state} from '../src/core/state.js';
import {chicagoDate} from '../src/taxonomy.js';
import {dateText} from '../src/core/format.js';
import {billRow} from '../src/features/bills/row.js';
import {hearingsMarkup, calendarsMarkup} from '../src/features/hearings/view.js';
import {todayMarkup} from '../src/features/today/view.js';

const FORMAT = 'texas-bill-today-v1';
const TODAY = chicagoDate(new Date());
const shift = n => {
  const d = new Date(`${TODAY}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
};
const NEXT = shift(1), PAST = shift(-1);
const HOSTILE = '<img src=x onerror=alert(1)>';
const NOTICE = 'https://capitol.texas.gov/notice/1.pdf';
const CAL_URL = 'https://capitol.texas.gov/cal/house/20261113';

const todayRow = row => billRow(row.bill, {by: 'true'});
const bill = (id, extra = {}) => ({id, number: id.replace(/^([A-Z]+)/, '$1 '), title: `Title of ${id}`, caption: '', author: '',
  chamber: 'House', topics: [], agencies: [], last_action: 'Filed', last_action_date: '2020-01-01', actions: [], ...extra});
const meet = (id, time = '', extra = {}) => ({id, code: `M${id}`, time, time_note: '', room: 'E1.030', notice_url: NOTICE, ...extra});
const listed = (id, kind = 'hearing') => ({id, kind, posted: '2026-11-10'});
const group = (extra = {}) => ({chamber: 'House', date: TODAY, committee: 'Public Education',
  meetings: [meet('m1', '8:00 AM')], bills: [listed('HB1')], ...extra});
const schedule = (hearings = [], extra = {}) => ({format: FORMAT, hearings, placements: [], ...extra});

function setup(sched, bills = [], patch = {}) {
  Object.assign(state, {schedule: sched, bills, todayTopic: '', todayLimit: 100, todayAllTopics: false, lunaPending: false, ...patch});
}

test('with no schedule the Today page is unchanged and both sections are empty', () => {
  const bills = [bill('HB1', {last_action_date: TODAY})];
  setup(null, bills);
  const html = todayMarkup({todayRow});
  assert.equal(hearingsMarkup(TODAY), '');
  assert.equal(calendarsMarkup(TODAY), '');
  assert.ok(!html.includes('today-hearings'));
  assert.ok(!html.includes('today-calendars'));
  setup(undefined, bills);
  assert.equal(todayMarkup({todayRow}), html);
  setup(schedule(), bills);  // an empty schedule has nothing to show either
  assert.equal(hearingsMarkup(TODAY), '');
  assert.equal(calendarsMarkup(TODAY), '');
  assert.equal(todayMarkup({todayRow}), html);
});

test('one meeting: heading line, room, note and a named notice link', () => {
  const meetings = [meet('m9', '8:00 AM', {room: 'E1.030', time_note: 'or upon adjournment'})];
  setup(schedule([group({meetings, bills: [listed('HB1'), listed('HB2', 'meeting')]})]), [bill('HB1'), bill('HB2')]);
  const html = hearingsMarkup(TODAY);
  assert.match(html, /^<section class="today-hearings" aria-labelledby="today-hearings-heading"><h2 id="today-hearings-heading">Hearings and committee meetings<\/h2>/);
  assert.ok(html.includes(`<h3>Today, ${dateText(TODAY)}</h3>`));
  assert.ok(html.includes('<h4><span class="hearing-time">8:00 AM</span> House Public Education</h4>'));
  assert.ok(html.includes(`<li>E1.030 \u00b7 or upon adjournment \u00b7 <a class="text-link" href="${NOTICE}" target="_blank" rel="noopener noreferrer" aria-label="Notice for House Public Education, ${dateText(TODAY)}, 8:00 AM">Notice</a></li>`));
  assert.ok(html.includes('<span class="row-action">Public hearing</span>'));
  assert.ok(html.includes('<span class="row-action">Formal meeting</span>'));
  assert.ok(html.includes('data-bill-id="HB2"'));
  assert.ok(!html.includes('<details'));
});

test('two meetings: each line starts with its own time and the heading lists both', () => {
  const meetings = [meet('m1', '8:00 AM'), meet('m2', '1:30 PM', {room: 'E1.036', time_note: 'or upon recess', notice_url: 'https://capitol.texas.gov/notice/2.pdf'})];
  setup(schedule([group({meetings})]), [bill('HB1')]);
  const html = hearingsMarkup(TODAY);
  assert.ok(html.includes('<span class="hearing-time">8:00 AM and 1:30 PM</span>'));
  assert.ok(html.includes(`<li>8:00 AM \u00b7 E1.030 \u00b7 <a class="text-link" href="${NOTICE}"`));
  assert.ok(html.includes('<li>1:30 PM \u00b7 E1.036 \u00b7 or upon recess \u00b7 <a class="text-link" href="https://capitol.texas.gov/notice/2.pdf"'));
  assert.ok(html.includes(`aria-label="Notice for House Public Education, ${dateText(TODAY)}, 1:30 PM"`));
});

test('a group with no meeting says the time and room are not posted yet', () => {
  setup(schedule([group({meetings: []})]), [bill('HB1')]);
  const html = hearingsMarkup(TODAY);
  assert.ok(html.includes('<p class="hearing-empty">Time and room not posted yet.</p>'));
  assert.ok(html.includes('data-bill-id="HB1"'));
  assert.ok(!html.includes('hearing-time'));
  assert.ok(!html.includes('Notice'));
});

test('a group with meetings but no bills says no bills are recorded yet', () => {
  setup(schedule([group({bills: []})]), []);
  const html = hearingsMarkup(TODAY);
  assert.ok(html.includes('<p class="hearing-empty">No bills are recorded for this meeting yet.</p>'));
  assert.ok(!html.includes('bill-row'));
});

test('bills missing from the snapshot are skipped, and all missing reads like no bills', () => {
  setup(schedule([group({bills: [listed('HB1'), listed('HB99', 'meeting')]})]), [bill('HB1')]);
  let html = hearingsMarkup(TODAY);
  assert.ok(html.includes('data-bill-id="HB1"'));
  assert.ok(!html.includes('HB99'));
  assert.ok(!html.includes('No bills are recorded'));
  setup(schedule([group({bills: [listed('HB99')]})]), [bill('HB1')]);
  html = hearingsMarkup(TODAY);
  assert.ok(html.includes('No bills are recorded for this meeting yet.'));
  assert.ok(!html.includes('bill-row'));
});

test('six bills show five and fold the rest behind a details summary', () => {
  const ids = ['HB1', 'HB2', 'HB3', 'HB4', 'HB5', 'HB6'];
  setup(schedule([group({bills: ids.map(id => listed(id))})]), ids.map(id => bill(id)));
  const html = hearingsMarkup(TODAY);
  const [shown, folded] = html.split('<details class="hearings-more">');
  assert.equal((shown.match(/class="bill-row"/g) || []).length, 5);
  assert.ok(folded.includes('<summary>1 more bill</summary>'));
  assert.equal((folded.match(/class="bill-row"/g) || []).length, 1);
  assert.ok(folded.includes('data-bill-id="HB6"'));
});

test('a group with no committee shows only the chamber', () => {
  setup(schedule([group({committee: ''})]), [bill('HB1')]);
  const html = hearingsMarkup(TODAY);
  assert.ok(html.includes('<span class="hearing-time">8:00 AM</span> House</h4>'));
  assert.ok(!html.includes('House <'));
  assert.ok(html.includes(`aria-label="Notice for House, ${dateText(TODAY)}, 8:00 AM"`));
});

test('day headings come in date order with Today first', () => {
  const later = group({date: NEXT, committee: 'Ways and Means', meetings: [meet('m2', '10:00 AM')]});
  setup(schedule([later, group({})]), [bill('HB1')]);
  const html = hearingsMarkup(TODAY);
  const todayAt = html.indexOf(`<h3>Today, ${dateText(TODAY)}</h3>`);
  const nextAt = html.indexOf(`<h3>${dateText(NEXT)}</h3>`);
  assert.ok(todayAt > -1);
  assert.ok(nextAt > todayAt);
  assert.ok(!html.includes(`Today, ${dateText(NEXT)}`));
});

test('groups dated before today are not shown', () => {
  setup(schedule([group({date: PAST, committee: 'Past Committee'})]), [bill('HB1')]);
  assert.equal(hearingsMarkup(TODAY), '');
  assert.equal(calendarsMarkup(TODAY), '');
  setup(schedule([group({date: PAST, committee: 'Past Committee'}), group({})]), [bill('HB1')]);
  const html = hearingsMarkup(TODAY);
  assert.ok(!html.includes('Past Committee'));
  assert.ok(html.includes('Public Education'));
});

test('stale meetings give one line at the top, alone when there are no groups', () => {
  const stamp = '2026-11-08T03:00:00Z';
  const line = `<p class="today-stale">Times and rooms were last updated before ${dateText(chicagoDate(stamp))}; the official feed is not answering.</p>`;
  setup(schedule([group({})], {sources: {meetings_house: {stale_since: stamp}}}), [bill('HB1')]);
  let html = hearingsMarkup(TODAY);
  assert.ok(html.includes(line));
  assert.ok(html.indexOf(line) < html.indexOf(`<h3>Today, ${dateText(TODAY)}</h3>`));
  assert.equal(calendarsMarkup(TODAY), '');  // a stale meeting feed says nothing about calendars
  setup(schedule([], {sources: {meetings_house: {stale_since: stamp}}}), []);
  html = hearingsMarkup(TODAY);
  assert.ok(html.includes(line));
  assert.ok(!html.includes('hearings-day'));
  assert.equal(calendarsMarkup(TODAY), '');
});

test('floor calendars show the official links, the placements and their own stale line', () => {
  const staleStamp = '2026-11-10T12:00:00Z';
  const sched = schedule([], {
    feeds: {calendars: [{chamber: 'House', name: 'House Local', date: NEXT, url: CAL_URL}, {chamber: 'House', name: 'House Plain', date: NEXT, url: ''}]},
    placements: [{bill: 'HB1', chamber: 'House', date: NEXT, calendar: 'House Local'}],
    sources: {calendars_senate: {stale_since: staleStamp}},
  });
  setup(sched, [bill('HB1')]);
  const html = calendarsMarkup(TODAY);
  assert.match(html, /^<section class="today-calendars" aria-labelledby="today-calendars-heading"><h2 id="today-calendars-heading">Floor calendars<\/h2>/);
  assert.ok(html.includes(`<p class="today-stale">Floor calendars were last updated before ${dateText(chicagoDate(staleStamp))}; the official feed is not answering.</p>`));
  assert.ok(html.includes(`<h3>${dateText(NEXT)}</h3>`));
  assert.ok(html.includes('<h4>House</h4>'));
  assert.ok(html.includes(`<a class="text-link" href="${CAL_URL}" target="_blank" rel="noopener noreferrer">House Local</a>`));
  assert.ok(html.includes('House Plain'));
  assert.ok(!html.includes('House Plain</a>'));
  assert.ok(html.includes('<span class="row-action">On the House Local</span>'));
  assert.ok(html.includes('data-bill-id="HB1"'));
  assert.equal(hearingsMarkup(TODAY), '');
  setup(schedule([], {sources: {calendars_house: {stale_since: staleStamp}}}), []);
  const only = calendarsMarkup(TODAY);
  assert.ok(only.includes('Floor calendars were last updated before'));
  assert.ok(!only.includes('calendars-day'));
});

test('both sections show on a quiet day and while a topic chip is selected', () => {
  const sched = schedule([group({})], {
    feeds: {calendars: [{chamber: 'House', name: 'House Local', date: NEXT, url: CAL_URL}]},
    placements: [{bill: 'HB1', chamber: 'House', date: NEXT, calendar: 'House Local'}],
  });
  setup(sched, [bill('HB1')]);  // last action long past: nothing recorded today
  let html = todayMarkup({todayRow});
  assert.ok(html.includes('No recorded activity today'));
  assert.ok(html.includes('class="today-hearings"'));
  assert.ok(html.includes('class="today-calendars"'));
  setup(sched, [bill('HB1', {topics: ['Education'], last_action_date: TODAY})], {todayTopic: 'Education'});
  html = todayMarkup({todayRow});
  assert.ok(html.includes('class="topic-chip selected" data-today-topic="Education"'));
  assert.ok(html.includes('class="today-hearings"'));
  assert.ok(html.includes('class="today-calendars"'));
});

test('hostile file text is escaped and unsafe notices and calendar links are left out', () => {
  const hostileGroup = group({committee: HOSTILE, meetings: [
    meet('m1', '8:00 AM', {room: HOSTILE, time_note: HOSTILE, notice_url: 'javascript:alert(1)'}),
    meet('m2', '9:00 AM', {notice_url: 'https://evil.example/notice.pdf'}),
  ]});
  const sched = schedule([hostileGroup], {
    feeds: {calendars: [{chamber: 'House', name: HOSTILE, date: TODAY, url: 'https://evil.example/cal.pdf'}]},
  });
  setup(sched, [bill('HB1')]);
  const html = hearingsMarkup(TODAY);
  assert.ok(!html.includes('<img'));
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.ok(!html.includes('javascript:'));
  assert.ok(!html.includes('evil.example'));
  assert.ok(!html.includes('>Notice</a>'));
  assert.ok(!html.includes('aria-label="Notice for'));
  assert.ok(!html.includes('Time and room not posted yet.'));
  const cal = calendarsMarkup(TODAY);
  assert.ok(!cal.includes('<img'));
  assert.ok(cal.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.ok(!cal.includes('evil.example'));
  assert.ok(!cal.includes('<a class="text-link"'));
});

test('the first day is open and later days fold under their heading with a count', () => {
  setup(schedule([group(), group({date: NEXT, committee: 'Beta'}), group({date: NEXT, committee: 'Gamma'})]), [bill('HB1')]);
  const html = hearingsMarkup(TODAY);
  assert.ok(html.includes(`<div class="hearings-day"><h3>Today, ${dateText(TODAY)}</h3>`));
  assert.ok(html.includes(`<details class="hearings-day day-more"><summary><h3>${dateText(NEXT)}</h3> <span>2 committees</span></summary>`));
  assert.equal(html.match(/<details/g).length, 1);
});

test('hearings come before the heading of the day whose bills are listed', () => {
  setup(schedule([group()]), [bill('HB1', {last_action_date: TODAY})]);
  const html = todayMarkup({todayRow}), hearings = html.indexOf('class="today-hearings"'), head = html.indexOf('class="section-head"');
  assert.ok(hearings >= 0 && head > hearings);
});
