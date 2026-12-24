# Writing, discovery, and build review

Use `python scripts/review_build.py --check --json` to detect candidate drift
in a read-only local CI step. Exit 0 means the passing candidate has identical
bytes to the current output; exit 2 means files were added, changed or removed;
exit 1 means the candidate could not pass review. The same full report is
printed on exit 0 or 2. A missing `site/` is a first build and exits 2. Without
`--check`, a passing candidate still exits 0 even when its files differ.
The quality subprocess must return both a zero exit status and a valid JSON
report with `passed: true` and no failures before the review can pass.

Before replacing a local build, run `python scripts/review_build.py` (or `--json`). It builds in a temporary directory, runs the real required quality gate and offline artifact audit, then reports added, changed, removed, and unchanged outputs against actual current bytes. The JSON includes path, byte counts, hashes, the candidate manifest hash, and the gate's warnings, counted in `quality_warnings` and listed in `quality_warning_messages`. A candidate that fails the gate is reported with the gate's own failure messages. Existing artifact drift is reported separately. Missing `site/` is treated as a first build. The command leaves current output untouched, removes its temporary candidate, and fails if current output changes during review. It never deploys or approves factual claims. Run the regular builder when ready to replace the local output. The quality CLI accepts `--site DIRECTORY --config FILE` for inspecting an explicit candidate; `--live` remains a separate opt-in network check.

Search supports page-type and authored-topic filters, literal text snippets, and shareable `q`, `type`, and `topic` URL parameters. If filters hide every matching page, search shows how many results you can recover by clearing page type or topic. It offers to clear both only when neither change works alone. Your search words stay in place. If no page contains all your terms, search shows which single word or quoted phrase you can remove to get results within your filters. Choose a suggestion to update the query, or use Back to return to the original wording. Typing updates the current URL; filter changes and clearing create navigation history, and Back/Forward restore it. Skip to content keeps your filters and any results you expanded. If the browser cannot update the address, results still follow the controls. Wait for the address warning to clear before sharing a search link. Query text remains client-side search input, but a shared or reloaded URL contains that text and may appear in ordinary hosting logs. No analytics service is added. If loading fails or exceeds ten seconds, the original complete page list stays available and Retry fetches fresh data; successful retry restores the chosen filters. Retry keeps focus on a restored link or a control you selected during loading. Otherwise it focuses the search box. Without JavaScript, use that static directory.

To exclude a word or phrase, try `city -train` or `city -"late train"`. The minus applies to any searchable field, including titles and topics. Quote the entire term to find a literal leading minus, as in `"-train"`. If an exact phrase prevents a match, choose to search for its words separately. The count includes only pages that still match every other term, exclusion and filter. Back restores the exact phrase.

Search also recognizes a complete published path such as `/writing/field-notes.md`, `writing/field-notes.html` or a filename such as `field-notes.md`. A filename may match several pages. Include the leading slash to specify a root page. You can exclude a path with a minus sign.

Article HTML links to up to three other published articles sharing authored topics. More shared topics sort first; ties retain archive order. The current article and drafts are excluded. This is transparent topic navigation, not an authority or relevance score inferred from personal data. The writing archive remains available when there are no shared-topic matches.

`topics.html` and `topics.md` group published writing by authored `about` metadata. Up to 12 comma-separated topics of 80 characters each are supported. Grouping normalizes whitespace, Unicode composition and case; topic anchors remain stable when articles are reordered. Labels stay escaped literal text. Draft topics are excluded, and no topics are inferred from prose. The Atom feed exposes the same authored categories.

The writing archive orders articles by their explicit `updated` date, or explicit `published` date when no article update is supplied. Articles with neither date follow in title order. Each row distinguishes declared publication/article-update dates from the configured site-date fallback. No publication date is invented for undated work; the Atom feed uses the same article ordering.

Character references are literal text during Markdown parsing: `&#42;` displays `*` without creating emphasis, and `&#124;` displays a pipe without splitting a table. URL safety checks still use decoded destination text. Configured contact addresses encode Markdown delimiters as character references so every accepted local-part character remains literal in readable core pages. Other configured values keep apostrophes and quotation marks literal in Markdown and text files, with `&`, `<` and `>` written as character references; HTML pages escape all five. Inline and fenced code continue preserving their literal entity spelling.

