// Today's recent hearings: transcript flags survive the model, add in-app links beside flagged recordings,
// and leave the markup byte-for-byte unchanged when no recording has a transcript.
import test from 'node:test';
import assert from 'node:assert/strict';
import {state} from '../src/core/state.js';
import {chicagoDate} from '../src/taxonomy.js';
import {dateText} from '../src/core/format.js';
import {recentHearings, watchLinks, transcriptLink, recentLinks} from '../src/features/hearings/model.js';
import {recentMarkup} from '../src/features/hearings/view.js';

const FORMAT = 'texas-bill-today-v1';
const TODAY = chicagoDate(new Date());
const PAST = (() => {
  const day = new Date(`${TODAY}T12:00:00Z`);
  day.setUTCDate(day.getUTCDate() - 1);
  return day.toISOString().slice(0, 10);
})();
const FUTURE = (() => {
  const day = new Date(`${TODAY}T12:00:00Z`);
  day.setUTCDate(day.getUTCDate() + 1);
  return day.toISOString().slice(0, 10);
})();
const PLAYER = 'https://senate.texas.gov/videoplayer.php?vid=';

const video = (vid, extra = {}) => ({vid, part: 0, audio_only: false, ...extra});
const recorded = (videos, extra = {}) => ({chamber: 'Senate', date: PAST, committee: 'Education', videos, bills: [], ...extra});
const schedule = recent => ({format: FORMAT, hearings: [], placements: [], recent});

function setup(raw) {
  state.schedule = raw;
  state.bills = [];
}

test('recentHearings keeps the transcript flag and watchLinks output is unchanged', () => {
  const raw = schedule([recorded([
    video('100', {transcript: true}),
    video('101', {part: 2, audio_only: true, transcript: true}),
    video('102', {part: 1}),
    video('103', {transcript: false}),
    video('104', {part: -1, transcript: true}),
  ])]);
  const groups = recentHearings(raw, TODAY);
  assert.equal(groups[0].videos[0].transcript, true);
  assert.equal(groups[0].videos[1].transcript, true);
  assert.equal(groups[0].videos[2].transcript, undefined);
  assert.equal(groups[0].videos[3].transcript, false);
  assert.equal(raw.recent[0].videos[0].transcript, true, 'the schedule itself is untouched');

  assert.deepEqual(watchLinks(groups[0].videos).map(link => link.label),
    ['Watch', 'Listen part 2', 'Watch part 1', 'Watch (2)', 'Watch (3)']);
  assert.deepEqual(transcriptLink(video('200', {transcript: true})), {href: '/transcript/200', label: 'Transcript', internal: true});
  assert.deepEqual(transcriptLink(video('201', {part: 2, transcript: true})), {href: '/transcript/201', label: 'Transcript part 2', internal: true});
  assert.equal(transcriptLink(video('202')), null);
  assert.equal(transcriptLink(video('203', {transcript: false})), null);
  assert.deepEqual(recentLinks(groups[0].videos).map(link => link.label),
    ['Watch', 'Transcript', 'Listen part 2', 'Transcript part 2', 'Watch part 1', 'Watch (2)', 'Watch (3)', 'Transcript']);
});

test('flagged recordings show a Transcript link and the section has one All transcripts link', () => {
  setup(schedule([recorded([
    video('100', {transcript: true}),
    video('101', {part: 2, audio_only: true, transcript: true}),
    video('102', {part: 1}),
    video('103', {transcript: false}),
  ])]));
  const html = recentMarkup(TODAY);
  const short = `Senate Education, ${dateText(PAST)}`;
  assert.ok(html.includes(`<a class="text-link" href="/transcript/100" aria-label="Transcript: ${short}">Transcript</a>`));
  assert.ok(html.includes(`<a class="text-link" href="/transcript/101" aria-label="Transcript part 2: ${short}">Transcript part 2</a>`));
  assert.equal((html.match(/href="\/transcript\//g) || []).length, 2);
  assert.ok(!html.includes('/transcript/102'));
  assert.ok(!html.includes('/transcript/103'));
  assert.equal((html.match(/href="\/transcripts"/g) || []).length, 1);
  assert.ok(html.includes('>All transcripts</a>'));
  assert.ok(html.includes(`href="${PLAYER}100&amp;lang=en"`));
  assert.ok(html.includes(`href="${PLAYER}101&amp;lang=en"`));
  assert.ok(html.includes('>Listen part 2</a>'));
  assert.ok(html.match(/<section class="today-recent"[\s\S]*href="\/transcripts"[\s\S]*<\/section>/));
  const player100 = html.indexOf(`href="${PLAYER}100&amp;lang=en"`);
  const transcript100 = html.indexOf('href="/transcript/100"');
  const player101 = html.indexOf(`href="${PLAYER}101&amp;lang=en"`);
  const transcript101 = html.indexOf('href="/transcript/101"');
  assert.ok(player100 > -1 && transcript100 > player100 && player101 > transcript100 && transcript101 > player101);
});

test('with no transcript flag the markup is byte-for-byte the existing Today markup', () => {
  const plain = schedule([recorded([video('200')])]);
  const expected = `<section class="today-recent" aria-labelledby="today-recent-heading"><h2 id="today-recent-heading">Recent Senate hearings</h2><p class="hearing-empty">Official recordings on the Senate's website, usually posted after the hearing.</p><div class="hearings-day"><h3>${dateText(PAST)}</h3><article class="hearing-entry"><h4>Senate Education</h4><p class="calendar-links"><a class="text-link" href="${PLAYER}200&amp;lang=en" target="_blank" rel="noopener noreferrer" aria-label="Watch: Senate Education, ${dateText(PAST)} (opens the Senate&#39;s website)">Watch</a></p></article></div></section>`;
  setup(plain);
  assert.equal(recentMarkup(TODAY), expected);

  setup(schedule([recorded([video('200', {transcript: false})])]));
  assert.equal(recentMarkup(TODAY), expected);

  setup(schedule([recorded([video('200')]), recorded([video('201', {transcript: true})], {date: FUTURE})]));
  assert.equal(recentMarkup(TODAY), expected, 'a future flagged group is not shown and adds no All transcripts link');
});
