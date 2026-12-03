# Review and package a site offline

The workbench runs on Python 3.11 or later with the standard library. Start in
your fork with its usual `site.config.json` and `template/`. The following
example uses an article called `field-notes`. Use your own reviewer label and
reason. Every CLI result except the preview server URL and verification summary
can be read as JSON where documented below.

## Stage a revision

Create or edit your article in `template/writing/`. For example, start with
`python scripts/article.py new field-notes --title "Field notes" --description "Notes from the field." --topic Research --updated 2026-11-30`.
Replace its scaffold with a body, preserving its heading and metadata. Check
the article's date and facts before moving it into a candidate.

```sh
python scripts/publication.py stage --promote field-notes
python scripts/publication.py preview 1
python scripts/publication.py serve 1
```

Stage inherits the preceding revision's selection. Use repeated `--promote`
and `--withdraw` arguments to change several articles together. An article
selection persists across stages until `--reset SLUG` restores the source
metadata as its authority. Stage with no options after editing content or
configuration. A new promotion needs a title, summary, topic, consistent title and heading,
body and explicit review date. The command reports editorial issues by path.
A generated candidate must pass the real offline quality checks and artifact
audit, including local links and fragments. Fix the reported issue and retry.

The stage builds a temporary copy, preserving the authored metadata and the
existing `site/`. A successful stage prints its revision number, the SHA-256
of its public manifest and gate warnings. Staging the same public bytes, warnings and
selection twice reuses the latest revision. Changed selections, warnings or public bytes
produce a new one. `preview` gives the local snapshot path and warning list.
`serve` prints a loopback URL for reviewing its pages and search, with a free
port by default. Visit the URL and press Ctrl-C when finished. Absolute links
to other websites still point to their authors' destinations.

## Compare and record a decision

```sh
python scripts/publication.py diff 1
python scripts/publication.py history
python scripts/publication.py decide 1 approve --digest REVIEWED_SHA256 --reviewer editor --reason "Checked text and sources."
python scripts/publication.py bundle 1 field-notes.zip
```

Replace `REVIEWED_SHA256` with the digest printed by `preview`. Diff lists
changes in paths, sizes and hashes against the preceding revision. Use
`--against NUMBER` for another revision, or `--against 0` for a full inventory.
A recorded `request-changes` decision blocks export until a subsequent approval.
Each decision retains its operator-supplied label and reason locally. History
records the order of decisions. The label carries no authentication or signature.

Only the latest reviewed revision can be bundled. Packaging runs the build and
gates again, compares public bytes with the frozen preview, and creates a new
ZIP exclusively. If the public source has changed, stage and review it again.
Retained draft-only edits that leave the public candidate identical require no
new decision. Existing bundle paths are protected. Use a new name for a new
revision. Packaging requires a local filesystem that supports hard links.

## Verify or recover elsewhere

Copy the ZIP to the recipient and convey its **reviewed manifest digest** by a
trusted channel. A recipient with a copy of these scripts needs neither the
author's config nor editorial state to run the following commands.

```sh
python scripts/publication_bundle.py verify field-notes.zip --expected-id REVIEWED_SHA256
python scripts/publication_bundle.py list field-notes.zip --expected-id REVIEWED_SHA256
python scripts/publication_bundle.py restore field-notes.zip recovered-site --expected-id REVIEWED_SHA256
```

The verifier checks every file against the manifest, including its path and
length. Without an expected digest it checks internal consistency only. Restore
writes verified static files into a fresh directory. Keep the previous bundle
and expected digest to recover a prior site. Creating two bundles from the
same approved public bytes yields identical ZIP bytes across supported hosts.
These commands leave the choice of deploying a recovered directory to its owner.

## Migrate a v1 fork

Keep your existing config, template, authored statuses, build and audit commands.
The first `stage` uses the same selection as a normal build and establishes the
first revision. The generator marker in the public manifest changes to 2.0.0.
Existing articles with no status retain published status. The new editorial
requirements apply when an operator explicitly promotes an article. For the
reviewed workflow, publish the verified ZIP's contents. Running the old builder
still uses the on-disk article statuses and can yield a different selection.

The ignored `.publication-local/` directory holds frozen candidates and a SQLite
history database. Keep it on a private local filesystem, outside any directory
your host serves. To retain editorial history, back up that complete directory
while the workbench is closed. A public bundle contains only deployable site
files. A lost history can be restarted by staging again and collecting a fresh
approval. Reviews and draft sources cannot be reconstructed from a public ZIP.

## Compare the words and share review evidence

With 2.1, existing V2 revisions and approvals remain readable. Stage again after
upgrading to build a candidate with the new generator marker. A review of an
older frozen revision uses the bytes already stored for that revision.

