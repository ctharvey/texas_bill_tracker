import test from 'node:test';
import assert from 'node:assert/strict';
import {state} from '../src/core/state.js';
import {chicagoDate} from '../src/taxonomy.js';
import {dateText} from '../src/core/format.js';
import {billRow} from '../src/features/bills/row.js';
import {recentHearings, watchLinks} from '../src/features/hearings/model.js';
import {hearingsMarkup, calendarsMarkup, recentMarkup} from '../src/features/hearings/view.js';
import {todayMarkup} from '../src/features/today/view.js';

const FORMAT = 'texas-bill-today-v1';
const TODAY = chicagoDate(new Date());
const shift = n => {
  const d = new Date(`${TODAY}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
};
const SOON = shift(1), PAST = shift(-1), OLDER = shift(-2);
const HOSTILE = '<img src=x onerror=alert(1)>';
const PLAYER = 'https://senate.texas.gov/videoplayer.php?vid=';

const todayRow = row => billRow(row.bill, {by: 'true'});
const bill = (id, extra = {}) => ({id, number: id.replace(/^([A-Z]+)/, '$1 '), title: `Title of ${id}`, caption: '', author: '',
  chamber: 'Senate', topics: [], agencies: [], last_action: 'Filed', last_action_date: '2020-01-01', actions: [], ...extra});
const meet = (id, time = '') => ({id, code: `M${id}`, time, time_note: '', room: 'E1.030', notice_url: 'https://capitol.texas.gov/notice/1.pdf'});
const group = (extra = {}) => ({chamber: 'Senate', date: TODAY, committee: 'Education', meetings: [meet('m1', '8:00 AM')], bills: [], ...extra});
const video = (vid, extra = {}) => ({vid, part: 0, audio_only: false, ...extra});
const recorded = (extra = {}) => ({chamber: 'Senate', date: PAST, committee: 'Education', videos: [video('100')], bills: [], ...extra});
const schedule = (hearings = [], extra = {}) => ({format: FORMAT, hearings, placements: [], ...extra});

function setup(sched, bills = [], patch = {}) {
  Object.assign(state, {schedule: sched, bills, todayTopic: '', todayLimit: 100, todayAllTopics: false, lunaPending: false, ...patch});
}

test('a missing or non-array recent list yields no groups and no section', () => {
  for (const recent of [undefined, null, 'nope', 7, {}, [null, 'x', 3]]) {
    const sched = {format: FORMAT, hearings: [], placements: []};
    if (recent !== undefined) sched.recent = recent;
    assert.deepEqual(recentHearings(sched, TODAY), []);
    setup(sched);
    assert.equal(recentMarkup(TODAY), '');
  }
  assert.deepEqual(recentHearings(null, TODAY), []);
  setup(null);
  assert.equal(recentMarkup(TODAY), '');
});

test('only videos with a numeric string vid are kept and copied', () => {
  const sched = schedule([], {recent: [recorded({videos: [
    video(123), video('1234567890'), video('1 2'), video(''), video('12a'), video('1" onmouseover="x'), video('<img>'),
    null, 'x', {}, video('42', {part: 1, audio_only: true}), video('789'),
  ]})]});
  const groups = recentHearings(sched, TODAY);
  assert.equal(groups.length, 1);
  assert.deepEqual(groups[0].videos.map(v => v.vid), ['42', '789']);
  assert.deepEqual(groups[0].videos[0], {vid: '42', part: 1, audio_only: true});
  groups[0].videos[0].vid = 'changed';
  groups[0].videos.pop();
  assert.equal(sched.recent[0].videos.length, 12);  // the schedule itself is untouched
  setup(sched);
  const html = recentMarkup(TODAY);
  assert.ok(html.includes(`href="${PLAYER}42&amp;lang=en"`));
  assert.ok(html.includes('>Listen part 1</a>'));
  assert.ok(!html.includes('1234567890'));
  assert.ok(!html.includes('1 2'));
  assert.ok(!html.includes('<img'));
});

test('a group with no valid video is left out entirely', () => {
  setup(schedule([], {recent: [recorded({videos: []}), recorded({videos: [video(7)]}), recorded({videos: null})]}));
  assert.deepEqual(recentHearings(state.schedule, TODAY), []);
  assert.equal(recentMarkup(TODAY), '');
});

test('links read Watch or Listen, name the part, and number repeated labels', () => {
  const links = watchLinks([
    video('11'),
    video('12', {audio_only: true}),
    video('13', {part: 2}),
    video('14', {part: '2'}),
    video('15'),
    video('16', {part: -1}),
    video('17', {audio_only: true}),
    video('18', {part: 1}),
  ]);
  assert.deepEqual(links.map(link => link.label),
    ['Watch', 'Listen', 'Watch part 2', 'Watch (2)', 'Watch (3)', 'Watch (4)', 'Listen (2)', 'Watch part 1']);
  assert.equal(links[0].href, `${PLAYER}11&lang=en`);
  assert.equal(links[2].href, `${PLAYER}13&lang=en`);
  assert.equal(links[7].href, `${PLAYER}18&lang=en`);
  assert.deepEqual(watchLinks([video(1), video('bad')]), []);  // a number is not a vid
  assert.deepEqual(watchLinks(null), []);
});

test('a recorded hearing lists its committee, links and listed bills', () => {
  const sched = schedule([], {recent: [recorded({
    committee: 'Education',
    videos: [video('100'), video('101', {audio_only: true}), video('102', {part: 2})],
    bills: [{id: 'SB1', kind: 'hearing'}, {id: 'SB2', kind: 'meeting'}, {id: 'SB3'}],
  })]});
  setup(sched, [bill('SB1'), bill('SB2'), bill('SB3')]);
  const html = recentMarkup(TODAY);
  assert.match(html, /^<section class="today-recent" aria-labelledby="today-recent-heading"><h2 id="today-recent-heading">Recent Senate hearings<\/h2>/);
  assert.ok(html.includes('<p class="hearing-empty">Official recordings on the Senate\'s website, usually posted after the hearing.</p>'));
  assert.ok(html.includes(`<div class="hearings-day"><h3>${dateText(PAST)}</h3>`));
  assert.ok(html.includes('<article class="hearing-entry"><h4>Senate Education</h4>'));
  assert.ok(html.includes(`<p class="calendar-links"><a class="text-link" href="${PLAYER}100&amp;lang=en" target="_blank" rel="noopener noreferrer" aria-label="Watch: Senate Education, ${dateText(PAST)} (opens the Senate&#39;s website)">Watch</a> \u00b7 <a class="text-link" href="${PLAYER}101&amp;lang=en" target="_blank" rel="noopener noreferrer" aria-label="Listen: Senate Education, ${dateText(PAST)} (opens the Senate&#39;s website)">Listen</a> \u00b7 <a class="text-link" href="${PLAYER}102&amp;lang=en" target="_blank" rel="noopener noreferrer" aria-label="Watch part 2: Senate Education, ${dateText(PAST)} (opens the Senate&#39;s website)">Watch part 2</a></p>`));
  assert.ok(html.includes('data-bill-id="SB1"'));
  assert.ok(html.includes('data-bill-id="SB2"'));
  assert.ok(html.includes('data-bill-id="SB3"'));
  assert.equal((html.match(/<span class="row-action">Listed for this hearing<\/span>/g) || []).length, 2);
  assert.equal((html.match(/<span class="row-action">Listed for this meeting<\/span>/g) || []).length, 1);
});

test('a hostile committee name is escaped in the heading and the link name', () => {
  setup(schedule([], {recent: [recorded({committee: HOSTILE, videos: [video('100')]})]}));
  const html = recentMarkup(TODAY);
  assert.ok(!html.includes('<img'));
  assert.ok(html.includes(`<h4>Senate ${'&lt;img src=x onerror=alert(1)&gt;'}</h4>`));
  assert.ok(html.includes(`aria-label="Watch: Senate &lt;img src=x onerror=alert(1)&gt;, ${dateText(PAST)} (opens the Senate&#39;s website)"`));
});

test('future groups are dropped and days run newest first with file order inside a day', () => {
  const olderFirst = recorded({date: OLDER, committee: 'Alpha'});
  const olderSecond = recorded({date: OLDER, committee: 'Beta'});
  const newer = recorded({date: PAST, committee: 'Gamma'});
  const future = recorded({date: SOON, committee: 'Future Committee'});
  setup(schedule([], {recent: [olderFirst, newer, olderSecond, future]}));
  const html = recentMarkup(TODAY);
  assert.ok(!html.includes('Future Committee'));
  const gamma = html.indexOf('Senate Gamma'), alpha = html.indexOf('Senate Alpha'), beta = html.indexOf('Senate Beta');
  assert.ok(gamma > -1 && alpha > gamma && beta > alpha);
  assert.ok(html.indexOf(`<h3>${dateText(PAST)}</h3>`) < html.indexOf(`<h3>${dateText(OLDER)}</h3>`));
  assert.ok(recentHearings(state.schedule, TODAY).map(g => g.committee).join(',') === 'Gamma,Alpha,Beta');
});

test('the first recent day is open and later days fold with a committee count', () => {
  setup(schedule([], {recent: [
    recorded({date: PAST, committee: 'Gamma'}),
    recorded({date: OLDER, committee: 'Alpha'}),
    recorded({date: OLDER, committee: 'Beta'}),
  ]}));
  const html = recentMarkup(TODAY);
  assert.ok(html.includes(`<div class="hearings-day"><h3>${dateText(PAST)}</h3>`));
  assert.ok(html.includes(`<details class="hearings-day day-more"><summary><h3>${dateText(OLDER)}</h3> <span>2 committees</span></summary>`));
  assert.equal(html.match(/<details/g).length, 1);
  setup(schedule([], {recent: [recorded({date: PAST}), recorded({date: OLDER, committee: 'Alpha'})]}));
  assert.ok(recentMarkup(TODAY).includes(`<span>1 committee</span>`));
});

test('bills missing from the snapshot are skipped without extra text', () => {
  setup(schedule([], {recent: [recorded({bills: [{id: 'SB1', kind: 'hearing'}, {id: 'SB99', kind: 'meeting'}]})]}), [bill('SB1')]);
  const html = recentMarkup(TODAY);
  assert.ok(html.includes('data-bill-id="SB1"'));
  assert.ok(!html.includes('SB99'));
  assert.ok(!html.includes('No bills are recorded'));
  setup(schedule([], {recent: [recorded({bills: []})]}), []);
  const empty = recentMarkup(TODAY);
  assert.ok(!empty.includes('bill-row'));
  assert.ok(!empty.includes('hearing-empty">No bills'));
  setup(schedule([], {recent: [recorded({bills: [{id: 'SB99'}]})]}), [bill('SB1')]);
  assert.ok(!recentMarkup(TODAY).includes('SB99'));
});

test('upcoming hearings and calendars are unchanged by the presence of recent recordings', () => {
  const hearings = [group({})];
  setup(schedule(hearings), [bill('SB1')]);
  const beforeHearings = hearingsMarkup(TODAY), beforeCalendars = calendarsMarkup(TODAY);
  setup(schedule(hearings, {recent: [recorded({})]}), [bill('SB1')]);
  assert.equal(hearingsMarkup(TODAY), beforeHearings);
  assert.equal(calendarsMarkup(TODAY), beforeCalendars);
  assert.ok(recentMarkup(TODAY).includes('Recent Senate hearings'));
});

test('on the Today page recent recordings come after calendars and before the day heading', () => {
  const sched = schedule([group({})], {
    feeds: {calendars: [{chamber: 'Senate', name: 'Senate Calendars', date: SOON, url: 'https://capitol.texas.gov/cal/senate/20261113'}]},
    placements: [{bill: 'SB1', chamber: 'Senate', date: SOON, calendar: 'Senate Calendars'}],
    recent: [recorded({bill: 'SB1', bills: [{id: 'SB1', kind: 'hearing'}]})],
  });
  setup(sched, [bill('SB1', {last_action_date: TODAY})]);
  const html = todayMarkup({todayRow});
  const hearings = html.indexOf('class="today-hearings"'), calendars = html.indexOf('class="today-calendars"');
  const recent = html.indexOf('class="today-recent"'), head = html.indexOf('class="section-head"');
  assert.ok(hearings > -1 && calendars > hearings && recent > calendars && head > recent);
  assert.ok(html.indexOf('Senate Education') < head);
});

test('with only recent recordings the Today page still shows them ahead of the day heading', () => {
  setup(schedule([], {recent: [recorded({})]}), [bill('SB1', {last_action_date: TODAY})]);
  const html = todayMarkup({todayRow});
  assert.ok(html.indexOf('class="today-recent"') > -1);
  assert.ok(html.indexOf('class="today-recent"') < html.indexOf('class="section-head"'));
  assert.ok(!html.includes('class="today-hearings"'));
});
