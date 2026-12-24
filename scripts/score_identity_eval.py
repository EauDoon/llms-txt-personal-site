#!/usr/bin/env python3
"""Score a pasted answer or compare complete answer sets against identity questions.

The question, gold answer, must_include and must_not_include fields may hold
{{KEY}} tokens, the placeholders the builder fills. Each is filled from the
site config, so the eval scores this site's current facts and follows a
changed title or date without a hand edit. must_not_match is a literal
regular expression. An eval without tokens never reads the config.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import locale
import re
import sys
from pathlib import Path

from console_output import configure, dump_json
from version import __version__

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "eval" / "identity_questions.json"
DEFAULT_CONFIG = ROOT / "site.config.json"
EXAMPLE_CONFIG = ROOT / "site.config.example.json"
# The builder's placeholder syntax, so one spelling fills pages and the eval.
TOKEN = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
# Optional in the site config, so a fork may have no answer to give.
OPTIONAL_CONFIG_KEYS = ("X_HANDLE", "LINKEDIN_SLUG")
FILLED_FIELDS = ("question", "gold_answer", "must_include", "must_not_include")
SCORING_NOTE = (
    "This is mechanical phrase coverage, not a live-model evaluation or proof "
    "that the answer contains no unsupported claims. Review the answer before publication."
)


def normalize(value: str) -> str:
    return " ".join(value.casefold().split())


def _string_list(value: object, field: str, question_id: str) -> list[str]:
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError("%s.%s must be a list of nonempty strings" % (question_id, field))
    return value


def has_tokens(question: dict[str, object]) -> bool:
    """Return whether any field the config fills holds a {{KEY}} token."""
    for field in FILLED_FIELDS:
        value = question.get(field, [])
        for text in (value if isinstance(value, list) else [value]):
            if isinstance(text, str) and TOKEN.search(text):
                return True
    return False


def fill_question(question: dict[str, object], config: dict[str, object],
                  config_name: str = "the config") -> dict[str, object]:
    """Return a copy of question with every {{KEY}} replaced by its config value.

    A key the config does not set to a nonempty string is an error. Scoring
    the literal token would report a correct answer as missing it.
    """
    def value(match: re.Match[str]) -> str:
        key = match.group(1)
        found = config.get(key)
        if not isinstance(found, str) or not found.strip():
            raise ValueError("%s uses {{%s}}, but %s has no nonempty string value for %s"
                             % (question["id"], key, config_name, key))
        return found

    filled = dict(question)
    for field in FILLED_FIELDS:
        if isinstance(filled.get(field), str):
            filled[field] = TOKEN.sub(value, filled[field])
        elif isinstance(filled.get(field), list):
            filled[field] = [TOKEN.sub(value, item) for item in filled[field]]
    return filled


def fill_eval(dataset: dict[str, object], config: dict[str, object],
              config_name: str = "the config") -> dict[str, object]:
    """Return the dataset with each question's tokens filled from config.

    A question about an optional profile the subject does not have is left
    out: the site has no answer to it.
    """
    absent = {key for key in OPTIONAL_CONFIG_KEYS if config.get(key) in (None, "")}
    return dict(dataset, questions=[
        fill_question(question, config, config_name) for question in dataset["questions"]
        if not any(set(TOKEN.findall(str(question.get(field, "")))) & absent for field in FILLED_FIELDS)])


def self_check(dataset: dict[str, object], questions_with_tokens: set[str]) -> list[str]:
    """Name each filled question whose gold answer fails its own phrase lists.

    A fork that rewrote an absence sentence, or wrote a year into one, keeps
    the sample's literal fragments and patterns until it adapts the eval.
    """
    problems = []
    for question in dataset["questions"]:
        if question["id"] not in questions_with_tokens:
            continue
        result = score_answer(question, question["gold_answer"])
        if not result["passed"]:
            problems.append("%s: the filled gold answer fails its own lists (missing %s, contradictions %s); "
                            "adapt this question to your site"
                            % (question["id"], result["missing"], result["contradictions"]))
    return problems


def read_config(path: Path | str) -> dict[str, object]:
    """Return a site config as build.py reads it, a byte order mark allowed."""
    config_path = Path(path)
    try:
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("cannot read config at %s: %s" % (config_path, exc)) from exc
    if not isinstance(config, dict):
        raise ValueError("config at %s must contain a JSON object" % config_path)
    return config


def load_eval(path: Path | str = DEFAULT_DATA, config: dict[str, object] | None = None) -> dict[str, object]:
    """Read and validate an eval file, filling its tokens when config is given."""
    data_path = Path(path)
    try:
        dataset = json.loads(data_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("cannot read identity eval data at %s: %s" % (data_path, exc)) from exc

    if not isinstance(dataset, dict) or not isinstance(dataset.get("questions"), list):
        raise ValueError("identity eval data must contain a questions list")
    if "scores" in dataset or "runs" in dataset:
        raise ValueError("identity eval data must not contain stored scores or runs")

    seen = set()
    for index, question in enumerate(dataset["questions"]):
        if not isinstance(question, dict):
            raise ValueError("questions[%d] must be an object" % index)
        question_id = question.get("id")
        if not isinstance(question_id, str) or not re.fullmatch(
            r"[a-z][a-z0-9_]*", question_id
        ):
            raise ValueError("questions[%d].id must be a lowercase identifier" % index)
        if question_id in seen:
            raise ValueError("duplicate identity question id: %s" % question_id)
        seen.add(question_id)

        for field in ("question", "gold_answer"):
            if not isinstance(question.get(field), str) or not question[field].strip():
                raise ValueError("%s.%s must be a nonempty string" % (question_id, field))
        _string_list(question.get("source_files"), "source_files", question_id)
        required = _string_list(question.get("must_include"), "must_include", question_id)
        if not required:
            raise ValueError("%s.must_include must not be empty" % question_id)
        _string_list(question.get("must_not_include", []), "must_not_include", question_id)
        patterns = _string_list(
            question.get("must_not_match", []), "must_not_match", question_id
        )
        for pattern in patterns:
            try:
                re.compile(pattern, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(
                    "%s.must_not_match contains an invalid pattern: %s"
                    % (question_id, pattern)
                ) from exc

    return dataset if config is None else fill_eval(dataset, config)


def score_answer(question: dict[str, object], answer: str) -> dict[str, object]:
    normalized_answer = normalize(answer)
    required = question["must_include"]
    missing = [
        phrase for phrase in required if normalize(phrase) not in normalized_answer
    ]
    contradictions = [
        phrase
        for phrase in question.get("must_not_include", [])
        if normalize(phrase) in normalized_answer
    ]
    contradictions.extend(
        pattern
        for pattern in question.get("must_not_match", [])
        if re.search(pattern, answer, re.IGNORECASE)
    )
    earned = len(required) - len(missing)
    possible = len(required)
    return {
        "passed": not missing and not contradictions,
        "earned": earned,
        "possible": possible,
        "missing": missing,
        "contradictions": contradictions,
    }


def read_answer(stream) -> str:
    """Return the answer on standard input, reading redirected bytes as UTF-8 first.

    Windows decodes redirected input in the ANSI code page, such as cp1252, so
    a UTF-8 answer was read as mojibake and a correct answer failed. Bytes
    that are not UTF-8 are still decoded in the stream's own encoding, as
    before, and only input that is neither is refused.
    """
    if stream.isatty():
        print("Paste the assistant answer, then send end-of-file:", file=sys.stderr)
        return stream.read()
    raw = getattr(stream, "buffer", None)
    if raw is None:
        return stream.read()
    data = raw.read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        fallback = getattr(stream, "encoding", None) or locale.getpreferredencoding(False)
        try:
            text = data.decode(fallback)
        except (UnicodeDecodeError, LookupError):
            raise ValueError("standard input is not text in UTF-8 or %s" % fallback) from None
    # Text-mode reads translate line endings; keep doing so.
    return text.replace("\r\n", "\n").replace("\r", "\n")


def score_set(path, questions):
    """Require exactly one nonblank answer per question, regardless of file order."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate answer ID: " + key)
            result[key] = value
        return result

    try:
        answers = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"cannot read answers from {path}: {exc}") from exc
    if not isinstance(answers, dict) or not questions:
        raise ValueError("expected an answer object and at least one question")
    missing = sorted(questions.keys() - answers.keys())
    unknown = sorted(answers.keys() - questions.keys())
    if missing or unknown:
        raise ValueError(f"{path}: missing IDs {missing}, unknown IDs {unknown}")
    rows = []
    for key, question in questions.items():
        answer = answers[key]
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError(f"{path}: {key} requires a nonempty answer string")
        rows.append({"question_id": key, "source_files": question["source_files"],
                     **score_answer(question, answer)})
    return rows