```sh
python scripts/publication.py review 2 --against 1
python scripts/publication.py review 2 --against 1 --path writing/field-notes.md
python scripts/publication.py review 2 --against 1 --path about.html --json
```

The text view shows removed and added wording from Markdown and static HTML.
The JSON view also records both file hashes, line coordinates and short
word-level substitutions. Focusing an HTML path shows its static text even if
the site has a Markdown twin. Browser scripts and external stylesheets never
run during comparison. Static HTML comparisons omit script, style, comments,
attributes and explicitly hidden content; inspect the frozen browser preview
for layout and CSS behavior. Binary and generated machine-readable files retain
their inventory comparison.

The overview prioritizes wording, limits itself to 40 changed paths, and
reports omitted paths or excerpts. Focus one exact path to inspect it separately.
The comparator reads at most 256 KiB and 1,000 lines per page and 2 MiB across a
report. For longer pages, use the frozen previews and their verified manifests.
The existing `diff` command still gives the full inventory. Revision zero is the
empty baseline.

A warning change can produce a new revision while the manifest stays identical.
The review reports both revision numbers, their warning counts, and whether
the stored warning lists differ. Inspect `preview 1` and `preview 2` locally to
read the warnings. Approval belongs to a particular revision.

### Request an offline review before approval

Export a **review-only dossier** for a pending revision. By default the dossier
contains the bounded overview of visible changes. Use an exact path to send a
focused excerpt. The dossier can include removed wording from the baseline.
Choose the scope and recipient accordingly. Before sending, read the dossier
yourself using the exported digest.

```sh
python scripts/publication.py dossier 2 field-review.json --against 1 --path writing/field-notes.md
python scripts/publication_evidence.py read field-review.json --expected-id DOSSIER_SHA256
```

A reviewer needs only the scripts, dossier, and its digest received through a
trusted channel. Reading it verifies the transmitted bytes and displays the
wording, omissions, recorded decision, and manifest references. The recipient
can return comments by their usual channel. The operator records a decision
against the reviewed candidate's manifest digest with `decide`. A pending
revision cannot produce a deployable ZIP. A dossier has excerpts for review and
cannot be restored as a site. For independent recomputation of the edits from
complete site bytes after approval, use the two-ZIP check below.

### Give a recipient a verifiable comparison

Save each approved bundle while its revision is current. Export a review
receipt for a chosen pair of frozen revisions. The receipt retains their IDs,
manifest digests, counts of public file changes and gate warnings, and the
candidate's decision counts and last recorded decision. Reviewer labels,
reasons, timestamps, draft names, local paths, excerpts and rule strings stay
out of the receipt.

```sh
python scripts/publication.py evidence 2 review.json --against 1
python scripts/publication_evidence.py verify review.json candidate.zip --baseline previous.zip --expected-id RECEIPT_SHA256
python scripts/publication_evidence.py review review.json candidate.zip --baseline previous.zip --expected-id RECEIPT_SHA256 --path writing/field-notes.md
```

Convey the printed **receipt SHA-256** separately through a trusted channel.
The recipient needs the scripts and the two bundles, with no source checkout,
config or review database. For a first revision or an explicit empty baseline,
omit `--baseline`. If both revisions use the same digest, the same ZIP works
on both sides. Receipts are safe to regenerate from intact snapshots; choose
a fresh filename. A lost or edited receipt requires another copy and a trusted
digest. A missing baseline requires its exact archived ZIP before the comparison
can be independently verified. A baseline may contain previously visible
material that the candidate withdraws; share it only with its intended reviewers.

The verifier checks the exact receipt, both ZIPs, and the change counts. Local
operator decisions and warnings are statements carried by the receipt. Anyone
holding the trusted receipt digest can detect edits to those statements. The
digest does not authenticate a reviewer or establish the accuracy of a claim.

### Repair a frozen revision

If local preview or comparison reports missing or changed candidate bytes,
recover the revision using an existing ZIP with the matching manifest.

```sh
python scripts/publication.py recover 1 previous.zip
python scripts/publication.py preview 1
```

Recovery verifies the entire ZIP before replacing a damaged directory and
prints the private quarantine path for the preserved original. A missing
directory is recreated from the verified ZIP. An intact revision is left in
place. Recovery preserves decisions and leaves the current selection alone.
The command requires an existing revision record. Restore the private workspace
backup to recover a lost database.

## Return findings to the operator

Starting in 2.2, an operator can register an offline request for the current
revision before approval. Each request accepts one response. Issue a distinct
request for each reviewer. The ordinary 2.1 dossier command still makes its
original read-only packet. Existing receipts, approvals and bundles work with
the new scripts. The private database acquires the review tables automatically.

### Issue a request

Keep both packets outside the publishable template. The examples use the
Git-ignored `.review-exchange/` directory. Create it on each computer first.

