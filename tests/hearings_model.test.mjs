import test from 'node:test';
import assert from 'node:assert/strict';
import {
  validSchedule,
  upcomingGroups,
  newlyScheduled,
  groupTime,
  calendarDays,
  staleSince,
  safeNotice,
} from '../src/features/hearings/model.js';

const FORMAT = 'texas-bill-today-v1';

const meet = (id, time = '', extra = {}) => ({id, code: `M${id}`, time, time_note: '', room: 'E1.030', notice_url: 'https://capitol.texas.gov/notice/1.pdf', ...extra});
const hbill = (id, kind, posted) => ({id, kind, posted});

function sample() {
  return {
    format: FORMAT,
    generated_at: '2026-11-12T12:00:00Z',
    sources: {
      meetings_house: {checked_at: '2026-11-12T06:00:00Z', stale_since: '2026-11-11T00:00:00Z'},
      meetings_senate: {checked_at: '2026-11-12T06:00:00Z', stale_since: '2026-11-08T00:00:00Z'},
      calendars_house: {checked_at: '2026-11-12T06:00:00Z', stale_since: ''},
      calendars_senate: {checked_at: '2026-11-12T06:00:00Z', stale_since: '2026-11-10T00:00:00Z'},
    },
    feeds: {
      meetings: [],
      calendars: [
        {chamber: 'Senate', name: 'Senate Calendars', date: '2026-11-13', url: 'https://capitol.texas.gov/cal/senate/20261113'},
        {chamber: 'House', name: 'House Local', date: '2026-11-13', url: 'https://capitol.texas.gov/cal/house/20261113'},
        {chamber: 'House', name: 'House Next', date: '2026-11-14', url: 'https://capitol.texas.gov/cal/house/20261114'},
        {chamber: 'House', name: 'House Past', date: '2026-11-11', url: 'https://capitol.texas.gov/cal/house/20261111'},
        {chamber: 'House', name: 'Bad Date', date: '11/13/2026', url: 'https://capitol.texas.gov/cal/house/bad'},
        {chamber: 'Senate', date: '2026-11-13', url: 'https://capitol.texas.gov/cal/senate/noname'},
        null,
      ],
    },
    hearings: [
      {
        chamber: 'House', date: '2026-11-20', committee: 'Ways and Means',
        meetings: [meet(1, '8:00 AM')],
        bills: [hbill('HB1', 'hearing', '2026-11-10'), hbill('HB7', 'meeting', '2026-11-12'), hbill('HB9', 'hearing', '2026-11-05')],
      },
      {
        chamber: 'House', date: '2026-11-12', committee: 'Education',
        meetings: [meet(2, '8:00 AM'), meet(3, '1:30 PM')],
        bills: [hbill('HB1', 'hearing', '2026-11-11'), hbill('HB2', 'meeting', '2026-11-09')],
      },
      {
        chamber: 'Senate', date: '2026-11-21', committee: 'Finance',
        meetings: [meet(4, '8:00 AM'), meet(5, '10:00 AM'), meet(6, '1:30 PM')],
        bills: [hbill('SB1', 'hearing', '2026-11-12'), hbill('HB1', 'hearing', '2026-11-12')],
      },
      {
        chamber: 'House', date: '2026-11-11', committee: 'Past',
        meetings: [meet(7, '9:00 AM')],
        bills: [hbill('HB3', 'hearing', '2026-11-12')],
      },
      {
        chamber: 'House', date: '2026/11/25', committee: 'Bad Date',
        meetings: [meet(8, '9:00 AM')],
        bills: [hbill('HB4', 'hearing', '2026-11-12')],
      },
      {
        chamber: 'House', date: '2026-11-25', committee: 'Bad Bills',
        meetings: [meet(9, ''), meet(10, '8:00 AM'), meet(11, '8:00 AM')],
        bills: [
          null, 'bad',
          {id: '', kind: 'hearing', posted: '2026-11-12'},
          {id: 'HB5', kind: 'hearing', posted: 'tomorrow'},
          {id: 'HB5', kind: 7, posted: '2026-11-12'},
          {id: 5, kind: 'hearing', posted: '2026-11-12'},
          hbill('HB6', 'hearing', '2026-11-12'),
        ],
      },
      null,
    ],
    placements: [
      {bill: 'HB1', chamber: 'House', date: '2026-11-13', calendar: 'House Local'},
      {bill: 'SB1', chamber: 'Senate', date: '2026-11-13', calendar: 'Senate Calendars'},
      {bill: 'HB2', chamber: 'House', date: '2026-11-13', calendar: 'House Local'},
      {bill: 'HB8', chamber: 'House', date: '2026-11-15', calendar: 'House Local'},
      {bill: 'HB4', chamber: 'House', date: '2026-11-13', calendar: 'House Local'},
      {bill: 'HB3', chamber: 'House', date: '2026-11-11', calendar: 'House Past'},
      {bill: 'HB5', chamber: 'House', date: 'bad', calendar: 'House Local'},
      {bill: 7, chamber: 'House', date: '2026-11-13', calendar: 'House Local'},
      {bill: 'HB9', chamber: 'Other', date: '2026-11-13', calendar: 'X'},
      null,
    ],
  };
}

