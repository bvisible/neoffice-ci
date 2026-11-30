#!/usr/bin/env python3
"""A new microphone of the desk is the one microphone: found without running anything.

Every dictation of Neoffice is one component (bvisible/neoffice-design-system, readme §6.21 « Dictation: one
microphone », 30.11.2026): in the desk the theme's `frappe.neo_dictation` (public/js/dictation.js, on the engine of
public/js/bar_dictation.js), elsewhere a port that reads components/forms/dictation.contract.json. It stops by itself
after 3 s of silence, wears one look and sends nothing. Counted on 30.11.2026 before it: 32 microphones, no two alike
(five icon sources and two emojis, 15 button sizes, 11 listening colours, 13 names for the gesture), none stopping on a
silence. This check stops a new one from being made by hand again.

The rules, each named by the id that a message, the inventory and an exception use:

  hand-made-mic   An added line opens the microphone or transcribes by itself: `getUserMedia({ audio … })`,
                  `new MediaRecorder(`, the browser's speech recognition (`SpeechRecognition`,
                  `webkitSpeechRecognition`), or a call to the transcription (`nora.api.stt.transcribe`,
                  `/v1/audio/transcriptions`). Call `frappe.neo_dictation.listen(button, done, opts)` instead.
  mic-icon        An added line draws a microphone itself: Lucide's `mic` by name (`#icon-lucide-mic`,
                  `data-lucide="mic"`, `icon("mic")`, `lucide("mic")`, `<Mic`), its older path drawn inline, or an
                  emoji (🎙, 🎤). The one microphone draws its own (`frappe.neo_dictation.button(…)`).

It judges the change, not the stock: only the lines a push adds are read, so the 32 microphones of before block nobody
until someone touches them, and `--inventory` lists them. What it reads is the text of the client's files (scripts,
markup); the server, which transcribes, is not judged. The one microphone's own files, bundles (`assets/`, lines of a
bundler's length), vendored libraries, `node_modules/`, `dist/`, `build/`, tests and the `docs/` and `design/` of a
repository (mock-ups) are not read. Nothing is imported or executed.

A microphone that is no dictation (a meeting recorded, a remote assistance call, a video call) says so on its line or on
the line above: `// neo-mic-ok: <why>` (`#` or `<!-- -->` where that is the language's comment), with a reason of three
words at least.
"""

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass

OK_MARK = "neo-mic-ok:"
SCRIPTS = {".js", ".mjs", ".ts", ".jsx", ".tsx", ".vue", ".html", ".svelte"}
# the one microphone's own files: they are what the others call
MODULE_FILES = {
    "dictation.js",
    "bar_dictation.js",
    "dictation.css",
    "Dictation.jsx",
    "NoraEntry.jsx",
    "dictation.card.html",
}
SKIP_PARTS = (
    "/node_modules/",
    "/dist/",
    "/build/",
    "/vendor/",
    "/public/js/lib/",
    "/assets/",
    "/docs/",
    "/design/",
    "/tests/",
    "/__tests__/",
    "/e2e/",
    "/cypress/",
)
BUNDLED_LINE = 400  # a line this long on average is a bundler's
COMMENTS = ("//", "/*", "* ", "#", "<!--")

RULES = {
    "hand-made-mic": [
        re.compile(r"getUserMedia\s*\(\s*\{[^}]*\baudio\s*:\s*(?:true|\{)"),
        re.compile(r"\bnew\s+MediaRecorder\s*\("),
        re.compile(r"\b(?:webkit)?SpeechRecognition\b"),
        re.compile(r"nora\.api\.stt\.transcribe"),
        re.compile(r"/v1/audio/transcriptions"),
    ],
    "mic-icon": [
        re.compile(r"#icon-lucide-mic\b(?!-)"),
        re.compile(r"""data-lucide\s*=\s*["']mic["']"""),
        re.compile(r"""\b(?:icon|lucide)\(\s*["']mic["']"""),
        re.compile(r"<Mic\b(?![A-Za-z])"),
        re.compile(r"M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5"),
        re.compile("[\U0001f399\U0001f3a4]"),
    ],
}
WHAT = {
    "hand-made-mic": "a microphone opened by hand: call frappe.neo_dictation.listen(button, done, opts)",
    "mic-icon": "a microphone drawn by hand: the one microphone draws its own (frappe.neo_dictation.button)",
}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    text: str


def is_judged(path: str) -> bool:
    path = path.replace(os.sep, "/")
    name = os.path.basename(path)
    if os.path.splitext(name)[1].lower() not in SCRIPTS or name in MODULE_FILES:
        return False
    if name.endswith((".min.js", ".test.js", ".spec.js", ".test.ts", ".spec.ts")):
        return False
    return not any(part in "/" + path for part in SKIP_PARTS)


def is_bundled(text: str) -> bool:
    lines = text.count("\n") + 1
    return len(text) > 2000 and len(text) / lines > BUNDLED_LINE


def excused(lines: list[str], number: int) -> bool:
    """`neo-mic-ok: <three words at least>` on the line or on the line above."""
    for at in (number, number - 1):
        if 1 <= at <= len(lines) and OK_MARK in lines[at - 1]:
            reason = lines[at - 1].split(OK_MARK, 1)[1]
            reason = re.sub(r"(\*/|-->)\s*$", "", reason).strip()
            if len(reason.split()) >= 3:
                return True
    return False