```sh
python scripts/publication.py dossier 2 .review-exchange/request.json --replyable --against 1 --path about.md
python scripts/publication.py feedback 2
```

Give the reviewer the request and the 2.2 scripts, and communicate the printed
dossier SHA-256 through a trusted channel. The packet has a unique request ID.
Its anchors cover the hunk sides actually shown in that dossier. Each identifies
a public path, a side, a line range, the complete file SHA-256 and a checksum of
the displayed excerpt. Markdown ranges count decoded text lines. HTML ranges
count lines of static visible text in the comparison, not raw HTML source or
browser layout. A clipped hunk has anchors only for the displayed lines.
Inventory-only or omitted material has none. A dossier can include withdrawn
wording from the baseline. Choose the path and recipient before handing it over.

### Send back findings offline

```sh
python scripts/publication_evidence.py read .review-exchange/request.json --expected-id DOSSIER_SHA256
python scripts/review_reply.py anchors .review-exchange/request.json --expected-id DOSSIER_SHA256
python scripts/review_reply.py compose .review-exchange/request.json .review-exchange/response.json --expected-id DOSSIER_SHA256 --finding ANCHOR_ID blocking "Please verify this frequency."
```

Choose `note`, `concern` or `blocking` and use one `--finding` per item, up to
16. Keep each message to a single line of at most 500 characters. Use
`--no-findings` to explicitly complete a review without comments. The response
has a 16 KiB encoded limit. It contains IDs and the reviewer-entered messages;
reviewers should put only material intended for the operator in those messages.
Return the response and communicate its printed SHA-256 independently. The
hashes identify exchanged bytes. They do not authenticate a reviewer.

### Intake and disposition

```sh
python scripts/publication.py ingest 2 .review-exchange/response.json --request DOSSIER_SHA256 --expected-id RESPONSE_SHA256
python scripts/publication.py feedback 2
python scripts/publication.py resolve 2 1 addressed --on 3 --digest REVISION_3_MANIFEST_SHA256 --operator editor --reason "Compared the revised wording with the source."
python scripts/publication.py decide 3 approve --digest REVISION_3_MANIFEST_SHA256 --reviewer editor --reason "Reviewed the corrected candidate."
```

The second argument to `resolve` is the finding ID returned by intake. Use the
original revision as its first argument. `--on` and `--digest` identify the
current candidate checked by the operator; they can identify the original
revision if an edit is unnecessary. The disposition can be `addressed` or
`dismissed`. Both require a private operator label and rationale. Accepting a
response checks its request, revision, digest and anchors against the frozen
candidate and baseline before saving any finding. A blocking finding prevents
approval and packaging across later stages until the operator records its
disposition. Notes and concerns remain visible for triage. Importing an empty
reply or disposing a finding never grants publication approval.

A response retry with identical bytes returns the original intake status without
creating another finding or reopening a disposition. A different second response
is rejected. Replacing a still-open request on the same revision uses
`dossier ... --replyable --replaces OLD_DOSSIER_SHA256`. A new revision or a new
operator decision expires unanswered requests on the old review. If a dossier
export was interrupted, use `feedback REVISION` to confirm registration before
handoff. A packet missing from the registry can be replaced by a fresh export.
Use the existing recovery command for a damaged frozen site and retry intake
with the original response. Back up the private workspace to retain request and
disposition history. Findings and operator rationales stay out of the static ZIP,
ordinary evidence receipts and later dossiers.

## Verify the wording used to close a finding

In 2.3, a disposition can include reproducible evidence of a textual substitution.
Use `feedback` to find the original revision, finding ID, public path and anchor
line range. Choose the inclusive line range containing the challenged words.
Stage the revised candidate, then inspect the comparison before closing the finding.

```sh
python scripts/publication.py correction 2 1 --on 3 --digest MANIFEST_SHA256 --lines 26:26 --quote weekly
python scripts/publication.py resolve 2 1 corrected --on 3 --digest MANIFEST_SHA256 --lines 26:26 --quote weekly --proof PROOF_SHA256 --operator editor --reason "Checked the revised interval against its source."
python scripts/publication.py feedback 2
```

Substitute the revision numbers, finding ID, line range and digests from your own
history. The comparison reports the observed words and their line coordinates.
Only a `substituted` result has a proof digest. Resolution recomputes it from the
verified frozen files before recording the operator, rationale and comparison.
Any other comparison result leaves the finding open. Replaying a comparison on
its original evaluated revision produces the same proof.

