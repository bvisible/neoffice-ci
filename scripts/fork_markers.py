#!/usr/bin/env python3
"""Fork-marker discipline for the Neoffice forks (frappe, erpnext, wiki, raven, ...).

Every change we make to code that is not ours must carry a `//// Neoffice` comment that says
why (CLAUDE.md, rule "mark every change to code that is not ours"). This script is the
mechanical half of that rule; the AI half (writing the reasons) runs in the fork-markers
workflow of bvisible/neoffice-ci.

  fork_markers.py check  --base SHA --head SHA [--upstream-base SHA] [--json report.json] [--verbose]
      List the hunks of BASE..HEAD that add or remove non-comment lines without a `////`
      marker nearby. Exit 1 when there is at least one.
  fork_markers.py verify --base SHA [--verbose]
      Assert that the working tree differs from BASE by comments only (marker insertions):
      no removed line, every added line a comment or blank. NEOFFICE_FORK_MARKERS.md is
      free-form. Exit 1 otherwise. Run after the AI pass, before committing its work.
  fork_markers.py ruff-version
      The ruff the fork formats with: the `rev` of its astral-sh/ruff-pre-commit hook, else an
      exact `ruff==X.Y.Z` in its pyproject.toml, else RUFF_DEFAULT.
  fork_markers.py format --base SHA [--ruff PATH]
      After the AI pass (and its verify): run `ruff format` on the Python files the pass changed,
      only those ruff found clean at BASE, and keep the result only when it changes nothing but
      blank lines and where comments stand. Never fails: a file it cannot vouch for is left as
      the pass wrote it.

A hunk counts as marked when one of its added lines carries `////`, or when the new file
has a `////` line within LOOKBACK lines above the hunk (a marker placed just before the
change). In a tag-based template (HTML, Vue, Jinja...), a change to the attributes of a
multi-line opening tag counts as marked when the marker sits within LOOKBACK lines above
that tag's `<` line: no comment can go between attributes, so the element is where the
marker lives (neoffice-maintenance#354). A hunk made only of comment lines is a marker
itself, never flagged — and in a Python file a docstring counts as a comment: it cannot
carry a `#` marker, and the lines above it are more docstring, so no placement could ever
satisfy the check (neoffice-maintenance#293). A file that is ours whole declares it with a
`//// Neoffice — added file (no upstream equivalent)` header and needs no per-hunk marker: read
in the first OWN_FILE_HEAD lines, or anywhere in the file when --upstream-base proves that the
upstream tree lacks the file. Files that cannot carry comments (JSON,
PO/MO, images, lockfiles, built assets, symlinks: a symlink holds a path, not text) are flagged unless
NEOFFICE_FORK_MARKERS.md at HEAD names their path. A committed build artifact is skipped when the manifest names it (full
path or glob) in the first column of a table headed `| Artifact |`. A binary file (an image,
a font, a wasm module) may also be matched by a path or glob in the first column of a table
headed `| Binary |`, which gives the reason once for a whole set of files
(neoffice-maintenance#414). With --upstream-base, a change that only moves the fork back to upstream needs no
marker either: a file byte-identical to upstream's, a hunk that leaves upstream's very text where it lands, and a
removal of lines we had added (not of a line of ours that stood in place of one of upstream).
"""
from __future__ import annotations

import argparse
import fnmatch
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tokenize

MARK = "////"
LOOKBACK = 3
MANIFEST = "NEOFFICE_FORK_MARKERS.md"

HASH_COMMENT = {".py", ".pyi", ".yml", ".yaml", ".toml", ".txt", ".cfg", ".ini", ".sh", ".bash", ".gitignore", ".dockerignore", ".conf", ".rb", ".pl", ".r"}
SLASH_COMMENT = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue", ".scss", ".css", ".less", ".java", ".go", ".rs", ".c", ".h", ".cpp", ".swift", ".kt", ".php"}
MARKUP_COMMENT = {".html", ".htm", ".xml", ".svg", ".md", ".jinja", ".j2", ".hbs", ".mustache", ".vue"}
# SQL comments with `--` (and `#` on MariaDB, and /* */): the schema files of a fork carry markers
# like any other source. Classing them "not commentable" sent every marked line of
# framework_mariadb.sql to the manifest and kept the run red for nothing.
SQL_COMMENT = {".sql"}
NOT_COMMENTABLE = {".json", ".po", ".pot", ".mo", ".csv", ".lock", ".map", ".min.js", ".min.css", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".svgz", ".woff", ".woff2", ".ttf", ".eot", ".otf", ".pdf", ".zip", ".gz", ".wasm", ".pyc"}
SKIP_DIRS = ("/dist/", "/node_modules/", "/__pycache__/", "/.git/", "/build/", "/public/frontend/", "/public/dist/", "/locale/", "/translations/", "/.github/")
SKIP_FILES = ("yarn.lock", "package-lock.json", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock", MANIFEST, "manifest.json", "version.json", "sw.js", "service-worker.js", "registerSW.js")
# Built SPA output committed by the build bots (commit-the-build forks): vite hashes its chunks,
# workbox ships its runtime, and none of it is source anyone marks.
_BUILT_ASSET = re.compile(r"(/public/[^/]+/assets/|/public/[^/]+/(index|sw|workbox)[-.][^/]*\.(js|css)$|-[A-Za-z0-9_]{8}\.(js|css)(\.map)?$|/workbox-[^/]+\.js$)")
# A vendored bundle is a build output someone committed, not source anyone edits:
# `public/js/lib/` is where frappe keeps third-party libraries, and a `*.global.js`
# is a tsup IIFE build (that is how the NeoCockpit React library reaches the desk).
# They are minified onto a handful of enormous lines, so there is no line to write a
# marker on — and the check stayed red on every push for five hunks nobody could
# ever mark. A verifier that cannot be satisfied is a verifier people stop reading.
_VENDORED_BUNDLE = re.compile(r"(/public/js/lib/|\.global\.js$)")


def sh(*args: str, cwd: str | None = None) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True, errors="replace").stdout


