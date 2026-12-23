const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

async function search(query, records, response, navigation = {}) {
  const element = () => ({
    set href(path) { this.address = new URL(path, location.href).href; },
    get href() { return this.address; },
    children: [], value: '', options: [{ value: '' }], listeners: {},
    setAttribute(name, value) { this[name] = value; },
    append(child) { this.children.push(child); },
    replaceChildren(...children) { this.children = children; },
    addEventListener(name, fn) { this.listeners[name] = fn; },
    focus() { document.activeElement = this; this.focused = true; },
    cloneNode() { return this; },
  });
  const controls = Object.fromEntries(['query', 'page-type', 'topic', 'search-results', 'search-status', 'search-recovery', 'search-retry', 'search-more']
    .map(id => ['#' + id, element()]));
  controls['#query'].form = element();
  const fallback = element();
  controls['#search-results'].children = [fallback];
  const listeners = {};
  const body = element();
  const location = {
    href: 'https://example.test/search.html?q=' + encodeURIComponent(query),
    get search() { return new URL(this.href).search; },
  };
  if (navigation.directoryHref) fallback.href = navigation.directoryHref;
  controls['#search-results'].querySelectorAll = () => [fallback];
  const history = {
    state: navigation.state,
    pushState(state, _, url) { this.state = state; location.href = url.href; },
    replaceState(state, _, url) { this.state = state; if (url) location.href = url.href; },
  };
  const document = { body, activeElement: body, querySelector: id => controls[id], createElement: element, createDocumentFragment: element };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../template/search.js'), 'utf8'), {
    document,
    location, history,
    window: {
      addEventListener(name, fn) { listeners[name] = fn; },
      performance: { getEntriesByType() { return [{ type: navigation.type }]; } },
    }, URL, AbortController, TextDecoder, setTimeout, clearTimeout,
    fetch: async () => typeof response === 'function' ? response() : response || new Response(JSON.stringify(records)),
  });
  await new Promise(resolve => setImmediate(resolve));
  return {
    controls, fallback, history, location, listeners, document,
    rows: () => controls['#search-results'].children[0].children,
    titles: () => controls['#search-results'].children[0].children.map(row => row.children[0].textContent),
  };
}
const record = (title, text = '', extra = {}) => ({title, text, url: '/' + encodeURIComponent(title) + '.html', type: 'page', topic_keys: [], ...extra});

test('oversized streamed search responses stop reading and preserve fallback', async () => {
  for (const length of [undefined, '1', String(21 * 1024 * 1024)]) {
    let reads = 0, cancelled = false;
    const body = new ReadableStream({
      pull(controller) { reads++; controller.enqueue(new Uint8Array(1024 * 1024)); },
      cancel() { cancelled = true; },
    }, { highWaterMark: 0 });
    const result = await search('', [], new Response(body, { headers: length ? { 'Content-Length': length } : {} }));
    assert.equal(reads, 21);
    assert.equal(cancelled, true);
    assert.equal(result.controls['#search-results'].children[0], result.fallback);
    assert.equal(result.controls['#search-retry'].hidden, false);
    assert.match(result.controls['#search-status'].textContent, /Search is unavailable/);
  }
});

test('streamed UTF-8 split across chunks remains searchable', async () => {
  const bytes = new TextEncoder().encode(JSON.stringify([record('Café')]));
  const offset = bytes.indexOf(0xc3) + 1;
  const body = new ReadableStream({ start(controller) {
    controller.enqueue(bytes.slice(0, offset)); controller.enqueue(bytes.slice(offset)); controller.close();
  } });
  assert.deepEqual((await search('cafe', [], new Response(body))).titles(), ['Café']);
});