test('validSchedule returns the same object only for the expected format with both row lists', () => {
  const data = sample();
  assert.equal(validSchedule(data), data);
  assert.ok(validSchedule({format: FORMAT, hearings: [], placements: []}));
  assert.equal(validSchedule(null), null);
  assert.equal(validSchedule(undefined), null);
  assert.equal(validSchedule('garbage'), null);
  assert.equal(validSchedule([]), null);
  assert.equal(validSchedule({...data, format: 'other'}), null);
  assert.equal(validSchedule({...data, hearings: null}), null);
  assert.equal(validSchedule({...data, placements: {}}), null);
});

test('upcomingGroups keeps dated groups in file order, including today, skipping bad rows', () => {
  const groups = upcomingGroups(sample(), '2026-11-12');
  assert.deepEqual(groups.map(g => [g.date, g.chamber, g.committee, g.bills.map(b => b.id)]), [
    ['2026-11-20', 'House', 'Ways and Means', ['HB1', 'HB7', 'HB9']],
    ['2026-11-12', 'House', 'Education', ['HB1', 'HB2']],
    ['2026-11-21', 'Senate', 'Finance', ['SB1', 'HB1']],
    ['2026-11-25', 'House', 'Bad Bills', ['HB6']],
  ]);
  assert.deepEqual(groups[0].meetings, sample().hearings[0].meetings);
  assert.deepEqual(upcomingGroups(sample(), '2026-11-26'), []);
});

test('upcomingGroups with ids narrows groups and bills to those ids and returns copies', () => {
  const data = sample();
  const one = upcomingGroups(data, '2026-11-12', new Set(['HB1']));
  assert.deepEqual(one.map(g => [g.date, g.bills.map(b => b.id)]), [
    ['2026-11-20', ['HB1']],
    ['2026-11-12', ['HB1']],
    ['2026-11-21', ['HB1']],
  ]);
  assert.deepEqual(Object.keys(one[0].bills[0]).sort(), ['id', 'kind', 'posted']);
  assert.deepEqual(upcomingGroups(data, '2026-11-12', new Set(['HB9', 'HB6'])).map(g => [g.committee, g.bills.map(b => b.id)]), [
    ['Ways and Means', ['HB9']],
    ['Bad Bills', ['HB6']],
  ]);
  assert.deepEqual(upcomingGroups(data, '2026-11-12', new Set(['HB3'])), []);
  assert.deepEqual(upcomingGroups(data, '2026-11-12', new Set()), []);
  assert.deepEqual(upcomingGroups(data, '2026-11-12', new Set(['NOPE'])), []);
  const found = upcomingGroups(data, '2026-11-12', new Set(['HB1']));
  assert.notEqual(found[0], data.hearings[0]);
  assert.notEqual(found[0].bills[0], data.hearings[0].bills[0]);
  found[0].bills[0].id = 'XX';
  found[0].bills.push(hbill('ZZ', 'hearing', '2026-11-12'));
  assert.equal(data.hearings[0].bills[0].id, 'HB1');
  assert.equal(data.hearings[0].bills.length, 3);
});

test('groupTime lists distinct non-empty times with commas and a final "and"', () => {
  const data = sample();
  assert.equal(groupTime(data.hearings[0]), '8:00 AM');
  assert.equal(groupTime(data.hearings[1]), '8:00 AM and 1:30 PM');
  assert.equal(groupTime(data.hearings[2]), '8:00 AM, 10:00 AM and 1:30 PM');
  assert.equal(groupTime(data.hearings[5]), '8:00 AM');
  assert.equal(groupTime({meetings: [{time: '10:00 AM'}, {time: '8:00 AM'}, {time: '10:00 AM'}, {time: ''}, {time: 5}, null, 'x']}), '10:00 AM and 8:00 AM');
  assert.equal(groupTime({meetings: [{time: '  '}, {time: null}, null]}), '');
  assert.equal(groupTime({meetings: []}), '');
  assert.equal(groupTime({}), '');
  assert.equal(groupTime({meetings: 'nope'}), '');
  assert.equal(groupTime(null), '');
});

