import test from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, readdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {normalizeBill} from '../src/taxonomy.js';
import {aiPrompt} from '../src/features/ai/model.js';
import {httpError} from '../src/core/net.js';

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const PY_SMALL = `
import json, sys
sys.path.insert(0, sys.argv[1])
from atlas.sync.app_snapshot import app_snapshot
print(json.dumps(app_snapshot(json.load(open(sys.argv[2], encoding='utf-8')))))
`;
const smallSnapshot = file => JSON.parse(execFileSync(process.env.PYTHON || 'python',
  ['-c', PY_SMALL, path.join(ROOT, 'scripts'), file],
  {maxBuffer: 128 * 1024 * 1024, encoding: 'utf8'}));

test('the Python helper shrinks both snapshots and normalizeBill agrees for every bill', () => {
  for (const name of ['data/bills.json', 'tests/e2e/fixtures/live/bills.json']) {
    const file = path.join(ROOT, name);
    const full = JSON.parse(readFileSync(file, 'utf8'));
    const small = smallSnapshot(file);
    assert.equal(small.bills.length, full.bills.length, name);
    assert.deepEqual(Object.keys(small).sort(), Object.keys(full).sort(), name);
    for (let i = 0; i < full.bills.length; i++) {
      const before = full.bills[i];
      const slim = small.bills[i];
      for (const field of ['coauthors', 'sponsors', 'cosponsors', 'subjects'])
        if (Array.isArray(before[field]) && before[field].length === 0) assert.deepEqual(slim[field], [], `${name} ${before.id} ${field}`);
      const fullNorm = normalizeBill(before, full.author_profiles);
      const smallNorm = normalizeBill(slim, full.author_profiles);
      assert.ok(fullNorm && smallNorm, `${name} ${before.id} normalized`);
      for (const field of ['source_path', 'source_record', 'source_updated'])
        assert.equal(field in smallNorm, false, `${name} ${before.id} carried ${field}`);
      const expected = {...fullNorm};
      for (const field of ['source_path', 'source_record', 'source_updated']) delete expected[field];
      // Non-https text_versions html links are omitted; src reads html only through httpsUrl (ai/model.js).
      if (Array.isArray(expected.text_versions)) {
        expected.text_versions = expected.text_versions.map((version, n) => {
          const omitted = version && typeof version === 'object' && 'html' in version
            && smallNorm.text_versions?.[n] && !('html' in smallNorm.text_versions[n]);
          if (!omitted) return version;
          const {html, ...rest} = version;
          return rest;
        });
      }
      assert.deepEqual(smallNorm, expected, `${name} ${before.id}`);
      assert.equal(aiPrompt(smallNorm, []), aiPrompt(fullNorm, []), `${name} ${before.id} AI text`);
    }
  }
});

test('src never reads the omitted provenance fields and reads text_versions.html only as a link', () => {
  const files = [];
  const walk = dir => {
    for (const entry of readdirSync(dir, {withFileTypes: true})) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (/\.(?:js|mjs)$/.test(entry.name)) files.push(full);
    }
  };
  walk(path.join(ROOT, 'src'));
  const source = files.map(file => readFileSync(file, 'utf8')).join('\n');
  for (const field of ['source_path', 'source_record', 'source_updated'])
    assert.equal(source.includes(field), false, `src reads ${field}`);
  const withVersions = files.filter(file => readFileSync(file, 'utf8').includes('text_versions'));
  assert.deepEqual(withVersions.map(file => path.relative(ROOT, file).split(path.sep).join('/')),
    ['src/features/ai/model.js']);
});

function loadSnapshotFromApp() {
  const source = readFileSync(new URL('../src/app.js', import.meta.url), 'utf8');
  const match = source.match(/async function loadSnapshot\([^)]*\)\{[\s\S]*?\n\}/);
  assert.ok(match, 'loadSnapshot is defined in src/app.js');
  return new Function('fetch', 'timeoutSignal', 'httpError', 'normalized',
    `${match[0]}; return loadSnapshot;`)(fetch, () => undefined, httpError, normalizeBill);
}

