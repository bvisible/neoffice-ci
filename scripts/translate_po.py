#!/usr/bin/env python3
"""Headless PO translator — fills empty msgstr with Haiku, in CI.

The manual half of the pipeline already exists (translate.sh does
generate-pot-file / update-po-files / compile-po-to-mo; the /translate skill does
the AI step interactively). This is the missing piece: a NON-interactive
translator the CI runs on every push, so new user-facing strings get translated
without anyone opening a session.

Design, on purpose:
- Only ever fills entries whose msgstr is empty. A human translation is never
  overwritten, and a re-run is a no-op — safe to run on every push.
- Never writes a translation identical to the source. Frappe merges every app's
  catalogue into one flat dict, last app installed winning, so an identity does
  not say nothing — it erases what another app translated, site-wide (#335).
- Never asks for a word the desk already has. The same flat dictionary means a bare
  msgid this app translates REPLACES the core's word on every screen (« Solde » read
  « Équilibre », « Commande » « Ordre »: neoffice-maintenance#619). So a bare msgid that
  frappe or a dependency app of the bench (erpnext, payments, neoffice_theme…) already
  translates is left EMPTY: Frappe ignores an empty value, the desk keeps the core's word,
  and the core can correct it later without a stale copy here overriding the correction.
  Copying the core's word instead would freeze it. A msgid with a context is another key
  (`msgid:context`) and is translated as before.
- Never fills a bare msgid this catalogue also carries WITH a context. An app that says its sense of a
  word through a context (`word:context` is looked up before the bare word, so no other app can take
  the sense) has chosen not to own the bare word: a bare entry of its own can only replace the sense
  another app gives it, on every screen. The extractor re-emits such a bare msgid every night (a DocType
  label is read without context), so the night used to undo, each time, what the app had removed on
  purpose: it stays EMPTY, like the core's words, and a human's translation of it is never touched.
- Never fills a bare msgid the app declares removed on purpose: `keep_empty.txt` next to the PO files,
  one msgid per line (blank lines and `#` comments ignored). It covers what the rule above cannot see:
  a word the app dropped altogether, with no contexted twin, because another app's word must win. The
  extractor brings such a msgid back every night (a Select option is read without context) and, with
  the account back, the night put it back each time, a commit that `[skip ci]` kept from any test.
- Never writes a word the app retired: `glossary_<lang>.txt` next to the PO files, one line per word,
  `pattern<TAB>what to write instead` (a Python regular expression, matched case-insensitively; the
  replacement may be left out; blank lines and `#` comments ignored). The lines go into the prompt as hard
  rules, and a translation that still matches one is dropped (left empty, like a placeholder mismatch) and
  named in the log. An app that settled its vocabulary, one word per thing on screen, guards it with a check
  of its own in pre-commit and CI; the night commits without either, so the first new string that said
  "visit" would have brought the old word back. The app's own check reads the same file: one list.
- Typesets a French answer: a NON-BREAKING space (U+00A0) before « ? ! : ; » » and after « « », whatever the model
  wrote (`french_spaces.py`, neoffice-maintenance#3680). A plain space lets the browser cut the line there and leave the
  sign alone at the start of the next one. A placeholder, a tag, a URL and a time are never touched, and the workflow
  refuses a catalogue that carries a new plain space (`french_spaces.py` on the command line).
- Placeholders, format specifiers and HTML are preserved verbatim (the model is
  told, and we verify every returned string still carries them; a mismatch is
  dropped, never written).
- The model is Haiku, billed to the subscription via the `claude` CLI print
  mode (CLAUDE_CODE_OAUTH_TOKEN): translation is volume, not reasoning, and
  Haiku 5.5 does it well for much less (fleet rule since 2026-10-08, Sonnet before).
- Fixes the PO `Language:` header while here (an empty one kills `bench build`).
- Writes the file IN PLACE (#1953): the answers go into the text of the file, on the `msgstr ""` line of each
  entry they fill, and nothing else moves. It used to read the catalogue with polib and save it back, which
  re-wraps every long msgstr at 78 columns: the night rewrote thousands of lines it had no reason to touch
  (6 420 lines of one fr.po for a few filled entries), and every branch that had edited the same entries in
  the old form then merged into duplicate entries and two translations glued in one msgstr. The file is
  written only when a re-read proves that every filled entry carries its answer and that no other entry, no
  comment, no flag and no line moved; if it does not, nothing is written and the run fails, loudly. A plural
  entry is not filled (it has no bare `msgstr`): it is not asked for either.

Exit 0 whether or not anything changed, and after a partial failure; prints a
one-line summary. A single failed batch never raises into the workflow: it logs and
moves on, leaving those msgids empty for the next run.

Exit 1 in the two cases where going green would hide that nothing can be translated
(#827): the Claude account behind CI has reached its usage limit (every later call
fails the same way, so the run stops at the first batch), or every call of the run
failed. The night then fails ONCE, with the reason on the run's summary, instead of
staying green for as long as the limit lasts.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import polib

# Next to this file (the workflow fetches both): the rule of French typography, one copy for the night and the check.
from french_spaces import french_spaces, is_french

# Tokens that must survive translation untouched. If a returned string loses any
# token the source had, we reject that translation (keep the msgid empty).
_PLACEHOLDER = re.compile(
    r"""(\{[^{}]*\}      # {0}, {name}, {} , {{ jinja }} handled by the {{ below
        |\{\{.*?\}\}      # {{ jinja }}
        |%\([^)]*\)[sdrfg]  # %(name)s
        |%[sdrfgi]        # %s %d …
        |</?[a-zA-Z][^>]*>) # HTML tags
    """,
    re.VERBOSE,
)

RULES = (
    "You translate Frappe ERP UI strings from English to {lang_name} for a Swiss "
    "business audience. Rules, strictly:\n"
    "- Swiss French register when the target is French: vouvoiement, currency CHF, "
    "calm professional tone, no marketing hype.\n"
    "- Preserve EVERY placeholder and tag verbatim and in place: {{0}}, {{name}}, "
    "{{{{ jinja }}}}, %s, %d, %(x)s, and HTML like <b>…</b>. Never translate, "
    "reorder inside, or drop them.\n"
    "- Preserve leading/trailing whitespace and trailing punctuation/colons.\n"
    "- Keep product names, code identifiers, DocType names and units as-is.\n"
    "- Translate the meaning, not word-for-word; keep it short (it is a UI label).\n"
    "- If a string should not change (already a proper noun, a code, a symbol), "
    "return it unchanged.\n"
    "Return ONLY a JSON array of objects {{\"i\": <index>, \"t\": <translation>}}, "
    "one per input item, no prose, no code fence."
)

LANG_NAMES = {"fr": "French", "de": "German", "it": "Italian", "en": "English"}

# What the CLI says when the account behind CI has used its allowance: « You've hit your weekly limit
# · resets Sep 28, 8pm (UTC) », « Claude usage limit reached. Your limit will reset at 8pm », « 5-hour
# limit reached ∙ resets 3pm ». Only ever read on a call that FAILED: a good answer is never scanned,
# so a string of the app that happens to say « resets » cannot be taken for a limit.
_LIMIT_MESSAGE = re.compile(
    r"hit your .*limit|weekly limit|usage limit|session limit|rate limit|limit reached|limit will reset"
    r"|\bresets\b",
    re.IGNORECASE,
)


class AccountLimitError(RuntimeError):
    """The Claude account behind CI has reached its usage limit: no later call can work until it resets."""


class ClaudeCallError(RuntimeError):
    """One call to the Claude CLI failed for a reason that may pass (timeout, transient error, no CLI)."""


def _tokens(s: str) -> list[str]:
    return sorted(_PLACEHOLDER.findall(s))


def _read_reply(stdout: str) -> tuple[bool, str]:
    """(is_error, text) of what `claude -p --output-format json` printed on STDOUT."""
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return False, stdout  # some versions print the text directly
    if isinstance(data, list):  # --verbose prints every message: the last "result" is the answer
        data = next((m for m in reversed(data) if isinstance(m, dict) and m.get("type") == "result"), {})
    if not isinstance(data, dict):
        return False, stdout
    return bool(data.get("is_error")), str(data.get("result") or "")


def _claude(prompt: str, model: str) -> str:
    """Call the Claude CLI in print mode and return the model's text.

    Raises AccountLimitError when the account's usage limit is reached (every later call would fail
    the same way, so the caller stops), and ClaudeCallError for any other failure of the call.

    The CLI writes its error message on STDOUT, as JSON with `is_error`, and leaves stderr empty. This
    function used to read stderr only: a limit came out as « claude exited 1: » with nothing after it,
    the batch was skipped like any other, and the nightly translation stayed green for two nights with
    0 of 189 strings filled (#827).
    """
    try:
        proc = subprocess.run(
            ["claude", "-p", prompt, "--model", model, "--output-format", "json"],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:  # noqa: BLE001
        raise ClaudeCallError(f"claude CLI call failed: {e}") from e
    is_error, text = _read_reply(proc.stdout)
    if proc.returncode == 0 and not is_error:
        return text
    detail = (text or proc.stderr or "").strip()
    if _LIMIT_MESSAGE.search(detail):
        raise AccountLimitError(detail[:300])
    raise ClaudeCallError(f"claude exited {proc.returncode}: {detail[:200] or 'no message'}")


# --- the words the desk already has --------------------------------------------------------------

def _read_po_words(path: Path) -> dict[str, str]:
    """{bare msgid: msgstr} of one PO file. Entries with a context, plurals, obsolete and empty ones say
    nothing a bare msgid could collide with, and are left out. An unreadable file reads as empty: the
    vocabulary is a help, never a reason to stop a night. A file that is not there is normal (frappe has
    no CSV, most apps have no PO for a locale) and says nothing."""
    if not path.is_file():
        return {}
    try:
        catalogue = polib.pofile(str(path))
    except (OSError, ValueError, UnicodeDecodeError) as e:  # polib raises OSError on a syntax error
        print(f"  ! vocabulary: cannot read {path}: {e}", file=sys.stderr)
        return {}
    return {
        e.msgid: e.msgstr
        for e in catalogue
        if e.msgid and e.msgstr.strip() and not (e.obsolete or e.msgctxt or e.msgid_plural)
    }


def _read_csv_words(path: Path) -> dict[str, str]:
    """{bare msgid: translation} of a Frappe `translations/<lang>.csv` (source, translation[, context])."""
    words: dict[str, str] = {}
    if not path.is_file():
        return words
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            for row in csv.reader(fh):
                if len(row) >= 2 and row[0] and row[1].strip() and not (len(row) > 2 and row[2].strip()):
                    words[row[0]] = row[1]
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        print(f"  ! vocabulary: cannot read {path}: {e}", file=sys.stderr)
    return words


def _app_words(package_dir: Path, lang: str) -> dict[str, str]:
    """What one app's SOURCE files translate, the way Frappe merges them: the CSV, then the PO on top.

    An identity (the English word said back) is dropped after the merge: it is no translation, it is the
    veto `translate_batch` refuses to write, and it must not stop a real translation being asked for.
    """
    words = _read_csv_words(package_dir / "translations" / f"{lang}.csv")
    words.update(_read_po_words(package_dir / "locale" / f"{lang}.po"))
    return {k: v for k, v in words.items() if v.strip() != k.strip()}


def core_vocabulary(po_path: str, lang: str) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """({bare msgid: (app, word)}, [apps read]) — what the bench around this PO file already translates.

    The bench is the one the workflow builds: `apps/frappe`, then every dependency app it got next to
    the app being translated (erpnext, payments, neoffice_theme… as `install_apps` says). The app's own
    catalogue is not part of it. Outside a bench (a laptop, a test) nothing is known and everything is
    translated as before. Read from source files: no site, no import of any app, no compiled `.mo`.
    """
    here = Path(po_path).resolve()
    apps_dir = next((d for d in here.parents if d.name == "apps" and (d / "frappe").is_dir()), None)
    if apps_dir is None:
        return {}, []
    target = here.relative_to(apps_dir).parts[0]
    siblings = sorted(
        (d for d in apps_dir.iterdir() if d.is_dir() and not d.name.startswith(".") and d.name != target),
        key=lambda d: (d.name != "frappe", d.name),
    )
    vocabulary: dict[str, tuple[str, str]] = {}
    read: list[str] = []
    for app in siblings:
        package = next((d for d in (app / app.name, app / app.name.replace("-", "_")) if d.is_dir()), None)
        if package is None:
            continue
        words = _app_words(package, lang)
        if words:
            read.append(app.name)
        for msgid, word in words.items():
            vocabulary.setdefault(msgid, (app.name, word))
    return vocabulary, read


def _left_to_the_core(entry: polib.POEntry, vocabulary: dict[str, tuple[str, str]]) -> bool:
    """True for an empty bare msgid the core already translates (see the design notes above)."""
    return not (entry.msgctxt or entry.msgid_plural) and entry.msgid in vocabulary


def _left_to_its_context(entry: polib.POEntry, contexted: set[str]) -> bool:
    """True for an empty bare msgid this catalogue also carries with a context (see the design notes above)."""
    return not (entry.msgctxt or entry.msgid_plural) and entry.msgid in contexted


KEEP_EMPTY_FILE = "keep_empty.txt"


def _read_keep_empty(po_path: Path) -> set[str]:
    """The bare msgids the app declares removed on purpose (see the design notes above). A file that is not
    there declares nothing, and neither does one that cannot be read: the declaration is a help, never a
    reason to stop a night."""
    path = po_path.parent / KEEP_EMPTY_FILE
    if not path.is_file():
        return set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as e:
        print(f"  ! keep-empty: cannot read {path}: {e}", file=sys.stderr)
        return set()
    return {line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")}


def _left_by_declaration(entry: polib.POEntry, declared: set[str]) -> bool:
    """True for an empty bare msgid the app declares removed on purpose."""
    return not (entry.msgctxt or entry.msgid_plural) and entry.msgid in declared


# --- the words the app retired --------------------------------------------------------------------

GLOSSARY_FILE = "glossary_{lang}.txt"


class RetiredWord(NamedTuple):
    pattern: str  # as the app wrote it, and as the model reads it
    regex: re.Pattern
    instead: str  # what to write instead; empty when the app did not say


def parse_glossary(text: str, name: str) -> list[RetiredWord]:
    """The retired words of one glossary file's text (see the design notes above). A line that is not a
    regular expression is named and skipped: the others still hold."""
    retired = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        pattern, _, instead = line.partition("\t")
        pattern, instead = pattern.strip(), instead.strip()
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            print(f"  ! glossary: {name}:{number} is not a regular expression ({e}), skipped: {pattern!r}",
                  file=sys.stderr)
            continue
        retired.append(RetiredWord(pattern, regex, instead))
    return retired


def read_glossary(po_path: Path, lang: str) -> list[RetiredWord]:
    """The words the app retired for this language. A file that is not there retires nothing, and neither does
    one that cannot be read: the glossary is a help, never a reason to stop a night."""
    path = po_path.parent / GLOSSARY_FILE.format(lang=lang)
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"  ! glossary: cannot read {path}: {e}", file=sys.stderr)
        return []
    return parse_glossary(text, path.name)


def _glossary_rules(retired: list[RetiredWord], lang_name: str) -> str:
    """The prompt's paragraph that gives the model the retired words, or nothing without any."""
    if not retired:
        return ""
    lines = "\n".join(
        f"- {w.pattern}" + (f"  ->  write instead: {w.instead}" if w.instead else "") for w in retired
    )
    return (
        f"\n\nThis app has RETIRED some {lang_name} words from its screens. A translation matching one of these "
        "patterns (Python regular expressions, case-insensitive) is thrown away: never use these words, in any "
        "form, and write what each line says instead:\n" + lines
    )


def _retired_in(text: str, retired: list[RetiredWord]) -> tuple[str, RetiredWord] | None:
    """(the words matched, the rule) of the first retired word `text` uses, or None."""
    for word in retired:
        found = word.regex.search(text)
        if found:
            return found.group(0), word
    return None


def _parse_json_array(text: str) -> list[dict]:
    text = text.strip()
    # tolerate a ```json fence or leading prose
    m = re.search(r"\[.*\]", text, re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def translate_batch(
    items: list[str], lang: str, model: str, retired: list[RetiredWord] | None = None
) -> dict[int, str]:
    """items -> {index: translation}, only for verified-safe translations.

    `retired` are the words the app retired (`read_glossary`): the model is told, and a translation that
    still uses one is dropped.

    Raises AccountLimitError or ClaudeCallError when the call itself failed (see `_claude`); a call that
    answered, with nothing safe to write, returns {}.
    """
    retired = retired or []
    lang_name = LANG_NAMES.get(lang, lang)
    numbered = [{"i": i, "s": s} for i, s in enumerate(items)]
    prompt = (
        RULES.format(lang_name=lang_name)
        + _glossary_rules(retired, lang_name)
        + "\n\nTranslate these items:\n"
        + json.dumps(numbered, ensure_ascii=False)
    )
    out = _parse_json_array(_claude(prompt, model))
    result: dict[int, str] = {}
    for row in out:
        i, t = row.get("i"), row.get("t")
        if not isinstance(i, int) or not isinstance(t, str) or not (0 <= i < len(items)):
            continue
        # Refuse any translation that lost or invented a placeholder/tag.
        if _tokens(t) != _tokens(items[i]):
            print(f"  ~ dropped (token mismatch): {items[i]!r}", file=sys.stderr)
            continue
        if t.strip() == "":
            continue
        # An identity translation is a fleet-wide VETO, not a translation.
        # `get_translations_from_apps` merges every installed app's catalogue in
        # installation order, last one wins -- so a catalogue that answers
        # "System Manager" for "System Manager" does not merely say nothing: it
        # ERASES the real translation another app ships, on every screen of the
        # site. Measured on the dev instance 2026-09-10: 1345 msgids where two
        # installed apps disagree, 43 of them won by an identity, "System
        # Manager" (disputed by 29 apps) among them -- so the whole fleet reads
        # the English (neoffice-maintenance#335).
        #
        # An empty msgstr says the same thing (this app has no opinion) and costs
        # nothing: the screen falls back to the source text either way, and
        # another app's real translation is free to apply. So the model's answer
        # is dropped rather than written, and the entry stays open for a later
        # run that finds a better word.
        if t.strip() == items[i].strip():
            print(f"  ~ dropped (identity, would veto other apps): {items[i]!r}", file=sys.stderr)
            continue
        # A word the app retired is left empty, like a lost placeholder: the next night asks again.
        hit = _retired_in(t, retired)
        if hit:
            words, rule = hit
            instead = f", write: {rule.instead}" if rule.instead else ""
            print(f"  ~ dropped (retired word « {words} »{instead}): {items[i]!r} -> {t!r}", file=sys.stderr)
            continue
        # French sets a NON-BREAKING space before « ? ! : ; » » and after « « »: the model writes plain ones, and a plain
        # space lets the browser leave the sign alone at the start of a line (#3680). Typeset here, after every check
        # above has read the answer as the model gave it.
        result[i] = french_spaces(t) if is_french(lang) else t
    return result

# --- writing the answers into the file ------------------------------------------------------------

_FIELD = re.compile(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?) "(.*)"$')
_LANGUAGE_HEADER = re.compile(r'^"Language:[ \t]*\\n"$')


class WriteRefused(RuntimeError):
    """The file was not written: the re-read could not prove that only the filled lines changed."""


def _scan_entries(lines: list[str]) -> list[dict]:
    """The entries of a PO text, in file order, as {field: [first line, last line, text]} (line numbers from 0).

    Enough of the format to find where a msgstr stands: msgctxt, msgid, msgid_plural, msgstr and msgstr[n],
    each on one line or over continuation lines, an entry ending at a blank line or where the next one starts.
    Obsolete entries (`#~`) and comments are not fields and are never read.
    """
    entries: list[dict] = []
    entry: dict | None = None
    field: str | None = None
    for number, raw in enumerate(lines):
        line = raw.rstrip("\r")
        found = _FIELD.match(line)
        if found:
            name, body = found.groups()
            starts = name == "msgctxt" or (
                name == "msgid" and (entry is None or any(k.startswith("msgstr") for k in entry))
            )
            if starts or entry is None:
                entry = {}
                entries.append(entry)
            entry[name] = [number, number, polib.unescape(body)]
            field = name
        elif field is not None and entry is not None and len(line) >= 2 and line[0] == '"' and line[-1] == '"':
            entry[field][1] = number
            entry[field][2] += polib.unescape(line[1:-1])
        else:
            field = None
            if not line.strip():
                entry = None
    return entries


def _filled_lines(
    lines: list[str], answers: dict[tuple[str, str | None], str], language: str
) -> tuple[list[str], int, bool]:
    """(new lines, entries filled, header fixed): `lines` with each answer put on the `msgstr ""` line of its
    entry, and the empty `Language:` line of the header given `language`. Nothing else is touched.

    Only a bare `msgstr ""` on a line of its own is filled: a plural entry, a msgstr that is not empty and one
    written over continuation lines are left exactly as they are.
    """
    entries = _scan_entries(lines)
    replace: dict[int, str] = {}
    after: dict[int, str] = {}
    filled = 0
    for entry in entries:
        if "msgid" not in entry or "msgstr" not in entry or "msgid_plural" in entry:
            continue
        msgid = entry["msgid"][2]
        first, last, value = entry["msgstr"]
        if not msgid or value != "" or first != last:
            continue
        key = (msgid, entry["msgctxt"][2] if "msgctxt" in entry else None)
        if key in answers:
            replace[first] = f'msgstr "{polib.escape(answers[key])}"'
            filled += 1

    fixed = False
    header = next((e for e in entries if "msgid" in e and e["msgid"][2] == "" and "msgctxt" not in e), None)
    if header is not None and "msgstr" in header and language:
        first, last, text = header["msgstr"]
        current = re.search(r"^Language:[ \t]*(.*)$", text, re.MULTILINE)
        if current is None:
            after[last] = f'"Language: {language}\\n"'
            fixed = True
        elif not current.group(1).strip():
            at = next((i for i in range(first, last + 1) if _LANGUAGE_HEADER.match(lines[i].rstrip("\r"))), None)
            if at is not None:
                replace[at] = f'"Language: {language}\\n"'
                fixed = True

    new: list[str] = []
    for number, raw in enumerate(lines):
        eol = "\r" if raw.endswith("\r") else ""
        new.append(replace[number] + eol if number in replace else raw)
        if number in after:
            new.append(after[number] + eol)
    return new, filled, fixed


def _duplicates(catalogue: polib.POFile) -> set[tuple[str | None, str]]:
    seen: set[tuple[str | None, str]] = set()
    twice: set[tuple[str | None, str]] = set()
    for e in catalogue:
        key = (e.msgctxt, e.msgid)
        (twice if key in seen else seen).add(key)
    return twice


def _prove(original: str, written: str, answers: dict, language: str, filled: int, fixed: bool) -> list[str]:
    """What is wrong with `written` as a re-read of `original` plus the answers: [] when nothing is."""
    problems: list[str] = []
    try:
        before, after = polib.pofile(original), polib.pofile(written)
    except (OSError, ValueError, UnicodeDecodeError) as e:
        return [f"the result cannot be read back: {e}"]
    if len(before) != len(after):
        return [f"{len(before)} entries became {len(after)}"]
    if _duplicates(after) != _duplicates(before):
        problems.append("an entry is written twice that was not")
    seen = 0
    for a, b in zip(before, after):
        shape = lambda e: (  # noqa: E731 - everything an entry holds but its translation
            e.msgctxt, e.msgid, e.msgid_plural, e.obsolete, e.flags, e.comment, e.tcomment, e.occurrences,
            e.msgstr_plural,
        )
        if shape(a) != shape(b):
            problems.append(f"{a.msgid[:60]!r} changed other than by its translation")
        elif a.msgstr == b.msgstr:
            continue
        elif a.msgstr == "" and not a.obsolete and not a.msgid_plural and b.msgstr == answers.get((a.msgid, a.msgctxt)):
            seen += 1
        else:
            problems.append(f"{a.msgid[:60]!r}: msgstr {a.msgstr!r} became {b.msgstr!r}")
    if seen != filled:
        problems.append(f"{filled} entries should have been filled and {seen} were")
    metadata = dict(before.metadata)
    if fixed:
        metadata["Language"] = language
    if dict(after.metadata) != metadata:
        problems.append("the header changed other than by its Language")
    return problems


def write_in_place(path: str, answers: dict[tuple[str, str | None], str], language: str) -> int:
    """Put `answers` ({(msgid, msgctxt): msgstr}) into the PO file at `path`, without rewriting the rest.

    Returns how many entries were filled. The file is read and written byte for byte (line endings kept),
    and written only if `_prove` finds nothing wrong; otherwise raises WriteRefused and the file stays as it
    was. With no answer and a good header the file is not even opened for writing.
    """
    with open(path, encoding="utf-8", newline="") as fh:
        original = fh.read()
    lines = original.split("\n")
    new_lines, filled, fixed = _filled_lines(lines, answers, language)
    if not filled and not fixed:
        return 0
    written = "\n".join(new_lines)
    problems = _prove(original, written, answers, language, filled, fixed)
    if problems:
        raise WriteRefused("; ".join(problems[:5]))
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(written)
    return filled


def _persist(po_path: str, answers: dict, language: str) -> int:
    """Write the answers (and the Language header) into the file in place. 0 when done, 1 when the re-read could
    not prove that only the filled lines changed: nothing is written then, and the night fails, because a
    translator that cannot write safely must not stay green."""
    try:
        written = write_in_place(po_path, answers, language)
    except WriteRefused as e:
        print(f"::error::{os.path.basename(po_path)} NOT WRITTEN: {e}. The file is as it was; the translations "
              "of this run are lost and the next run asks again.", flush=True)
        return 1
    if written:
        print(f"{os.path.basename(po_path)}: {written} entry(ies) filled in place, nothing else moved")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("po_path")
    ap.add_argument("--locale", default="fr")
    ap.add_argument("--model", default=os.environ.get("TRANSLATE_MODEL", "claude-haiku-5-5"))
    ap.add_argument("--batch", type=int, default=40)
    ap.add_argument("--max", type=int, default=int(os.environ.get("TRANSLATE_MAX", "600")),
                    help="cap msgids translated per run (cost guard)")
    args = ap.parse_args()

    if not os.path.exists(args.po_path):
        print(f"no PO file at {args.po_path} — nothing to do")
        return 0

    # The catalogue is READ with polib to know what to translate and never saved by it: the answers go into
    # the text of the file (write_in_place), and the empty Language header is given while here.
    po = polib.pofile(args.po_path)
    answers: dict[tuple[str, str | None], str] = {}

    # A plural entry has no bare msgstr to fill: it is neither asked for nor written.
    todo = [e for e in po if not e.obsolete and e.msgid and not e.msgstr and not e.msgid_plural]

    # A bare msgid the core already translates stays empty (see the design notes): it is not asked, and
    # it does not count against --max.
    vocabulary, sources = core_vocabulary(args.po_path, args.locale)
    left = [e for e in todo if _left_to_the_core(e, vocabulary)]
    left_ids = {id(e) for e in left}
    # So does a bare msgid this catalogue also carries with a context: the app says its sense through the
    # context and a bare entry of its own would replace another app's sense of the word.
    contexted = {e.msgid for e in po if e.msgctxt and e.msgid and not e.obsolete}
    by_context = [e for e in todo if id(e) not in left_ids and _left_to_its_context(e, contexted)]
    left_ids |= {id(e) for e in by_context}
    # And a bare msgid the app declares removed on purpose (keep_empty.txt).
    declared = _read_keep_empty(Path(args.po_path))
    by_declaration = [e for e in todo if id(e) not in left_ids and _left_by_declaration(e, declared)]
    left_ids |= {id(e) for e in by_declaration}
    todo = [e for e in todo if id(e) not in left_ids]
    if left:
        print(f"{os.path.basename(args.po_path)}: {len(left)} untranslated msgid(s) left empty: the desk "
              f"already has their word from {', '.join(sources)} — "
              + ", ".join(f"{e.msgid!r} ({vocabulary[e.msgid][0]})" for e in left[:12])
              + (" …" if len(left) > 12 else ""))
    if by_context:
        print(f"{os.path.basename(args.po_path)}: {len(by_context)} untranslated bare msgid(s) left empty: "
              "this app already says them through a context, and a bare entry of its own would replace the "
              "sense another app gives the word — "
              + ", ".join(repr(e.msgid) for e in by_context[:12])
              + (" …" if len(by_context) > 12 else ""))
    if by_declaration:
        print(f"{os.path.basename(args.po_path)}: {len(by_declaration)} untranslated bare msgid(s) left empty: "
              f"the app declares them removed on purpose ({KEEP_EMPTY_FILE}) — "
              + ", ".join(repr(e.msgid) for e in by_declaration[:12])
              + (" …" if len(by_declaration) > 12 else ""))
    if not todo:
        print(f"{os.path.basename(args.po_path)}: 0 to translate — nothing to do")
        return _persist(args.po_path, answers, args.locale)  # the Language header fix, if any

    todo = todo[: args.max]
    retired = read_glossary(Path(args.po_path), args.locale)
    if retired:
        print(f"{os.path.basename(args.po_path)}: {len(retired)} retired word(s) from "
              f"{GLOSSARY_FILE.format(lang=args.locale)} given to the model as rules; a translation that uses "
              "one is not written")
    filled = 0
    answered = 0  # calls that got an answer from the model, whatever was safe to write from it
    failed = 0  # calls that did not
    last_error = ""
    for start in range(0, len(todo), args.batch):
        chunk = todo[start : start + args.batch]
        try:
            got = translate_batch([e.msgid for e in chunk], args.locale, args.model, retired)
        except AccountLimitError as e:
            # No later batch can work: stop at the first, keep what this file already holds (and the
            # Language header fix), and FAIL the run once, with the reason, instead of going green.
            _persist(args.po_path, answers, args.locale)  # keep what this file already holds
            print(f"::error::Claude account limit reached: {e}. Nothing more can be translated until it "
                  f"resets; {os.path.basename(args.po_path)} keeps {filled} new translation(s) of "
                  f"{len(todo)} to do. Re-run this workflow after the reset.", flush=True)
            return 1
        except ClaudeCallError as e:
            failed += 1
            last_error = str(e)
            print(f"  ! {e}", file=sys.stderr)
            continue
        answered += 1
        for i, entry in enumerate(chunk):
            if i in got:
                entry.msgstr = got[i]  # in memory only, for the count below
                answers[(entry.msgid, entry.msgctxt)] = got[i]
                filled += 1

    refused = _persist(args.po_path, answers, args.locale)
    if refused:
        return refused
    still_empty = len(
        [e for e in po if not e.obsolete and e.msgid and not e.msgstr and not e.msgid_plural and id(e) not in left_ids]
    )
    print(f"{os.path.basename(args.po_path)}: filled {filled}/{len(todo)} "
          f"(of {still_empty + filled} to translate) with {args.model}")
    if not answered:
        # Every call failed (no CLI, bad token, a wall of errors): nothing was even attempted for real.
        print(f"::error::every Claude call failed ({failed} batch(es)) and nothing was translated: "
              f"{last_error}", flush=True)
        return 1
    # A partial fill is still progress, and a batch that could not be read stays empty for the next run.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