test('newlyScheduled filters by ids, today and since, picks the earliest hearing, and sorts', () => {
  const all = new Set(['HB1', 'HB2', 'SB1', 'HB7', 'HB9', 'HB3', 'HB4', 'HB5', 'HB6']);
  assert.deepEqual(newlyScheduled(sample(), all, '2026-11-10', '2026-11-12'), [
    {id: 'HB7', kind: 'meeting', date: '2026-11-20', committee: 'Ways and Means', chamber: 'House', time: '8:00 AM', posted: '2026-11-12'},
    {id: 'SB1', kind: 'hearing', date: '2026-11-21', committee: 'Finance', chamber: 'Senate', time: '', posted: '2026-11-12'},
    {id: 'HB6', kind: 'hearing', date: '2026-11-25', committee: 'Bad Bills', chamber: 'House', time: '', posted: '2026-11-12'},
    {id: 'HB1', kind: 'hearing', date: '2026-11-12', committee: 'Education', chamber: 'House', time: '', posted: '2026-11-11'},
  ]);
  assert.deepEqual(newlyScheduled(sample(), all, null, '2026-11-12').map(r => r.id), ['HB7', 'SB1', 'HB6', 'HB1', 'HB2', 'HB9']);
  assert.deepEqual(newlyScheduled(sample(), new Set(['HB1']), '2026-11-12', '2026-11-12'), [
    {id: 'HB1', kind: 'hearing', date: '2026-11-21', committee: 'Finance', chamber: 'Senate', time: '', posted: '2026-11-12'},
  ]);
  assert.deepEqual(newlyScheduled(sample(), new Set(['HB1']), '2026-11-12', '2026-11-22'), []);
  assert.deepEqual(newlyScheduled(sample(), new Set(['HB3', 'HB4', 'HB5']), null, '2026-11-12'), []);
  assert.deepEqual(newlyScheduled(sample(), null, null, '2026-11-12'), []);
});

test('newlyScheduled sorts same-day bills by id numerically and leaves time empty for a lone empty meeting', () => {
  const data = {
    hearings: [{
      chamber: 'House', date: '2026-11-20', committee: 'A',
      meetings: [meet(1, '')],
      bills: [hbill('HB10', 'hearing', '2026-11-12'), hbill('HB2', 'hearing', '2026-11-12')],
    }],
  };
  const rows = newlyScheduled(data, new Set(['HB2', 'HB10', 'HB99']), null, '2026-11-12');
  assert.deepEqual(rows.map(r => r.id), ['HB2', 'HB10']);
  assert.deepEqual(rows[0], {id: 'HB2', kind: 'hearing', date: '2026-11-20', committee: 'A', chamber: 'House', time: '', posted: '2026-11-12'});
});

test('calendarDays joins calendars and placements by date and chamber, ordered by date then House before Senate', () => {
  const days = calendarDays(sample(), '2026-11-12');
  assert.deepEqual(days, [
    {
      date: '2026-11-13', chamber: 'House',
      calendars: [{name: 'House Local', url: 'https://capitol.texas.gov/cal/house/20261113'}],
      placements: [
        {bill: 'HB1', calendar: 'House Local'},
        {bill: 'HB2', calendar: 'House Local'},
        {bill: 'HB4', calendar: 'House Local'},
      ],
    },
    {
      date: '2026-11-13', chamber: 'Senate',
      calendars: [{name: 'Senate Calendars', url: 'https://capitol.texas.gov/cal/senate/20261113'}],
      placements: [{bill: 'SB1', calendar: 'Senate Calendars'}],
    },
    {
      date: '2026-11-14', chamber: 'House',
      calendars: [{name: 'House Next', url: 'https://capitol.texas.gov/cal/house/20261114'}],
      placements: [],
    },
    {
      date: '2026-11-15', chamber: 'House',
      calendars: [],
      placements: [{bill: 'HB8', calendar: 'House Local'}],
    },
  ]);
  assert.deepEqual(calendarDays(sample(), '2026-11-14').map(d => [d.date, d.chamber]), [
    ['2026-11-14', 'House'],
    ['2026-11-15', 'House'],
  ]);
});

