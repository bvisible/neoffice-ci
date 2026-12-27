#!/usr/bin/env python3
"""Carry `version-15` into `version-16`: what the fleet's branch receives reaches the Frappe 16 branch of the same app.

    carry_to_16.py --repo <clone>              says what would happen, pushes nothing
    carry_to_16.py --repo <clone> --push       merges and pushes when nothing is left to decide
    carry_to_16.py --repo <clone> --open <dir>   writes the files a person has to settle, with conflict markers
    carry_to_16.py --repo <clone> --close <dir> [--push]   takes them back, checks them, makes the merge

Why it exists: development goes on on `version-15` until the fleet runs Frappe 16. A fix that stays there is lost on the day of
the move. It is a true merge, not a copy of commits: git then knows what `version-16` already holds, and the next run starts there.

The merge is made from the two remote branches in the object store: the checkout, whatever it holds, is never touched.
Five kinds of files are settled here, because the answer is always the same; every other collision is named and left to a person:

- `.github/`: version-16 keeps its own. Its workflows run on another bench (and the token of a workflow may not write them).
- a front end that the CI builds and commits: version-16 keeps its own, built from its own sources (`build-frontend.yml`). The
  one a release of the cockpit commits with its pin is such a build too; the pin itself is carried.
- `*.pot`: version-16 keeps its own, it is generated from its own sources, with the strings version-15 added since: their code is
  carried too. One that only repeats an older one of version-15 is no template of its own: it follows version-15's, as nothing
  makes it again on version-16.
- `*.po`: each entry on its own; a translation version-15 changed wins, everything version-16 has besides stays.
- `*.json`: each key on its own, lists of fields by their name. A key that both sides changed is left to a person, and so is a
  file version-16 dropped and version-15 changed: its definition may live in another app there.

Exit code: 0 nothing to carry, or carried; 1 a person has to settle files; 2 it could not be judged.
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

OLD, NEW = "version-15", "version-16"
SUBJECT = "chore: merge version-15 into version-16"
BUILT_SUBJECT = "[skip-build]"  # the subject of the commits build-frontend.yml makes
# the subject of the commit cockpit-release.sh makes in an app that compiles the cockpit in: its pin, which is a source, and the
# front end built with it, which is not. Told apart by the names the build robot writes, whose hash follows the content.
RELEASE_SUBJECT = re.compile(r"^build\([\w-]+\): bump cockpit pin\b")
HASH = re.compile(r"-[\w-]{8}(?=\.\w+(?:\.\w+)?$)")
# what makes GitHub start no workflow when it stands anywhere in the message of the commit pushed: said of one carried commit (a
# translation), it would leave the whole merge, code included, without the tests of version-16
SKIPS_THE_CI = re.compile(r"\s*\[(?:skip ci|ci skip|no ci|skip actions|actions skip)\]", re.I)
MARKER = re.compile(rb"^(<{7}|>{7}) ", re.M)
# the settings of TypeScript and of VS Code allow comments: read as strict JSON, one that came with an upstream merge stopped it
COMMENTED_JSON = re.compile(r"(^|/)(?:[jt]sconfig[\w.-]*\.json|\.vscode/[\w.-]+\.json)$")
MISSING = object()


class Git:
    def __init__(self, repo):
        self.repo = str(repo)
        self.index = None

    def __call__(self, *args, data=None, check=True, raw=False):
        env = dict(os.environ, **({"GIT_INDEX_FILE": self.index} if self.index else {}))
        done = subprocess.run(["git", "-C", self.repo, *args], input=data, capture_output=True, env=env, check=False)
        if check and done.returncode:
            raise RuntimeError(f"git {' '.join(args)[:120]}: {done.stderr.decode(errors='replace').strip()[-400:]}")
        if not check:
            return done
        return done.stdout if raw else done.stdout.decode(errors="replace").strip()

    def blob(self, tree, path):
        """(mode, content) of a path in a tree, or (None, None)."""
        line = self("ls-tree", tree, "--", path)
        if not line:
            return None, None
        mode, kind, oid = line.split("\t")[0].split()
        return (mode, self("cat-file", "blob", oid, raw=True)) if kind == "blob" else (mode, None)


# --- the files with one answer ----------------------------------------------------------------------------------------


def po_blocks(text):
    """[(key, value, block)] of a catalogue; the key of a block that holds no entry is None."""
    found = []
    for block in re.split(r"\n\s*\n", text.strip("\n")):
        fields, current = {}, None
        for line in block.split("\n"):
            start = re.match(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)\s+"(.*)"\s*$', line)
            if start:
                current = start.group(1)
                fields[current] = start.group(2)
            elif line.startswith('"') and current:
                fields[current] += line.strip()[1:-1]
            else:
                current = None
        key = None
        if "msgid" in fields:
            key = (fields.get("msgctxt"), fields["msgid"], fields.get("msgid_plural"))
        found.append((key, tuple(sorted((k, v) for k, v in fields.items() if k.startswith("msgstr"))), block))
    return found


def merge_po(base, old, new):
    """The catalogue of version-16, with the entries version-15 translated, changed or added since ``base``."""
    before = {key: value for key, value, _block in po_blocks(base) if key}
    changed = {
        key: (value, block)
        for key, value, block in po_blocks(old)
        if key and key[1] and before.get(key) != value and any(text for _name, text in value)
    }
    blocks, seen = [], set()
    for key, _value, block in po_blocks(new):
        blocks.append(changed[key][1] if key in changed else block)
        seen.add(key)
    blocks += [block for key, (_value, block) in changed.items() if key not in seen]
    return "\n\n".join(blocks) + "\n"


def merge_pot(base, old, new):
    """The template of version-16, with the strings version-15 added since ``base``; the text of version-16 when it added none."""
    known = {key for text in (base, new) for key, _value, _block in po_blocks(text) if key}
    added = {key: block for key, _value, block in po_blocks(old) if key and key[1] and key not in known}
    return "\n\n".join([new.rstrip("\n"), *added.values()]) + "\n" if added else new


def identity(items):
    for key in ("fieldname", "name", "role", "link_to", "label", "value", "id", "key"):
        if items and all(isinstance(item, dict) and item.get(key) not in (None, "") for item in items):
            values = [_ident(item, key) for item in items]
            if len(set(values)) == len(values):
                return key
    return None


def _ident(item, key):
    return (str(item.get(key)), item.get("permlevel", 0), item.get("if_owner", 0))


def merge_value(base, old, new, where, clashes):
    if old == base:
        return new
    if new == base or old == new:
        return old
    if isinstance(old, dict) and isinstance(new, dict):
        known = base if isinstance(base, dict) else {}
        merged = {}
        for key in [*new, *(key for key in old if key not in new)]:
            value = merge_value(
                known.get(key, MISSING), old.get(key, MISSING), new.get(key, MISSING), f"{where}.{key}", clashes
            )
            if value is not MISSING:
                merged[key] = value
        return merged
    if isinstance(old, list) and isinstance(new, list):
        known = base if isinstance(base, list) else []
        if all(isinstance(item, str) for item in (*old, *new, *known)):
            merged = [item for item in new if not (item in known and item not in old)]
            for rank, item in enumerate(old):
                if item in known or item in merged:
                    continue
                before = next((left for left in reversed(old[:rank]) if left in merged), None)
                merged.insert(merged.index(before) + 1 if before is not None else 0, item)
            return merged
        key = identity(old)
        if key and identity(new) == key and (not known or identity(known) == key):
            sides = [{_ident(item, key): item for item in side} for side in (known, old, new)]
            merged = []
            for name in [*sides[2], *(name for name in sides[1] if name not in sides[2])]:
                value = merge_value(*(side.get(name, MISSING) for side in sides), f"{where}[{name[0]}]", clashes)
                if value is not MISSING:
                    merged.append(value)
            return merged
    if where.rsplit(".", 1)[-1] in ("modified", "modified_by", "creation"):
        return new
    clashes.append(where)
    return new


def merge_json(base, old, new):
    """(text, clashes): ``clashes`` names the keys both sides changed to something else."""
    clashes = []
    merged = merge_value(*(json.loads(text) if text.strip() else MISSING for text in (base, old, new)), "", clashes)
    if isinstance(merged, dict) and "fields" in merged and "field_order" in merged:
        names = [field["fieldname"] for field in merged["fields"]]
        order = [name for name in merged["field_order"] if name in names]
        order += [name for name in names if name not in order]
        merged["field_order"] = order
        merged["fields"].sort(key=lambda field: order.index(field["fieldname"]))
    if isinstance(merged, dict) and "modified" in merged:
        merged["modified"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.000000")
    indent = re.search(r"^([ \t]+)\S", new, re.M)
    indent = indent.group(1) if indent else " "
    text = json.dumps(
        merged, indent=len(indent) if indent[0] == " " else indent, ensure_ascii=False, separators=(",", ": ")
    )
    return text + ("\n" if new.endswith("\n") else ""), clashes


# --- the merge --------------------------------------------------------------------------------------------------------


class Carry:
    def __init__(self, repo, old=f"origin/{OLD}", new=f"origin/{NEW}"):
        self.git = Git(repo)
        self.old, self.new = self.git("rev-parse", old), self.git("rev-parse", new)
        self.left, self.settled, self.tree = {}, [], None

    def state(self):
        if self._ancestor(self.old, self.new):
            return "up to date"
        return "fast forward" if self._ancestor(self.new, self.old) else "merge"

    def _ancestor(self, older, newer):
        return self.git("merge-base", "--is-ancestor", older, newer, check=False).returncode == 0

    def subjects(self):
        lines = self.git("log", "--no-merges", "--reverse", "--format=%s", f"{self.new}..{self.old}").split("\n")
        return [line for line in lines if line and not line.startswith(BUILT_SUBJECT)]

    def built_files(self):
        """The files only a build wrote since the last carry, on either side: a build names its files after their content, so git may
        see one file that both sides renamed, and a collision then bears a name that only version-16 has."""
        robot = r"--grep=^\[skip-build\]"
        written = self.git("log", "--no-merges", "--no-renames", "--name-only", "--format=", robot, self.new, self.old)
        built = {HASH.sub("-*", name) for name in written.split("\n") if name}
        return self._by_a_build(self.new, self.old, built) | self._by_a_build(self.old, self.new, built)

    def _by_a_build(self, without, branch, built):
        by_robot, by_hand = set(), set()
        log = self.git("log", "--no-merges", "--no-renames", "--name-only", "--format=%x00%s", f"{without}..{branch}")
        for commit in log.split("\0")[1:]:
            subject, *names = [line for line in commit.split("\n") if line]
            if subject.startswith(BUILT_SUBJECT):
                by_robot.update(names)
            elif RELEASE_SUBJECT.match(subject):
                outputs = {name for name in names if HASH.sub("-*", name) in built}
                by_robot.update(outputs)
                by_hand.update(set(names) - outputs)
            else:
                by_hand.update(names)
        return by_robot - by_hand

    def copied_templates(self):
        """The templates to take from version-15: version-16 has no text of its own for them, at most an older one of version-15."""
        mine, theirs = self._template_blobs(self.new), self._template_blobs(self.old)
        base = self._template_blobs(self.git("merge-base", self.old, self.new))
        return {
            path
            for path, blob in theirs.items()
            if mine.get(path) != blob and (mine[path] in self._past_blobs(path) if path in mine else path not in base)
        }

    def _template_blobs(self, tree):
        entries = self.git("ls-tree", "-r", "-z", tree, raw=True).decode(errors="replace").split("\0")
        return {path: info.split()[2] for info, _tab, path in (entry.partition("\t") for entry in entries) if path.endswith(".pot")}

    def _past_blobs(self, path):
        """Every text the file ever had on version-15, those that a merge gave it included."""
        log = self.git("log", "-m", "--full-history", "--raw", "--no-abbrev", "--no-renames", "--format=", self.old, "--", path)
        return {oid for line in log.split("\n") if line.startswith(":") for oid in line.split()[2:4]}

    def dropped_definitions(self):
        """({a .json version-16 dropped and version-15 changed since}, {a .json only version-16 has}). Git sees a rename when the
        two look alike, and lays the change of a type that went to another app on its neighbour, without a word. A definition
        that only moved within the app keeps its name: it is in neither."""
        base = self.git("merge-base", self.old, self.new)
        gone = self._json_changes("D", base, self.new) & self._json_changes("M", base, self.old)
        added = self._json_changes("A", base, self.new)
        names = {path: self._name_in(self.new, path) for path in added} if gone else {}
        moved = {path for path in gone if (name := self._name_in(base, path)) and name in names.values()}
        kept = {self._name_in(base, path) for path in moved}
        return gone - moved, {path for path, name in names.items() if name not in kept}

    def _json_changes(self, kind, older, newer):
        names = self.git("diff", "--name-only", "--no-renames", f"--diff-filter={kind}", "-z", older, newer, raw=True)
        return {name for name in names.decode(errors="replace").split("\0") if name.endswith(".json")}

    def _name_in(self, tree, path):
        try:
            said = json.loads(self.git.blob(tree, path)[1] or b"")
        except ValueError:
            return None
        return said.get("name") if isinstance(said, dict) else None

    def merge(self):
        """Fills ``tree`` (the merged tree, version-16's text where a person has to settle) and ``left``."""
        done = self.git("merge-tree", "--write-tree", "-z", "--no-messages", self.new, self.old, check=False)
        if done.returncode not in (0, 1):
            # a clone too shallow has no common ancestor to merge from
            raise RuntimeError(f"merge-tree: {done.stderr.decode(errors='replace').strip()[-300:]}")
        tree, *entries = [part for part in done.stdout.decode(errors="replace").split("\0") if part]
        conflicts = {}
        for entry in entries:
            info, _tab, path = entry.partition("\t")
            _mode, oid, stage = info.split()
            conflicts.setdefault(path, {})[int(stage)] = oid
        writes = {}
        own = {path for path in self.built_files()}
        copied = self.copied_templates()
        merge_base = self.git("merge-base", self.old, self.new)
        changed = self.git("diff", "--name-only", "--no-renames", "-z", self.new, tree, raw=True).decode().split("\0")
        for path in {name for name in changed if name} | set(conflicts) | copied:
            if path.startswith(".github/") or path.endswith(".pot") or path in own:
                writes[path] = self.git.blob(self.old if path in copied else self.new, path)
                if path.endswith(".pot") and path not in copied:
                    texts = [self.git.blob(tree_ish, path)[1] for tree_ish in (merge_base, self.old, self.new)]
                    if None not in texts:
                        writes[path] = (writes[path][0], merge_pot(*(text.decode() for text in texts)).encode())
                if path in conflicts:
                    self.settled.append(path)
                    del conflicts[path]
        dropped, only_there = self.dropped_definitions()
        if dropped:
            for path in only_there & ({name for name in changed if name} | set(conflicts)):
                conflicts.pop(path, None)
                writes[path] = self.git.blob(self.new, path)
            for path in dropped:
                conflicts.pop(path, None)
                self.left[path] = self.git.blob(self.old, path)[1]
                writes[path] = (None, None)
        for path, stages in conflicts.items():
            mode, text = self._settle(path, stages)
            if text is None:
                self.left[path] = self._with_markers(path, stages)
                writes[path] = self.git.blob(self.new, path)
            else:
                self.settled.append(path)
                writes[path] = (mode, text)
        self.tree = self._write(tree, writes)
        return self

    def _settle(self, path, stages):
        if len(stages) != 3 or not path.endswith((".po", ".json")):
            return None, None
        base, new, old = (self.git("cat-file", "blob", stages[stage], raw=True).decode() for stage in (1, 2, 3))
        mode = self.git.blob(self.new, path)[0] or "100644"
        if path.endswith(".po"):
            return mode, merge_po(base, old, new).encode()
        try:
            text, clashes = merge_json(base, old, new)
        except ValueError:
            return None, None
        return (None, None) if clashes else (mode, text.encode())

    def _with_markers(self, path, stages):
        """The file as `git merge` would leave it; for one side only, that side's text."""
        texts = {stage: self.git("cat-file", "blob", oid, raw=True) for stage, oid in stages.items()}
        if not {2, 3} <= set(texts):
            return texts.get(2) or texts.get(3) or b""
        with tempfile.TemporaryDirectory() as folder:
            names = []
            for stage, label in ((2, NEW), (1, "base"), (3, OLD)):
                (Path(folder) / label).write_bytes(texts.get(stage, b""))
                names.append(str(Path(folder) / label))
            labels = [part for label in (NEW, "base", OLD) for part in ("-L", label)]
            return self.git("merge-file", "-p", "--diff3", *labels, *names, check=False).stdout

    def _write(self, tree, writes):
        with tempfile.TemporaryDirectory() as folder:
            self.git.index = str(Path(folder) / "index")
            try:
                self.git("read-tree", tree)
                for path, (mode, content) in writes.items():
                    if content is None:
                        self.git("update-index", "--force-remove", "--", path)
                        continue
                    oid = self.git("hash-object", "-w", "--stdin", data=content)
                    self.git("update-index", "--add", "--cacheinfo", f"{mode},{oid},{path}")
                return self.git("write-tree")
            finally:
                self.git.index = None

    def faults(self):
        """What the merged tree must never hold: a conflict marker, a Python file or a JSON file that does not read."""
        found = []
        names = self.git("diff", "--name-only", "--no-renames", "--diff-filter=d", "-z", self.new, self.tree, raw=True)
        for path in [name for name in names.decode().split("\0") if name]:
            _mode, content = self.git.blob(self.tree, path)
            if content is None:
                continue
            if MARKER.search(content) and not path.endswith((".md", ".rst", ".js", ".map")):
                found.append(f"{path}: a conflict marker is left")
            try:
                if path.endswith(".py"):
                    compile(content, path, "exec")
                elif path.endswith(".json") and content.strip() and not COMMENTED_JSON.search(path):
                    json.loads(content)
            except (SyntaxError, ValueError) as error:
                found.append(f"{path}: {type(error).__name__}: {str(error)[:120]}")
        return found

    def commit(self):
        subjects = self.subjects()
        lines = [f"- {SKIPS_THE_CI.sub('', subject)}" for subject in subjects[:40]]
        if len(subjects) > 40:
            lines.append(f"- and {len(subjects) - 40} more")
        message = f"{SUBJECT}\n\n" + "\n".join(lines) + "\n"
        return self.git("commit-tree", self.tree, "-p", self.new, "-p", self.old, "-F", "-", data=message.encode())

    def push(self, commit):
        # not forced: refused when someone pushed to version-16 meanwhile, and the next run starts from there
        self.git("push", "-q", "origin", f"{commit}:refs/heads/{NEW}")


def write_work(carry, folder):
    folder.mkdir(parents=True)
    for path, content in carry.left.items():
        target = folder / "files" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    facts = {"old": carry.old, "new": carry.new, "files": sorted(carry.left)}
    (folder / "carry.json").write_text(json.dumps(facts, indent=1) + "\n")


def take_back(repo, folder):
    """The merge with the files a person settled. A file removed from the folder is removed from version-16."""
    facts = json.loads((folder / "carry.json").read_text())
    carry = Carry(repo, facts["old"], facts["new"]).merge()
    writes = {}
    for path in facts["files"]:
        target = folder / "files" / path
        mode = carry.git.blob(carry.new, path)[0] or carry.git.blob(carry.old, path)[0] or "100644"
        writes[path] = (mode, target.read_bytes()) if target.exists() else (None, None)
    carry.tree, carry.left = carry._write(carry.tree, writes), {}
    return carry


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--no-fetch", action="store_true", help="the two remote branches are already up to date")
    work = parser.add_mutually_exclusive_group()
    work.add_argument("--open", type=Path, metavar="DIR", help="a folder that does not exist yet")
    work.add_argument("--close", type=Path, metavar="DIR")
    options = parser.parse_args(argv)
    try:
        if not options.no_fetch:
            Git(options.repo)("fetch", "-q", "origin", OLD, NEW)
        if options.close:
            carry, state = take_back(options.repo, options.close), "merge"
        else:
            carry = Carry(options.repo)
            state = carry.state()
        if state == "up to date":
            print(f"{NEW}: up to date")
            return 0
        if state == "fast forward":
            commit = carry.old
        else:
            if carry.tree is None:
                carry.merge()
            if carry.left:
                print(f"{NEW}: {len(carry.left)} file(s) to settle by hand")
                print("\n".join(f"  {path}" for path in sorted(carry.left)))
                if options.open:
                    write_work(carry, options.open)
                    print(f"written to {options.open}: settle them there, then --close {options.open} --push")
                return 1
            faults = carry.faults()
            if faults:
                print(f"{NEW}: the merge does not hold\n" + "\n".join(f"  {fault}" for fault in faults))
                return 1
            commit = carry.commit()
        count = carry.git("rev-list", "--count", f"{carry.new}..{carry.old}")
        settled = f", settled by rule: {', '.join(sorted(carry.settled))}" if carry.settled else ""
        if options.push:
            carry.push(commit)
        print(f"{NEW}: {state} of {count} commit(s), {'pushed' if options.push else 'not pushed'} {commit[:12]}{settled}")
        return 0
    except (RuntimeError, OSError) as error:
        print(f"could not be judged: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