def score_runs(questions, current, previous, *, fail_on_new_errors=False):
    rows = score_set(current, questions)
    count = sum(row["passed"] for row in rows)
    report = {"total": len(rows), "passed_count": count, "passed": count == len(rows),
              "results": rows, "scoring_note": SCORING_NOTE}
    if previous is not None:
        prior = score_set(previous, questions)
        changes = {"recovered": [], "regressed": [], "previous_passed_count": sum(r["passed"] for r in prior)}
        errors = []
        for old, new in zip(prior, rows, strict=True):
            if old["passed"] != new["passed"]:
                changes["recovered" if new["passed"] else "regressed"].append(new["question_id"])
            if fail_on_new_errors:
                added = {field: list((Counter(new[field]) - Counter(old[field])).elements())
                         for field in ("missing", "contradictions")}
                if any(added.values()):
                    errors.append({"question_id": new["question_id"], **added})
        report["comparison"] = changes
        if fail_on_new_errors:
            report["newErrors"] = errors
    return report


def run_history(questions, files, current):
    """Track pass/fail changes in supplied file order, ending with the current set."""
    passed_counts = []
    previous = {}
    failed = {key: [] for key in questions}
    changes = []

    def record(rows):
        position = len(passed_counts) + 1
        passed_counts.append(sum(row["passed"] for row in rows))
        for row in rows:
            key, passed = row["question_id"], row["passed"]
            if not passed:
                failed[key].append(position)
            if key in previous and previous[key] != passed:
                changes.append({"question_id": key, "run": position,
                                "change": "recovered" if passed else "regressed"})
            previous[key] = passed

    for path in files:
        record(score_set(path, questions))
    record(current)
    return {"passed_counts": passed_counts, "changes": changes,
            "failed_runs": {key: runs for key, runs in failed.items() if runs},
            "always_failed": [key for key, runs in failed.items() if len(runs) == len(passed_counts)],
            "intermittent": [key for key, runs in failed.items() if 0 < len(runs) < len(passed_counts)]}


