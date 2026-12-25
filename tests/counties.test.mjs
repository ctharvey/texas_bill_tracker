// County addresses (#63): the app names counties as scripts/atlas/feeds/counties.py does (tests/fixtures/counties.json).
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {countySlug, countyPath, countyBySlug, COUNTY_SLUG} from '../src/core/counties.js';
import {parseLocation, buildUrl} from '../src/prefs.js';

const fixture = JSON.parse(readFileSync(new URL('./fixtures/counties.json', import.meta.url), 'utf8'));

test('county slugs match the data run', () => {
  for (const [name, slug] of fixture.slugs) {
    assert.equal(countySlug(name), slug, name);
    assert.ok(COUNTY_SLUG.test(slug), slug);
    assert.equal(countyPath(name), `/county/${slug}`);
    assert.equal(countyBySlug(fixture.slugs.map(([n]) => n), slug), name);
  }
  assert.equal(countyBySlug(['Harris'], 'nope'), null);
});

test('a county address round-trips and keeps nothing but the slug', () => {
  const p = parseLocation('/county/Fort-Bend/', '');
  assert.equal(p.view, 'county');
  assert.equal(p.county, 'fort-bend');
  assert.equal(buildUrl('county', {}, {county: 'fort-bend'}), '/county/fort-bend');
  assert.equal(buildUrl('counties', {}, {}), '/counties');
  assert.equal(parseLocation('/counties', '').view, 'counties');
});
