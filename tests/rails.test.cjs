const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {summarize} = require('../docs/rails.js');
const data = JSON.parse(fs.readFileSync(new URL('../data/rails/evidence.json', `file://${__filename}`)));

// Isolate review timing from future editorial revisions.
for (const record of data.records) record.reviewed_at = '2026-12-19';

test('static source works without generated runtime with explicit coverage counts', () => {
  const result = summarize(data, '2027-01-19');
  assert.equal(result.stage_counts['limited-production'], 3);
  assert.equal(result.stage_counts['recurring-production'], 0);
  assert.equal(result.category_counts['payment-settlement'], 1);
  assert.equal(result.category_counts['securities-collateral'], 1);
  assert.equal(result.overdue_reviews, 3);
  assert.equal(result.records[0].review_due, '2027-01-18');
  assert.equal(result.records[0].volume.value, null);
});

test('static renderer rejects unsupported production claims', () => {
  const changed = structuredClone(data);
  changed.records[0].stage = 'recurring-production';
  assert.throws(() => summarize(changed, '2026-12-19'), /Unsupported recurring/);
});

test('review overdue boundary and paused stage are not promoted by time', () => {
  assert.equal(summarize(data, '2027-01-18').overdue_reviews, 0);
  assert.equal(summarize(data, '2027-01-19').overdue_reviews, 3);
  const changed = structuredClone(data);
  changed.records[0].stage = 'paused';
  assert.equal(summarize(changed, '2030-01-01').stage_counts.paused, 1);
});

test('dashboard loads its data when the chart library is missing', () => {
  const vm = require('node:vm');
  const path = require('node:path');
  const docs = path.join(__dirname, '../docs');
  const requested = [];
  vm.runInNewContext(fs.readFileSync(path.join(docs, 'dashboard.js'), 'utf8'), {
    document: {readyState: 'complete'},
    fetch: (url) => { requested.push(url); return new Promise(() => {}); },
  });
  assert.ok(requested.includes('data/adoption/layers.json'));
  assert.ok(requested.includes('data/regulatory/genius_act.json'));
});

test('dashboard scripts are served from this repository', () => {
  const path = require('node:path');
  const docs = path.join(__dirname, '../docs');
  const sources = [...fs.readFileSync(path.join(docs, 'index.html'), 'utf8').matchAll(/<script[^>]*\ssrc="([^"]+)"/g)].map((m) => m[1]);
  assert.ok(sources.length >= 3);
  for (const src of sources) assert.ok(!/^(https?:)?\/\//.test(src) && fs.existsSync(path.join(docs, src)), src);
});