Core root-level Markdown pages also receive readable HTML companions with source links, section anchors, and an outline. Existing authored HTML companions are preserved. Search points to the HTML companion only when it advertises the matching Markdown source. Root `index`, `writing`, `search`, and `topics` names remain reserved for their existing/generated surfaces. Core pages are not mislabeled as Article structured data.

Run `python scripts/article.py review` to list drafts, published articles, missing summaries/topics/body, declared-date errors, and use of the site review-date fallback. `--json` produces a versioned report for local tooling; `--strict` also returns a failure for incomplete published articles. Draft warnings do not block strict review, but malformed metadata does. Review compares the titles readers see, including headings or filenames used when title metadata is absent. It still flags missing metadata. An outline made entirely of headings needs a body. Tables, code blocks and image descriptions count as content. This command reads sources without building, changing files, approving facts, or publishing anything.

Start an article with `python scripts/article.py new field-notes --title "Field notes" --description "A sourced summary." --topic Research`. The command creates `template/writing/field-notes.md` as a draft, without inventing publication or review dates. It refuses existing files, unsafe/reserved names, multiline metadata, and link-like directories. Write and review the content before changing its status to published.

Quoted contact routes can be wrapped in matching Markdown emphasis or inline-code delimiters, for example `**'mailto:you@example.com'**`. The checker recognizes paired outer framing in source and rendered prose. It never removes bytes from an actual HTML contact destination or treats an unmatched trailing suffix as formatting.

The configured email supports a plain ASCII dot-atom address: nonempty atoms separated by single dots, a local part of at most 64 characters, and a dotted domain with nonempty DNS-style labels of 1 to 63 ASCII letters, digits, or internal hyphens. Leading/trailing local dots, repeated dots, edge-hyphen labels, quoted local parts, Unicode addresses, single-label hosts, and bracketed address literals are rejected. ASCII punycode domain labels are supported. The complete address is limited to 254 characters (the domain also has a 253-character limit). These are syntax checks only; no DNS lookup, mailbox ownership, or deliverability check is performed. Supported local-part punctuation is percent-encoded in the generated `mailto:` URI so characters such as `?` and `#` remain part of the address. `EMAIL_URI` is derived by the builder and should not be configured separately.

The required quality gate uses the same email syntax. It checks prose addresses on the configured site domain and configured email domain, using complete domain names, and checks every explicit `mailto:` route and JSON-LD `email` field against the configured contact even when its domain differs. Unrelated third-party prose addresses are outside this consistency check. HTML entities, XML, and JSON-LD use their own parsers; only `mailto:` paths, including Markdown/text links, receive one URI-decoding pass. A literal `%2F` in an email local part remains `%2F` in prose and is encoded as `%252F` in the route. Local-part spelling must match exactly; domain case is ignored. This comparison does not establish ownership or deliverability.

Write articles in `template/writing/*.md`. The builder creates an HTML companion, a writing directory at `/writing.html`, a local search at `/search.html`, and an Atom feed at `/feed.xml`. The directory and search both have Markdown companion indexes. Root-page search titles use the first rendered H1's visible text, including supported formatting, links, and literal inline code. Headings inside code or guidance comments are ignored; a page without a rendered H1 uses its filename. Removing an article removes it from the next complete build.

Keep the Markdown layout flat: pages at the template root and articles directly in `writing/`. The full-text bundle, `llms.txt`, search, the feed, and the HTML companions read only those two places, while `sitemap.xml` lists every published file, so the build refuses published Markdown anywhere else (for example `guides/a.md`, `writing/2026/a.md`, or `Writing/a.md`) instead of advertising a page that nothing else describes. A draft in a nested folder under `writing/` is never built and is allowed. Name every page with the lowercase `.md` suffix: those generators skip `notes.MD`, so the build refuses it too. The quality gate scans pages at every depth, so a hand-assembled site with a nested page still fails it.