def ext_of(path: str) -> str:
    low = path.lower()
    for multi in (".min.js", ".min.css", ".bundle.js", ".bundle.css"):
        if low.endswith(multi):
            return multi
    return os.path.splitext(low)[1]


def kind_of(path: str) -> str:
    """'hash' | 'slash' | 'markup' | 'none' | 'skip'"""
    low = "/" + path.lower()
    if (
        any(d in low for d in SKIP_DIRS)
        or os.path.basename(path) in SKIP_FILES
        or _BUILT_ASSET.search("/" + path)
        or _VENDORED_BUNDLE.search("/" + path)
    ):
        return "skip"
    e = ext_of(path)
    if e in NOT_COMMENTABLE or e in (".bundle.js", ".bundle.css"):
        return "none"
    if e in HASH_COMMENT:
        return "hash"
    if e in SLASH_COMMENT:
        return "slash"
    if e in MARKUP_COMMENT:
        return "markup"
    if e in SQL_COMMENT:
        return "sql"
    if e == "":
        return "hash"  # scripts without extension, Makefile-like files
    return "none"


_COMMENT_RE = {
    "hash": re.compile(r"^\s*(#.*)?$"),
    "slash": re.compile(r"^\s*(//.*|/\*.*|\*.*|\*/.*)?$"),
    "markup": re.compile(r"^\s*(<!--.*|-->.*|\{#.*|#\}.*|//.*|/\*.*|\*.*|\*/.*)?$"),
    "sql": re.compile(r"^\s*(--.*|#.*|/\*.*|\*.*|\*/.*)?$"),
}


def is_comment_line(kind: str, line: str) -> bool:
    if MARK in line:
        return True
    rx = _COMMENT_RE.get(kind)
    return bool(rx and rx.match(line))


_BLOCK_DELIMS = {
    "slash": (("/*", "*/"),),
    "markup": (("<!--", "-->"), ("{#", "#}"), ("/*", "*/")),
    "sql": (("/*", "*/"),),
}


_HTML_COMMENT = re.compile(r"^\s*<!--.*-->\s*$")

# After these characters and words, a `/` in JavaScript opens a regular expression
# rather than a division (the usual lexer heuristic). A regex must also close on its
# own line, so a wrong guess never reaches past that line.
_REGEX_AFTER_CHARS = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_AFTER_WORDS = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do", "yield", "await"}


def _regex_may_start(line: str, i: int) -> bool:
    """Whether the `/` at line[i] opens a regex literal. Looks back past spaces only:
    reading the whole line up to every `/` made a long line quadratic (11 s for twenty
    32 000-character lines of divisions, minutes for a minified bundle)."""
    j = i - 1
    while j >= 0 and line[j] in " \t":
        j -= 1
    if j < 0:
        return True
    c = line[j]
    if c in "+-" and j > 0 and line[j - 1] == c:
        return False                 # `a++ / 2` divides
    if c in _REGEX_AFTER_CHARS:
        return True
    k = j
    while k >= 0 and (line[k].isalnum() or line[k] in "_$"):
        k -= 1
    return line[k + 1 : j + 1] in _REGEX_AFTER_WORDS


_REGEX_MAX_LENGTH = 300              # a longer "regex" is read as a division


def _regex_end(line: str, start: int):
    """Index just past the regex literal opened at `start`, flags included, or None
    when nothing closes it within _REGEX_MAX_LENGTH characters on this line: the `/`
    was not a regex after all."""
    i, in_class = start + 1, False
    stop = min(len(line), start + _REGEX_MAX_LENGTH)
    while i < stop:
        c = line[i]
        if c == "\\":
            i += 2
            continue
        if in_class:
            if c == "]":
                in_class = False
        elif c == "[":
            in_class = True
        elif c == "/":
            i += 1
            while i < len(line) and line[i].isalpha():
                i += 1
            return i
        i += 1
    return None