test('accent-insensitive matching preserves readable original excerpts', async () => {
  const text = 'Opening '.repeat(30) + 'Café research in Zürich.';
  const result = await search('cafe zurich', [record('Notes', text), record('Other')]);
  assert.deepEqual(result.titles(), ['Notes']);
  assert.match(result.rows()[0].children[1].textContent, /Café research in Zürich/);
  assert.deepEqual((await search('CAFÉ', [record('Cafe\u0301')])).titles(), ['Cafe\u0301']);
});

test('phrases match displayed spaces while keeping the original excerpt and cell boundaries', async () => {
  const text = 'time   and   tide '.repeat(70) + '🌊 Café\u00a0du   Port at 20\u202fkm';
  const records = [record('Notes', text), record('Cells', 'Café\tdu Port'), record('Break', 'Café\ndu Port')];
  const result = await search('"cafe du port"', records);
  assert.deepEqual(result.titles(), ['Notes']);
  assert.ok(result.rows()[0].children[1].textContent.includes('🌊 Café\u00a0du   Port'));
  assert.deepEqual((await search('"20  km"', records)).titles(), ['Notes']);
  const fields = [record('Blue\u00a0sky'), record('Guide', '', {description: 'blue   sky'})];
  assert.deepEqual((await search('"blue sky"', fields)).titles(), ['Blue\u00a0sky', 'Guide']);
});

test('distant matches get a second passage while nearby terms share one', async () => {
  const text = 'Café platform. ' + 'Next stop. '.repeat(80) + 'North\u00a0gate is open.';
  const records = [record('Transit', text)];
  const result = await search('transit cafe platform "north gate"', records);
  const snippets = result.rows()[0].children;
  assert.ok(snippets[1].textContent.includes('Café platform.'));
  assert.ok(snippets[2].textContent.includes('North\u00a0gate is open.'));
  assert.equal(snippets[3].textContent, 'Core page');
  const nearby = await search('cafe platform café', records);
  assert.equal(nearby.rows()[0].children[2].textContent, 'Core page');
  assert.deepEqual((await search('cafe "northern gate"', records)).titles(), []);
});

test('pasted typographic quotes match an exact phrase without changing the saved search', async () => {
  const records = [record('Port', 'North gate direct'), record('Other', 'North station gate direct')];
  for (const q of ['“north gate” direct', '«north gate» direct']) {
    const session = await search(q, records);
    assert.deepEqual(session.titles(), ['Port']);
    assert.equal(session.controls['#query'].value, q);
    assert.equal(new URL(session.location.href).searchParams.get('q'), q);
  }
  assert.deepEqual((await search('“north gate”', [record('North', 'gate')])).titles(), []);
});

test('search combines independent words and respects quoted phrases', async () => {
  const records = [record('Alpha', 'Something beta'), record('Alpha beta'), record('Alpha only')];
  assert.deepEqual((await search('alpha beta', records)).titles(), ['Alpha beta', 'Alpha']);
  assert.deepEqual((await search('"alpha beta"', records)).titles(), ['Alpha beta']);
  assert.deepEqual((await search('"alpha beta', records)).titles(), ['Alpha beta']);
  assert.equal((await search('""', records)).titles().length, 3);
});

test('search ranks title matches first and preserves order for ties and empty queries', async () => {
  const records = [record('Background', 'needle'), record('Needle notes'), record('Needle examples')];
  assert.deepEqual((await search('needle', records)).titles(), ['Needle notes', 'Needle examples', 'Background']);
  assert.deepEqual((await search('', records)).titles(), ['Background', 'Needle notes', 'Needle examples']);
});

test('exact phrases stay within each authored search field', async () => {
  const records = [record('Alpha', 'Beta', {description:'Research', topics:['Methods', 'Practice']}),
    record('Whole phrase', 'Alpha beta', {description:'Research methods', topics:['Methods practice']})];
  for (const phrase of ['alpha beta', 'research methods', 'methods practice']) {
    assert.deepEqual((await search('"' + phrase + '"', records)).titles(), ['Whole phrase']);
    assert.equal((await search(phrase, records)).titles().length, 2);
  }
});

