#!/usr/bin/env python3
"""Report size and structure budget violations across APP.

Usage:
  python3 tools/check_budgets.py            report; exit 1 if any violation fails
  python3 tools/check_budgets.py --baseline record current violations to
                                            tools/budget_baseline.json; exit 0

With a baseline file present, only NEW violations, or existing ones that got
WORSE (larger value), fail. Without one, every violation fails.
"""
import json
import os
import re
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE_PATH = os.path.join(APP, "tools", "budget_baseline.json")

MAX_MD_LINES = 300
MAX_MD_FILES_PER_FOLDER = 12
MAX_HEADINGS_PER_FILE = 25
MAX_PARAGRAPHS_PER_HEADING = 12
MAX_CODE_LINES = 4000   # raised 2026-12-06: the user prefers fewer, bigger files over splitting
MAX_COMMENT_RUN = 6

CODE_EXTS = {".py", ".js", ".swift", ".css", ".html", ".sh"}
SKIP_DIRS = {"data", "dist", "export", "node_modules", "vendor"}   # vendor: third-party code, kept as published
INDEX_NAME = "INDEX.md"
FENCES = ("```", "~~~")
HEADING_RE = re.compile(r"^ {0,3}#{1,6}\s+(.*?)\s*#*\s*$")
LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
BLOCK_COMMENTS = {".js": ("/*", "*/"), ".swift": ("/*", "*/"),
                  ".css": ("/*", "*/"), ".html": ("<!--", "-->")}
LINE_COMMENTS = {".js": "//", ".swift": "//"}


def skipped(name):
    return name in SKIP_DIRS or name.startswith(".")


def rel(path):
    return os.path.relpath(path, APP).replace(os.sep, "/")


def md_structure(lines):
    """Return (heading_count, [(heading_title, paragraph_count), ...])."""
    sections = [["(before first heading)", 0]]
    headings = 0
    prev, in_fence = None, False
    for line in lines:
        s = line.strip()
        if in_fence:
            in_fence = not s.startswith(FENCES)
            continue
        if s.startswith(FENCES):
            in_fence = True
            if prev != "code":
                sections[-1][1] += 1
            prev = "code"
            continue
        m = HEADING_RE.match(line)
        if m:
            headings += 1
            sections.append([m.group(1), 0])
            prev = None
            continue
        if not s:
            prev = None
            continue
        if s.startswith("|"):
            kind = "table"
            if prev != "table":
                sections[-1][1] += 1
        elif LIST_RE.match(line):
            kind = "item"
            sections[-1][1] += 1
        else:
            kind = "prose"
            if prev in (None, "table", "code"):
                sections[-1][1] += 1
        prev = kind
    return headings, sections


def comment_runs(lines, ext):
    """Yield (length, first_line_text) for each run of consecutive comment lines."""
    runs, run, in_block = [], [], False
    close = BLOCK_COMMENTS.get(ext, ("", ""))[1]
    for idx, line in enumerate(lines):
        s = line.strip()
        flag = False
        if in_block:
            flag = True
            in_block = close not in s
        elif ext in (".py", ".sh"):
            flag = s.startswith("#") and not (idx == 0 and s.startswith("#!"))
        elif ext in LINE_COMMENTS and s.startswith(LINE_COMMENTS[ext]):
            flag = True
        elif ext in BLOCK_COMMENTS and s.startswith(BLOCK_COMMENTS[ext][0]):
            flag = True
            in_block = close not in s[len(BLOCK_COMMENTS[ext][0]):]
        if flag:
            run.append(s)
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    return [(len(r), r[0][:60]) for r in runs]


def numbered(subjects):
    """Make subjects unique by appending an occurrence number to repeats."""
    seen, out = {}, []
    for subj in subjects:
        seen[subj] = seen.get(subj, 0) + 1
        out.append(subj if seen[subj] == 1 else "%s [%d]" % (subj, seen[subj]))
    return out


def violation(rule, path, subject, value, limit):
    return {"rule": rule, "path": path, "subject": subject, "value": value, "limit": limit}


