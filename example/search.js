"use strict";
(() => {
  const query = document.querySelector("#query");
  const type = document.querySelector("#page-type");
  const topic = document.querySelector("#topic");
  const results = document.querySelector("#search-results");
  const status = document.querySelector("#search-status");
  const recovery = document.querySelector("#search-recovery");
  const retry = document.querySelector("#search-retry");
  const more = document.querySelector('#search-more');
  const fallback = Array.from(results.children);
  let indexed = null;
  let loading = false;
  let visible = 25;
  let returnHref = null;
  let addressStale = false;
  let lastSearch = location.search;
  const normalize = text => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().replace(/\p{Zs}+/gu, ' ');

  function excerpt(text, offset, length) {
    // Translate both ends of the normalized match back to authored text.
    let normalized = 0, start = 0, end = 0;
    let previousSpace = false;
    for (const char of text) {
      const folded = normalize(char);
      const width = folded === ' ' && previousSpace ? 0 : folded.length;
      if (folded) previousSpace = folded === ' ';
      if (normalized >= offset + length && width) break;
      if (normalized < offset || (normalized === offset && !width)) start += char.length;
      normalized += width;
      end += char.length;
    }
    // Keep the usual context, extending it for a long phrase. Never split
    // a surrogate pair or leave a trailing accent outside the excerpt.
    let left = Math.max(0, start - 60);
    let right = Math.max(end, left + 180);
    if (/[\uDC00-\uDFFF]/.test(text.charAt(left))) left--;
    if (/[\uDC00-\uDFFF]/.test(text.charAt(right))) right++;
    const marks = /^\p{M}+/u.exec(text.slice(right));
    if (marks) right += marks[0].length;
    // Start and end on whole words when a space is near the cut.
    if (left) {
      const gap = text.slice(left, start).search(/\s/);
      if (gap >= 0 && gap < 24) left += gap + 1;
    }
    if (right < text.length && !/\s/.test(text.charAt(right))) {
      const cut = text.slice(end, right).search(/\s\S*$/);
      if (cut > 0 && right - end - cut < 24) right = end + cut;
    }
    return (left ? "…" : "") + text.slice(left, right).trim() + (right < text.length ? "…" : "");
  }

  function restoreState() {
    visible = 25;
    returnHref = null;
    lastSearch = location.search;
    addressStale = false;
    const params = new URL(location.href).searchParams;
    query.value = (params.get("q") || "").slice(0, 200);
    for (const [control, key] of [[type, "type"], [topic, "topic"]]) {
      const value = params.get(key) || "";
      control.value = Array.from(control.options).some(option => option.value === value) ? value : "";
    }
  }

  function saveState(mode) {
    const url = new URL(location.href);
    for (const [key, value] of [["q", query.value.slice(0, 200)], ["type", type.value], ["topic", topic.value]]) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    try {
      if (url.href !== location.href) history[mode + "State"](null, "", url);
    } catch {
      // Browsers can throttle frequent history writes. Keep filtering locally.
    }
    lastSearch = location.search;
    addressStale = url.href !== location.href;
  }

  function canRestoreFocus() {
    return document.activeElement === document.body || document.activeElement === retry;
  }

  function search(mode, expand = false) {
    const previous = visible;
    if (expand) visible += 25;
    else if (mode) {
      visible = 25;
      returnHref = null;
    }
    if (mode) saveState(mode);
    if (!indexed) return;
    const text = query.value.slice(0, 200);
    // Paired typographic quotes occupy the same number of code units as
    // straight ones, so recovery can still slice the original query.
    const phrased = text.replace(/“([^”"]*)”|«([^»"]*)»/gu, (_, curved, angled) => '"' + (curved ?? angled) + '"');
    function parse(input) {
      return Array.from(input.matchAll(/(-(?=\S))?(?:"([^"]*)"?|([^\s"]+))/g), match => {
        const label = (match[2] ?? match[3]).trim();
        return { label, term: normalize(label), excluded: !!match[1], phrase: match[2] !== undefined,
          start: match.index, end: match.index + match[0].length };
      }).filter(token => token.term);
    }
    const tokens = parse(phrased);
    const terms = tokens.filter(token => !token.excluded).map(token => token.term);
    const accepts = (record, token) => (record.paths.includes(token.term)
      || record.fields.some(field => field.includes(token.term))) !== token.excluded;
    const matches = indexed.filter(record => tokens.every(token => accepts(record, token)));
    const matchesType = record => !type.value || record.type === type.value;
    const matchesTopic = record => !topic.value || record.topic_keys.includes(topic.value);
    const found = matches.filter(record => matchesType(record) && matchesTopic(record));
    const score = record => terms.filter(term => record.titleTerms.includes(term)).length;
    found.sort((a, b) => score(b) - score(a));
    if (returnHref && found.length > visible) {
      // New publications can push the link beyond its original batch.
      const matchesReturn = path => new URL(path, location.href).href === returnHref;
      const position = found.findIndex(record => matchesReturn(record.url)
        || (record.source && matchesReturn(record.source)));
      if (position >= visible) visible = (Math.floor(position / 25) + 1) * 25;
    }
    const fragment = document.createDocumentFragment();
    let firstNew, returning;
    for (const [index, record] of found.slice(0, visible).entries()) {
      const li = document.createElement("li");
      const link = document.createElement("a");
      link.href = record.url;
      if (link.href === returnHref) returning = link;
      link.textContent = record.title;
      if (expand && index === previous) firstNew = link;
      li.append(link);
      // Show a second passage only for a body match outside the first.
      let firstPassage = "";
      for (const term of terms) {
        if (firstPassage.includes(term)) continue;
        const offset = record.bodyTerms.indexOf(term);
        if (offset < 0) continue;
        const paragraph = document.createElement("p");
        paragraph.textContent = excerpt(record.text, offset, term.length);
        li.append(paragraph);
        if (firstPassage) break;
        firstPassage = normalize(paragraph.textContent);
      }
      if (record.description) {
        const description = document.createElement('p');
        description.textContent = record.description;
        li.append(description);
      }
      const context = document.createElement('p');
      context.textContent = [record.type === 'article' ? 'Writing' : 'Core page', ...(record.topics || [])].join(' · ');
      li.append(context);
      if (record.source && record.source !== record.url) {
        const source = document.createElement("a");
        source.href = record.source;
        if (source.href === returnHref) returning = source;
        source.textContent = "Markdown source";
        source.setAttribute("aria-label", "Markdown source for " + record.title);
        li.append(source);
      }
      fragment.append(li);
    }
    recovery?.replaceChildren();
    let recoveryHint = "";
    if (recovery && !found.length) {
      function offer(label, count, control, change) {
        if (!count) return;
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = `${label} (${count} ${count === 1 ? "page" : "pages"})`;
        button.addEventListener("click", () => {
          change();
          search("push");
          control.focus();
        });
        recovery.append(button);
      }
      if (matches.length) {
        const withoutType = matches.filter(matchesTopic).length;
        const withoutTopic = matches.filter(matchesType).length;
        offer("Clear page type", withoutType, type, () => { type.value = ""; });
        offer("Clear topic", withoutTopic, topic, () => { topic.value = ""; });
        if (!withoutType && !withoutTopic) {
          offer("Clear both filters", matches.length, type, () => { type.value = topic.value = ""; });
        }
        recoveryHint = "No pages match these filters. Keep your search and change the filters below.";
      } else if (tokens.length === 1 && tokens[0].phrase && !tokens[0].excluded) {
        const words = parse(tokens[0].label);
        if (words.length > 1 && words.every(word => !word.excluded && !word.phrase)) {
          const count = indexed.filter(record => matchesType(record) && matchesTopic(record)
            && words.every(word => accepts(record, word))).length;
          offer("Search for the words separately", count, query, () => { query.value = tokens[0].label; });
          if (count) recoveryHint = "No exact phrase found. Search for all the words in any order.";
        }
      } else if (tokens.length > 1) {
        // Count exact one-term omissions separately from omissions that
        // also need one filter lifted. Prefer a single change when possible.
        const relax = tokens.map(token => {
          if (!token.phrase || token.excluded) return null;
          const words = parse(token.label);
          if (words.length < 2 || words.some(word => word.excluded || word.phrase)) return null;
          const value = [text.slice(0, token.start).trimEnd(), token.label, text.slice(token.end).trimStart()]
            .filter(Boolean).join(" ");
          return { words, value, count: 0 };
        });
        const counts = tokens.map(() => 0);
        const clearType = tokens.map(() => 0);
        const clearTopic = tokens.map(() => 0);
        for (const record of indexed) {
          const wrongType = !matchesType(record), wrongTopic = !matchesTopic(record);
          if (wrongType && wrongTopic) continue;
          const first = tokens.findIndex(token => !accepts(record, token));
          if (first < 0 || !tokens.every((token, i) => i <= first || accepts(record, token))) continue;
          const group = wrongType ? clearType : wrongTopic ? clearTopic : counts;
          group[first]++;
          const option = relax[first];
          if (group === counts && option && option.words.every(word => accepts(record, word))) option.count++;
        }
        const single = counts.some(Boolean);
        tokens.forEach(({ label, start, end, excluded }, i) => {
          const action = excluded ? "Remove exclusion" : "Remove";
          const remove = () => {
            // Separate adjacent words even when the removed phrase had no surrounding spaces.
            query.value = [text.slice(0, start).trimEnd(), text.slice(end).trimStart()].join(" ").trim();
          };
          const option = relax[i];
          if (option) {
            offer(`Search “${label}” as separate words`, option.count, query, () => { query.value = option.value; });
          }
          if (single) {
            offer(`${action} “${label}”`, counts[i], query, remove);
          } else {
            offer(`${action} “${label}” and clear page type`, clearType[i], query, () => {
              remove();
              type.value = "";
            });
            offer(`${action} “${label}” and clear topic`, clearTopic[i], query, () => {
              remove();
              topic.value = "";
            });
          }
        });
        if (relax.some(option => option?.count)) recoveryHint = "No pages match. Try separate words or remove a term.";
        else if (single) recoveryHint = "No pages match. Remove one search term below to see results.";
        else if (clearType.some(Boolean) || clearTopic.some(Boolean)) {
          recoveryHint = "No pages match. Remove a term and clear one filter below to see results.";
        }
      }
    }
    if (recovery) recovery.hidden = !recoveryHint;
    results.replaceChildren(fragment);
    if (firstNew) firstNew.focus();
    if (returning && canRestoreFocus()) returning.focus();
    returnHref = null;
    more.hidden = visible >= found.length;
    status.textContent = found.length ? `${found.length} matching page${found.length === 1 ? "" : "s"}.`
      : recoveryHint || "No pages match. Try a shorter phrase or clear search.";
    if (found.length > 25) status.textContent += ` Showing ${Math.min(visible, found.length)}.`;
    if (addressStale) status.textContent += " The page address does not reflect this search.";
  }

  async function load(isRetry = false) {
    if (loading) return;
    loading = true;
    retry.disabled = true;
    status.textContent = "Loading search. Published page links remain available below.";
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch("/search-index.json", { credentials: "omit", cache: "no-store", signal: controller.signal });
      if (!response.ok) throw new Error("Search index unavailable");
      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8", { fatal: true });
      let text = "", bytes = 0;
      try {
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          bytes += value.byteLength;
          if (bytes > 20 * 1024 * 1024) throw new Error("Search index exceeds the limit");
          text += decoder.decode(value, { stream: true });
        }
        text += decoder.decode();
      } catch (error) {
        controller.abort();
        await reader.cancel().catch(() => {});
        throw error;
      } finally {
        reader.releaseLock();
      }
      const records = JSON.parse(text);
      if (!Array.isArray(records) || records.length > 5000 || records.some(record =>
        !record || typeof record.title !== "string" || typeof record.text !== "string" || (record.text.length > 100000 && (record.text.length > 200000 || [...record.text].length > 100000))
        || typeof record.url !== "string" || !/^\/(?!\/)[^\\\s]*$/.test(record.url)
        || (record.source !== undefined && (typeof record.source !== "string"
          || record.source !== record.url.replace(/\.html$/, ".md")))
        || !["article", "page"].includes(record.type) || !Array.isArray(record.topic_keys)
        || record.topic_keys.length > 12 || record.topic_keys.some(key => typeof key !== "string")
        || (record.description !== undefined && (typeof record.description !== 'string' || record.description.length > 1000))
        || (record.topics !== undefined && (!Array.isArray(record.topics) || record.topics.length > 12
          || record.topics.some(value => typeof value !== 'string' || value.length > 160))))) {
        throw new Error("Invalid search index");
      }
      indexed = records.map(record => ({ ...record, fields: [record.title, record.text, record.description || '', ...(record.topics || [])].map(normalize),
        paths: [record.url, record.source].filter(Boolean)
          .flatMap(path => [path, path.slice(1), path.slice(path.lastIndexOf("/") + 1)]).map(normalize),
        bodyTerms: normalize(record.text), titleTerms: normalize(record.title) }));
      // A reader may already be browsing the directory while the index downloads.
      const focused = document.querySelector("#search-results a:focus");
      if (focused) returnHref = focused.href;
      retry.hidden = true;
      search();
      if ((isRetry || focused) && canRestoreFocus()) query.focus();
    } catch {
      // A failed fetch leaves the original links and their focus intact.
      if (indexed) results.replaceChildren(...fallback);
      indexed = null;
      more.hidden = true;
      status.textContent = "Search is unavailable. Browse all published pages below or retry.";
      retry.hidden = false;
      if (!isRetry && returnHref && canRestoreFocus()) {
        Array.from(results.querySelectorAll("a")).find(link => link.href === returnHref)?.focus();
      }
    } finally {
      clearTimeout(timeout);
      loading = false;
      retry.disabled = false;
    }
  }

  query.addEventListener("input", () => search("replace"));
  for (const control of [type, topic]) control.addEventListener("change", () => search("push"));
  query.form.addEventListener("submit", event => { event.preventDefault(); search("push"); });
  query.form.addEventListener("reset", event => {
    event.preventDefault(); query.value = ""; type.value = ""; topic.value = ""; search("push"); query.focus();
  });
  retry.addEventListener("click", () => load(true));
  more.addEventListener('click', () => search(null, true));
  results.addEventListener('click', event => {
    const link = event.target.closest('a');
    if (addressStale || !link ||
        event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    try {
      const state = history.state;
      if (state != null && Object.getPrototypeOf(state) !== Object.prototype) return;
      // New articles can move even a first-batch selection past the cutoff.
      const searchReturn = { limit: visible, href: link.href };
      history.replaceState({ ...state, searchReturn }, "");
    } catch {
      // Following the result still works if this browser cannot save the return position.
    }
  });
  window.addEventListener("popstate", () => {
    // Skip to content also triggers popstate. Only a changed query restores filters.
    if (location.search === lastSearch) return;
    restoreState();
    search();
  });
  restoreState();
  // Restore only this document's history entry. Shared URLs and reloads start at 25.
  if (window.performance?.getEntriesByType?.('navigation')[0]?.type === 'back_forward') {
    const { limit, href } = history.state?.searchReturn || {};
    if (Number.isInteger(limit) && limit >= 25 && limit <= 5000 && limit % 25 === 0 && typeof href === 'string') {
      visible = limit;
      returnHref = href;
    }
  }
  load();
})();
