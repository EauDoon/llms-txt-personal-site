# Changelog

All notable changes to this template are recorded here. The format follows [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html). A version describes the public contract: the `site.config.json` keys, the script commands and options, the output layout under `site/`, and the quality gate's default rules.

## [Unreleased]

### Added

- Retest questions citing a changed source with `score_identity_eval.py --source`. Use repeated `--history` inputs to find intermittent failures across answer sets.

- Find links to drafts and missing articles with `article.py links --audit`. Plan the minimum additional links to connect a series with `links --from SLUG --connect`.

- Filter the maintenance queue by one or more article topics and export dated review tasks as an iCalendar file with `--calendar`.

### Fixed

- Notes to the author no longer reach readers. The HTML pages always hid the `<!-- ... -->` comments of a Markdown page, but its published `.md` copy and `llms-full.txt` kept them, and the homepage kept the template's `GUIDANCE` block in its source. The build now removes them. The metadata comment of an article stays, and so does a comment in a fenced code block or in inline code on one line. A comment that is never closed stops the build, because it would hide the rest of the page.

- An employer, name or other fact that ends in a full stop, for example `Acme Inc.`, no longer gives two full stops at the end of a sentence.

## [2.10.0] - 2026-12-23

The previous GitHub release was v1.0.0. The [changelog](https://github.com/EauDoon/llms-txt-personal-site/blob/main/CHANGELOG.md) also describes versions 2.0.0 to 2.9.0, which this release includes. If you come from v1.0.0, read the migration notes in [Review and package a revision](https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md).

### Design and setup

- New design for every page. The homepage, core pages, writing, search, topics and error page share one stylesheet, `template/site.css`, with a common header and footer, light and dark versions, and a self-hosted font. No page loads anything from another host.
- Choose a color theme with `THEME`: `spruce`, `cobalt`, `ember`, `plum` or `graphite`.
- Add a portrait with `PORTRAIT` and `PORTRAIT_ALT`. It appears on the homepage, in link previews and in the structured data.
- `LINKEDIN_SLUG` and `X_HANDLE` are now optional. Before this, a person without one of those accounts could not build the site. Set the key to `""` and no page mentions it.
- List GitHub, Mastodon, ORCID and other accounts in `PROFILES`. They reach the profile, contact, press and question pages and the structured data.
- `python scripts/preview.py` builds in memory and serves the site locally with the shipped security headers. It reloads open pages when you save, and shows build errors without losing the last good version. It works before any fact is confirmed.
- `python scripts/preview.py --demo` shows a finished site for a fictional person, from the new `demo/` folder.
- Articles show their declared dates and reading time under the title. The homepage lists writing newest first with summaries.
- Search excerpts start and end on whole words.
- The error page sends readers to HTML pages instead of Markdown files.
- `python scripts/run_tests.py` runs the Python tests with one process per core. CI uses it, and now also checks that `example/` matches the template.

Existing sites still build. A template without `site.css` keeps its own homepage, and its generated pages use a small built-in style. [Customize the site](https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/CUSTOMIZE.md#update-a-site-you-made-earlier) gives the steps to move to the new design.

### Writing, search and review tools

- Find pages by published path or filename. Recover a search by loosening one quoted phrase while keeping all other terms and filters.

- Trace lost routes and detours into a destination after withdrawals. Find pairs of articles whose joint withdrawal breaks a reading path.

- Exclude words and quoted phrases from reader searches. When a phrase has no exact matches, try all its words separately without dropping filters.

- Trace reading paths into a chosen article and rank single article withdrawals by how many other articles would lose their route.

- Search for exact phrases pasted with curly double quotes or guillemets. When no single change can restore results, offer a counted choice to drop one term and clear one filter together.

- End automatic article summaries at full-width sentence marks. Resolve same-page links to unique translated headings while keeping existing bookmarks.
- Keep steps and nested bullets inside quotations. Preserve pipes inside inline code in article tables.

- Preserve deliberate line breaks in article prose, quotations and lists. Render parenthesized steps and plus-sign bullets as nested lists.

- Resolve relative links against the first HTML base URL and recognize legacy named anchors, top-of-page links and text fragment directives in navigation and artifact checks.

- Catch new missing facts and contradictions in answers that already failed, and separate answer omissions from gaps in the named build files.

- Detect newly broken links against a previous build and plan the minimum links needed to reconnect unreachable pages.

- Preview lost reading paths before withdrawing articles and list reviews coming due within a chosen number of days.

- Check required identity phrases in their named source pages and select questions to rerun after a rebuild.

- Review lost HTML bookmarks and exact or ambiguous file moves before replacing site output.

- Compare reader routes against an earlier build and preview page closures with the navigation CLI.

- Score a complete JSON answer set offline and compare it with a previous set to find individual recoveries and regressions.

- Article review checks for duplicate titles using the same heading and filename fallbacks as the site. Strict review also catches published outlines with headings but no body.

- See how many pages would match after removing one word or quoted phrase. Choose a suggestion to keep the rest of the query and both filters.

- Recover matching pages from an empty search by clearing just the filters that hide them. Each option shows the number of pages it restores.

- Recognize underlined Markdown titles and sections in pages, outlines, search and feeds. Automatic summaries skip the heading and its underline.

- Show a second search excerpt when a matching word or quoted phrase falls outside the first passage.

- Articles without title metadata now use their first rendered H1 across the page, indexes, search and Atom feed. The filename remains the fallback for a page without a heading.

- Keep replies and quoted paragraphs separate in articles, search and the feed. A comparison such as `>5 minutes` after a quote keeps its greater-than sign.

- Find quoted phrases such as `"20 km"` even when the author uses a nonbreaking space or several spaces between words.

- Keep Markdown table rows under their headings in HTML and search when the author omits the outside pipes.

- Keep indented checklists under their parent steps in HTML so substeps no longer change the numbering of the main list.

- Keep the complete matching phrase in search excerpts, including accents and emoji at the edges.

- Restore the link opened from the first 25 search results when Back returns to a longer list.

- Return to the most recent directory link when using Back after a slow or failed search.

- Keep the reader’s place in the page directory when the search index finishes loading or fails.

- Keep keyboard focus on the restored result or the filter you chose while search was retrying.

- Keep parallel staging working when another writer finishes while the history directory is being read.

- Return to the same article or Markdown link in expanded search results, even when new articles move it into a later batch.

- Keep expanded results and local filters when readers use Skip to content.

- Keep search results current and warn readers when the browser cannot update the search link.

- Use the opening sentence for article summaries when a table comes first.

- Keep escaped pipes inside Markdown table cells so later values stay under the correct headings.

- Read and search formatted image descriptions without literal formatting marks or code tags.

- Name image headings in page outlines while preserving existing bookmarks.

- Find writing by its image descriptions and keep those descriptions in Atom articles and inline summaries.

- Keep images and their descriptions visible to readers when a Markdown link wraps an image.

- Keep blank cells at the start and end of Markdown table rows so entries stay under the correct headings.

- Package a complete citation delivery into a portable directory and verify or restore it from the retained checklist pin on a separate machine.

- A custodian can require every case on a pinned citation checklist to pass before installing a single closing release.

## [2.9.0] - 2026-12-01

### Added

- Issue a redacted receipt for one sealed citation case against its actual baseline and closing publication ZIPs. The receipt excludes private review history and intermediate-only article names.
- A detached custodian can inspect the recorded decisions, compare source and article bytes and observed citations in both releases, and restore the verified closing site to a fresh directory.

## [2.8.0] - 2026-12-01

### Added

- Open a private review case for an observed source change and record a separate decision on each enrolled article. The workbench pins the evidence, retains requests for changes and detects later edits to an article or its support.
- Release approval seals ready cases. Open cases hold new ZIP exports, including those with an earlier approval. A sealed case preserves the item history, evaluated revision and closing approval.

## [2.7.0] - 2026-12-01

### Added

- Identify articles whose rendered links or embedded images refer to a public file that changed between frozen revisions. Focus a supporting path for bounded wording evidence, or replay the same comparison from a pinned receipt and two public ZIPs.
- Article recovery now reports changes to cited sources even when the recovered wording is identical and the build passes. Coverage counters identify unread or truncated input and separate external and query-dependent references.

## [2.6.0] - 2026-12-01

### Added

- Recover one article from a pinned public ZIP as a local draft. Preview its impact against the current revision using the real build and quality checks, then apply the reviewed plan without changing source files for unrelated pages.
- A recovery that needs editorial repair can remain a draft. Existing source and HTML companions are protected. Explicit promotion, operator approval and ZIP export use the ordinary publication workflow.

## [2.5.0] - 2026-12-01

### Added

- Plan a rollback between independently pinned public ZIPs for one site, inspect affected paths and compare the wording of a selected page without the authoring workspace.
- Prepare a fresh local target and verify every materialized public byte and path. Readback detects stale files left by an overlay, same-length edits, missing files, type conflicts and unexpected entries. Unknown local names and contents stay out of reports.

## [2.4.0] - 2026-11-30

### Added

- Inspect release holds for previously blocking findings after their corrected page changes. Revalidate the original substitution on current frozen text or record a private, revision-specific exception. Approval and new ZIP exports enforce every required clearance.
- Retain the original correction, prior decisions and issued ZIPs across upgrade. The release report names pending findings and lets an operator retrieve the clearance used on an earlier revision.

## [2.3.0] - 2026-11-30

### Added

- Compare a finding's challenged wording with the evaluated frozen site. A corrected disposition reproduces and stores the selected passage, file and manifest digests, and the operator's recorded rationale.
- Approval and bundle output distinguish operator judgments, substitutions on current file bytes, and historical substitution evidence after a later edit or reversion. Existing 2.2 archives and judgments remain usable.

## [2.2.0] - 2026-11-30

### Added

- Issue an offline review dossier with reply anchors bound to frozen paths, excerpt lines and file hashes. Reviewers can return structured findings or an explicit empty response using the scripts alone.
- Pin a returned response to one registered request, inspect it privately, and record a disposition against the revision the operator evaluated. Accepted blocking findings carry forward until disposition.
- Replaced, superseded and late requests cannot introduce findings. An exact reply retry preserves its existing findings and dispositions. Existing V2.1 review packets and publication archives remain readable.

## [2.1.0] - 2026-11-30

### Added

- Review changes to the wording of a frozen site's pages and see when gate warnings changed between revisions.
- Export a redacted review receipt and verify it on another computer against the exact baseline and candidate bundles. Read their page changes without sharing the editorial database.
- Recover a missing or damaged frozen site from an existing verified bundle. A damaged copy is kept privately for inspection.

## [2.0.0] - 2026-11-30

### Added

- Stage a persistent editorial selection across articles with checked promotions, withdrawals and resets. Each successful stage freezes a complete preview with its generator manifest.
- Compare any two revisions and record the reviewer's reason for approval or requested changes against a manifest digest. Public input drift and superseded approvals block packaging.
- Export deterministic static-site ZIPs. Verify site membership and hashes against an independent review digest, or recover a verified copy into a new directory.
- See `docs/PUBLICATION.md` for the v1 migration and the offline review and recovery commands.

- The shipped `.htaccess` answers `Accept: text/markdown` with the page's Markdown twin at the same URL, `profile.md` for the homepage, and sends `Vary: Accept` on HTML and Markdown responses. Coding agents such as Claude Code and Cursor ask for Markdown this way; browsers and search crawlers still get HTML. Cloudflare Pages `_headers` and `vercel.json` cannot vary by request header, so those hosts are unchanged. Tested against Apache 2.4 with mod_rewrite and mod_headers.
- The homepage states every fact from its JSON-LD in visible text: a Key facts list (role, location, employer description, `KNOWS_ABOUT`, `ALUMNI_OF`) and a Common questions section that renders the same three questions and answers as the `FAQPage` markup, from one shared list. AI fetchers outside Google have been observed to drop JSON-LD and read only the visible page, and Google requires FAQ markup to match visible content, so these facts used to reach structured-data readers only.
- The README now leads with HTML first, Markdown twins second and `llms.txt` as an extra index, with dated sources for what agents and AI search read.

- Add a local, interactive publication map of the template build and its artifacts, with a linked dependency directory. Directional arrows identify consumers, and a portrait layout keeps labels separated as the graph rotates on narrow screens. A horizontal touch rotation now leaves the first tap on Reset view available in Chromium.
- Search results link to original Markdown in both interactive and static views. Topic directories link to a prefiltered writing search, and writing feed entries link to their Markdown alternate.
- Accept the builder’s 100,000-character search text limit for supplementary Unicode characters. Previously JavaScript counted UTF-16 code units, so one valid long page could disable search for the entire site.

- Render five- and six-hash Markdown headings as navigable headings instead of prose. They no longer leak into fallback article descriptions, even when they start the article before the first paragraph.

### Fixed

- Configured facts keep apostrophes and quotation marks in Markdown and text output. `llms.txt`, `llms-full.txt` and every `.md` page used to publish a name such as O'Brien as `O&#x27;Brien` and a quoted phrase as `&quot;...&quot;`, so an assistant that quoted the source verbatim repeated the entity, and `score_identity_eval.py` scored that answer as missing the name. HTML pages keep the attribute-safe spelling, `&`, `<` and `>` are escaped as before, and the `EMAIL` rules do not change. The sample build is byte-identical.
- An invalid article date names the article and the field. A `published` or `updated` value such as `2026-13-01` used to stop `build.py` with "LAST_UPDATED must be a calendar-valid YYYY-MM-DD date", although the config date was valid, and `article.py review` and `article.py new --updated` reported the same wrong field. The build now says `writing/notes.md: article updated date must be ...`, and `article.py new` names `--published` or `--updated`.
- The build refuses an `ALUMNI_OF` entry without a nonempty `name` and a `KNOWS_ABOUT` array with an entry that is not a nonempty string. Both used to build and pass the quality gate while the homepage JSON-LD published an organization named `""` or a `knowsAbout` list holding `null`, numbers or objects. A single nonempty string for `KNOWS_ABOUT` and an absent or empty collection are accepted as before. A single string that is empty or only spaces is refused like a blank array entry.
- A rejected `X_HANDLE` or `LINKEDIN_SLUG` says what to write: the handle without `@`, or the part of the profile address after `linkedin.com/in/`. The error used to say only "must be a plain public contact identifier".

- Next publisher patch: when an article has no authored description, its HTML, machine-readable index, directory and Atom summary skip headings and fenced code examples. Inline code in prose is retained, and code-only articles no longer use a command as their description. Gate this on the writing regressions plus the reproducible sample build; keep authored summaries, visible code and search content unchanged.

### Added

- Writing HTML supports tilde-fenced code blocks and preserves comments and headings inside them. Closing fences must match the opening character and minimum length.

- `review_build.py --check` provides a read-only drift gate: a passing identical candidate exits 0, added/changed/removed output exits 2 with the full report, and review failure exits 1. It never replaces the current site.

- An article without a `desc` is described by its own first sentence in its `llms.txt` link, the writing directory (`writing.html` and `writing.md`) and the Atom `summary`, the same sentence its meta description already used. They used to publish no description, and the feed an empty `summary`. An article with no sentence gets no `summary` element. Search still shows only an authored `desc`.
- `quality_check.py --live` checks that the host serves this build's exact bytes. It requests every file in `site/` at its served path, except the host configs, compares each response with the local file, and compares the deployed `content-manifest.json` with this build's, naming the release and review date a differing one records. A stale, partial or interrupted upload used to pass as long as every linked URL answered `200`, and files such as `search.js`, `search-index.json`, `robots.txt` and `feed.xml` were never requested. Differences are warnings, because a host that rewrites responses changes bytes too.
- `quality_check.py --live` checks the headers the shipped host configs promise on every response it fetched: the `Link: </llms.txt>; rel=describedby` discovery header, Markdown served inline as `text/markdown`, text files such as `llms.txt` served inline as `text/plain`, `sitemap.xml` served as XML, and `X-Frame-Options: DENY` and a `Permissions-Policy` on the homepage. Each missed rule is one warning with up to eight paths. Only the homepage's `nosniff` and Content-Security-Policy and the type of `/profile.md` used to be checked, so a host that dropped the discovery header or served `llms.txt` as a download passed.
- The quality gate warns about each published Markdown page that `llms.txt` does not link, such as a new core page added to `template/` without a hand-written index link. The build creates the page's HTML companion, `llms-full.txt` section and sitemap entry, so the page used to go live while staying invisible to an agent that routes through `llms.txt`, and nothing reported it. The generated `writing.md`, `topics.md` and `search.md` are exempt, and the sample build has no such warning.
- The quality gate warns about each root Markdown page that the homepage links neither as Markdown nor as its HTML companion. The homepage navigation is written by hand, like the core `llms.txt` links, so a new page could go live with no route from the page a reader or crawler lands on first, and nothing reported it. The shipped homepage had exactly this gap: it never linked `about.html`, and now does. The generated `writing.md`, `topics.md` and `search.md` and the articles under `writing/` are exempt.
- The quality gate warns when `LAST_UPDATED`, or a page's "Last updated" line, is after tomorrow in UTC. The date is published on every page and as every sitemap `lastmod`, and `llms.txt` tells assistants to prefer the site for current facts, so a typo such as `2062-01-01` for `2026-01-01` used to pass unnoticed. Tomorrow is allowed, because a correct local date in a time zone east of UTC can be a day ahead of a UTC clock in CI. The pages are reported in one warning that names up to eight.
- An optional `freshness.max_age_days` in `quality.local.json` makes the gate warn when `LAST_UPDATED` is older than that many days, for a scheduled check that the facts are still reviewed. It is off by default, so an unchanged build passes the same way on every date. A value that is not a positive whole number stops the gate with one failure, as other malformed rules do.
- `quality_check.py --json` prints one JSON document instead of the text report: the generator release, the site, whether the run was live and passed, every failure and warning as the text summary lists them, and the report lines of each section. The exit status is unchanged, and a config problem gives the same document with its one failure. Tools used to scrape the text report.
- `review_build.py` runs the gate with `--json`. Its report keeps `quality_warnings` and adds `quality_warning_messages`, the warnings themselves, and a failing candidate is reported with the gate's failure messages instead of the last 6,000 characters of its output.
- The identity eval follows the config. `eval/identity_questions.json` may hold `{{KEY}}` tokens in a question, reference answer, `must_include` or `must_not_include` entry, and `score_identity_eval.py` fills them from `site.config.json`, from the file named by the new `--config` option, or, when neither exists, from `site.config.example.json` with a note. The shipped questions use tokens for the name, title, employer, city, email, LinkedIn and X profiles, absence statements and `LAST_UPDATED`, so they score a fork's own facts. They used to be hand-copied sample values: after a title change the correct new title scored as missing, and every `LAST_UPDATED` refresh failed a correct `podcast_absence` answer. A token without a nonempty string value in the config exits 2 and names the key, a filled reference answer that fails its own lists is named on standard error, and `--list` prints the filled questions. An eval without tokens, such as one written for 1.0.0, never reads a config and scores exactly as before.
- `quality_check.py --live-exact`, which runs the `--live` checks and fails on any deployed file that differs from this build or is not served, for a check after each deploy.

### Changed

- All three host configs send `Strict-Transport-Security: max-age=63072000`, and `quality_check.py --live` warns when the homepage does not send HSTS. Only `.htaccess` sent it before, so a site on Cloudflare Pages had none although the README said every host sends the same security headers. The `.htaccess` value drops `includeSubDomains`, which forced every subdomain of a fork's domain to HTTPS for a year whether or not it served HTTPS; add it back in all three files only once every subdomain does. If your site must stay reachable over plain HTTP, remove the header from all three before you deploy.
- A generated page names you once in its `<title>`. A heading that already holds `FULL_NAME` is the whole title, so `profile.html` is titled `Your Full Name` instead of `Your Full Name | Your Full Name`, and `press.html` and `now.html` no longer repeat the name. Other pages keep the `Heading | Name` form.
- The core page companions, `writing.html`, `topics.html` and `search.html` carry `author`, Open Graph (`og:type`, `og:site_name`, `og:title`, `og:description`, `og:url`) and `twitter:card` tags, so a link to `profile.html` or `contact.html` shared in chat or on social media shows a preview. Only the homepage and articles had them. The homepage and articles also gain `og:site_name`.
- The HTML companions render `*emphasis*` and `_emphasis_`, which used to appear with their delimiters, and `**strong**` and emphasis nest in either order. A delimiter that touches a letter, digit or `@` on its outside, follows a backslash, or is written as a character reference stays literal, so `snake_case`, `2*3*4` and `@_handle_` are unchanged. Emphasis now runs after links are parsed, so `**` inside a link destination stays in the `href`, and an image's `alt` text no longer carries `<strong>` markup. Check pages that use a literal pair of `*` or `_` around a word.
- `quality_check.py --live` requests each path once and shares the response between its checks. A link with a fragment, such as the JSON-LD `@id` `https://yourname.com/#person`, is checked through the page it names rather than requested again, and the homepage and `/profile.md` are no longer fetched twice.

### Removed

- Seven unused pieces of code in the build scripts: a `json` import in `render_page`, an `unquote` import in `quality_check.py`, the `meta` half of the front-matter unpack in `build_search`, a `DESCRIPTION_NOISE` pattern in `build_catalog.py` that nothing read, and the `visible_markdown_text`, `ScriptSafeJson` and `markdown_label` wrappers, which only called the function they wrapped. The build output does not change.
- The four scratch reports under `audits/` and the `PROGRESS.md` build log. They came from a dated triage workflow and recorded a superseded state: an old test count, a source layout survey that no longer matches the tree, and a README quick start check for work that is done. Nothing in the repository linked to them, and a reader could take them for the current state of the project. `CHANGELOG.md` is the history.

### Fixed

- HTML companions and the live link check preserve trailing underscores in bare URLs. An underscore that closes Markdown emphasis still renders as formatting and stays outside the requested URL.
- Build review now requires a valid quality-gate JSON report with `passed: true` and an empty failures list as well as a zero subprocess exit code. Empty, malformed or contradictory successful output can no longer be labelled a passing candidate.

- The homepage JSON-LD no longer states two facts the config never supplies. It published `COUNTRY_NAME`, the country you are based in, as the Person's `nationality`, and gave the employer `Organization` an `address` in your `CITY`. A subject based abroad, or an employer headquartered elsewhere, was misdescribed in the data assistants read as fact. The location fields now describe only the Person's `homeLocation`, which also gains a `name` such as `Lisbon, Portugal`. The config keys are unchanged.
- A published Markdown page with an uppercase suffix, such as `notes.MD` or `writing/note.Md`, now stops the build with its path. It used to be listed in `sitemap.xml` while missing from `llms-full.txt`, `llms.txt`, search, the feed and the HTML companions, and the quality gate passed it. `article.py review` reports such an article as an error, or as a warning while it is a draft.
- `site.config.json` and the rules file may be saved as UTF-8 with a byte order mark, as Windows PowerShell 5.1 writes them. `build.py`, `quality_check.py`, `verify_build.py`, `review_build.py`, `article.py` and `fork.py` used to stop with "Unexpected UTF-8 BOM".
- Numbered list items separated by blank lines render as one list. Each item used to open its own list, so steps 1, 2 and 3 all displayed as "1.". A numbered list that resumes after a code block or quote keeps its first number through the `start` attribute, and a different bullet after a blank line starts a new list, as in CommonMark.
- A bare URL wrapped in `*` or `_`, such as `*https://example.com/a*`, links to `/a`. The HTML companion used to publish `href="https://example.com/a*"`, an underscore-wrapped URL was not linked at all, and `quality_check.py --live` requested `/a**` for `**https://domain/a**` and failed a correct deployment.
- `quality_check.py` reads `robots.txt` the way crawlers do and ends each line at `#`, as RFC 9309 specifies. `Disallow: / # keep out` under `User-agent: *`, or a `User-agent: * # everyone else` line above `Disallow: /`, used to pass although it blocks every unspecified crawler, and a comment after the `Sitemap:` URL failed a correct file.
- A page whose `Last updated:` label or date is wrapped in Markdown emphasis, such as `**Last updated:** 2026-01-01` or `Last updated: _2026-01-01_`, passes the date check. The quality gate used to read the delimiters as the date and fail the page.
- `quality_check.py` escapes any character its output encoding cannot show instead of stopping with `UnicodeEncodeError`. Windows writes redirected output in the ANSI code page, such as cp1252, so a job title in Polish, Greek or Chinese ended the gate with exit 1 on a correct site, and `review_build.py`, which runs the gate through a pipe, reported a failed candidate.
- Every other command survives the same output encodings. `build.py`, `article.py`, `review_build.py`, `score_identity_eval.py`, `check_artifacts.py`, `verify_build.py`, `fork.py` and `regenerate_example.py` escape a character the encoding cannot show, and every `--json` report escapes it inside the JSON, so the report still parses. `article.py review` and `build.py` used to exit 1 on an article title or file name with such a character, `article.py review --json` failed with "Article command failed: 'charmap' codec", and `score_identity_eval.py` ended in a traceback on a gold answer with one. `review_build.py` now reads the gate's output as UTF-8 rather than in the locale code page.
- `score_identity_eval.py` reads an answer redirected from a file or pipe as UTF-8, with or without a byte order mark, and falls back to the console's encoding for other bytes, as it did before. Windows decoded a UTF-8 answer in the ANSI code page, so a correct answer such as "Ingeniero de señales" scored `passed: false` with exit 1. Input that is text in neither encoding exits 2 with "standard input is not text in UTF-8 or cp1252".
- "The generated-file trap" in `DOCTRINE.md` now describes the repository as it is. It told a fork to update the concatenation list and the sitemap by hand when adding a page, but the build creates both, and the HTML companion, for every published page. Only the `llms.txt` link and the homepage navigation are manual, and the gate now warns about the first.
- `quality_check.py --live` requests the configured `google_html_file` and IndexNow key file on the site. It used to put the origin in front of them twice, requesting `https://yourname.comhttps://yourname.com/google0123456789abcdef.html`, so every deployment that set a verification token failed with "ownership proof missing" although the files were served.

## [1.0.0] - 2026-10-09

The first versioned release. It declares the config keys, script commands, output layout and default gate rules as the public contract, so a change that breaks any of them is a new major version from here on. The behavior changes a fork should check before upgrading are listed under Changed.

### Added

- `scripts/version.py`, the single source of the release version. Every script accepts `--version`, `content-manifest.json` records a `generator` such as `llms-txt-personal-site 1.0.0`, and `quality_check.py --live` sends a versioned User-Agent.
- This changelog, a tag, version and changelog consistency check (`version.py --check-tag` and `--notes`) that runs in every CI job, and a release workflow that publishes a GitHub Release from a `vX.Y.Z` tag with its notes taken from this file.
- `scripts/regenerate_example.py`, the only supported way to update `example/`. It builds the sample config and nothing else, and `--check` lists any drift.
- An optional `SITE_LANGUAGE` config key that sets `<html lang>` on every page and Article `inLanguage`. It defaults to `en`.
- The `verification` config block is now published: `bing_msvalidate` as a `msvalidate.01` meta tag on the homepage, `google_html_file` as that file at the site root, and `indexnow_key` as `<key>.txt` at the site root. Invalid tokens stop the build, and the proof files stay out of `sitemap.xml` and the page checks.
- An optional `quality.local.json` rules file, ignored by Git, or any file passed with `--rules FILE`. It holds forbidden strings, allowed exceptions that each need a reason, and switches for the two writing-style rules. `quality.local.example.json` shows the schema.
- `fork.py` runs the offline artifact audit after the quality gate, as CI does.
- CI runs Linux and Windows on Python 3.11, 3.12, 3.13 and 3.14 with a concurrency group, and Dependabot keeps the pinned actions current.

### Changed

- The shipped Vercel config sets `cleanUrls` to `false`. Vercel had answered every `.html` URL with a 308 redirect to an extensionless path, which contradicted the published canonicals and failed `quality_check.py --live`. Extensionless URLs now return 404 on Vercel, so any link to one must use the `.html` path.
- Published Markdown outside the template root and `writing/` now fails the build. It used to be listed in `sitemap.xml` while missing from `llms-full.txt`, `llms.txt`, search and the feed. A draft in a nested folder under `writing/` is still allowed and never built.
- `quality_check.py` exits 1 with a single failure when `site.config.json` is missing, unreadable, not a JSON object, or has no `DOMAIN`, instead of checking the build against `example.com`. A malformed config is a one-line error in `build.py`, `quality_check.py` and `verify_build.py`.
- `build.py --help` and `verify_build.py --help` print usage instead of building.
- The quality gate scans pages at every depth of the build and no longer exempts root `README.md`, `PROMOTION.md`, `RECOMMENDATIONS.md` and `MONITORING.md`.
- Forbidden strings are matched literally and ignoring case in every text file and file name of the build, dot-directories and URLs included. A hit is reported by entry number and file, never by the matched text.
- The homepage and the 404 page wrap their content in a `main` landmark with a skip link and a visible focus outline, and links there and in articles are underlined instead of being told apart by color alone.
- The host configs add a Content-Security-Policy, `X-Frame-Options` and `Permissions-Policy` header and no longer repeat the CORS header in specific rules (see Security).
- Fonts (`.woff`, `.woff2`, `.ttf`, `.otf`, `.eot`), `.avif` and `.bmp` images, audio, video, `.zip` and `.gz` files in `template/` are copied as binary.
- Python 3.11 is the oldest supported version.

### Removed

- The `FORBIDDEN` and `ALLOWED` lists in `scripts/quality_check.py`. If you typed entries into them, move each forbidden string into the `forbidden` list of `quality.local.json` and each `(pattern, reason)` pair into `allowed` as `{"pattern": "...", "reason": "..."}`, then delete them from the tracked script. A public fork that committed them has published them in its Git history.

### Fixed

- On Python 3.11 the content inventory followed Windows junctions and hashed files outside the build. It now refuses any link-like path on every supported version.
- A template file that is not UTF-8 text stops the build with its path instead of a codec error that names no file.
- A link-like template root ends `build.py` with one error message instead of a traceback.
- The artifact audit parses JSON-LD whose type carries a parameter or a different case, and accepts any spelling of a `data:` image favicon's `rel`.
- `article.py review` reports a nested published article as an error and a nested draft as a warning.
- `LICENSE-CONTENT`, `CONTRIBUTING.md`, `SECURITY.md` and `DOCTRINE.md` now describe the repository as it is.
- The test that keeps `template/` and `example/` generic recognizes reference-identity markers by digest instead of spelling them.

### Security

- All three host configs (`.htaccess`, `_headers` and `vercel.json`) send the same Content-Security-Policy, `X-Frame-Options: DENY` and `Permissions-Policy`, and a test keeps them in step. A fork that adds third-party scripts, fonts or embeds must widen the policy.
- The Agent Card's `Access-Control-Allow-Origin` header is set only by the catch-all rule. Cloudflare Pages had joined the duplicate into `*, *`, which browsers reject. `quality_check.py --live` now fails a published card whose header is not exactly `*`, and warns when the homepage lacks `nosniff` or a Content-Security-Policy.
- Forbidden strings no longer live in a tracked script and never appear in the gate's output.

[Unreleased]: https://github.com/EauDoon/llms-txt-personal-site/commits/main
[2.10.0]: https://github.com/EauDoon/llms-txt-personal-site/releases/tag/v2.10.0
[2.9.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md#hand-a-sealed-citation-case-to-a-release-custodian
[2.8.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md#act-on-a-citation-change
[2.7.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md#review-articles-that-cite-changed-sources
[2.6.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md#recover-one-archived-article-as-a-draft
[2.5.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md#rehearse-a-rollback-from-two-public-bundles
[2.4.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md#clear-a-changed-page-for-release
[2.3.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md#verify-the-wording-used-to-close-a-finding
[2.2.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md#return-findings-to-the-operator
[2.1.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md#compare-the-words-and-share-review-evidence
[2.0.0]: https://github.com/EauDoon/llms-txt-personal-site/blob/main/docs/PUBLICATION.md
[1.0.0]: https://github.com/EauDoon/llms-txt-personal-site/releases/tag/v1.0.0