The check considers the selected page. It compares Unicode-normalized,
case-folded words, so punctuation, spacing and case alone cannot establish a
substitution. The old quote must occur uniquely and disappear from that page.
The replacement must align with the selected lines, include a changed word in
the quote, and have unique neighboring context. Copying the old wording
elsewhere on the page, deleting a passage, broad rewrites, missing files, or
ambiguous matches cannot produce a substitution proof. For a before-side
anchor, the selected baseline passage must also be uniquely present and intact
in the candidate as originally reviewed. HTML uses the static text
representation shown in the dossier. The existing excerpt limits still apply.
For long or complex edits, narrow the selected lines or record the editorial
judgment explicitly.

The operator chooses the quote and assesses whether the edit resolves the
reviewer's concern. The comparison establishes changes in wording. Factual
accuracy, source reliability and reviewer identity require separate judgment.
A legitimate fact check can leave wording intact. Use `addressed` with a reason
or `dismissed` for a declined finding. Both report `operator_judgment` as their
basis. Existing 2.2 dispositions retain their operator attribution and carry
this same basis after upgrading.

Approval and bundle creation report counts for the workspace's resolved findings.
`substitutions_on_current_file_bytes` matches the evaluated file SHA-256 to the
current file at the same path. An unrelated edit on another page leaves that
evidence current. Any byte change or removal of the evaluated file moves that
proof to `historical_substitutions_only`, even if its wording remains equivalent.
In 2.3 an operator could approve that revision directly. Starting with 2.4, a
previously blocking correction requires the release clearance described below. The original proof remains reproducible against
its pinned revisions. The private feedback history retains the quotes, reasons
and proofs. The deployable ZIP, dossiers and portable receipts exclude them.


## Clear a changed page for release

Suppose a blocking finding challenged “weekly” in revision 2. You verified a
replacement of “monthly” and closed the finding on revision 3. Later, revision 4
edits that page. Check what carries forward before approving revision 4.

```sh
python scripts/publication.py release-review 4
```

The private report lists unresolved blocking findings and each previously
blocking correction whose page has changed bytes or disappeared. For each
clearance it shows the finding, path, original lines and quote, previously
verified passage, prior proof digest and status. An unchanged corrected page
retains its original evidence. A changed advisory finding contributes to the
historical evidence count and does not require clearance.

To carry forward the recorded replacement, use the candidate digest and prior
proof from the report. Supply the actual revision and finding number.

```sh
python scripts/publication.py clear-release 4 1 revalidate --digest MANIFEST_SHA256 --prior-proof ORIGINAL_PROOF_SHA256 --operator editor --reason "The new paragraph preserves the corrected reporting interval."
python scripts/publication.py decide 4 approve --digest MANIFEST_SHA256 --reviewer editor --reason "Reviewed the current publication."
python scripts/publication.py bundle 4 field-notes.zip
```

Revalidation repeats the original challenge against the verified frozen files.
The recorded replacement passage must still occur uniquely in the aligned edit,
with a surviving, unique neighboring line at a matching edge. This permits an
adjacent new paragraph while distinguishing copied passages and competing
replacements. Passage comparison preserves punctuation, signs and case, folds
whitespace within each line and accepts canonically equivalent Unicode. The
private clearance includes the fresh comparison and its digest. Check the
result against your sources to decide whether the wording is accurate.

If revision 4 restores “weekly”, `revalidate` reports `retained`. The hold
persists. A different replacement, a removed passage, or ambiguous alignment
also calls for an editorial decision. Edit and stage a new candidate, or
explicitly accept this particular revision with a dated, attributed exception
in the private workbench.

```sh
python scripts/publication.py clear-release 4 1 exception --digest MANIFEST_SHA256 --prior-proof ORIGINAL_PROOF_SHA256 --operator editor --reason "The current source now specifies weekly reporting."
python scripts/publication.py release-review 4
python scripts/publication.py decide 4 approve --digest MANIFEST_SHA256 --reviewer editor --reason "Checked the new reporting period."
python scripts/publication.py bundle 4 field-notes.zip
```

An exception leaves the substitution historical and appears in the separate
exception count. Approval and ZIP creation require clearance of every affected
blocking finding. After the last clearance, record approval as a separate step.
A clearance belongs to one revision, including when a new warning changes only
the revision number. Repeating the same clearance returns its original receipt.
A conflicting clearance on that revision is refused. To reverse an approval,
use the existing `decide ... request-changes` command.

### Upgrade a 2.3 workbench

Back up the complete private `.publication-local/` directory while closed.
The first 2.4 invocation adds the local clearance table. Existing history and
original correction proofs remain readable. Use `release-review REV` to read
the clearances recorded against a pinned revision, and `feedback ORIGINAL_REV`
to read the original resolution. Previously issued ZIPs still verify and restore
with their original manifest digest.

An upgraded workspace with an old approval and a historical blocking correction
holds new ZIP export for clearance and a fresh approval. Stage after upgrading
to build with the new generator version. A fresh stage needs its own clearance
even if an earlier revision was cleared. Clearance statements, operator names
and reasons live in the private SQLite database. Portable review packets and
public ZIPs exclude them. Restore a private backup to recover a damaged
clearance record.