Every template file is filled as UTF-8 text except these binary types, which are copied byte for byte: `.png`, `.jpg`, `.jpeg`, `.gif`, `.ico`, `.webp`, `.avif`, `.bmp`, `.pdf`, `.woff`, `.woff2`, `.ttf`, `.otf`, `.eot`, `.mp3`, `.mp4`, `.webm`, `.ogg`, `.wav`, `.zip`, and `.gz`. SVG is text, so it can carry a placeholder. A file of any other type that is not valid UTF-8 stops the build with its path; add its suffix to `BINARY_SUFFIXES` in `scripts/build.py` or convert it.

Article metadata is optional and appears in a leading HTML comment:

```markdown
<!--
title: Your article title
desc: A factual one-sentence summary.
about: First topic, Second topic
published: 2026-01-01
updated: 2026-01-02
-->
# Your article title
```

Use `status: draft` in that leading comment to exclude an article's Markdown and same-stem HTML companion before any public output is copied. Its bytes do not enter search, feeds, indexes, the full-text bundle, or the manifest. Changing it to `status: published` publishes it; changing it back removes it from the next complete local build. Articles without status retain the legacy published behavior. Status values are exact, and unknown/duplicate metadata fields or malformed status fail the build while preserving the preceding output. Keep metadata in the leading comment, before the H1. Drafts are an editorial convenience, not a private storage area: other assets in `template/` are public, and Git history is separate from build output.

Without `title`, the article, directories, search, feed and `llms.txt` use the visible text of the first rendered H1. If there is no such heading, they use the filename.

Without `desc`, the article's first sentence after its heading describes it in the page's meta description, its `llms.txt` link, the writing directory, and the feed summary; search shows only an authored `desc`. A table before the opening sentence stays in the article, search text and feed content. Its headings and cells are skipped when choosing a summary. An article with no sentence gets no description and no feed summary.

Use only dates you can support. Dates must be real calendar dates in `YYYY-MM-DD` format, and publication cannot follow the updated date. Without `published`, no publication date is asserted. Without `updated`, Article metadata and Atom use the configured site review date, `LAST_UPDATED`. Midnight UTC in Atom encodes a date, not an observed publication time. The feed includes summaries and full visible article text, and does not retain deleted entries.

Make a chart clickable with `[![Weekly distances](/media/week.png)](https://example.com/report)`. The image description also names the link for screen reader users. Search and the Atom feed include these descriptions in reading order. Bold, emphasis and inline code in an image description contribute their text. For example, `![**North** _station_](/map.svg)` gives readers the name “North station”. An image on its own does not replace the opening prose in an article summary.

You can omit the outside pipes in a table. For example, write `Route | Stops`, then `--- | ---`, then `East | 2` on separate lines. Match the number of divider cells to the headings. Separate following prose with a blank line.

To leave a table cell empty, put two pipes next to each other. Under `|Mon|Tue|Wed|`, the row `||Clinic|Lab|` leaves Monday blank and places Clinic on Tuesday and Lab on Wednesday. To include a literal pipe in a cell, escape it with a backslash. The row `|North\|West|Walk|Rest|` places “North|West” in the first cell.

For addresses or verse, end a line with two spaces or one backslash to start a new line within the same paragraph, list item or quote. Ordinary wrapped lines still join with a space.

To put a checklist under a numbered step, indent the child markers to line up with the first word of the step. Use three spaces under `1. ` and four under `10. `. Return to the original column for the next step. This works with `-`, `*` and plus-sign bullets. Numbered items may use a period or a closing parenthesis, including another list inside a substep.

```md
1. Prepare the release
   - Check the files
   - Check the dates
2. Send the release
```

Start quoted lines with `> `. Use a line containing only `>` between quoted paragraphs. Start a nested reply with `> > `. A comparison such as `>5 minutes` stays outside the quote.

For an underlined heading, put a line of equal signs directly below the title or a line of hyphens directly below a section name. Wrapped title lines form one heading. Leave a blank line before `---` when you want a horizontal rule after a paragraph.