def references(questions):
    """Resolve dataset source names relative to the selected build."""
    if not questions:
        raise ValueError("source checks require at least one question")
    result = {}
    for key, question in questions.items():
        names = []
        for source in question["source_files"]:
            name = source.removeprefix("example/") if source.startswith("example/") else source.removeprefix("site/")
            if (not name.endswith((".md", ".txt")) or "\\" in name or ":" in name
                    or any(part in ("", ".", "..") for part in name.split("/"))):
                raise ValueError("%s needs build-relative Markdown or text sources" % key)
            if name not in names:
                names.append(name)
        if not names:
            raise ValueError("%s has no sources to check" % key)
        result[key] = names
    return result


def source_index(root, refs):
    from build import is_link_like
    from build_inventory import inventory

    if is_link_like(root) or not root.is_dir():
        raise ValueError("expected a local build directory")
    wanted = {path for sources in refs.values() for path in sources}
    return {row["path"]: row["sha256"] for row in inventory(root) if row["path"] in wanted}


def audit_sources(questions, root):
    refs = references(questions)
    files = source_index(root, refs)
    texts = {path: normalize((root / path).read_text(encoding="utf-8")) for path in files}
    results = []
    for key, names in refs.items():
        absent = [name for name in names if name not in texts]
        evidence = []
        missing = []
        for phrase in questions[key]["must_include"]:
            found = [name for name in names if name in texts and normalize(phrase) in texts[name]]
            evidence.append({"phrase": phrase, "files": found})
            if not found:
                missing.append(phrase)
        results.append({"question_id": key, "missingFiles": absent, "missing": missing,
                        "evidence": evidence, "passed": not absent and not missing})
    return {"passed": all(row["passed"] for row in results), "results": results,
            "scope": "Required phrases in named source files. Answer-only exclusions are scored separately."}


