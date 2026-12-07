import test from 'node:test';
import assert from 'node:assert/strict';
import {attachMembers, rosterEntry} from '../src/taxonomy.js';

const ochoa = {chamber: 'house', code: 'A4965', display_name: 'Ochoa', full_name: 'Oziel Ochoa, Jr.'};
const members = {'house|Ochoa': ochoa, 'house|Bucy': {chamber: 'house', code: 'A1', display_name: 'Bucy'}};
const roster = {format: 'texas-bill-members-v1', members, aliases: {'house|Ochoa, Jr.': 'house|Ochoa'}};
const hb = {id: 'HB1391', authors: ['Ochoa, Jr.', 'Bucy'], coauthors: ['Nobody']};

test('attachMembers links a suffixed bill name to the member through aliases', () => {
  const p = attachMembers(hb, roster).people;
  assert.equal(p.authors[0].member, ochoa);
  assert.equal(p.authors[1].member, members['house|Bucy']);
  assert.equal(p.coauthors[0].member, null);
});

test('rosterEntry is chamber-bound and ignores missing or malformed aliases', () => {
  assert.equal(rosterEntry(roster, 'house', 'Ochoa, Jr.'), ochoa);
  assert.equal(rosterEntry(roster, 'senate', 'Ochoa, Jr.'), null);
  for (const aliases of [undefined, null, [], 'x', {'house|Ochoa, Jr.': 5}, {'house|Ochoa, Jr.': 'house|Missing'}]) {
    assert.equal(rosterEntry({...roster, aliases}, 'house', 'Ochoa, Jr.'), null);
    assert.equal(attachMembers(hb, {...roster, aliases}).people.authors[0].member, null);
  }
  assert.equal(rosterEntry({members}, 'house', 'Ochoa'), ochoa);
});