test('result descriptions and authored topics are searchable and rendered as text', async () => {
  const result = await search('methods', [record('Notes', 'Body', {
    type: 'article', description: 'Research methods <img>', topics: ['Lab notes'], topic_keys: ['lab notes'],
  })]);
  assert.deepEqual(result.titles(), ['Notes']);
  assert.equal(result.rows()[0].children[1].textContent, 'Research methods <img>');
  assert.equal(result.rows()[0].children[2].textContent, 'Writing · Lab notes');
  assert.deepEqual((await search('lab', [record('Notes', '', {topics: ['Lab notes']})])).titles(), ['Notes']);
});

test('large result sets expand in bounded batches and reset on a new query', async () => {
  const result = await search('', Array.from({length: 60}, (_, i) => record('Note ' + i)));
  assert.equal(result.rows().length, 25);
  const more = result.controls['#search-more'];
  assert.equal(more.hidden, false);
  more.listeners.click();
  assert.equal(result.rows().length, 50);
  assert.equal(result.rows()[25].children[0].focused, true);
  more.listeners.click();
  assert.equal(result.rows().length, 60);
  assert.equal(more.hidden, true);
  result.controls['#query'].value = 'Note 59';
  result.controls['#query'].listeners.input();
  assert.equal(result.rows().length, 1);
  result.controls['#query'].form.listeners.reset({preventDefault() {}});
  assert.equal(result.rows().length, 25);
  assert.equal(result.controls['#query'].focused, true);
});

test('builder-sized Unicode pages keep the index available', async () => {
  const text = '𠮷'.repeat(100000);
  const valid = await search('needle', [record('Needle', text)]);
  assert.deepEqual(valid.titles(), ['Needle']);
  const invalid = await search('', [record('Too long', text + 'a')]);
  assert.equal(invalid.controls['#search-results'].children[0], invalid.fallback);
});

test('source link points to the matching Markdown companion', async () => {
  const valid = await search('notes', [record('Notes', '', {source: '/Notes.md'})]);
  const link = valid.rows()[0].children.at(-1);
  assert.equal(link.href, 'https://example.test/Notes.md');
  assert.equal(link['aria-label'], 'Markdown source for Notes');
  const invalid = await search('', [record('Notes', '', {source: '/Other.md'})]);
  assert.equal(invalid.controls['#search-results'].children[0], invalid.fallback);
});

test('search stays usable when the browser cannot update the address', async () => {
  const result = await search('Pine', [record('Pine'), record('Brook', '', { type: 'article' })]);
  const { controls, history, location } = result;
  const query = controls['#query'];
  const status = controls['#search-status'];
  const replace = history.replaceState;
  history.replaceState = () => { throw new Error('History unavailable'); };
  history.pushState = () => {};
  query.value = 'Brook';
  query.listeners.input();
  assert.deepEqual(result.titles(), ['Brook']);
  assert.match(status.textContent, /1 matching page.*address/);
  controls['#page-type'].value = 'page';
  controls['#page-type'].listeners.change();
  assert.deepEqual(result.titles(), []);
  assert.match(status.textContent, /No pages match.*address/);
  query.form.listeners.reset({ preventDefault() {} });
  assert.equal(query.focused, true);
  assert.equal(result.rows().length, 2);
  assert.match(status.textContent, /address/);
  assert.equal(new URL(location.href).searchParams.get('q'), 'Pine');
  history.replaceState = replace;
  query.value = 'Brook';
  query.listeners.input();
  assert.equal(new URL(location.href).searchParams.get('q'), 'Brook');
  assert.equal(status.textContent, '1 matching page.');
});