def collect():
    """Walk APP and return (violations, file_count, code_count, folder_count)."""
    found, md_count, code_count, folder_count = [], 0, 0, 0
    for dirpath, dirnames, filenames in os.walk(APP):
        dirnames[:] = sorted(d for d in dirnames if not skipped(d))
        folder_count += 1
        path_rel = rel(dirpath)
        mds = [f for f in filenames if f.endswith(".md") and f != INDEX_NAME and not f.startswith(".")]
        if len(mds) > MAX_MD_FILES_PER_FOLDER:
            found.append(violation("md-files-per-folder", path_rel, "", len(mds), MAX_MD_FILES_PER_FOLDER))
        for name in sorted(filenames):
            ext = os.path.splitext(name)[1]
            if name.startswith(".") or ext not in (".md",) + tuple(CODE_EXTS):
                continue
            full = os.path.join(dirpath, name)
            with open(full, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
            fpath = rel(full)
            if ext == ".md":
                md_count += 1
                found.extend(check_md(fpath, lines))
            else:
                code_count += 1
                found.extend(check_code(fpath, ext, lines))
    return found, md_count, code_count, folder_count


def check_md(fpath, lines):
    out = []
    if len(lines) > MAX_MD_LINES:
        out.append(violation("md-lines", fpath, "", len(lines), MAX_MD_LINES))
    headings, sections = md_structure(lines)
    if headings > MAX_HEADINGS_PER_FILE:
        out.append(violation("md-headings", fpath, "", headings, MAX_HEADINGS_PER_FILE))
    titles = numbered([title for title, _ in sections])
    for subject, (_, count) in zip(titles, sections):
        if count > MAX_PARAGRAPHS_PER_HEADING:
            out.append(violation("md-paragraphs-per-heading", fpath, subject,
                                 count, MAX_PARAGRAPHS_PER_HEADING))
    return out


def check_code(fpath, ext, lines):
    out = []
    if len(lines) > MAX_CODE_LINES:
        out.append(violation("code-lines", fpath, "", len(lines), MAX_CODE_LINES))
    runs = comment_runs(lines, ext)
    subjects = numbered([snippet for _, snippet in runs])
    for subject, (length, _) in zip(subjects, runs):
        if length > MAX_COMMENT_RUN:
            out.append(violation("comment-run", fpath, subject, length, MAX_COMMENT_RUN))
    return out


def key(v):
    return "%s|%s|%s" % (v["rule"], v["path"], v["subject"])


def load_baseline():
    if not os.path.isfile(BASELINE_PATH):
        return None
    with open(BASELINE_PATH, encoding="utf-8") as f:
        return {key(v): v["value"] for v in json.load(f)["violations"]}


def classify(found, baseline):
    """Set v['status'] and return the list of violations that fail the run."""
    failing = []
    for v in found:
        if baseline is None:
            v["status"] = "violation"
        elif key(v) not in baseline:
            v["status"] = "NEW"
        elif v["value"] > baseline[key(v)]:
            v["status"] = "WORSE (was %d)" % baseline[key(v)]
        else:
            v["status"] = "existing"
            continue
        failing.append(v)
    return failing


def describe(v):
    where = v["path"] + (" :: " + v["subject"] if v["subject"] else "")
    return "%s  %s  (%d, limit %d)" % (where, v["status"], v["value"], v["limit"])


def print_report(found, failing, counts):
    rules = sorted({v["rule"] for v in found})
    for rule in rules:
        items = [v for v in found if v["rule"] == rule]
        print("\n%s  (%d)" % (rule, len(items)))
        for v in items:
            print("  " + describe(v))
    md, code, folders = counts
    print("\nChecked: %d markdown files, %d code files, %d folders" % (md, code, folders))
    print("Violations: %d total, %d failing" % (len(found), len(failing)))


def main(argv):
    record = "--baseline" in argv
    found, md, code, folders = collect()
    baseline = None if record else load_baseline()
    failing = classify(found, baseline)
    print_report(found, failing, (md, code, folders))
    if record:
        data = {"violations": [{k: v[k] for k in ("rule", "path", "subject", "value", "limit")}
                               for v in found]}
        with open(BASELINE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        print("\nBaseline written: %d violations -> %s" % (len(found), rel(BASELINE_PATH)))
        return 0
    if baseline is None and not found:
        print("\nPASS")
    elif failing:
        print("\nFAIL")
    else:
        print("\nPASS (existing violations only; see baseline)")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