Headings receive unique section links and an on-page outline. Outline labels include image descriptions. A heading without text or a description appears as “Section” followed by its position in the outline. Existing section links stay the same. Fenced code blocks preserve literal text, including HTML examples. Raw HTML in Markdown is escaped. This is a deliberately small Markdown renderer, not a complete CommonMark implementation. Backtick fences, headings, simple lists, links, quotes, simple tables, `**strong**`, and `*emphasis*` or `_emphasis_` are supported. An emphasis delimiter that touches a letter, digit, or `@` on its outside stays literal, so `snake_case`, `2*3*4`, and `@_handle_` keep their text; so does one after a backslash, or written as `&#42;` or `&#95;`. Link destinations and bare URLs are never formatted. List items separated by blank lines stay in one list, and a numbered list that resumes after a code block keeps its number. Article tables scroll horizontally, keyboard users can skip navigation, and printing removes the outline.

When search terms occur far apart, the results show up to two passages from the page. Terms visible in the first passage share that excerpt.

Search matches a literal phrase against titles and the first 100,000 characters of each page's rendered text. The index extracts text from the same Markdown renderer as the article. Authored and configured prose entities are decoded once, then safely escaped for their output context. For example, prose `&amp;` displays and searches as `&`; `&amp;lt;` displays and searches as the literal text `&lt;`. Inline and fenced code retain literal entities, so code containing `&amp;` displays and searches as `&amp;`. Metadata follows the prose policy. The browser search has no analytics or external service. The generated index is public, like the source pages. Guidance comments outside code are omitted. The build also removes them from the published `.md` copies and from `llms-full.txt`; only the leading metadata comment of an article stays. A comment that is never closed stops the build. To show a comment as sample code, put it in a fenced code block. A comment in code that is only indented by four spaces is removed, as it is on the HTML pages. Without JavaScript or if the index fails to load, the page still lists links to all indexed pages. Clear search restores all results. Search does not establish factual accuracy or rank authority.

After building, run:

```bash
python scripts/quality_check.py
python scripts/check_artifacts.py
python scripts/verify_build.py
```

