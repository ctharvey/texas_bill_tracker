// src/taxonomy_lists.js is the one source of the agency register and policy areas: the browser imports it as a module
// and the Python extraction and classification read it as JSON (atlas/extraction/extract_bill.load_taxonomy_lists).
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import lists from '../src/taxonomy_lists.js';
import {AGENCIES, POLICY_AREAS} from '../src/taxonomy.js';

const source = readFileSync(new URL('../src/taxonomy_lists.js', import.meta.url), 'utf8').replace(/\r\n/g, '\n');

test('the file is export default and strict JSON, which Python reads', () => {
  assert.ok(source.startsWith('export default '));
  assert.ok(source.endsWith(';\n'));
  assert.deepEqual(JSON.parse(source.slice('export default '.length, -';\n'.length)), lists);
});

test('agency ids and policy area names are unique; nothing dedupes them later', () => {
  const ids = lists.agencies.map(([id]) => id);
  assert.equal(new Set(ids).size, ids.length);
  const names = lists.policy_areas.map(a => a.name);
  assert.equal(new Set(names).size, names.length);
  assert.equal(ids[0], 'all-state-agencies');
  assert.deepEqual(lists.agencies_unlisted.filter(id => !ids.includes(id)), []);
});

test('taxonomy.js exposes the lists in the shapes the app uses', () => {
  assert.deepEqual(AGENCIES, [...lists.agencies, ...lists.agencies_added].filter(([id]) => !lists.agencies_unlisted.includes(id)).map(([id, name]) => ({id, name})));
  assert.deepEqual(POLICY_AREAS.map(a => [a.name, a.pattern.source, a.pattern.flags]),
    lists.policy_areas.map(a => [a.name, new RegExp(a.pattern, 'i').source, 'i']));
  assert.ok(POLICY_AREAS.find(a => a.name === 'Medicaid').pattern.test('MEDICAID expansion'));
});