## Rehearse a rollback from two public bundles

Copy the recovery scripts and two site ZIPs to an offline computer. Bring each
ZIP's public manifest digest from a trusted record. Select the release you
believe is currently in use and the release you intend to restore. The order is
your decision. ZIP timestamps and generator versions cannot establish it.

```sh
python scripts/publication_rollback.py plan current.zip previous.zip --current-id CURRENT_SHA --target-id PREVIOUS_SHA
python scripts/publication_rollback.py plan current.zip previous.zip --current-id CURRENT_SHA --target-id PREVIOUS_SHA --path about.md
```

Both archives must verify in full and declare the same HTTPS site origin.
The plan lists target-only paths to restore, current-only paths to retire,
shared paths to replace, and a count of unchanged files. A focused plan also
shows the bounded editorial comparison from current to target. This can
include words removed from the current release. Keep it with the intended
reviewers. The same pair and direction produce the same `plan_id` for both
views. Reversing two different releases changes the ID. An identical pair has
an empty change list.

Prepare a complete target in an unused local directory. Replace the digest
placeholders with your independently retained manifest IDs and the printed
plan ID.

```sh
python scripts/publication_rollback.py prepare current.zip previous.zip recovered-site --current-id CURRENT_SHA --target-id PREVIOUS_SHA --plan-id PLAN_ID
python scripts/publication_rollback.py check current.zip previous.zip recovered-site --current-id CURRENT_SHA --target-id PREVIOUS_SHA --plan-id PLAN_ID
```

Preparation verifies and stages the selected ZIP, independently reads back
its files, and exposes the completed directory. It refuses an occupied
destination. To check a copy made by some other process, pass that directory
to `check`. Keep the scripts and ZIPs outside the directory being checked.
Use a stationary local copy. Concurrent writes can prevent a consistent view.

If someone copied the earlier release over the current one, its manifest may
be exactly right while a withdrawn page still exists. `retired_paths_present`
identifies those public paths. `changed` flags bytes that disagree even when
file lengths match. `missing`, `wrong_type` and `retired_directories_present`
identify other discrepancies. `unknown_entries` counts unexpected entries at
the boundary of known public directories. Each unknown subtree counts once.
Its names and contents stay private. The check also covers the manifest, host
configuration and dotfiles declared in the ZIP. Links and special files cannot
satisfy a required regular file.

Read the exit status in a recovery script. Status 0 means the plan completed or
the checked directory matched exactly. Status 1 means a complete readback
found drift and wrote a JSON report. Status 2 means the comparison could not
complete, for example because the archive is damaged, a pin or plan ID differs,
or the destination exists. When a copy has drifted, keep it for investigation
and repeat `prepare` into another fresh directory. To inspect the repaired
copy independently, run `check` again.

### Use earlier bundles

Version 2.5 reads the existing V2 public ZIP and manifest formats. The recovery
commands require only those archives, their expected IDs and the scripts.
Private review decisions, source drafts and host state require their own
records. These checks establish the contents of local files. Use the existing live
checker when you also need to verify what a host serves.

## Recover one archived article as a draft

A previous ZIP may contain a withdrawn article you want to revisit while the
current site's other updates are still correct. Use `rescue-article` from the
authoring workspace. It needs the existing current site sources and config,
an archived ZIP of the same site, and that archive's independently held
manifest digest. `stage` first to capture the current workspace, including any
pending public changes. On a version upgrade this also records the new
generator marker.

```sh
python scripts/publication.py stage
python scripts/publication.py rescue-article 4 previous.zip field-notes --digest CURRENT_SHA --archive-id ARCHIVE_SHA
```

Use the revision and digest printed by `stage`. This example selects only
`writing/field-notes.md`. The plan verifies the entire archive, checks the
site origin, and gives SHA-256 digests for the archived Markdown, its parsed
body and the proposed draft. Quotes and supported metadata, including the
original dates, carry into the draft. Add `--show-article` to inspect up to
20 lines and 3,000 characters of archived Markdown. This optional output can
include wording the current site has withdrawn. The plan ID stays the same.
Configuration values already filled in
the published Markdown stay literal. The ZIP cannot reconstruct the author's
original template placeholders or unpublished source material.

The operator can inspect the promotion preview before installing anything.
It rebuilds the current inputs, then promotes the article in a separate
temporary copy through the normal article review, build, artifact audit and
quality gate. A successful preview lists every public path added, changed or
removed and the projected candidate manifest. This includes generated HTML,
feeds, search and indexes. A review hold identifies which check needs
attention and leaves the draft available to recover and edit. For example, an
archived reference may point at a supporting file the current site has retired.