test('fragment navigation preserves expanded results and a search ahead of the address', async () => {
  const result = await search('', Array.from({ length: 31 }, (_, i) => record('Note ' + i)));
  const { controls, history, location, listeners } = result;
  const query = controls['#query'];
  query.value = 'Note';
  query.listeners.input();
  controls['#search-more'].listeners.click();
  location.href += '#main-content';
  listeners.popstate();
  assert.equal(result.rows().length, 31);

  history.replaceState = () => {};
  query.value = 'Note 30';
  query.listeners.input();
  location.href = location.href.split('#')[0];
  listeners.popstate();
  assert.equal(query.value, 'Note 30');
  assert.deepEqual(result.titles(), ['Note 30']);
  assert.match(controls['#search-status'].textContent, /address/);

  location.href = 'https://example.test/search.html?q=Note+29';
  listeners.popstate();
  assert.equal(query.value, 'Note 29');
  assert.deepEqual(result.titles(), ['Note 29']);
  assert.doesNotMatch(controls['#search-status'].textContent, /address/);
});

test('returning from a result restores the expanded batch only on document history navigation', async () => {
  const records = Array.from({ length: 57 }, (_, i) => record('Note ' + i));
  const first = await search('Note', records);
  const address = first.location.href;
  const more = first.controls['#search-more'];
  more.listeners.click();
  more.listeners.click();
  const open = { target: { closest: () => first.rows()[50].children[0] } };
  first.controls['#search-results'].listeners.click(open);
  assert.equal(first.location.href, address);
  const state = first.history.state;
  const back = await search('Note', records, undefined, { state, type: 'back_forward' });
  assert.equal(back.rows().length, 57);
  assert.equal(back.controls['#search-more'].hidden, true);
  assert.equal(back.rows()[25].children[0].focused, undefined);
  assert.equal(back.rows()[50].children[0].focused, true);
  back.controls['#query'].listeners.input();
  assert.equal(back.rows().length, 25);
  for (const type of ['navigate', 'reload']) {
    assert.equal((await search('Note', records, undefined, { state, type })).rows().length, 25);
  }
  first.history.replaceState = () => { throw new Error('History unavailable'); };
  assert.doesNotThrow(() => first.controls['#search-results'].listeners.click(open));
});

test('Back follows a moved article or source across batches without selecting a replacement', async () => {
  const notes = Array.from({ length: 80 }, (_, i) => record('Note ' + i));
  notes[49].source = '/Note%2049.md';
  const additions = [record('Note A'), record('Note B'), record('Note C')];
  for (const child of [0, 2]) {
    const first = await search('Note', notes);
    first.controls['#search-more'].listeners.click();
    const link = first.rows()[49].children[child];
    first.controls['#search-results'].listeners.click({ target: { closest: () => link } });
    const navigation = { state: first.history.state, type: 'back_forward' };
    const back = await search('Note', additions.concat(notes), undefined, navigation);
    assert.equal(back.rows().length, 75);
    assert.equal(back.rows()[52].children[child].focused, true);
    back.controls['#search-more'].listeners.click();
    assert.equal(back.rows().length, 83);
    assert.equal(back.rows()[75].children[0].focused, true);

    const removed = await search('Note', notes.filter(note => note !== notes[49]), undefined, navigation);
    assert.equal(removed.rows().length, 50);
    assert.equal(removed.rows().some(row => row.children.some(element => element.focused)), false);
  }
});

test('Retry keeps the restored link or the control chosen while loading', async () => {
  const notes = Array.from({ length: 60 }, (_, i) => record('Note ' + i));
  for (const scenario of ['return', 'filter', 'fresh']) {
    let finish;
    const retry = new Promise(resolve => { finish = resolve; });
    let requests = 0;
    const fetchIndex = () => requests++ === 0 ? new Response(null, { status: 503 }) : retry;
    const state = { searchReturn: { limit: 50, href: 'https://example.test/Note%2052.html' } };
    const result = await search('Note', notes, fetchIndex,
      scenario === 'fresh' ? {} : { state, type: 'back_forward' });
    const { controls, document } = result;
    const button = controls['#search-retry'];
    assert.equal(button.hidden, false);
    const loading = button.listeners.click();
    if (scenario === 'filter') {
      controls['#page-type'].focus();
      controls['#page-type'].value = 'page';
      controls['#page-type'].listeners.change();
    }
    finish(new Response(JSON.stringify(notes)));
    await loading;
    assert.equal(button.hidden, true);
    assert.equal(result.rows().length, scenario === 'return' ? 60 : 25);
    const expected = scenario === 'return' ? result.rows()[52].children[0]
      : controls[scenario === 'filter' ? '#page-type' : '#query'];
    assert.equal(document.activeElement, expected);
  }
});

