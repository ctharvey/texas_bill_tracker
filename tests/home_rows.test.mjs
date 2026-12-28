import test from 'node:test';
import assert from 'node:assert/strict';
import {POLICY_AREAS} from '../src/taxonomy.js';
import {TOPIC_HUES, topicHue, plainTitle, daysUntil, subjectKicker, partyLetter, nextMilestone, SESSION_START} from '../src/features/home/rows.js';

test('party marker: R and D only, nothing for other or unknown parties', () => {
  assert.deepEqual(['Republican', 'Democratic', 'Libertarian', '', null, undefined].map(partyLetter), ['R', 'D', '', '', '', '']);
});

test('every policy area has its own colour, and nothing else does', () => {
  const names = POLICY_AREAS.map(p => p.name);
  assert.deepEqual(Object.keys(TOPIC_HUES).sort(), [...names].sort());
  assert.equal(new Set(Object.values(TOPIC_HUES)).size, names.length);
  for (const name of names) assert.ok(Number.isInteger(topicHue(name)) && topicHue(name) >= 0 && topicHue(name) < 360, name);
  for (const bad of ['Nope', '', null, undefined, 'toString', 'constructor']) assert.equal(topicHue(bad), null);
});


test('the row text is the plain summary, else the caption without "Relating to"', () => {
  assert.equal(plainTitle({headline: ' Lets cities lower speed limits. ', title: 'Relating to speed.'}), 'Lets cities lower speed limits.');
  assert.equal(plainTitle({headline: '', title: 'Relating to the authority of a municipality.'}), 'Authority of a municipality.');
  assert.equal(plainTitle({title: 'relating to fees.'}), 'Fees.');
  assert.equal(plainTitle({title: 'An act about water.'}), 'An act about water.');
  assert.equal(plainTitle({}), '');
});

test('days until the session counts whole days and stops at zero', () => {
  assert.equal(daysUntil('2026-11-17', '2027-01-12'), 56);
  assert.equal(daysUntil('2027-01-12', '2027-01-12'), 0);
  assert.equal(daysUntil('2027-02-01', '2027-01-12'), 0);
  assert.equal(daysUntil('bad', '2027-01-12'), 0);
});

test('the home milestone moves on once each session date passes', () => {
  assert.equal(SESSION_START, '2027-01-12');
  assert.equal(nextMilestone('2026-12-11').date, '2027-01-12');
  assert.equal(nextMilestone('2027-01-12').date, '2027-01-12');  // the day itself still shows it
  assert.equal(nextMilestone('2027-01-13').date, '2027-03-12');
  assert.match(nextMilestone('2027-01-13').label, /file bills/);
  assert.equal(nextMilestone('2027-03-13').date, '2027-05-31');
  assert.equal(nextMilestone('2027-06-15').date, '2027-05-31');  // after sine die the last one stays
});

test('subject kicker: structured terms grouped by first level, index names and "General" left out', () => {
  // HB 238 (90R), as the Legislature lists its subjects.
  assert.equal(subjectKicker(['Education--School Districts', 'Elections--General', 'Elections--School District', 'BONDS']),
    'Education: school districts · Elections: school district');
  assert.equal(subjectKicker(['Education--Higher--Admission & Attendance', 'Education--Higher--Student Fees', 'HIGHER EDUCATION COORDINATING BOARD, TEXAS']),
    'Education: higher, admission & attendance, student fees');
  assert.equal(subjectKicker(['Health Care Providers']), 'Health Care Providers');
  assert.equal(subjectKicker(['Elections--General']), 'Elections');
  assert.equal(subjectKicker(['Disaster Preparedness & Relief', 'Governor', 'Legislature']), 'Disaster Preparedness & Relief · Governor');
  assert.equal(subjectKicker(['Disaster Preparedness & Relief', 'Governor', 'Legislature'], 3), 'Disaster Preparedness & Relief · Governor · Legislature');
  for (const none of [undefined, null, [], ['GAMBLING'], [3, '', '--']]) assert.equal(subjectKicker(none), '');
});