```sh
python scripts/publication.py rescue-article 4 previous.zip field-notes --digest CURRENT_SHA --archive-id ARCHIVE_SHA --apply PLAN_ID
python scripts/article.py review
python scripts/publication.py stage
```

Apply recomputes the preview and requires its exact plan ID. It writes a
single draft at `template/writing/field-notes.md`. A plain stage keeps it
outside the public candidate. Applying the same plan to a byte-identical
draft reports its presence. A different article, an existing HTML companion
or an inherited promotion for that slug blocks the operation. If the
revision or source inputs have changed, stage again and inspect a new plan.

Review the recovered claims, dates and supporting links. Fix any reported
issues in the draft, then promote it when ready. If the draft was edited,
the resulting candidate can differ from the original projection.

```sh
python scripts/publication.py stage --promote field-notes
python scripts/publication.py review 5 --against 4 --path writing/field-notes.md
python scripts/publication.py decide 5 approve --digest PROMOTED_SHA --reviewer editor --reason "Reviewed the recovered article and its current sources."
python scripts/publication.py bundle 5 reviewed-site.zip
```

The operation accepts one portable, lowercase slug directly under `writing/`.
Archived Markdown containing an active configuration placeholder is refused. Related assets and handcrafted HTML need separate
review. The current generator produces the new article companion. The ordinary
release gate still requires the actual promoted revision to be approved. The
existing format for public ZIPs and the private history schema remain compatible.

## Review articles that cite changed sources

A public source can change at the same URL while the article citing it builds
successfully and still says exactly the same thing. Compare the baseline
and candidate revisions before deciding whether an article needs another
fact check.

```sh
python scripts/publication.py citation-impact 5 --against 4
python scripts/publication.py citation-impact 5 --against 4 --source support.txt
python scripts/publication.py citation-impact 5 --against 4 --article writing/field-notes.md
```

Each source row names the public supporting path, the current articles that
link to it, the member on each side and its exact SHA-256. States distinguish
changed, added, removed and unavailable files. An exact source focus also
shows an unchanged cited file. An uncited file has no row. Relative, absolute
same-origin and embedded image links follow the shipped Markdown renderer.
Repeated references from one article count once per resolved source path.

For a focused .txt or .md file, the report shows bounded changed lines.
For HTML it compares static text. A binary file has inventory evidence only.
File hashes cover the whole file. A hash change can come from navigation or
formatting. Fragment links identify the containing file. Check the named
passage and anchor as part of your editorial review. A source can still be
inaccurate with exactly the same bytes.

Read `coverage` alongside the rows. External destinations are counted without
fetching or printing their addresses. Links to the same article are counted
separately. Same-origin URLs with query parameters require separate review
and make `complete_local_inventory` false. Code samples and hidden Markdown
guidance do not produce body links. Generated navigation, external content,
other articles' own citations and links inside linked files are outside this
one-hop comparison.

One scan reads up to 128 articles, 256 KiB per article and 2 MiB of article
text. Page limits are 1,000 lines and 2,000 characters per line. The scan
considers up to 256 rendered links per article and 2,048 total. It lists up
to 100 source rows. Counts of omitted articles, links and rows, up to 12
examples of limited articles, and unresolved URLs identify partial coverage.
A partial scan with zero matches still requires inspection. Use `--article`
to give one article its own scan budget and `--source` to focus the output.
The focused wording view also observes the editorial excerpt limits.

### Replay a citation comparison elsewhere

Export the existing review receipt for the two revisions, keep both approved
ZIPs and retain the receipt digest separately. The recipient can reproduce
the report offline with those artifacts and a copy of the scripts.

```sh
python scripts/publication.py evidence 5 review.json --against 4
python scripts/publication_evidence.py citation-impact review.json candidate.zip --baseline baseline.zip --expected-id RECEIPT_SHA256 --source support.txt
```

A wrong bundle or changed receipt fails verification. If a local frozen tree
has drifted, use `publication.py recover REV matching.zip` and repeat the
original comparison. The portable workflow can also run after the authoring
workspace is lost. Reports with wording excerpts may contain retired public
material and should be kept with their intended reviewers.

### Review a recovered article's citations

The ordinary `rescue-article` plan includes `citation_impact` for its selected
archived article. It compares that article's body links with the archive and
the current frozen site's supporting files, even when a missing asset holds
the promotion preview. `article_body_manifest` identifies which release
supplied the article, and the other two manifest digests identify the support
inventories. A passing build can therefore coexist with a changed supporting
source. Review the difference and edit the draft if needed. Ordinary
promotion and release approval remain separate decisions.

Existing frozen revisions, V2 bundles, and paired review receipts work with
the new comparison. When upgrading from 2.6, stage the authoring sources
with the new generator version and obtain a fresh rescue plan ID before
applying a previously planned draft.

