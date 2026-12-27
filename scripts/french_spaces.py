#!/usr/bin/env python3
"""French typography of a catalogue: a NON-BREAKING space before « ? ! : ; » » and after « « » (neoffice-maintenance#3680).

A plain space there lets the browser cut the line at it, and the sign starts the next line alone: on 2.12.2026 the Finance
welcome showed a « ? » alone at the start of a line (554 msgstr of the theme ended « ␣? » with a plain space, 13 with U+00A0).
The translators write plain spaces; this file holds the rule once, for both uses:

  - `french_spaces(text)` is what the nightly translator (translate_po.py) writes: the answer of the model, typeset.
    `scripts/translate/fill_po_in_place.py` of bvisible/neoffice-devops carries the same rule for the sessions' batches:
    keep the two in step (their tests hold the same cases).
  - the command line refuses a translation that does not follow it, in the nightly workflow (before the commit) and in the CI
    of an app (on a push):

      french_spaces.py [--before COMMITTED.po] [--warn-only] FILE.po [FILE.po ...]
      french_spaces.py --base SHA [--ref HEAD] [--warn-only]      # the fr catalogues changed between SHA and HEAD
      french_spaces.py --base HEAD FILE.po [FILE.po ...]          # before a commit: the files as they are on the disk

    Without --before every plain space fails (exit 1). With --before (file mode) or --base (the catalogues a push
    changed), only a translation the committed file did not already carry fails: old damage is named as a warning, so
    that a catalogue not yet passed through the one-off pass does not stay red. --warn-only reports and never fails
    (a run with no range to judge). A catalogue whose language is not French (de.po, it.po) is not read.

The rule never enters a placeholder (`{0}`, `%s`, `%(x)s`, `{{ … }}`, `{% … %}`), an HTML tag, a URL or an entity, and a colon
with no space before it (`12:30`, `http://`) is not reached: only a plain space between a word and the sign changes.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

NBSP = " "

_PROTECTED = (
    r"\{\{.*?\}\}|\{%.*?%\}|\{[^{}\s]*\}|%\([^)]+\)[sdf]|%[sdf]"  # placeholders
    r"|</?[a-zA-Z][^>]*>"  # HTML tags, attributes included
    r"|https?://[^\s\"'<>)]+"  # URLs
    r"|&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);"  # entities
)
# One pass: a protected span is matched first and left as it is, so a sign inside it is never reached, and the space that
# follows it (« {0} : ») still has a non-space character behind it for the lookbehind.
_SPACING = re.compile(
    rf"(?P<protected>{_PROTECTED})|(?P<before>(?<=\S) +(?=[?!:;»]))|(?P<after>« +(?=\S))", re.DOTALL
)


def french_spaces(text: str) -> str:
    """`text` with a non-breaking space where French sets one. A text that already has them is unchanged."""

    def put(match: re.Match) -> str:
        if match.group("protected") is not None:
            return match.group(0)
        return NBSP if match.group("before") is not None else "«" + NBSP

    return _SPACING.sub(put, text)


def plain_french_spaces(text: str) -> list[str]:
    """What `french_spaces` would change in `text`: the plain spaces (with a few characters around them) left before or
    after a French sign. [] when the text is typeset."""
    return [
        text[max(0, m.start() - 12) : m.end() + 6] for m in _SPACING.finditer(text) if m.group("protected") is None
    ]


def is_french(locale: str) -> bool:
    """True for « fr », « fr_CH »: the languages that set a space before a sign."""
    return locale.split("_")[0].lower() == "fr"


# --- reading a catalogue -------------------------------------------------------------------------------

_FIELD = re.compile(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[(\d+)\])?)\s+"(.*)"\s*$')
_ESCAPE = {"n": "\n", "t": "\t"}


def _unescape(body: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ESCAPE.get(m.group(1), m.group(1)), body)


def read_msgstrs(text: str) -> list[tuple[int, str | None, str, int, str]]:
    """[(line of the msgstr, msgctxt, msgid, form, msgstr)] of a .po text, one per form (`msgstr[0]`, `msgstr[1]`…), the
    continuation lines joined: a long msgctxt, msgid or msgstr is wrapped over several lines by polib and Babel, and two
    wrapped entries must not read as one key. Obsolete entries (`#~`) are comments here: never read. Enough of the format
    for this check."""
    out: list[tuple[int, str | None, str, int, str]] = []
    ctx: list = [None]  # one-item holders, so that a continuation line can append to the field being read
    msgid: list = [""]
    forms: dict[int, list] = {}  # form -> [line, text]
    target: tuple[list, int] | None = None  # (holder, index) of the field a continuation line goes to

    def flush() -> None:
        nonlocal forms, target
        for form, (line, body) in forms.items():
            out.append((line, ctx[0], msgid[0], form, body))
        ctx[0], msgid[0], forms, target = None, "", {}, None

    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.rstrip("\r")
        found = _FIELD.match(line)
        if found:
            name, form, body = found.group(1), found.group(2), _unescape(found.group(3))
            if name == "msgctxt":
                if forms:
                    flush()
                ctx[0] = body
                target = (ctx, 0)
            elif name == "msgid":
                if forms:
                    flush()
                msgid[0] = body
                target = (msgid, 0)
            elif name == "msgid_plural":
                target = None
            else:
                entry = [number, body]
                forms[int(form) if form is not None else 0] = entry
                target = (entry, 1)
            continue
        if len(line) >= 2 and line.startswith('"') and line.endswith('"'):
            if target is not None:
                holder, index = target
                holder[index] += _unescape(line[1:-1])
            continue
        # a comment, an obsolete entry or a blank line: the entry is over
        if forms:
            flush()
        target = None
    if forms:
        flush()
    return out


def defects(text: str) -> dict[tuple[str, str, int], tuple[int, str]]:
    """{(msgctxt, msgid, form): (line, msgstr)} of the translations that hold a plain space before or after a French sign."""
    return {
        (ctx or "", msgid, form): (line, msgstr)
        for line, ctx, msgid, form, msgstr in read_msgstrs(text)
        if msgstr and plain_french_spaces(msgstr) and (msgid or ctx)  # the header (empty msgid) is no translation
    }


# --- the command line ----------------------------------------------------------------------------------


def _read(path: str) -> str:
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read().replace("\r\n", "\n")


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def _report(path: str, text: str, committed: str | None, warn_only: bool) -> int:
    """Print what `text` (the catalogue at `path`) holds; the number of NEW defects, which are errors unless `warn_only`."""
    known = defects(committed) if committed is not None else {}
    new = 0
    for key, (line, msgstr) in sorted(defects(text).items(), key=lambda kv: kv[1][0]):
        where = f"file={path},line={line}::{key[1][:70]!r}"
        if key in known and known[key][1] == msgstr:
            print(f"::warning {where} has a plain space before or after a French sign (already so in the committed file)")
        elif warn_only:
            print(f"::warning {where} has a plain space before or after a French sign: write U+00A0")
        else:
            print(f"::error {where} has a plain space before or after a French sign: write U+00A0")
            new += 1
    return new


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("po", nargs="*", help="the catalogue(s) to check")
    parser.add_argument("--before", help="the catalogue as committed: only a translation it did not carry fails")
    parser.add_argument("--base", help="a commit: check the fr catalogues changed between it and --ref, against it")
    parser.add_argument("--ref", default="HEAD", help="with --base: the commit pushed (default HEAD)")
    parser.add_argument("--warn-only", action="store_true", help="report, never fail (no range to judge)")
    args = parser.parse_args(argv)

    failed = 0
    checked = 0
    if args.base:
        names = args.po or _git(
            "diff", "--name-only", "--diff-filter=AM", args.base, args.ref, "--", ":(glob)**/locale/fr*.po"
        ).split()
        for path in names:
            if not is_french(os.path.basename(path)[: -len(".po")]):
                continue
            try:
                old = _git("show", f"{args.base}:{path}").replace("\r\n", "\n")
            except subprocess.CalledProcessError:
                old = ""  # a catalogue the push adds: all of it is new
            new = _read(path) if args.po else _git("show", f"{args.ref}:{path}").replace("\r\n", "\n")
            failed += _report(path, new, old, args.warn_only)
            checked += 1
    else:
        committed = _read(args.before) if args.before and os.path.exists(args.before) else None
        for path in args.po:
            if not is_french(os.path.basename(path).removesuffix(".po")):
                continue
            failed += _report(path, _read(path), committed, args.warn_only)
            checked += 1
    if failed:
        print(
            f"{failed} translation(s) with a plain space before or after a French sign: French sets a non-breaking space "
            "(U+00A0) before ? ! : ; » and after «, or the browser cuts the line there and the sign starts the next one alone. "
            "Fix: run the rule on the msgstr (scripts/french_spaces.py of neoffice-ci, `french_spaces`)."
        )
    else:
        print(f"{checked} French catalogue(s) read, no new plain space")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
