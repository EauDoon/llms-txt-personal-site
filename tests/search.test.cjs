const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('title-only search results omit unrelated body excerpts', async () => {
  const element = () => ({
    children: [], value: '', options: [{ value: '' }],
    append(child) { this.children.push(child); },
    replaceChildren(...children) { this.children = children; },
    addEventListener() {},
  });
  const controls = Object.fromEntries(['query', 'page-type', 'topic', 'search-results', 'search-status', 'search-recovery', 'search-retry', 'search-more']
    .map(id => ['#' + id, element()]));
  controls['#query'].form = element();
  const records = [
    { title: 'Needle title', text: 'Unrelated opening.', url: '/title.html', type: 'page',
      topic_keys: ['ffi'.repeat(80), '\u{1f600}'.repeat(80)] },
    { title: 'Body match', text: 'Contains needle in the body.', url: '/body.html', type: 'page', topic_keys: [] },
  ];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../template/search.js'), 'utf8'), {
    document: { querySelector: id => controls[id], createElement: element, createDocumentFragment: element },
    location: { href: 'https://example.test/search.html?q=needle' }, history: {},
    window: { addEventListener() {} }, URL, AbortController, TextDecoder, setTimeout, clearTimeout,
    fetch: async () => new Response(JSON.stringify(records)),
  });
  await new Promise(resolve => setImmediate(resolve));
  const results = controls['#search-results'].children[0].children;
  assert.equal(results.length, 2);
  assert.equal(results[0].children.length, 2);
  assert.equal(results[0].children[1].textContent, 'Core page');
  assert.equal(results[0].children[0].textContent, 'Needle title');
  assert.equal(results[1].children[1].textContent, 'Contains needle in the body.');
});

test('search excerpts start and end on whole words', async () => {
  const element = () => ({
    children: [], value: '', options: [{ value: '' }],
    append(child) { this.children.push(child); },
    replaceChildren(...children) { this.children = children; },
    addEventListener() {},
  });
  const controls = Object.fromEntries(['query', 'page-type', 'topic', 'search-results', 'search-status', 'search-recovery', 'search-retry', 'search-more']
    .map(id => ['#' + id, element()]));
  controls['#query'].form = element();
  const before = Array.from({ length: 60 }, (_, i) => 'before' + i).join(' ');
  const after = Array.from({ length: 60 }, (_, i) => 'after' + i).join(' ');
  const text = `${before} needle ${after}`;
  const unbroken = '\u6f6e'.repeat(300) + 'needle' + '\u6f6e'.repeat(300);
  const records = [
    { title: 'Spaced', text, url: '/spaced.html', type: 'page', topic_keys: [] },
    { title: 'Unbroken', text: unbroken, url: '/unbroken.html', type: 'page', topic_keys: [] },
  ];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../template/search.js'), 'utf8'), {
    document: { querySelector: id => controls[id], createElement: element, createDocumentFragment: element },
    location: { href: 'https://example.test/search.html?q=needle' }, history: {},
    window: { addEventListener() {} }, URL, AbortController, TextDecoder, setTimeout, clearTimeout,
    fetch: async () => new Response(JSON.stringify(records)),
  });
  await new Promise(resolve => setImmediate(resolve));
  const [spaced, long] = controls['#search-results'].children[0].children.map(item => item.children[1].textContent);
  assert.match(spaced, /^\u2026before\d+ .* needle .* after\d+\u2026$/);
  const words = new Set(text.split(' '));
  for (const word of spaced.replaceAll('\u2026', '').split(' ')) assert.ok(words.has(word), word);
  // Text without spaces keeps the plain cut instead of losing its context.
  assert.match(long, /^\u2026\u6f6e+needle\u6f6e+\u2026$/);
});