test('a focused directory link survives a delayed index or stays put after a failed load', async () => {
  const notes = Array.from({ length: 60 }, (_, i) => record('Note ' + i, '', { source: '/Note%20' + i + '.md' }));
  for (const mode of ['success', 'removed', 'unavailable']) {
    let finish;
    const pending = new Promise(resolve => { finish = resolve; });
    const result = await search('Note', notes, () => pending);
    const { controls, document, fallback } = result;
    fallback.href = notes[52].source;
    fallback.focus();
    controls['#search-results a:focus'] = fallback;
    // Removing a focused link returns focus to the document body.
    const list = controls['#search-results'];
    const render = list.replaceChildren.bind(list);
    list.replaceChildren = (...children) => {
      if (document.activeElement === fallback) document.activeElement = document.body;
      render(...children);
    };
    finish(mode === 'unavailable' ? new Response(null, { status: 503 })
      : new Response(JSON.stringify(mode === 'removed' ? notes.slice(0, 40) : notes)));
    await new Promise(resolve => setImmediate(resolve));
    if (mode === 'success') {
      assert.equal(result.rows().length, 60);
      assert.equal(document.activeElement, result.rows()[52].children.at(-1));
    } else {
      assert.equal(document.activeElement, mode === 'removed' ? controls['#query'] : fallback);
    }
  }
});

test('Back follows a directory link selected before the index becomes available', async () => {
  const notes = Array.from({ length: 70 }, (_, i) => record('Note ' + i));
  notes[62].source = '/Note%2062.md';
  const unavailable = () => new Response(null, { status: 503 });
  const first = await search('Note', notes, unavailable);
  const address = first.location.href;
  first.fallback.href = notes[62].source;
  const open = { target: { closest: () => first.fallback } };
  first.controls['#search-results'].listeners.click({ ...open, ctrlKey: true });
  assert.equal(first.history.state, undefined);
  first.controls['#search-results'].listeners.click(open);
  assert.equal(first.location.href, address);
  const state = first.history.state;
  const back = await search('Note', notes, undefined, { state, type: 'back_forward' });
  assert.equal(back.rows().length, 70);
  assert.equal(back.document.activeElement.href, first.fallback.href);
  const offline = await search('Note', notes, unavailable,
    { state, type: 'back_forward', directoryHref: notes[62].source });
  assert.equal(offline.document.activeElement, offline.fallback);
  const reload = await search('Note', notes, undefined, { state, type: 'reload' });
  assert.equal(reload.rows().length, 25);
});

test('Back restores the first batch selection even when it moves to the next batch', async () => {
  const notes = Array.from({ length: 60 }, (_, i) => record('Note ' + i));
  notes[24].source = '/Note%2024.md';
  for (const child of [0, 2]) {
    const first = await search('Note', notes);
    const link = first.rows()[24].children[child];
    first.controls['#search-results'].listeners.click({ target: { closest: () => link } });
    const state = first.history.state;
    const later = [record('Note A'), ...notes];
    const back = await search('Note', later, undefined, { state, type: 'back_forward' });
    assert.equal(back.rows().length, 50);
    assert.equal(back.document.activeElement.href, link.href);
    assert.equal((await search('Note', later, undefined, { state, type: 'reload' })).rows().length, 25);
  }
});