def template_literal_lines(lines: list[str]) -> set[int]:
    """1-based numbers of the lines that sit INSIDE a JS template literal.

    There, `////` is not a comment: it is content, and it is rendered on screen. The
    bot wrote two such lines into frappe's form hero, and every document with a key
    value displayed the sentence under its amount (neoffice-maintenance#331). Nothing
    catches it otherwise -- the file still parses, the tests still pass, and the diff
    looks exactly like a comment.

    A small scanner rather than a regex, because the states NEST and alternate: a
    `${...}` inside a literal is code again (so a `//` in there IS a comment), that
    code may open another literal (`${x ? `a` : `b`}` is everywhere), and a backtick
    inside a quoted string or a comment opens nothing at all. The stack is what says
    which of the two we are in, which a depth counter cannot.

    Two more things a JavaScript lexer knows, and this scanner has to: a `/` after an
    operator, a `(` or a keyword opens a regular expression, whose quotes and backticks
    delimit nothing (one `/"/g` inside a `${...}` flipped every string after it, and
    579 lines of a shop's checkout script read as literal text); and a '...' or "..."
    string never outlives its line, so whatever misleads the scanner on one line stops
    misleading it at the next.
    """
    inside: set[int] = set()
    stack: list[tuple[str, int]] = []   # ("lit", 0) | ("sub", brace depth on entry)
    quote = ""                          # ' or " while inside an ordinary string
    block = False                       # inside /* */
    braces = 0

    def in_literal() -> bool:
        return bool(stack) and stack[-1][0] == "lit"

    for n, line in enumerate(lines, 1):
        if in_literal() and not quote and not block:
            inside.add(n)
        i, L = 0, len(line)
        while i < L:
            c = line[i]
            two = line[i : i + 2]
            if block:
                if two == "*/":
                    block = False
                    i += 2
                    continue
                i += 1
                continue
            if quote:
                if c == "\\":
                    i += 2
                    continue
                if c == quote:
                    quote = ""
                i += 1
                continue
            if in_literal():
                if c == "\\":
                    i += 2
                    continue
                if two == "${":
                    stack.append(("sub", braces))
                    braces += 1
                    i += 2
                    continue
                if c == "`":
                    stack.pop()
                i += 1
                continue
            # plain code -- either the top level or inside a ${ }
            if two == "//":
                break                    # the rest of the line is a comment
            if two == "/*":
                block = True
                i += 2
                continue
            if c == "/" and _regex_may_start(line, i):
                end = _regex_end(line, i)
                if end is not None:
                    i = end              # its quotes and backticks delimit nothing
                    continue
            if c in "'\"":
                quote = c
                i += 1
                continue
            if c == "`":
                stack.append(("lit", 0))
                i += 1
                continue
            if c == "{":
                braces += 1
            elif c == "}":
                braces -= 1
                if stack and stack[-1][0] == "sub" and braces == stack[-1][1]:
                    stack.pop()          # back inside the literal that opened it
            i += 1
        if quote and not line.endswith("\\"):
            quote = ""                   # a '...' or "..." string never outlives its line
    return inside


def block_comment_lines(lines: list[str], kind: str) -> set[int]:
    """1-based numbers of the lines that sit INSIDE a block comment.

    A `/* … */` (or `<!-- … -->`, `{# … #}`) marker spans several lines, and its middle lines
    start with ordinary words. The line regex only recognises a line that OPENS or continues with
    a delimiter, so the marker pass wrote a perfectly good multi-line comment and its own verifier
    then called it code — every push to builder went red and no marker was ever written
    (neoffice-maintenance#205, 2026-09-09). Membership in a block is what makes a line a comment,
    not how it happens to start.
    """
    covered: set[int] = set()
    delims = _BLOCK_DELIMS.get(kind)
    if not delims:
        return covered
    open_tok = close_tok = None
    for n, line in enumerate(lines, start=1):
        rest = line
        while rest:
            if open_tok is None:
                nxt = min(
                    ((rest.find(o), o, c) for o, c in delims if rest.find(o) != -1),
                    default=None,
                )
                if nxt is None:
                    break
                i, open_tok, close_tok = nxt
                rest = rest[i + len(open_tok):]
                covered.add(n)
            else:
                covered.add(n)
                j = rest.find(close_tok)
                if j == -1:
                    break
                rest = rest[j + len(close_tok):]
                open_tok = close_tok = None
    return covered


def _header_path(line: str, prefix: str) -> str:
    """The path named by a `--- a/…` or `+++ b/…` header line of a diff.

    git ends that line with a TAB when the path holds a space, so that patch(1) can tell
    where the name stops. Read raw, `Settings/Assignment Rules/AssignmentRuleView.vue`
    ended in `.vue\\t`, an extension nobody knows: the file was declared to have no
    comment syntax, its hunks could only be excused by naming the path — tab included —
    in the manifest, and verify refused every marker written into it. A red run no
    marker could turn green (neoffice-maintenance#358).
    """
    path = line[len(prefix):] if line.startswith(prefix) else line[4:]
    return path[:-1] if path.endswith("\t") else path


def _binary_paths(line: str) -> tuple[str | None, str | None]:
    """The (old, new) paths of a `Binary files a/… and b/… differ` line; None stands for /dev/null.

    A binary diff has no `--- a/…` / `+++ b/…` header: this line is the only place git names the
    file. Read from the headers alone, every binary came out without a path and was skipped as
    a deleted file, so an image, a font or a wasm module we changed never reached the manifest
    check (neoffice-maintenance#414). A name may itself hold " and ", so each split is tried and
    the one whose two sides name the same file wins; a renamed binary takes the first valid one.
    """
    body = line[len("Binary files "):]
    if body.endswith(" differ"):
        body = body[: -len(" differ")]
    first_valid = None
    start = body.find(" and ")
    while start >= 0:
        old, new = body[:start], body[start + len(" and "):]
        if (old == "/dev/null" or old.startswith("a/")) and (new == "/dev/null" or new.startswith("b/")):
            pair = (None if old == "/dev/null" else old[2:], None if new == "/dev/null" else new[2:])
            if None in pair or pair[0] == pair[1]:
                return pair
            first_valid = first_valid or pair
        start = body.find(" and ", start + 1)
    return first_valid or (None, None)