## Act on a citation change

Suppose revision 2 changes a supporting file used by two articles. One author
can keep the existing wording after checking the new evidence. The other
article needs a correction. Preview a case using the exact source path from
the citation-impact report.

```sh
python scripts/publication.py citation-impact 2 --against 1 --source support.txt
python scripts/publication.py citation-case 2 --against 1 --source support.txt
python scripts/publication.py citation-case 2 --against 1 --source support.txt --open CASE_ID
python scripts/publication.py citation-work 2 --case CASE_ID
```

Use the case ID from the preview. Opening the case enrolls the listed articles
and holds new release approvals and ZIP exports until they have been reviewed.
A plain citation-impact report or case preview is read-only. If the current
revision already has an approval, a new ZIP needs a fresh approval after the
review. Previously issued ZIPs remain independently verifiable.

The case identifies observed static citations and retains the original scan's
coverage, including partial results. Inspect that coverage before opening the
case. An omitted article, an external source or a citation introduced on a
later revision falls outside its enrollment. Use `--article writing/name.md`
to plan a case for a specific observed article. The original plan pins the
baseline and candidate manifests, both source identities and each enrolled
Markdown file.

Inspect an item and use the token from its most recent view.

```sh
python scripts/publication.py citation-work 2 --case CASE_ID --article writing/dispatch.md
python scripts/publication.py citation-decide 2 CASE_ID writing/dispatch.md accept --expected FIRST_TOKEN --operator editor --reason "The current evidence still supports this wording."
python scripts/publication.py citation-decide 2 CASE_ID writing/second.md request-changes --expected SECOND_TOKEN --operator editor --reason "Revise the estimate against the new evidence."
```

The focused view shows bounded supporting-file and article wording changes.
An item records the public site's identity, the Markdown and HTML hashes,
and the resolved source member and hash. `accept` records the operator's
judgment about the current evidence. `request-changes` holds the item. The
operator and rationale stay in local history. Tokens bind the exact item,
current revision, evidence and latest decision. Exact retries return the
existing receipt. Re-read the item after another operator acts or after
staging.

Edit the second article and stage it using the normal workflow. First-stage
revision numbers vary by workspace. In this example the edit creates revision 3.

```sh
python scripts/publication.py stage
python scripts/publication.py citation-work 3 --case CASE_ID --article writing/second.md
python scripts/publication.py citation-decide 3 CASE_ID writing/second.md accept --expected NEW_TOKEN --operator editor --reason "Checked the revised estimate against the current source."
python scripts/publication.py decide 3 approve --digest MANIFEST_SHA --reviewer editor --reason "Reviewed the corrected release."
python scripts/publication.py bundle 3 reviewed.zip
```

While a case is active, a previous acceptance carries forward when all of
that item's evidence is identical. Changing the article, its public HTML
companion, the supporting member or its bytes brings the item back for
review. A change to a shared source can affect multiple item decisions.
If both article paths have disappeared, use `confirm-withdrawal` with a
reason after inspecting the current candidate. An HTML-only companion still
counts as public and requires review.

Approval seals all ready active cases in the same database transaction.
Other publication gates must also pass. A single outstanding item holds the
release. A sealed case records the closing approval and stops following
subsequent changes. To read it, use `citation-work REV --case CASE_ID` with
its sealed revision number or the current revision. To see all active and
sealed case IDs, run `citation-work` with the current revision number.

### Preserve private case records

The 2.8 workbench adds its private case tables on the first invocation.
Earlier workspaces start with no open cases. Back up the entire closed
`.publication-local/` directory to retain the cases, dispositions, reasons
and frozen revisions. A damaged candidate can be repaired with its matching
public ZIP using `recover`. To restore a damaged decision record, recover the
private backup. Per-record SHA-256 receipts detect inconsistent stored data;
they do not authenticate identity or protect against someone rewriting the
entire local database. Public ZIPs and portable citation-impact receipts
contain no case history.

## Hand a sealed citation case to a release custodian

After exporting a release, an editor can give a custodian a record of one
sealed case without copying the private workspace. Retain the ZIP from the
case's baseline and the ZIP from its closing approval. In this example
revision 4 sealed the case. Use its exact revision even if the authoring
workspace has moved on.

```sh
python scripts/publication.py citation-release 4 CASE_ID release.zip case.json --baseline baseline.zip
```

The command checks the enrolled items and private decision receipts, then
checks the public archives before writing a new file. An open case, a
mismatched release, or a later request for changes on the closing revision
prevents issuance. Each enrolled writing path and the supporting route must
be present in at least one supplied release. If they existed only in an
intermediate revision, keep the case private. The receipt carries the
accepted or withdrawn outcome, public paths and file hashes. Operator names,
rationales, article bodies and draft content stay in the authoring workspace.