test('excerpts show the complete phrase and keep Unicode intact at both edges', async () => {
  const phrase = 'Cafe\u0301 '.repeat(30) + 'finale\u0301';
  const cases = [
    ['"' + 'cafe '.repeat(30) + 'finale"', 'x'.repeat(90) + phrase + ' more', phrase],
    ['find', '📖' + 'a'.repeat(59) + 'find' + 'b'.repeat(115) + '🔍', 'find'],
  ];
  for (const [query, body, expected] of cases) {
    const result = await search(query, [record('Entry', body)]);
    const excerpt = result.rows()[0].children[1].textContent;
    assert.ok(excerpt.includes(expected), excerpt);
    assert.equal(excerpt, Buffer.from(excerpt).toString());
  }
});

test('an empty intersection offers only effective filter changes and keeps the phrase', async () => {
  const records = [record('Map', 'North gate'),
    record('Train', 'North gate', {type: 'article', topic_keys: ['rail']}),
    record('Boat', 'North gate', {type: 'article', topic_keys: ['water']}),
    record('Other', 'North exit', {type: 'page', topic_keys: ['rail']})];
  const result = await search('"north gate"', records);
  const {controls, location, listeners} = result;
  const type = controls['#page-type'], topic = controls['#topic'];
  type.options.push({value: 'page'});
  topic.options.push({value: 'rail'});
  type.value = 'page';
  topic.value = 'rail';
  topic.listeners.change();
  const original = location.href;
  assert.deepEqual(controls['#search-recovery'].children.map(button => button.textContent), ['Clear page type (1 page)', 'Clear topic (1 page)']);
  controls['#search-recovery'].children[0].listeners.click();
  assert.deepEqual(result.titles(), ['Train']);
  assert.equal(topic.value, 'rail');
  assert.equal(new URL(location.href).searchParams.get('q'), '"north gate"');
  assert.equal(result.document.activeElement, type);
  location.href = original;
  listeners.popstate();
  controls['#search-recovery'].children[1].listeners.click();
  assert.deepEqual(result.titles(), ['Map']);
  assert.equal(type.value, 'page');
  assert.equal(topic.value, '');
});

test('offer a combined reset only if neither filter alone works', async () => {
  const result = await search('ticket', [record('Train ticket', '', {type: 'article'}),
    record('Boat ticket', '', {type: 'article'})]);
  const controls = result.controls;
  controls['#page-type'].value = 'page';
  controls['#topic'].value = 'air';
  controls['#topic'].listeners.change();
  assert.deepEqual(controls['#search-recovery'].children.map(button => button.textContent), ['Clear both filters (2 pages)']);
  controls['#search-recovery'].children[0].listeners.click();
  assert.deepEqual(result.titles(), ['Train ticket', 'Boat ticket']);
  controls['#topic'].value = 'air';
  controls['#query'].value = 'absent';
  controls['#query'].listeners.input();
  assert.deepEqual(result.rows(), []);
  assert.equal(controls['#search-recovery'].hidden, true);
});

test('recover a query by removing one term, preserving filters, phrases and history', async () => {
  const article = {type: 'article', topic_keys: ['travel']};
  const result = await search('"North gate" train ferry', [
    record('Tour', 'North gate train', article),
    record('Express', 'North gate train', article),
    record('Rail', 'ferry train', article),
    record('Other topic', 'North gate ferry', {type: 'article'}),
    record('Other type', 'North gate ferry', {topic_keys: ['travel']}),
    record('Split', 'North station gate train', article),
  ]);
  const {controls, location, listeners} = result;
  const type = controls['#page-type'], topic = controls['#topic'], query = controls['#query'];
  type.options.push({value: 'article'});
  topic.options.push({value: 'travel'});
  type.value = 'article';
  topic.value = 'travel';
  topic.listeners.change();
  const original = location.href;
  const buttons = () => controls['#search-recovery'].children;
  assert.deepEqual(buttons().map(b => b.textContent), ['Remove “North gate” (1 page)', 'Remove “ferry” (2 pages)']);
  buttons()[1].listeners.click();
  assert.equal(query.value, '"North gate" train');
  assert.equal(result.document.activeElement, query);
  assert.deepEqual(result.titles(), ['Tour', 'Express']);
  assert.equal(new URL(location.href).searchParams.get('q'), query.value);
  assert.equal(controls['#search-recovery'].hidden, true);
  location.href = original;
  listeners.popstate();
  assert.equal(query.value, '"North gate" train ferry');
  buttons()[0].listeners.click();
  assert.deepEqual(result.titles(), ['Rail']);
  assert.equal(type.value, 'article');
  assert.equal(topic.value, 'travel');
});