const liveBill = n => ({id: `HB${n}`, title: 'Relating to water.', caption: 'Relating to water.'});
const liveSnapshot = (mode = 'official-ftp', count = 1000) => ({
  session: '90R', data_mode: mode, generated_at: '2026-11-12T00:00:00Z', author_profiles: {},
  bills: Array.from({length: count}, (_, i) => liveBill(i + 1)),
});
const bundledSnapshot = () => ({session: '90R', data_mode: 'bundled', generated_at: '2026-11-01T00:00:00Z', author_profiles: {}, bills: [liveBill(1)]});
const answer = (status, body) => ({ok: status >= 200 && status < 300, status, json: async () => body,
  body: {cancel: async () => {}}});
const timeout = () => Object.assign(new Error('timed out'), {name: 'TimeoutError'});

test('the app loads live/bills-app.json first and labels it as the live snapshot', async () => {
  const loadSnapshot = loadSnapshotFromApp();
  const seen = [];
  const app = liveSnapshot();
  const result = await loadSnapshot(async url => { seen.push(url); return answer(200, app); });
  assert.deepEqual(seen, ['./live/bills-app.json']);
  assert.equal(result.label, 'Live server snapshot');
  assert.equal(result.data, app);
  assert.equal(result.bills.length, 1000);
});

test('a 404 on bills-app.json falls through to live/bills.json, which is also validated and labelled live', async () => {
  const loadSnapshot = loadSnapshotFromApp();
  const seen = [];
  const live = liveSnapshot();
  let cancelled = 0;
  const missing = answer(404, null);
  missing.body = {cancel: async () => { cancelled++; }};
  const result = await loadSnapshot(async url => {
    seen.push(url);
    if (url === './live/bills-app.json') return missing;
    if (url === './live/bills.json') return answer(200, live);
    return answer(200, bundledSnapshot());
  });
  assert.deepEqual(seen, ['./live/bills-app.json', './live/bills.json']);
  assert.equal(cancelled, 1, 'the 404 body is released');
  assert.equal(result.label, 'Live server snapshot');
  assert.equal(result.data, live);
});

test('an invalid bills-app.json falls through to live/bills.json', async () => {
  const loadSnapshot = loadSnapshotFromApp();
  const seen = [];
  const live = liveSnapshot();
  const result = await loadSnapshot(async url => {
    seen.push(url);
    if (url === './live/bills-app.json') return answer(200, {...liveSnapshot(), session: '89R'});
    if (url === './live/bills.json') return answer(200, live);
    return answer(200, bundledSnapshot());
  });
  assert.deepEqual(seen, ['./live/bills-app.json', './live/bills.json']);
  assert.equal(result.label, 'Live server snapshot');
  assert.equal(result.data, live);
});

test('a timeout on bills-app.json goes straight to the bundled copy', async () => {
  const loadSnapshot = loadSnapshotFromApp();
  const seen = [];
  const bundled = bundledSnapshot();
  const result = await loadSnapshot(async url => {
    seen.push(url);
    if (url === './live/bills-app.json') throw timeout();
    if (url === './data/bills.json') return answer(200, bundled);
    throw Error('live/bills.json must be skipped after a timeout');
  });
  assert.deepEqual(seen, ['./live/bills-app.json', './data/bills.json']);
  assert.equal(result.label, 'Bundled fallback snapshot');
  assert.equal(result.data, bundled);
  assert.equal(result.bills.length, 1);
});

test('live/bills.json gets the live validation and an invalid live file falls to the bundled copy', async () => {
  const loadSnapshot = loadSnapshotFromApp();
  const seen = [];
  const bundled = bundledSnapshot();
  const result = await loadSnapshot(async url => {
    seen.push(url);
    if (url === './live/bills-app.json') return answer(404, null);
    if (url === './live/bills.json') return answer(200, liveSnapshot('official-ftp', 999));
    return answer(200, bundled);
  });
  assert.deepEqual(seen, ['./live/bills-app.json', './live/bills.json', './data/bills.json']);
  assert.equal(result.label, 'Bundled fallback snapshot');
  assert.equal(result.data, bundled);
});