test('staleSince returns the earliest non-empty stale_since for the kind, or null', () => {
  const data = sample();
  assert.equal(staleSince(data, 'meetings'), '2026-11-08T00:00:00Z');
  assert.equal(staleSince(data, 'calendars'), '2026-11-10T00:00:00Z');
  assert.equal(staleSince(data, 'bills'), null);
  assert.equal(staleSince(data, ''), null);
  assert.equal(staleSince(data, null), null);
  assert.equal(staleSince(null, 'meetings'), null);
  assert.equal(staleSince({}, 'meetings'), null);
  assert.equal(staleSince({sources: null}, 'meetings'), null);
  assert.equal(staleSince({sources: {meetings_house: {stale_since: ''}, meetings_senate: {stale_since: null}}}, 'meetings'), null);
  assert.equal(staleSince({sources: {meetings_house: null, meetings_senate: {stale_since: '  '}, meetings_other: {stale_since: '2026-11-01T00:00:00Z'}}}, 'meetings'), '2026-11-01T00:00:00Z');
});

test('safeNotice accepts only https on the exact capitol.texas.gov host without credentials', () => {
  const good = 'https://capitol.texas.gov/tlodocs/89R/senate/html/SB1.htm';
  assert.equal(safeNotice(good), good);
  assert.equal(safeNotice('https://capitol.texas.gov'), 'https://capitol.texas.gov');
  assert.equal(safeNotice('http://capitol.texas.gov/notice.pdf'), '');
  assert.equal(safeNotice('javascript:alert(1)'), '');
  assert.equal(safeNotice('https://capitol.texas.gov.evil.com/x'), '');
  assert.equal(safeNotice('https://capitol.texas.gov@evil.com/x'), '');
  assert.equal(safeNotice('https://user:pass@capitol.texas.gov/x'), '');
  assert.equal(safeNotice('https://user@capitol.texas.gov/x'), '');
  assert.equal(safeNotice('https://capitol.texas.gov:8443/x'), '');
  assert.equal(safeNotice('https://sub.capitol.texas.gov/x'), '');
  assert.equal(safeNotice('https://capitol.texas.gov./x'), '');
  assert.equal(safeNotice('not a url'), '');
  assert.equal(safeNotice(''), '');
  assert.equal(safeNotice(null), '');
  assert.equal(safeNotice(undefined), '');
  assert.equal(safeNotice(42), '');
  assert.equal(safeNotice(true), '');
  assert.equal(safeNotice({toString: () => good}), '');
  assert.equal(safeNotice([good]), '');
});

test('every export tolerates a null or broken schedule', () => {
  assert.deepEqual(upcomingGroups(null, '2026-11-12'), []);
  assert.deepEqual(newlyScheduled(null, new Set(['HB1']), null, '2026-11-12'), []);
  assert.equal(groupTime(null), '');
  assert.deepEqual(calendarDays(null, '2026-11-12'), []);
  assert.equal(staleSince(null, 'meetings'), null);
  assert.equal(validSchedule(null), null);
  for (const bad of [undefined, 'x', 42, [], {format: FORMAT}, {hearings: 'no', placements: 7, feeds: null, sources: null}]) {
    assert.doesNotThrow(() => upcomingGroups(bad, '2026-11-12'));
    assert.doesNotThrow(() => newlyScheduled(bad, new Set(['HB1']), '2026-11-10', '2026-11-12'));
    assert.doesNotThrow(() => calendarDays(bad, '2026-11-12'));
    assert.doesNotThrow(() => staleSince(bad, 'meetings'));
    assert.equal(validSchedule(bad), null);
  }
  const broken = {
    hearings: [null, 7, {date: '2026-11-12', bills: 'x', meetings: 9}, {date: 'soon', bills: []}],
    placements: 'none',
    feeds: {calendars: [{chamber: 'House'}, null]},
    sources: {meetings_house: null, meetings_senate: {stale_since: 42}},
  };
  assert.deepEqual(upcomingGroups(broken, '2026-11-12'), [{date: '2026-11-12', bills: [], meetings: 9}]);
  assert.deepEqual(newlyScheduled(broken, new Set(['HB1']), null, '2026-11-12'), []);
  assert.deepEqual(calendarDays(broken, '2026-11-12'), []);
  assert.equal(staleSince(broken, 'meetings'), null);
});

test('none of the exports mutate the schedule', () => {
  const data = sample();
  const before = JSON.stringify(data);
  validSchedule(data);
  upcomingGroups(data, '2026-11-12');
  upcomingGroups(data, '2026-11-12', new Set(['HB1']));
  newlyScheduled(data, new Set(['HB1', 'HB7']), null, '2026-11-12');
  groupTime(data.hearings[1]);
  calendarDays(data, '2026-11-12');
  staleSince(data, 'meetings');
  assert.equal(JSON.stringify(data), before);
});