def parse_diff(diff: str):
    """Yield (path, [hunk]) from a `git diff -U0` output. hunk = dict(old_start, old_count, new_start, new_count, added, removed)."""
    files = []
    cur = None
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            cur = {"path": None, "old_path": None, "hunks": [], "binary": False, "symlink": False}
            files.append(cur)
        elif cur is None:
            continue
        elif line.startswith("--- "):
            cur["old_path"] = None if line[4:] == "/dev/null" else _header_path(line, "--- a/")
        elif line.startswith("+++ "):
            cur["path"] = None if line[4:] == "/dev/null" else _header_path(line, "+++ b/")
        elif line.startswith(("new file mode 120000", "new mode 120000")) or re.match(r"index \w+\.\.\w+ 120000$", line):
            cur["symlink"] = True  # a link holds a path, not text: no marker can sit on it
        elif line.startswith("Binary files"):
            cur["binary"] = True
            old, new = _binary_paths(line)
            cur["old_path"] = cur["old_path"] or old
            cur["path"] = cur["path"] or new
        elif line.startswith("@@"):
            m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
            old_start = int(m.group(1))
            old_count = int(m.group(2)) if m.group(2) is not None else 1
            new_start = int(m.group(3))
            new_count = int(m.group(4)) if m.group(4) is not None else 1
            cur["hunks"].append({"old_start": old_start, "old_count": old_count, "new_start": new_start, "new_count": new_count, "added": [], "removed": []})
        elif cur["hunks"]:
            h = cur["hunks"][-1]
            if line.startswith("+"):
                h["added"].append(line[1:])
            elif line.startswith("-"):
                h["removed"].append(line[1:])
    return [f for f in files if f["path"] is not None or f["binary"]]


def head_lines(head: str, path: str, repo: str) -> list[str]:
    try:
        return sh("git", "show", f"{head}:{path}", cwd=repo).splitlines()
    except subprocess.CalledProcessError:
        return []


def docstring_lines(lines: list[str]) -> set[int]:
    """1-based numbers of the lines covered by bare string statements — docstrings — in a Python file.

    A docstring cannot carry a `#` marker and the LOOKBACK lines above it are more docstring, so a
    docstring edit in a fork file could never pass the check, and the marker pass could never make
    it pass (neoffice-maintenance#293). Documentation is not code: those lines count as comments.
    Only bare string STATEMENTS qualify; a string assigned or passed (an SQL query, a template) is
    code and stays subject to the rule. A file tokenize cannot read yields nothing: back to strict.
    """
    covered: set[int] = set()
    try:
        toks = list(tokenize.generate_tokens(io.StringIO("\n".join(lines) + "\n").readline))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return covered
    statement_start = (None, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT)
    prev = None
    for i, tok in enumerate(toks):
        if tok.type in (tokenize.NL, tokenize.COMMENT):
            continue
        if tok.type == tokenize.STRING and prev in statement_start:
            following = next((t.type for t in toks[i + 1:] if t.type not in (tokenize.NL, tokenize.COMMENT)), None)
            if following in (tokenize.NEWLINE, tokenize.ENDMARKER, None):
                covered.update(range(tok.start[0], tok.end[0] + 1))
        prev = tok.type
    return covered


_OWN_FILE_RE = re.compile(r"////.*added file", re.IGNORECASE)
OWN_FILE_HEAD = 12  # the convention puts the header at the very top


def is_own_file(lines: list[str]) -> bool:
    """True when the file declares itself as ours, with no upstream counterpart.

    The convention (CLAUDE.md) asks for a header — `//// Neoffice — added file (no upstream
    equivalent)` — on a file upstream does not ship. The `////` map exists to tell OUR intent from
    THEIRS inside a file we both have; in a file that is ours whole there is no theirs, so a marker
    per hunk says nothing and the pass rewrites the same file forever. One such hunk sat in the
    middle of a prompt STRING, where no comment can go at all, and kept a fork's run red
    (neoffice-maintenance#205, 2026-09-09).
    """
    return any(_OWN_FILE_RE.search(l) for l in lines[:OWN_FILE_HEAD])


# The claim itself, owner right after the slashes: a marker that only MENTIONS an added file in its
# prose is not a statement about the whole file.
_CLAIM_RE = re.compile(r"////\s*(?:Neoffice|Neoservice)\s*[—–-]+\s*added file\b", re.IGNORECASE)


def absent_from_upstream(repo: str, upstream_base: str | None, path: str) -> bool:
    """True only when `upstream_base` is a commit we can read and `path` is not in its tree.

    Any error answers False (no base, an unknown revision, git failing), so the file stays checked.
    """
    if not upstream_base:
        return False
    known = subprocess.run(["git", "rev-parse", "--verify", "-q", f"{upstream_base}^{{commit}}"], cwd=repo, capture_output=True)
    if known.returncode != 0:
        return False
    listed = subprocess.run(["git", "ls-tree", "--name-only", upstream_base, "--", path], cwd=repo, capture_output=True, text=True)
    return listed.returncode == 0 and not listed.stdout.strip()


def is_own_file_verified(repo: str, upstream_base: str | None, path: str, lines: list[str]) -> bool:
    """A file whose `added file` header sits below line OWN_FILE_HEAD, proved by the upstream instead.

    The position rule above is a guess at where a header would be. In a Vue file that opens with a
    doc comment, or a script that imports first, the header lands past line 12, and then a file that
    is ours whole is asked for a marker on every hunk: 51 of them on one till editor on 2026-10-02,
    one run red from 09:16, while the same run had already found the upstream base and could have
    said the file is not there. With that base the claim is checked, not guessed: the header may
    stand anywhere, provided the upstream tree really lacks the file. Without a base (or when the
    file exists upstream, so the claim is wrong) nothing changes and the hunks stay checked.
    """
    return any(_CLAIM_RE.search(l) for l in lines) and absent_from_upstream(repo, upstream_base, path)


