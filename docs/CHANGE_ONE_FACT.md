# Worked case: change one fact

For a hiring manager or recruiter, a current title should match in the readable
profile and the machine-readable page data. This synthetic case changes only
`JOB_TITLE` in the sample config:

```json
"JOB_TITLE": "Synthetic Staff Engineer"
```

Run the focused reproducer from the repository root:

```bash
python -m unittest tests.test_build.BuildTests.test_one_fact_change_propagates_to_markdown_html_and_json_ld -v
```

The test builds from the existing `template/` into a temporary directory. It
does not write `site.config.json`, `template/`, `example/`, or `site/`.

Observed output from that temporary build:

```text
profile.md
| Current title | Synthetic Staff Engineer |

profile.html
<tr><td>Current title</td><td>Synthetic Staff Engineer</td></tr>

index.html
<title>Your Full Name: Synthetic Staff Engineer at Your Employer | Your City</title>

index.html JSON-LD
Person.jobTitle = "Synthetic Staff Engineer"
```

The identity eval follows the same config, so after this change
`python scripts/score_identity_eval.py current_title` expects
"Synthetic Staff Engineer" without an edit to `eval/identity_questions.json`.

This proves local propagation and consistency for one config value across
generated Markdown, HTML, and JSON-LD. It does not verify the truth of a title,
subject approval, source quality, indexing, assistant retrieval, or hiring
outcomes. Narrative context, sources, historical roles, and dates still need
manual review and editing where they change.

For a real fork, set `FORK_FACTS_CONFIRMED` to `true` only after the subject
signs every published fact and source. Set `FORK_ABSENCES_CONFIRMED` to `true`
only after checking the stated absences, then run the normal fork, build, and
quality checks.

## Score a complete set of saved answers

Use `python scripts/score_identity_eval.py --list` to see the question IDs.
Create a local UTF-8 JSON object with one nonempty answer string per ID.
For example, the entry for this change is `"current_title": "Synthetic Staff Engineer"`.
Include all remaining IDs. Keep answer files outside the published directory.

```sh
python scripts/score_identity_eval.py --answers current.json
python scripts/score_identity_eval.py --answers current.json --compare-to earlier.json
```

Both sets are scored against the same current questions and configuration.
The comparison names questions that recovered or regressed even if the total
stayed the same. Missing phrases and contradictions appear by question.
Exit 0 means every current answer passed, 1 means at least one failed, and
2 signals invalid input. The scorer never calls an assistant or saves a run.

## Check the evidence after rebuilding

    python scripts/score_identity_eval.py --audit-sources site
    python scripts/score_identity_eval.py --source-changes previous-site site

The audit looks for each filled required phrase within at least one of the
question’s named Markdown or text files. It checks normalized source text,
including markup. Missing phrases or files give exit 1. Invalid input gives
exit 2. An answer-only exclusion such as a year pattern is inappropriate for
an entire page with unrelated dates. Continue to score the actual answer for
contradictions and check factual meaning yourself.

The second command compares the bytes of cited files across two builds and
returns the questions to ask again in dataset order. Added and removed files
also count. Unrelated edits and changes confined to the configuration or
questions are outside this comparison. Both commands resolve example/ and
site/ prefixes against the named build and accept build-relative paths.