Give the custodian the two ZIPs and receipt. Give them the printed
`receipt_sha256` over a separately trusted channel. From a copy of the
scripts they can inspect the case offline and, if satisfied, restore the
verified closing release into a fresh directory.

```sh
python scripts/publication_evidence.py citation-release case.json release.zip --baseline baseline.zip --expected-id RECEIPT_SHA
python scripts/publication_evidence.py citation-release case.json release.zip --baseline baseline.zip --expected-id RECEIPT_SHA --restore reviewed-site
```

For each article, compare the recorded disposition with the observed
baseline and closing Markdown citations. An accepted article may have
removed the citation after editorial review. `observed` identifies a
rendered static link or embedded image. `not-observed` requires a complete
scan of that article's Markdown. The verifier hashes the actual HTML companion
and observes citations by rendering the public Markdown with the site tools.
`incomplete` covers an HTML-only article or a scan limit. The baseline reports
`absent` if neither article path existed there. A closing `withdrawn` means
both the Markdown and HTML paths are absent.
Read the coverage flag even when a link is observed. The report includes
the actual article, companion and resolved source hashes from each ZIP.
Only a successful verification installs the closing release. A wrong ZIP
or pin can be replaced and the command retried with the same fresh path.
Installation requires a filesystem that supports atomic directory rename
without overwriting an existing destination. Inspection works independently
of this filesystem capability.

If delivery requires continued citation of the source, add `--require-cited`
to either recipient command. This policy requires a present closing
source, at least one accepted article, and an observed static reference to
that source in every accepted article. Confirmed withdrawals are allowed.
An otherwise valid release that rewrote its articles to remove the citation
can therefore be inspected and declined by the custodian before installation.

The detached checks establish the exact bytes in the two supplied archives.
Case enrollment, recorded dispositions and editorial acceptance are
statements from the issuer. A SHA-256 pin protects the receipt in transit.
Trust in the issuer and the authenticity of the pin come from its delivery
channel. The receipt covers its listed articles at the named release.
Later decisions and the state of a live site require separate evidence.

Workspaces, V2 publication ZIPs and sealed cases created with 2.8 can be
used directly. The custodian needs the two ZIPs, the receipt, its separate
pin and these scripts. A public receipt cannot rebuild private case history.

### Require several citation cases for a single release

The custodian can install the closing ZIP only after every case on an independently accepted checklist passes. Save a JSON file with this shape and replace the placeholders with the exact retained SHA-256 values.

```json
{"format":"site-citation-delivery/1","release_manifest":"CLOSING_MANIFEST","cases":[
  {"receipt_sha256":"FIRST_RECEIPT_PIN","require_cited":true},
  {"receipt_sha256":"SECOND_RECEIPT_PIN","require_cited":false}
]}
```

Retain the SHA-256 of those checklist bytes. Supply each receipt pin, receipt file and matching baseline ZIP as one group. Groups may arrive in any order. Each case can have a different baseline. A true policy requires an observed citation in every accepted article and a present source.

```sh
python scripts/publication_evidence.py citation-delivery checklist.json closing.zip \
  --expected-id "$CHECKLIST_PIN" --case "$FIRST_PIN" first.json baseline-one.zip \
  --case "$SECOND_PIN" second.json baseline-two.zip --restore accepted-site
```

The tool stages one verified closing ZIP, checks all required cases, and installs it into a fresh directory. Omit `--restore` to inspect the reports only. Supply one to eight distinct cases. A custodian must independently decide which receipts and policies belong on the checklist. The checklist covers the named cases, with the same static Markdown coverage as the single-receipt command.

### Transfer a complete citation delivery

Prepare one fresh directory to send to a recipient who has the offline scripts. The packer takes the same approved checklist, release and case groups. It verifies the copied evidence before making the directory available.

```sh
python scripts/publication_evidence.py citation-pack checklist.json closing.zip transfer \
  --expected-id "$CHECKLIST_PIN" --case "$FIRST_PIN" first.json baseline-one.zip \
  --case "$SECOND_PIN" second.json baseline-two.zip
```

Copy the entire directory and convey the checklist SHA-256 independently. The recipient can inspect it or restore to a new path outside the packet.

```sh
python scripts/publication_evidence.py citation-open transfer --expected-id "$CHECKLIST_PIN"
python scripts/publication_evidence.py citation-open transfer --expected-id "$CHECKLIST_PIN" --restore accepted-site
```

The directory contains the original checklist and closing ZIP, one receipt per required pin, and one ZIP per distinct baseline manifest. It excludes the operator workspace and unrelated local files. Missing or unexpected members, stale pins and failing case policies stop restoration. The bound is 384 MiB across the packet files, with the existing per-file and case limits. The pin binds the checklist and the release inventories it identifies. Obtain it through a trusted channel.