def marker_nearby(lines: list[str], new_start: int, new_count: int) -> bool:
    lo = max(0, new_start - 1 - LOOKBACK)
    hi = min(len(lines), new_start - 1 + max(new_count, 1) + (LOOKBACK if new_count == 0 else 0))
    return any(MARK in l for l in lines[lo:hi])


# Tag-based templates, where an opening tag may span lines and nothing — neither an HTML nor a
# template comment — can sit between its attributes. JSX is not here: it accepts `{/* */}`.
TAGGED = {".html", ".htm", ".vue", ".xml", ".svg", ".jinja", ".j2", ".hbs", ".mustache"}
_TAG_OPEN = re.compile(r"^\s*<[A-Za-z][\w.:-]*")
TAG_SCAN = 40  # how far above an attribute the `<tag` line that opens it may sit


def enclosing_tag_line(lines: list[str], line_no: int) -> int | None:
    """1-based line of the `<tag` whose multi-line opening tag holds line `line_no`, or None.

    The marker for an attribute change can only go on the element, above its `<tag` line, and
    LOOKBACK counts from the hunk: a tag with ten attributes put that marker out of reach.
    Thirteen hunks of the wiki fork carried exactly that marker and were still reported, while
    the manifest promised the case was covered (neoffice-maintenance#354). Scanning up stops at
    the first line that closes a tag (`>`, but not an arrow `=>`): the line is then in content,
    not inside an opening tag, and the ordinary rule applies.
    """
    for n in range(min(line_no, len(lines)), max(0, line_no - TAG_SCAN), -1):
        text = lines[n - 1].rstrip()
        closes = text.endswith(">") and not text.endswith("=>")
        if _TAG_OPEN.match(text):
            return None if closes else n
        if closes:
            return None
    return None


def manifest_table(manifest: list[str], header: str) -> list[str]:
    """Path patterns named in the first column of the manifest tables whose first header cell
    starts with `header`. Only entries holding a `/` count: a bare `*.css` would excuse every
    stylesheet of the fork."""
    patterns: list[str] = []
    in_table = False
    for line in manifest:
        row = line.strip()
        if not row.startswith("|"):
            in_table = False
            continue
        first = row.strip("|").split("|")[0].strip()
        if not in_table:
            in_table = first.lower().startswith(header)
            continue
        patterns += [p for p in re.findall(r"`([^`\s]+)`", first) if "/" in p]
    return patterns


def manifest_artifacts(manifest: list[str]) -> list[str]:
    """Path patterns named in the first column of a manifest table headed `| Artifact |`.

    A commit-the-build fork keeps compiled output in git (wiki's tailwind.css, helpdesk's
    public/desk/**). A marker written INTO an artifact is wiped by the next build and the check
    goes red again, on a file nobody may hand-edit — so the decision is marked at its source
    (the `.gitignore` that un-ignores the output, the generator) and the manifest names the
    artifacts in a table. That table is what this reads.
    """
    return manifest_table(manifest, "artifact")


def manifest_binaries(manifest: list[str]) -> list[str]:
    """Path patterns named in the first column of a manifest table headed `| Binary |`.

    A binary diff has no line a marker could sit on, so a binary we add or change is excused by
    the manifest alone. Naming each file suits a logo; forty-seven PWA splash screens would bury
    the manifest under a list nobody reads, so the table takes a glob and gives the reason once
    (neoffice-maintenance#414). It excuses binaries only: a JSON file keeps needing its own
    entry, its diff is text a reader can follow.
    """
    return manifest_table(manifest, "binary")