test('recover an empty search by relaxing one term and one filter together', async () => {
  const session = await search('"north gate" express', [
    record('Port', 'north gate direct', {type: 'article', topic_keys: ['boats']}),
    record('Lane', 'north gate direct', {topic_keys: ['travel']}),
    record('Wrong on both', 'north gate direct', {topic_keys: ['boats']}),
    record('Two missing terms', 'north station gate', {type: 'article', topic_keys: ['travel']}),
  ]);
  const {controls, location, listeners} = session;
  const type = controls['#page-type'], topic = controls['#topic'], query = controls['#query'];
  type.options.push({value: 'article'});
  topic.options.push({value: 'travel'});
  type.value = 'article';
  topic.value = 'travel';
  topic.listeners.change();
  const original = location.href;
  const buttons = () => controls['#search-recovery'].children;
  assert.deepEqual(buttons().map(b => b.textContent), [
    'Remove “express” and clear page type (1 page)', 'Remove “express” and clear topic (1 page)',
  ]);
  buttons()[1].listeners.click();
  assert.deepEqual(session.titles(), ['Port']);
  assert.equal(type.value, 'article');
  assert.equal(topic.value, '');
  assert.equal(query.value, '"north gate"');
  assert.equal(session.document.activeElement, query);
  location.href = original;
  listeners.popstate();
  buttons()[0].listeners.click();
  assert.deepEqual(session.titles(), ['Lane']);
  assert.equal(topic.value, 'travel');
  assert.equal(type.value, '');
});

test('recover only a real single omission, even with adjacent or unfinished quotes', async () => {
  const {controls, titles} = await search('train"wrong stop"seat', [record('Train seat')]);
  const buttons = () => controls['#search-recovery'].children;
  const query = controls['#query'];
  buttons()[0].listeners.click();
  assert.equal(query.value, 'train seat');
  assert.deepEqual(titles(), ['Train seat']);
  for (const text of ['wrong', 'train wrong missing', 'train wrong wrong', '"" wrong', 'train']) {
    query.value = text;
    query.listeners.input();
    assert.equal(buttons().length, 0);
  }
  query.value = 'train "wrong stop';
  query.listeners.input();
  assert.equal(buttons()[0].textContent, 'Remove “wrong stop” (1 page)');
  buttons()[0].listeners.click();
  assert.equal(query.value, 'train');
});

test('relax one isolated quoted phrase explicitly under active filters, with Back', async () => {
  const s = await search('“north gate”', [
    record('Station', 'north station gate', {type: 'article', topic_keys: ['travel']}),
    record('North', 'gate'),
    record('South', 'gate', {type: 'article', topic_keys: ['travel']}),
  ]);
  const {controls, location, listeners} = s;
  const topic = controls['#topic'];
  topic.options.push({value: 'travel'});
  topic.value = 'travel';
  topic.listeners.change();
  const before = location.href;
  const buttons = () => controls['#search-recovery'].children;
  assert.deepEqual(s.titles(), []);
  assert.deepEqual(buttons().map(b => b.textContent), ['Search for the words separately (1 page)']);
  buttons()[0].listeners.click();
  assert.deepEqual(s.titles(), ['Station']);
  assert.equal(topic.value, 'travel');
  assert.equal(controls['#query'].value, 'north gate');
  location.href = before;
  listeners.popstate();
  assert.deepEqual(s.titles(), []);
  assert.equal(controls['#query'].value, '“north gate”');
  const exact = await search('"north gate"', [record('Exact', 'north gate')]);
  assert.equal(exact.controls['#search-recovery'].children.length, 0);
});