The quality gate applies two writing-style rules by default: it fails em and en dashes (including `&mdash;` and `&ndash;`) and common British spellings such as "colour" or "organise" outside URLs. Turn either off with `"style": {"em_dash": false}` or `"style": {"american_spelling": false}` in `quality.local.json`, and excuse a single proper noun with an `allowed` entry and its reason instead. See [What the quality gate checks](../README.md#what-the-quality-gate-checks).

The artifact audit compares every output file with `content-manifest.json`, validates article JSON-LD, and checks HTML local links and fragment targets. It makes no network requests and does not check external URLs or validate the truth of claims. The manifest deliberately excludes itself. Its hashes identify exact bytes, not authorship, signatures, or independent verification.

The reproducibility check builds twice in temporary directories and removes them afterward. It leaves your existing `site/` unchanged. CI runs both checks. Builds reject overlapping template/output paths, link-like source paths, more than 5,000 source/output files, individual files over 20 MiB, or total source/output bytes over 100 MiB. A template that leaves an unfilled `{{PLACEHOLDER}}` token in the result also stops the build with a nonzero exit code, before any output is promoted, so a mistyped key is never published as if it were a fact. These are static personal-site budgets, not a sandbox for untrusted Python or template code.

Preview locally with `python scripts/preview.py`, then open `http://127.0.0.1:8000`. It builds in memory, reloads when you save, and sends the headers in `template/_headers`. To look at the exact bytes in `site/` instead, use `python -m http.server 8000 --bind 127.0.0.1 --directory site`. Test search, clear, empty results, article section links, source links, and a narrow mobile viewport. Stop the server with Ctrl+C. Before deployment, confirm the generated facts and public inventory yourself. Hosting, cache behavior, and deployed content types require separate live verification.
## Reader and author workflow additions

Search initially renders 25 matches. **Show more results** adds the next 25 and moves keyboard focus to the first newly revealed link. Open an article or Markdown source in the same tab. Back can restore the list and focus the link you followed, including in the first 25 results, when the browser supports saving that history entry. If new articles push that link farther down, Back shows enough batches to reach it. The shared address stays the same. A fresh visit, reload, query or filter change, or Clear starts with 25 results. The total match count remains announced. Without JavaScript or when loading fails, the complete static page directory remains available. If you focus a directory link while search loads, the results expand to keep that link in focus. If it no longer matches, focus moves to the search field. If you follow a link before search loads or while it is unavailable, Back can return to that same link in the directory or the matching results.

Search results identify core pages versus writing and display authored article descriptions and topics. Descriptions and topics also participate in text matching. All result text is inserted as text, never HTML. Existing indexes without the optional context fields remain readable.

Search ranks results by the number of query terms found in the title. Equal scores preserve the generated directory order, and an empty query keeps that order. Ranking is a local matching rule, not an authority or factual-confidence score.

Search ignores letter case and Unicode combining accents, so `cafe` finds `Café` and decomposed `Café`. Excerpts show the first matching body term or phrase in full, with its original spelling. This is normalization, not translation, stemming, or transliteration; topic filters still select the exact normalized authored topic.

Search matches all unquoted words anywhere in a page; double-quoted phrases must appear together within one title, body, description, or topic. Repeated spaces and nonbreaking spaces count as a single space in a phrase. Tabs and line breaks still separate table cells and paragraphs. Words in separate fields can satisfy an unquoted query but cannot form a phrase. An unfinished opening quote treats the remainder as a phrase. Empty quotes are ignored. Queries remain capped at 200 characters. Run search regressions with `node --test tests/*.test.cjs`.

The Atom feed includes full visible article text as inert `type="text"` content, alongside summaries, dates, and authored topics. Article pages and the writing directory expose a subscription link, and generated reader pages advertise the feed for compatible readers. Drafts remain excluded. External feed-reader behavior requires testing with your chosen reader.

Writing cards and article pages show an approximate reading time, rounded up at 220 whitespace-delimited visible words per minute (minimum one minute). Headings and code count; hidden guidance and metadata do not. This is a reading aid, not a measured duration, and is less useful for languages without word spaces.

Editorial review warns when multiple valid articles (including drafts) share a title after Unicode, case, and whitespace normalization, or when title metadata disagrees with the visible first heading. These are review prompts, not fact-check failures. `review --strict` includes these warnings for published articles.

Use `--published YYYY-MM-DD` and `--updated YYYY-MM-DD` when the dates are known. Dates must be calendar-valid, and publication cannot follow an explicit update date. Neither option changes draft status or schedules publication. Build review still checks dates against the configured site date when no article update date is supplied.

`python scripts/article.py new notes --title "Notes" --body-file notes.md` copies a UTF-8 Markdown body into a new unpublished article. The source stays unchanged. Existing destinations, link-like inputs, oversized files, empty bodies, and leading comments containing recognized article metadata are rejected. Ordinary guidance comments are preserved in the source and hidden in rendered output. Supply metadata through the command options; review imported body text before publication.

### Plan an editorial review

Run `python scripts/article.py maintenance --as-of 2026-03-01 --days 90` to find published articles last reviewed at least 90 days earlier, oldest first. Undated and future-dated articles appear separately. Only an explicit article review date counts. Invalid articles stop the report so that a partial list cannot look complete.

To see one editor's queue, add `--topic "Storm surge"`. This matches a whole comma-separated topic in `about`, ignoring case and extra spaces. Repeat `--topic` to include articles from any of those topics once. Matching text is checked within the selection, including drafts. Source errors still stop the command across the whole collection.

To import review dates into a calendar, run this in a shell that preserves redirected bytes.

```sh
python scripts/article.py maintenance --as-of 2026-12-24 --days 30 --ahead 7 --calendar > reviews.ics
```

The UTF-8 file contains all-day events for overdue, due and upcoming published articles in the selected topics. Overdue events keep their original due date. Each event uses the local article path, with a stable identifier per site, path and due date. Keep the file private if those paths are private. Drafts stay out. Articles with missing or future review dates are listed on standard error instead. Use `--json` separately for the full maintenance report.

Add `--ahead 14` to plan the next two weeks. The upcoming list starts the day after the reference date and includes day 14. It excludes articles already due, drafts and articles with missing or future review dates.

The same command groups drafts and published articles that have identical nonempty reader text after dropping headings and normalizing Unicode, case and whitespace. Check these groups for copies under different titles. Two different links can have the same text, and even code is compared without regard to case. Review the sources before deciding to keep or remove a copy. Add `--json` for machine-readable paths and ages. This local report leaves the template and public output unchanged.

### Check reading paths before moving an article

Run `python scripts/article.py links --audit` to find links from published bodies to missing articles and drafts. The report preserves each distinct link, including query strings and fragments. It checks same-origin `/writing/name.md` and `/writing/name.html` destinations locally. It skips external hosts and does not check whether a fragment exists.

To connect a series, run `python scripts/article.py links --from introduction --connect`. The report suggests the fewest links to add to the introduction so that a reader can reach every published article. When several articles link back to each other, any listed choice in that group works. Use `--json` for the choices. Neither command edits your writing.

Run `python scripts/article.py links --from introduction` with the slug of a published article. Each route shows a shortest sequence of links to another published article. The separate list of unreachable articles can help you find missing connections in a series.

Use `python scripts/article.py links --to methods` to see a shortest reading path from each article into `methods`. Check the separate list of articles with no path to it. This traces incoming routes across multiple articles, even when the site navigation links directly to the destination.

Use `python scripts/article.py links --from introduction --critical` to find where another link would keep a series connected. The report ranks individual withdrawals by the number of other articles they strand. A longer surviving path does not count as lost. Articles already beyond reach stay out of the count. Add `--json` for the affected slugs.

Use `python scripts/article.py links --to methods --withdraw old-guide` to check which starting articles lose access to `methods`. The report also shows detours in reading order. Repeat `--withdraw` to test a group while keeping the destination.

Use `python scripts/article.py links --from introduction --critical-pairs` to find pairs of articles whose joint removal would strand a reader. A destination counts only if readers can still reach it after either removal alone. This opt-in scan can take longer on a large site.

Before retiring two articles together, run `python scripts/article.py links --withdraw old-guide --withdraw old-method`. The report lists links to repair in the articles that would remain. It retains distinct destinations, including query strings and fragments. Use `--json` for either report.

Add `--from introduction` to see which routes readers lose from that article. The report shows the old route to each newly stranded article and both routes for detours that add clicks. It ignores previously unreachable articles and generated navigation. The starting article must remain published.

Both commands read authored links from rendered Markdown bodies. They recognize local Markdown and HTML companions. Drafts, navigation generated by the site, images and other hosts are outside this report. No source changes or network requests are made. Continue to audit the complete build for broken links and fragments.

## Check changes to reader routes

Run `python scripts/navigation.py site --baseline prior-site --fail-on newBroken` to stop on newly broken links, including missing bookmarks. The audit compares the source page and literal link destination with the earlier build. Existing failures remain visible in `broken` and newly failing pairs appear in `newBroken`. Exit code 2 means a new failure was found.

Run `python scripts/navigation.py site --repair-islands` to plan the fewest new links needed to reach every HTML page. Add a link from a reachable page to **one** page in each group under `repair.chooseOneFromEach`. Pages in a group can already reach each other. The report omits pages that these links would also make reachable. This reads the current build without changing it.

Run `python scripts/navigation.py site --baseline prior-site --fail-on regressions` to
compare shortest paths from the same entry on two local builds of the same origin.
In `impact`, check `stranded` for lost routes and `detours` for longer ones. Both
include the previous route. Detours also show the new route. Recovered pages,
additions and removals are separate. Existing unreachable pages alone do not trip
this gate. Exit 2 means a requested check found an issue. Invalid comparison data or conflicting modes exit 1. Argument syntax errors exit 2 without JSON.

Before temporarily closing a page, try
`python scripts/navigation.py example --close search.html`. This strands
`profile.html` in the example. Repeat `--close` for joint closures. The entry
must stay open. The normal report and `--to` describe the unchanged build.
Only `impact` models the closure. Both comparisons require JSON and leave the
files untouched.

## Preserve reader bookmarks and download addresses

Run `python scripts/review_build.py --continuity --json` before replacing the current
site. Under continuity, lostBookmarks lists URL-encoded fragment addresses whose
targets vanished from retained HTML pages. This also catches bookmarks that nobody
links to inside the site. Static IDs and legacy anchor names count. Contents
inside HTML templates do not. Check removed pages separately.

For a moved download, exactMoves pairs one removed and one added path with the
same SHA-256 digest. When multiple paths match, ambiguousMoves keeps the whole
group for manual review. Edited files do not qualify. These suggestions do not
create redirects or prove author intent. The existing --check exit codes apply.