def is_listed_artifact(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


_BUILD_HEADING = re.compile(r"\b(build|built|artifacts?|generated|compiled)\b", re.IGNORECASE)


def manifest_lists_build_output(manifest: list[str], path: str) -> bool:
    """True when the manifest lists `path` in a table under a heading that talks of build output.

    Only the tables headed `Artifact` or `Binary` excuse a path. A table headed `Path`, `File` or
    anything else is prose to the check, and the author, who sees the path listed, does not know why
    it is still asked for markers: that cost an investigation on mint (2026-09-22) and twice on raven
    (2026-09-30, 2026-10-02: 24 hash lines of the rebuilt entry point). This lets the report say so.

    The heading is the discriminator. The same manifest names plain source files too, in its "what
    the next merge will fight over" and "unreachable hunks" tables, and telling the author of a
    template to rename a header there is noise (the wiki, 2026-10-03, the day after this hint
    shipped on every path the manifest named).
    """
    heading = ""
    for line in manifest:
        row = line.strip()
        if row.startswith("#"):
            heading = row
            continue
        if not row.startswith("|") or not _BUILD_HEADING.search(heading):
            continue
        first = row.strip("|").split("|")[0]
        if any("/" in pattern and fnmatch.fnmatchcase(path, pattern) for pattern in re.findall(r"`([^`\s]+)`", first)):
            return True
    return False


def same_as_upstream(repo: str, upstream_base: str, head: str, path: str) -> bool:
    """True when `path` at `head` is byte-identical to the same path at `upstream_base`.

    Any error (unknown revision, path absent upstream) answers False, so the hunk stays checked.
    """
    r = subprocess.run(["git", "diff", "--quiet", upstream_base, head, "--", path], cwd=repo, capture_output=True)
    return r.returncode == 0


def lines_of_ours(repo: str, upstream_base: str | None, head: str, path: str) -> set[int] | None:
    """The lines of `path` at `head` that differ from `upstream_base`, numbered as at `head`; None when it cannot tell.

    Where a line of upstream was removed, the two lines it sat between count as ours. A file upstream lacks is ours
    whole, as the diff shows it added; an unknown revision, a binary or a link answers None.
    """
    if not upstream_base:
        return None
    r = subprocess.run(
        ["git", "diff", "--unified=0", "--no-color", "--no-ext-diff", upstream_base, head, "--", path],
        cwd=repo, capture_output=True, text=True,
    )
    if r.returncode != 0:
        return None
    ours: set[int] = set()
    for f in parse_diff(r.stdout):
        if f["binary"] or f["symlink"]:
            return None
        for h in f["hunks"]:
            if h["new_count"]:
                ours.update(range(h["new_start"], h["new_start"] + h["new_count"]))
            else:
                ours.update((h["new_start"], h["new_start"] + 1))
    return ours


def lines_we_added(repo: str, upstream_base: str | None, rev: str, path: str) -> set[int] | None:
    """The lines of `path` at `rev` that we added to upstream, replacing nothing of it (numbered as at `rev`); None when
    it cannot tell. A line of ours that stands in place of one of upstream is not among them."""
    if not upstream_base:
        return None
    r = subprocess.run(
        ["git", "diff", "--unified=0", "--no-color", "--no-ext-diff", upstream_base, rev, "--", path],
        cwd=repo, capture_output=True, text=True,
    )
    if r.returncode != 0:
        return None
    added: set[int] = set()
    for f in parse_diff(r.stdout):
        if f["binary"] or f["symlink"]:
            return None
        for h in f["hunks"]:
            if h["old_count"] == 0 or f["old_path"] is None:
                added.update(range(h["new_start"], h["new_start"] + h["new_count"]))
    return added


def takes_out_only_what_we_added(h: dict, added: set[int] | None) -> bool:
    """True for a hunk that only removes lines we had added to upstream: what stays was there before, marked or not."""
    if added is None or h["added"] or not h["old_count"]:
        return False
    return all(n in added for n in range(h["old_start"], h["old_start"] + h["old_count"]))


def gives_upstream_back(h: dict, ours: set[int] | None) -> bool:
    """True when a hunk of the range leaves, where it lands, the very text of upstream: nothing of ours to explain.

    A removal lands between two lines (git names the one it follows): both must be upstream's.
    """
    if ours is None:
        return False
    span = range(h["new_start"], h["new_start"] + h["new_count"]) if h["new_count"] else (h["new_start"], h["new_start"] + 1)
    return not any(n in ours for n in span)


def check(repo: str, base: str, head: str, verbose: bool, upstream_base: str | None = None):
    diff = sh("git", "diff", "--unified=0", "--no-color", "--no-ext-diff", base, head, "--", ".", cwd=repo)
    manifest = head_lines(head, MANIFEST, repo)
    manifest_text = "\n".join(manifest)
    artifacts = manifest_artifacts(manifest)
    binaries = manifest_binaries(manifest)
    unmarked = []
    for f in parse_diff(diff):
        path = f["path"]
        if path is None:  # deleted file
            continue
        kind = kind_of(path)
        if kind == "skip" or is_listed_artifact(path, artifacts):
            continue
        # A file byte-identical to the upstream it is based on carries no divergence, so there is
        # nothing for a marker to explain, whatever the range changed in it. Without this, taking a
        # regenerated file back to upstream's exact bytes read as an unexplained change, and the
        # marking pass wrote a marker that CREATED the divergence it claimed to document (crm,
        # frontend/auto-imports.d.ts, 2026-09-11).
        if upstream_base and same_as_upstream(repo, upstream_base, head, path):
            continue
        if kind == "none" or f["binary"] or f["symlink"]:
            if path not in manifest_text and not (f["binary"] and is_listed_artifact(path, binaries)):
                if f["binary"]:
                    why = f"binary file — needs its path in {MANIFEST}, or a `| Binary |` table entry matching it"
                elif f["symlink"]:
                    why = f"symlink — it holds a path, not text, so no marker can sit on it: needs an entry naming the path in {MANIFEST}"
                else:
                    why = f"no comment syntax — needs an entry naming the path in {MANIFEST}"
                unmarked.append({"file": path, "kind": "not-commentable", "new_start": 0, "new_count": 0, "why": why, "snippet": []})
            continue
        lines = head_lines(head, path, repo)
        if is_own_file(lines) or is_own_file_verified(repo, upstream_base, path, lines):
            continue  # ours whole: the file header is the marker, per-hunk ones say nothing
        python = kind == "hash" and path.lower().endswith((".py", ".pyi"))
        tagged = ext_of(path) in TAGGED
        doc_head = docstring_lines(lines) if python else set()
        doc_base = None  # the BASE file is only read when a hunk removes lines
        ours = False  # the lines that differ from upstream, read the first time a hunk needs them
        added_at_base = False  # the lines we had added at the base, read the first time a removal needs them
        for h in f["hunks"]:
            added, removed = h["added"], h["removed"]
            # in a -U0 hunk the added lines sit at new_start.., the removed ones at old_start..
            code_added = [a for i, a in enumerate(added) if not is_comment_line(kind, a) and (h["new_start"] + i) not in doc_head]
            if removed and doc_base is None:
                doc_base = docstring_lines(head_lines(base, f["old_path"] or path, repo)) if python else set()
            code_removed = [r for j, r in enumerate(removed) if not is_comment_line(kind, r) and (h["old_start"] + j) not in (doc_base or set())]
            if not code_added and not code_removed:
                continue  # comments, blanks or docstrings only: a marker, or documentation
            if any(MARK in a for a in added):
                continue
            if marker_nearby(lines, h["new_start"], h["new_count"]):
                continue
            if tagged:
                # from the line above the change; for a pure removal, git names the line it follows
                tag = enclosing_tag_line(lines, h["new_start"] - 1 if h["new_count"] else h["new_start"])
                if tag and marker_nearby(lines, tag, 1):
                    continue
            # A hunk that gives upstream its own text back (our code removed, upstream's line restored) carries no
            # divergence, as a file wholly upstream's again does: a marker there would create the divergence it claims
            # to document. Taking the fork's old left sidebar out (2026-11-24) asked for 32 markers on upstream's text.
            if ours is False:
                ours = lines_of_ours(repo, upstream_base, head, path)
            if gives_upstream_back(h, ours):
                continue
            # Removing only lines we had added (a method of ours, a line inside a block of ours) creates no divergence
            # either: what stays beside it was there before. A line of ours that stood in place of one of upstream is
            # not among them: removing it without putting upstream's back loses upstream's text.
            if not h["added"]:
                if added_at_base is False:
                    added_at_base = lines_we_added(repo, upstream_base, base, f["old_path"] or path)
                if takes_out_only_what_we_added(h, added_at_base):
                    continue
            unmarked.append({
                "file": path, "kind": "removed-only" if not added else "modified" if removed else "added",
                "new_start": h["new_start"], "new_count": h["new_count"], "old_count": h["old_count"],
                "snippet": (code_added or code_removed)[:3],
                "why": "no `////` marker in the hunk nor within %d lines above it" % LOOKBACK + (
                    f"; {MANIFEST} names this path: if it is committed build output, the table that lists it "
                    "must be headed `Artifact` (or `Binary`), the only words the check reads"
                    if manifest_lists_build_output(manifest, path)
                    else ""
                ),
            })
    if verbose or True:
        for u in unmarked:
            loc = f"{u['file']}:{u['new_start']}" if u["new_start"] else u["file"]
            print(f"UNMARKED {u['kind']:<15} {loc}  ({u['why']})")
            for s in u["snippet"]:
                print("    | " + s[:140])
    print(f"{len(unmarked)} unmarked hunk(s) in {base[:10]}..{head[:10]}")
    return unmarked


def verify(repo: str, base: str, verbose: bool) -> list[str]:
    diff = sh("git", "diff", "--unified=0", "--no-color", "--no-ext-diff", base, "--", ".", f":!{MANIFEST}", cwd=repo)
    problems = []
    for f in parse_diff(diff):
        path = f["path"] or "(deleted file)"
        kind = kind_of(path)
        # the middle lines of a multi-line marker start with ordinary words: read the file as it
        # now stands and ask whether the line sits inside a block comment
        inside: set[int] = set()
        # `////` inside a JS template literal is not a comment, it is text on screen
        # (neoffice-maintenance#331). is_comment_line() waves it through because the
        # marker is in the line, so the literal has to be found separately.
        in_literal: set[int] = set()
        if kind in _BLOCK_DELIMS:
            try:
                src = pathlib.Path(repo, path).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                src = []
            inside = block_comment_lines(src, kind) if src else set()
            if src and ext_of(path) in (".js", ".ts", ".jsx", ".tsx", ".vue", ".mjs", ".cjs"):
                in_literal = template_literal_lines(src)
        for h in f["hunks"]:
            for r in h["removed"]:
                problems.append(f"{path}: removed line: {r[:120]}")
            for i, a in enumerate(h["added"]):
                if kind in ("none", "skip") or (
                    not is_comment_line(kind, a) and (h["new_start"] + i) not in inside
                ):
                    problems.append(f"{path}:{h['new_start']}: added non-comment line: {a[:120]}")
                # frappe.utils.jinja.safe_render refuses a template whose SOURCE contains ".__"
                # (anti-SSTI), comments included: a marker quoting it took /raven down with a 417.
                elif path.lower().endswith((".html", ".htm", ".jinja", ".j2")) and ".__" in a:
                    problems.append(f"{path}:{h['new_start']}: '.__' in a template comment (safe_render would answer 417): {a[:120]}")
                # A marker inside a template literal is rendered to the user: it took a
                # sentence about a registry onto every document's hero (#331).
                # The exception is an HTML comment: when the literal BUILDS HTML,
                # `<!-- … -->` is a real comment in the DOM and nobody sees it. Refusing
                # that too would leave no legal way to mark those hunks at all -- and a
                # guard with no way out is a guard someone switches off.
                elif (h["new_start"] + i) in in_literal and not _HTML_COMMENT.match(a):
                    problems.append(
                        f"{path}:{h['new_start'] + i}: marker inside a template literal — it would be DISPLAYED, "
                        f"not commented. Move it above the statement that opens the literal, or use <!-- --> "
                        f"if the literal builds HTML: {a[:100]}"
                    )
    for p in problems:
        print("NOT COMMENT-ONLY  " + p)
    print(f"verify: {'OK — comments only' if not problems else str(len(problems)) + ' problem(s)'}")
    return problems


# The marker pass writes comments, but the fork's formatter still decides the blank lines around
# them: a closing marker written at column 0 right under a function body wants two blank lines for
# ruff format. The marker commit skips CI, so only the fork's nightly linter saw it, red on a file
# nobody had touched that day (bvisible/suite, 21.10, neoffice-maintenance#1797).
RUFF_DEFAULT = "0.12.3"  # when the fork pins none: the version the suite fork formats with
PYTHON_EXTS = (".py", ".pyi")
_RUFF_REV = re.compile(r"""^\s*rev:\s*['"]?v?(\d+(?:\.\d+)*)['"]?\s*(#.*)?$""")
_RUFF_PIN = re.compile(r"""['"]ruff==(\d+(?:\.\d+)*)['"]""")


def ruff_version(repo: str) -> str:
    """The ruff the fork formats with: the `rev` of the astral-sh/ruff-pre-commit block of its
    .pre-commit-config.yaml, else an exact `ruff==X.Y.Z` in its pyproject.toml, else RUFF_DEFAULT."""
    try:
        config = pathlib.Path(repo, ".pre-commit-config.yaml").read_text(encoding="utf-8")
    except OSError:
        config = ""
    in_ruff = False
    for line in config.splitlines():
        if re.match(r"\s*-\s*repo:", line):
            in_ruff = "astral-sh/ruff-pre-commit" in line
        elif in_ruff:
            m = _RUFF_REV.match(line)
            if m:
                return m.group(1)
    try:
        m = _RUFF_PIN.search(pathlib.Path(repo, "pyproject.toml").read_text(encoding="utf-8"))
    except OSError:
        m = None
    return m.group(1) if m else RUFF_DEFAULT


def _layout_free_shape(source: str) -> tuple[list[str], list[str]]:
    """What a formatter may not change in a marked file: every code line, exactly (indentation
    included), and the text of every comment line. Blank lines and the indentation of a comment
    are the formatter's to decide."""
    code, comments = [], []
    for line in source.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            comments.append(stripped)
        else:
            code.append(line.rstrip())
    return code, comments


def format_python(repo: str, base: str, ruff: str = "ruff") -> dict[str, list[str]]:
    """`ruff format` on the Python files the marker pass changed since BASE, where it changes only
    the layout around the markers. A file ruff did not find clean at BASE is left alone (the
    formatter would rewrite code the pass never touched); a file whose code lines or comment texts
    it would change is put back as the pass wrote it. Returns what became of each file."""
    done: dict[str, list[str]] = {"formatted": [], "kept": [], "untouched": []}
    env = {**os.environ, "RUFF_NO_CACHE": "true"}  # no .ruff_cache left in the fork's tree
    listed = subprocess.run(
        ["git", "diff", "--name-only", "-z", "--no-renames", base, "--", *[f"*{e}" for e in PYTHON_EXTS]],
        cwd=repo, capture_output=True,
    )
    for path in (p for p in listed.stdout.decode("utf-8", "replace").split("\0") if p):
        before = subprocess.run(["git", "show", f"{base}:{path}"], cwd=repo, capture_output=True)
        if before.returncode != 0:  # a file the pass added: nothing to compare with
            done["untouched"].append(path)
            continue
        try:
            check = subprocess.run(
                [ruff, "format", "--force-exclude", "--check", "--stdin-filename", path, "-"],
                cwd=repo, input=before.stdout, capture_output=True, env=env,
            )
        except OSError:  # no ruff at that path
            check = None
        if check is None or check.returncode != 0:  # not clean at BASE, or a ruff that cannot say
            done["untouched"].append(path)
            continue
        file = pathlib.Path(repo, path)
        written = file.read_bytes()
        try:
            subprocess.run([ruff, "format", "--force-exclude", "--quiet", path], cwd=repo, capture_output=True, check=True, env=env)
            now = file.read_bytes()
            if now == written:
                continue
            if _layout_free_shape(now.decode("utf-8", "replace")) != _layout_free_shape(written.decode("utf-8", "replace")):
                file.write_bytes(written)
                done["kept"].append(path)
            else:
                done["formatted"].append(path)
        except Exception:
            file.write_bytes(written)
            done["kept"].append(path)
    for state, paths in done.items():
        for path in paths:
            print(f"format: {state:9} {path}")
    print(f"format: {len(done['formatted'])} file(s) formatted around their markers, {len(done['kept'])} kept as the pass wrote them")
    return done


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check"); c.add_argument("--base", required=True); c.add_argument("--head", default="HEAD"); c.add_argument("--json"); c.add_argument("--repo", default="."); c.add_argument("--verbose", action="store_true")
    c.add_argument("--upstream-base", help="upstream commit the fork is based on: files identical to it need no marker, and a file it lacks may carry its `added file` header anywhere")
    v = sub.add_parser("verify"); v.add_argument("--base", required=True); v.add_argument("--repo", default="."); v.add_argument("--verbose", action="store_true")
    r = sub.add_parser("ruff-version"); r.add_argument("--repo", default=".")
    f = sub.add_parser("format"); f.add_argument("--base", required=True); f.add_argument("--repo", default="."); f.add_argument("--ruff", default="ruff")
    a = ap.parse_args()
    if a.cmd == "ruff-version":
        print(ruff_version(a.repo))
        return 0
    if a.cmd == "format":
        format_python(a.repo, a.base, a.ruff)
        return 0
    if a.cmd == "check":
        unmarked = check(a.repo, a.base, a.head, a.verbose, a.upstream_base)
        if a.json:
            json.dump({"base": a.base, "head": a.head, "unmarked": unmarked}, open(a.json, "w"), indent=1)
        return 1 if unmarked else 0
    return 1 if verify(a.repo, a.base, a.verbose) else 0


if __name__ == "__main__":
    sys.exit(main())