def diagnose_sources(questions, answers, root):
    """Separate omissions in an answer from gaps in the named build files."""
    diagnostics = []
    for answer, source in zip(answers, audit_sources(questions, root)["results"], strict=True):
        row = {"question_id": answer["question_id"], "missingFiles": source["missingFiles"],
               "missingFromAnswer": [], "missingFromSources": [], "missingFromBoth": []}
        for item in source["evidence"]:
            if item["phrase"] in answer["missing"]:
                if item["files"]:
                    row["missingFromAnswer"].append(item)
                else:
                    row["missingFromBoth"].append(item["phrase"])
            elif not item["files"]:
                row["missingFromSources"].append(item["phrase"])
        if answer["missing"] or not source["passed"]:
            diagnostics.append(row)
    return diagnostics


def source_changes(questions, previous, current):
    refs = references(questions)
    before, after = source_index(previous, refs), source_index(current, refs)
    added = after.keys() - before.keys()
    removed = before.keys() - after.keys()
    changed = {key for key in before.keys() & after.keys() if before[key] != after[key]}
    touched = added | removed | changed
    return {"added": sorted(added), "removed": sorted(removed), "changed": sorted(changed),
            "questions": [key for key, names in refs.items() if touched.intersection(names)]}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Score one pasted answer or complete identity answer sets offline."
    )
    parser.add_argument("question_id", nargs="?", help="Question identifier to score")
    parser.add_argument(
        "--data",
        type=Path,
        default=DEFAULT_DATA,
        help="Identity eval JSON file",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="Site config whose values fill {{KEY}} tokens in the eval (default: site.config.json, "
        "or site.config.example.json when that is missing); read only when the eval holds tokens",
    )
    parser.add_argument(
        "--list", action="store_true", help="List question identifiers and prompts, filled from the config"
    )
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--audit-sources", type=Path, action="append", metavar="BUILD",
                         help="find required phrases missing from the named local source files")
    sources.add_argument("--source-changes", type=Path, action="append", nargs=2, metavar=("PRIOR", "CURRENT"),
                         help="list questions whose source files changed between local builds")
    parser.add_argument("--answers", type=Path, help="JSON object mapping each selected question ID to an answer")
    parser.add_argument("--source", action="append", metavar="SOURCE",
                        help="Select questions citing this exact source with --list or --answers. Repeat for a union.")
    parser.add_argument("--history", action="append", type=Path, metavar="FILE",
                        help="Prior answer set in run order. Repeat before the current --answers set.")
    parser.add_argument("--compare-to", type=Path, help="Previous answers to rescore using the same questions")
    parser.add_argument("--fail-on-new-errors", action="store_true",
                        help="With --compare-to, fail only for newly missing phrases or contradictions")
    parser.add_argument("--diagnose-sources", type=Path, action="append", metavar="BUILD",
                        help="Compare required phrases in answers and named source files")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    args = parser.parse_args(argv)
    if args.source and not (args.list or args.answers):
        parser.error("--source requires --list or --answers")
    if args.history and not args.answers:
        parser.error("--history requires --answers")
    if args.fail_on_new_errors and not args.compare_to:
        parser.error("--fail-on-new-errors requires --compare-to")
    if args.diagnose_sources and (not args.answers or len(args.diagnose_sources) != 1):
        parser.error("use --diagnose-sources once with --answers")
    if len(args.audit_sources or args.source_changes or []) > 1:
        parser.error("select one audit or source comparison")
    if (args.audit_sources or args.source_changes) and (args.list or args.question_id or args.answers or args.compare_to):
        parser.error("source checks cannot be combined with answer scoring or --list")
    if args.compare_to and not args.answers:
        parser.error("--compare-to requires --answers")
    if args.answers and (args.list or args.question_id):
        parser.error("--answers cannot be combined with --list or a question ID")
    return args