test('exclude words or complete phrases, with a literal fallback and recovery', async () => {
  const records = [record('Station', 'city train'), record('Port', 'city late train'),
    record('Airport', 'city late plane'), record('Outskirts', 'city -train')];
  assert.deepEqual((await search('city -“late train”', records)).titles(), ['Station', 'Airport', 'Outskirts']);
  assert.deepEqual((await search('city -train', records)).titles(), ['Airport']);
  assert.deepEqual((await search('city "-train"', records)).titles(), ['Outskirts']);
  assert.deepEqual((await search('city -late -train', records)).titles(), []);
  assert.deepEqual((await search('city -', records)).titles(), ['Outskirts']);
  const session = await search('city -train', records.slice(0, 2));
  const button = session.controls['#search-recovery'].children.find(b => b.textContent === 'Remove exclusion “train” (2 pages)');
  assert.ok(button);
  button.listeners.click();
  assert.equal(session.controls['#query'].value, 'city');
  assert.deepEqual(session.titles(), ['Station', 'Port']);
});

test('use published paths and exact filenames alone, with exclusions or with other terms', async () => {
  const records = [
    record('Station', 'train', {url:'/writing/june.html', source:'/writing/june.md', type:'article'}),
    record('City', 'train', {url:'/june.html', source:'/june.md'}),
    record('Port', 'boat', {url:'/writing/late-june.html'}),
  ];
  for (const term of ['writing/june.md', '/writing/june.html', 'train writing/june.html']) {
    assert.deepEqual((await search(term, records)).titles(), ['Station']);
  }
  assert.deepEqual((await search('june.md', records)).titles(), ['Station', 'City']);
  assert.deepEqual((await search('/june.md', records)).titles(), ['City']);
  assert.deepEqual((await search('train -writing/june.md', records)).titles(), ['City']);
  for (const term of ['une.html', 'writing/june', 'late-june.md', 'https://other.example/june.md']) {
    assert.deepEqual((await search(term, records)).titles(), []);
  }
});

test('relax a phrase without losing adjacent terms, exclusions or topic, with Back', async () => {
  const travel = {topic_keys: ['travel']};
  const records = [record('Station', 'city north station gate', travel), record('Pier', 'city north pier gate closed', travel),
    record('Field', 'city gate north'), record('Port', 'city north', travel), record('Airport', 'gate north', travel)];
  const s = await search('city«north gate» -closed', records);
  const {controls, location, listeners} = s;
  const topic = controls['#topic'];
  topic.options.push({value: 'travel'});
  topic.value = 'travel';
  topic.listeners.change();
  const before = location.href;
  const buttons = () => controls['#search-recovery'].children;
  assert.deepEqual(s.titles(), []);
  assert.deepEqual(buttons().map(b => b.textContent), [
    'Search “north gate” as separate words (1 page)', 'Remove “north gate” (2 pages)']);
  buttons()[0].listeners.click();
  assert.deepEqual(s.titles(), ['Station']);
  assert.equal(topic.value, 'travel');
  assert.equal(controls['#query'].value, 'city north gate -closed');
  location.href = before;
  listeners.popstate();
  assert.deepEqual(s.titles(), []);
  assert.equal(controls['#query'].value, 'city«north gate» -closed');
  for (const query of ['city "north -closed"', 'city "south gate"', 'city -"gate north" -north']) {
    const other = await search(query, records);
    assert.equal(other.controls['#search-recovery'].children.some(b => b.textContent.includes('separate words')), false);
  }
});