def findings_of(path: str, text: str, only: set[int] | None = None) -> list[Finding]:
    """What the text holds, on the lines `only` (None: all of them)."""
    if not is_judged(path) or is_bundled(text):
        return []
    lines = text.splitlines()
    found = []
    for number, line in enumerate(lines, 1):
        if only is not None and number not in only:
            continue
        # a comment that names the transcription is not a microphone
        if line.lstrip().startswith(COMMENTS):
            continue
        for rule, patterns in RULES.items():
            if any(p.search(line) for p in patterns) and not excused(lines, number):
                found.append(Finding(path, number, rule, line.strip()[:120]))
                break
    return found


def added_lines(text: str, base_text: str | None) -> set[int] | None:
    """The lines of `text` new or changed against `base_text`; None when the file is new (every line is)."""
    if base_text is None:
        return None
    new = [" ".join(line.split()) for line in text.splitlines()]
    old = [" ".join(line.split()) for line in base_text.splitlines()]
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    added: set[int] = set()
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            added.update(range(j1 + 1, j2 + 1))
    return added


def new_findings(path: str, text: str, base_text: str | None) -> list[Finding]:
    return findings_of(path, text, added_lines(text, base_text))


def git(root: str, *arguments: str) -> str | None:
    done = subprocess.run(["git", "-C", root, *arguments], capture_output=True, text=True, errors="replace")
    return done.stdout if done.returncode == 0 else None


def holds_a_merge(root: str, base: str) -> bool:
    """A merge of upstream brings their code: not ours to judge."""
    return bool((git(root, "rev-list", "--merges", f"{base}..HEAD") or "").strip())


def changed_files(root: str, base: str, staged: bool, on_disk: bool) -> dict[str, str]:
    arguments = ["diff", "--name-status", "-M"]
    arguments += ["--cached", base] if staged else [base] if on_disk else [base, "HEAD"]
    files = {}
    for line in (git(root, *arguments) or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or parts[0].startswith("D"):
            continue
        now, before = (parts[2], parts[1]) if parts[0][:1] in "RC" and len(parts) > 2 else (parts[1], parts[1])
        files[now] = before
    return files


def inventory(root: str) -> list[Finding]:
    rows = []
    for path in (git(root, "ls-files") or "").splitlines():
        if not is_judged(path):
            continue
        try:
            with open(os.path.join(root, path), encoding="utf-8", errors="replace") as handle:
                rows += findings_of(path, handle.read())
        except OSError:
            continue
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="*", help="files to read from disk, against --base (default HEAD)")
    parser.add_argument("--root", default=".", help="the repository (default: the current directory)")
    parser.add_argument("--base", help="the revision a microphone is new against")
    parser.add_argument("--staged", action="store_true", help="judge the staged files against HEAD")
    parser.add_argument("--inventory", action="store_true", help="list every microphone made by hand, refuse nothing")
    parser.add_argument("--json", action="store_true", help="with --inventory: one JSON document")
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    if args.inventory:
        rows = inventory(root)
        if args.json:
            print(json.dumps([r.__dict__ for r in rows], indent=1, ensure_ascii=False))
        else:
            for r in rows:
                print(f"{r.path}:{r.line}: {r.rule}: {r.text}")
            print(f"{len(rows)} line(s) made by hand")
        return 0

    base = args.base or ("HEAD" if args.staged or args.files else None)
    if not base:
        parser.error("say what a microphone is new against: --base <revision>, --staged, or files")
    on_disk = bool(args.files)
    if not on_disk and not args.staged and holds_a_merge(root, base):
        print("mics: a merge in the range, upstream's code is not judged")
        return 0

    renamed = changed_files(root, base, args.staged, on_disk)
    if on_disk:
        paths = {}
        for path in args.files:
            relative = os.path.relpath(os.path.abspath(path), root)
            paths[relative] = renamed.get(relative, relative)
    else:
        paths = renamed

    findings: list[Finding] = []
    for path, before in paths.items():
        if not is_judged(path):
            continue
        if on_disk:
            try:
                with open(os.path.join(root, path), encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except OSError:
                continue
        else:
            text = git(root, "show", f":{path}" if args.staged else f"HEAD:{path}")
            if text is None:
                continue
        findings += new_findings(path, text, git(root, "show", f"{base}:{before}"))

    on_github = os.environ.get("GITHUB_ACTIONS") == "true"
    for f in findings:
        where = f"file={f.path},line={f.line}" if on_github else f"{f.path}:{f.line}"
        text = f"{f.rule}: {WHAT[f.rule]}"
        print(f"::error {where}::{text}" if on_github else f"{where}: {text}")
    if findings:
        print(
            f"\n{len(findings)} refused: a microphone of Neoffice is the one microphone (neoffice-design-system, readme "
            f"§6.21), or says why it is no dictation on its line: `// {OK_MARK} <why>`. "
            "Why: scripts/check_mics.py of bvisible/neoffice-ci.",
            file=sys.stderr,
        )
        return 1
    print("mics: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