def main(argv: list[str] | None = None) -> int:
    configure()
    args = parse_args(argv)
    try:
        dataset = load_eval(args.data)
        with_tokens = {question["id"] for question in dataset["questions"] if has_tokens(question)}
        if with_tokens:
            config_path = args.config
            if config_path is None:
                config_path = DEFAULT_CONFIG
                if not config_path.is_file():
                    config_path = EXAMPLE_CONFIG
                    print("note: site.config.json not found; answers are filled from site.config.example.json",
                          file=sys.stderr)
            dataset = fill_eval(dataset, read_config(config_path), config_path.name)
            for problem in self_check(dataset, with_tokens):
                print("warning: %s" % problem, file=sys.stderr)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    questions = {question["id"]: question for question in dataset["questions"]}
    total_questions = len(questions)
    if args.source:
        sources = set(args.source)
        known = {path for q in questions.values() for path in q["source_files"]}
        if sources - known:
            print("error: unknown sources: " + ", ".join(sorted(sources - known)), file=sys.stderr)
            return 2
        questions = {key: q for key, q in questions.items() if sources.intersection(q["source_files"])}
    if args.audit_sources or args.source_changes:
        try:
            report = (audit_sources(questions, args.audit_sources[0]) if args.audit_sources else
                      source_changes(questions, *args.source_changes[0]))
        except (ValueError, OSError) as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        dump_json(report)
        return 0 if report.get("passed", True) else 1
    if args.answers:
        try:
            report = score_runs(questions, args.answers, args.compare_to, fail_on_new_errors=args.fail_on_new_errors)
            if args.source:
                report["selection"] = {"sources": sorted(sources), "total_questions": total_questions,
                                       "selected_questions": len(questions)}
            if args.history:
                report["history"] = run_history(questions, args.history, report["results"])
            if args.diagnose_sources:
                report["diagnostics"] = diagnose_sources(questions, report["results"], args.diagnose_sources[0])
        except (ValueError, OSError) as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        dump_json(report)
        if args.fail_on_new_errors:
            return 1 if report["newErrors"] else 0
        return 0 if report["passed"] else 1
    if args.list:
        for question in questions.values():
            print("%s\t%s" % (question["id"], question["question"]))
        return 0
    if not args.question_id:
        print("error: question_id is required unless --list is used", file=sys.stderr)
        return 2
    if args.question_id not in questions:
        print("error: unknown question_id: %s" % args.question_id, file=sys.stderr)
        return 2

    try:
        answer = read_answer(sys.stdin)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if not answer.strip():
        print("error: no assistant answer was provided on standard input", file=sys.stderr)
        return 2

    question = questions[args.question_id]
    result = {
        "question_id": question["id"],
        "question": question["question"],
        "gold_answer": question["gold_answer"],
        "source_files": question["source_files"],
        **score_answer(question, answer),
        "scoring_note": SCORING_NOTE,
    }
    dump_json(result)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
