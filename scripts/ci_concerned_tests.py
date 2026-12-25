#!/usr/bin/env python3
"""Which tests does a change concern, and since when? (frappe-app-ci.yml, `concerned_only`)

The whole suite of a big app takes one to three hours. On 24.12.2026 the pushes of one branch came faster than that: of 98
runs of one app in a day, 90 were replaced while they waited and none was green, so nobody knew what worked. A run of the
concerned tests takes minutes: it reads the change, plays the few dozen test files that change can break, and says so.
The whole suite plays each night, by hand, and before a wave.

    ci_concerned_tests.py choose --root DIR --app APP --head SHA --repo OWNER/NAME --workflow FILE.yml --branch BRANCH
                                 [--before SHA] [--budget N] --out picked.json
    ci_concerned_tests.py choose --root DIR --app APP --head SHA --base SHA --out picked.json        (by hand)

Since when: the commit of the last run of the same workflow that gave a verdict, green or red. One run plays, one waits,
and a waiting one gives way to a newer push, so what a replaced run would have judged is in the range of the next one: no
push is lost. The test files that were red at that verdict are played again, whatever changed: a red stays red until it
is mended. A run cut by its machine names no failing test and is no verdict, nor is one whose pytest its ceiling stopped.

Which tests: it reads text and syntax trees, never imports the app. A test file is picked for a reason printed with it:

  * it changed itself, or stood red at the last verdict;
  * it belongs to the DocType that changed;
  * it names the changed file (a test that reads `hooks.py`, a style sheet, a script of the desk);
  * it uses a function or a class that changed, or one that calls it, and reads the module it lives in;
  * it reads the changed module, by an import or by a dotted path in a string;
  * it goes through every file of that kind (a guard on every script);
  * it often changes in the same commit as the changed file;
  * it shares rare words with the changed lines.

A file that a conftest names in `collect_ignore` is no test and is never picked, unless it holds a TestCase: pytest skips it in
a folder, and plays it when it is given by name.

They are ranked and taken until `--budget` tests that need a site are reached (a test that only reads files counts for a
tenth); the surest reasons go on up to twice the budget. Replayed on past red runs of three apps (24.12.2026): 23 runs out
of 25 would have gone red, with 68 of the 88 tests that had newly failed among the picked ones. What it leaves is for the
night: its green never stands for the whole suite's (it reports in a lane of its own).
"""

from __future__ import annotations

import argparse
import ast
import collections
import json
import math
import os
import re
import subprocess
import sys
import urllib.request

WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
TEST_FILE = re.compile(r"(^|/)test_[^/]+\.py$")
DEFINED = re.compile(r"^\s*(?:async\s+)?def\s+test_", re.M)
TREE = re.compile(r"os\.walk|\brglob\(|\.glob\(|\biterdir\(|\blistdir\(|git ls-files")
# A test file with none of these reads text or runs plain functions: a hundred of them cost what one document costs.
SITE = re.compile(
    r"FrappeTestCase|IntegrationTestCase|frappe\.(?:db|get_doc|new_doc|set_user|get_all|get_list|call|qb|get_meta|get_cached|render|"
    r"get_single|connect|init|local|enqueue)|\.insert\(|\.submit\(|get_response|test_client"
)
LIGHT = 0.1
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# Names that say nothing of what changed: every class of the app has them.
COMMON = frozenset(
    "validate on_submit on_cancel on_update on_trash before_save before_insert after_insert after_save autoname execute "
    "setUp tearDown setUpClass tearDownClass __init__ main run get_data get_columns wrapper inner self name".split()
)
# A word that more test files than this hold tells one subject from another no more.
RARE_IN = 40
# A file written by a build and committed beside its sources (the bundles of the till): a line longer than this, or a name that
# carries a fingerprint. Its words are those of every library, and a push that carried one looked concerned by hundreds of tests.
BUILT_LINE = 500
BUILT_NAME = re.compile(r"/public/.*(?:-(?=[\w-]{0,7}[0-9A-Z])[\w-]{8}\.(?:js|mjs|css)|\.map)$")
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFINITIONS = (*FUNCTIONS, ast.ClassDef)
MUST = 50
HISTORY = "120 days ago"
# The steps of the jobs `tests` and `tests-mini` that say a run gave its verdict.
PLAYED = "Run the tests this change concerns"
PYTEST = "Pytest"
# What that step writes when its ceiling stopped the suite: with the tests it never reached, the run judged nothing.
CUT = re.compile(r"stopped at its ceiling of \d")
CHOSEN = "Which tests does this change concern?"
TESTS_JOB = "build + tests"
LIGHT_JOB = "light check"
FAILED = re.compile(r"(?:FAIL|ERROR):? +\w+ \(([A-Za-z_][\w.]*)\)")
FAILED_PYTEST = re.compile(r"(?:FAILED|ERROR) (?:\.\./)*(?:apps/\w+/)?(\S+?/test_[^/\s:]+\.py)")
RUNS_READ = 60
REDS_READ = 8
# A guard that goes through every file of a kind costs seconds and is what a small change breaks unseen.
GUARD = 55


def is_test(path: str) -> bool:
    return bool(TEST_FILE.search(path)) and not path.endswith("/test_runner.py") and "/doctype/doctype/boilerplate/" not in path


def git(root: str, *args: str) -> str:
    done = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or f"git {args[0]} failed")
    return done.stdout


class Change:
    """One changed file: the lines it lost and gained, and where."""

    def __init__(self, path: str):
        self.path = path
        self.words: collections.Counter = collections.Counter()
        self.old_lines: list[tuple[int, int]] = []
        self.new_lines: list[tuple[int, int]] = []
        self.added = False
        self.built = bool(BUILT_NAME.search(path))


def read_changes(diff: str) -> list[Change]:
    changes, now = [], None
    old = ""
    for line in diff.splitlines():
        if line.startswith("--- "):
            old = line[4:].strip()
            continue
        if line.startswith("+++ "):
            new = line[4:].strip()
            path = (new if new != "/dev/null" else old)[2:]
            now = Change(path)
            now.added = old == "/dev/null"
            changes.append(now)
            continue
        if line.startswith("diff --git"):
            now = None
            continue
        if line.startswith("Binary files "):
            for part in re.findall(r"(?:a|b)/(\S+)", line)[-1:]:
                changes.append(Change(part))
            continue
        if now is None:
            continue
        hunk = HUNK.match(line)
        if hunk:
            a, an, b, bn = (int(x) if x is not None else 1 for x in hunk.groups())
            now.old_lines.append((a, a + an))
            now.new_lines.append((b, b + bn))
        elif line[:1] in "+-":
            now.built = now.built or len(line) > BUILT_LINE
            now.words.update(WORD.findall(line[1:]))
    return changes


def names_at(source: str, ranges: list[tuple[int, int]]) -> set[str]:
    """The functions, classes and top-level names whose text the ranges touch."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()

    def touched(first: int, last: int) -> bool:
        # A range that holds no line (a pure deletion) still points at the line it follows.
        return any(a <= last and max(b, a + 1) > first for a, b in ranges)

    found: set[str] = set()

    def visit(node, top: bool):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, DEFINITIONS):
                if not touched(min([child.lineno] + [d.lineno for d in child.decorator_list]), child.end_lineno):
                    continue
                inside = [c for c in child.body if isinstance(c, FUNCTIONS) and touched(c.lineno, c.end_lineno)]
                # A class whose method changed is not named: every test of the class would come with it.
                if not (isinstance(child, ast.ClassDef) and inside):
                    found.add(child.name)
                visit(child, False)
            elif top and isinstance(child, (ast.Assign, ast.AnnAssign)) and touched(child.lineno, child.end_lineno):
                targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                found.update(t.id for t in targets if isinstance(t, ast.Name))

    visit(tree, True)
    return {n for n in found if n not in COMMON and len(n) > 3}


def kept_out_of_pytest(text: dict[str, str]) -> set[str]:
    """The files under a path that a conftest writes in its `collect_ignore`."""
    out: list[str] = []
    for conftest in (f for f in text if os.path.basename(f) == "conftest.py"):
        try:
            body = ast.parse(text[conftest]).body
        except SyntaxError:
            continue
        for node in body:
            if not (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "collect_ignore" for t in node.targets)):
                continue
            try:
                names = [name for name in ast.literal_eval(node.value) if isinstance(name, str)]
            except (ValueError, TypeError):  # a list built by code
                continue
            out += [os.path.normpath(os.path.join(os.path.dirname(conftest), name)) for name in names]
    return {f for f in text if any(f == path or f.startswith(path + "/") for path in out)}


class App:
    """The files of the app, read once."""

    def __init__(self, root: str, app: str, changed=()):
        self.root, self.app = root, app
        self.files = [f for f in git(root, "ls-files").splitlines() if f.startswith(app + "/")]
        # A file the change deleted is still what a test imports, and that test breaks first.
        gone = [f for f in changed if f.startswith(app + "/")]
        self.modules = {self.module_of(f): f for f in (*self.files, *gone) if f.endswith(".py")}
        self.text = {f: self.read(f) for f in self.files if f.endswith(".py")}
        kept_out = kept_out_of_pytest(self.text)
        # The runner of the bench collects the classes of unittest and reads no conftest: such a file is still a test.
        self.tests = [f for f in self.files if is_test(f) and (f not in kept_out or "TestCase" in self.text[f])]
        self.words = {f: set(WORD.findall(t)) for f, t in self.text.items()}
        self.count = {t: max(1, len(DEFINED.findall(self.text[t]))) for t in self.tests}
        self.weight = {t: n if SITE.search(self.text[t]) else n * LIGHT for t, n in self.count.items()}
        self.spread = collections.Counter(w for t in self.tests for w in self.words[t])
        dotted = re.compile(rf"\b{re.escape(app)}(?:\.\w+)+")
        self.reads = {f: self._references(t, f, dotted) for f, t in self.text.items()}
        self.guards = {t for t in self.tests if TREE.search(self.text[t])}
        self._calls: dict[str, tuple[str, dict[str, set[str]]]] = {}

    def callers(self, path: str, names: set[str]) -> set[str]:
        """The functions of a file that use one of these names."""
        text = self.text[path]
        kept = self._calls.get(path)
        if not kept or kept[0] is not text:
            kept = self._calls[path] = (text, functions_and_what_they_use(text))
        return {function for function, used in kept[1].items() if function not in names and used & names}

    def read(self, path: str) -> str:
        try:
            with open(os.path.join(self.root, path), encoding="utf-8", errors="replace") as handle:
                return handle.read()
        except OSError:
            return ""

    @staticmethod
    def module_of(path: str) -> str:
        name = path[:-3].replace("/", ".")
        return name[: -len(".__init__")] if name.endswith(".__init__") else name

    def _references(self, text: str, path: str, dotted) -> set[str]:
        """The modules of the app a file names: `from a.b import c`, `import a.b`, « a.b.c » in a string."""
        out: set[str] = set()

        def keep(name: str):
            while name:
                if name in self.modules:
                    out.add(name)
                    return
                name = name.rpartition(".")[0]

        for name in dotted.findall(text):
            keep(name)
        for base, names in re.findall(r"^\s*from\s+([\w.]+)\s+import\s+\(?([^#\n]*(?:\n[^)]*?)?)", text, re.M):
            if base.startswith("."):
                package = self.module_of(path).split(".")
                if not path.endswith("__init__.py"):
                    package = package[:-1]
                ups = len(base) - len(base.lstrip("."))
                base = ".".join(package[: len(package) - ups + 1] + ([base.lstrip(".")] if base.strip(".") else []))
            if base.split(".")[0] != self.app:
                continue
            for name in re.findall(r"\w+", names):
                if f"{base}.{name}" in self.modules:
                    out.add(f"{base}.{name}")
            keep(base)
        out.discard(self.module_of(path))
        return out


def changed_together(log: str, tests: set[str]) -> dict[str, collections.Counter]:
    """From `git log --name-only --format=@%H`: how many times each file changed in the same commit as each test."""
    together: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for commit in log.split("@")[1:]:
        names = set(commit.split("\n")[1:]) - {""}
        if len(names) > 40:
            continue
        with_it = names & tests
        for name in names - tests:
            together[name][""] += 1
            together[name].update(with_it)
    return together


def doctype_folder(path: str) -> str:
    parts = path.split("/")
    for i in range(len(parts) - 2, 0, -1):
        if parts[i - 1] in ("doctype", "report", "page", "print_format", "workspace") and i < len(parts) - 1:
            return "/".join(parts[: i + 1]) + "/"
    return ""


def rank(app: App, changes: list[Change], read_old=None, also=(), together=None) -> dict[str, tuple[float, str]]:
    """Each concerned test with its score and the first reason it was picked for."""
    score: dict[str, float] = collections.defaultdict(float)
    why: dict[str, str] = {}

    def add(test: str, points: float, reason: str):
        if points > 0 and (test not in why or points > why_points.get(test, 0)):
            why[test], why_points[test] = reason, points
        score[test] += points

    why_points: dict[str, float] = {}
    tests = set(app.tests)
    total = max(1, len(app.tests))
    for path in also:
        if path in tests:
            add(path, 1000, "red at the last verdict")

    # Who calls what, among the files that are no test: one step from a changed function to the one a test knows.
    code = [f for f in app.text if not is_test(f)]
    words: set[str] = set()
    for change in changes:
        path = change.path
        if path in tests:
            add(path, 500, "changed itself")
            continue
        if not path.startswith(app.app + "/"):
            continue
        past = (together or {}).get(path)
        if past:
            for test, times in past.items():
                if test in tests and times > 1:
                    add(test, 60 * times / (past[""] + 3), f"often changes with {os.path.basename(path)}")
        base = os.path.basename(path)
        folder = doctype_folder(path)
        # The words of a catalogue are the words of every screen.
        if not path.endswith((".po", ".pot")) and not change.built:
            words.update(change.words.keys())
        extension = os.path.splitext(base)[1]
        module = app.module_of(path) if path.endswith(".py") else ""
        names: set[str] = set()
        if module:
            names = names_at(app.text.get(path) or app.read(path), change.new_lines)
            if read_old:
                names |= names_at(read_old(path), change.old_lines)
        callers: set[str] = set()
        if names:
            for file in code:
                if file != path and module not in app.reads.get(file, ()):
                    continue
                held = names & app.words[file]
                if held:
                    callers |= app.callers(file, held) - names
        callers = {c for c in callers if c not in COMMON}
        title = _title(folder) if folder else ""
        whole = re.compile(rf"(?<![\w-]){re.escape(base)}(?![\w-])")
        readers = sum(1 for t in app.tests if module in app.reads[t]) if module else 0
        for test in app.tests:
            text, held = app.text[test], app.words[test]
            if folder and test.startswith(folder):
                add(test, 80, f"the test of {folder.rstrip('/').rpartition('/')[2]}")
            elif title and title in text:
                add(test, 12, f"names {title}")
            if base != "__init__.py" and base in text and whole.search(text):
                add(test, MUST + 5 if extension != ".py" else MUST, f"names {base}")
            if module:
                reads = module in app.reads[test]
                hit = names & held
                near = {n for n in hit if app.spread[n] <= RARE_IN}
                if reads and hit:
                    add(test, MUST + 20 + 5 * len(near), f"calls {sorted(near or hit)[0]}")
                elif near:
                    add(test, 30, f"names {sorted(near)[0]}")
                elif callers & held and (reads or any(app.spread[c] <= RARE_IN for c in callers & held)):
                    add(test, 22, f"calls {sorted(callers & held)[0]}, which calls what changed")
                if reads:
                    add(test, 24 / (1 + math.log2(1 + readers / 8)), f"reads {module.rpartition('.')[2]}")
            if test in app.guards and extension and (f"{extension}\"" in text or f"{extension}'" in text):
                add(test, GUARD, f"goes through the {extension} files")

    if words:
        rare = {w: math.log(total / app.spread[w]) for w in words if 0 < app.spread[w] <= RARE_IN and w not in COMMON}
        for test in app.tests:
            shared = rare.keys() & app.words[test]
            if shared:
                best = sorted((rare[w] for w in shared), reverse=True)[:12]
                score[test] += 3.0 * sum(best)
                why.setdefault(test, f"shares « {max(sorted(shared), key=lambda w: rare[w])} »")
    return {t: (s, why[t]) for t, s in score.items()}


def _title(folder: str) -> str:
    return folder.rstrip("/").rpartition("/")[2].replace("_", " ").title()


def functions_and_what_they_use(source: str) -> dict[str, set[str]]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    out: dict[str, set[str]] = collections.defaultdict(set)
    for node in ast.walk(tree):
        if isinstance(node, FUNCTIONS):
            for inner in ast.walk(node):
                if isinstance(inner, ast.Name):
                    out[node.name].add(inner.id)
                elif isinstance(inner, ast.Attribute):
                    out[node.name].add(inner.attr)
    return out


def pick(app: App, ranked: dict[str, tuple[float, str]], budget: int, floor: float = 10) -> list[str]:
    """The files to play, best first: the sure ones up to twice the budget, then the others while it lasts."""
    order = sorted(ranked, key=lambda t: (-ranked[t][0], t))
    out, spent = [], 0
    for test in order:
        points, _ = ranked[test]
        weight = app.weight[test]
        room = budget * 2 if points >= MUST else budget
        if points < floor:
            break
        if points < 500 and spent + weight > room:
            continue
        out.append(test)
        spent += weight
    return out


class GitHub:
    """What a run may read with the caller's own token (`contents: read`, `actions: read`)."""

    def __init__(self, token: str):
        self.token = token

    def raw(self, path: str) -> str:
        request = urllib.request.Request(f"https://api.github.com/{path}", headers={"Accept": "application/vnd.github+json"})
        # Not sent on to where GitHub redirects a log: that storage refuses a request that carries it.
        request.add_unredirected_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(request, timeout=60) as answer:
            return answer.read().decode("utf-8", "replace")

    def __call__(self, path: str) -> dict:
        return json.loads(self.raw(path))


def red_files(log: str) -> set[str]:
    """The paths a red log may mean: `a.b.test_c.Class.test_d` is a/b/test_c.py."""
    files = set(FAILED_PYTEST.findall(log))
    for name in FAILED.findall(log):
        parts = name.split(".")
        for i in range(2, len(parts) + 1):
            if parts[i - 1].startswith("test_"):
                files.add("/".join(parts[:i]) + ".py")
                break
    return files


def nothing_was_concerned(jobs: list[dict]) -> bool:
    """The run chose, found no test to play, and what is red there is a guard beside the tests.

    A guard can stay red all day (a translation, a window). Without this the day would have no verdict, and the range of
    every run would start from the morning."""
    chose = any(step["name"] == CHOSEN and step.get("conclusion") == "success" for job in jobs for step in job.get("steps") or [])
    played = [job.get("conclusion") for job in jobs if TESTS_JOB in job["name"]]
    light = [job.get("conclusion") for job in jobs if LIGHT_JOB in job["name"]]
    return chose and set(played) <= {"skipped"} and set(light) <= {"skipped", "success"}


def last_verdict(github, repo: str, workflow: str, branch: str) -> tuple[str, list[str]]:
    """The commit of the last run that gave a verdict, and the test files that were red there; ("", []) when none did."""
    base = f"repos/{repo}/actions"
    runs = github(f"{base}/workflows/{workflow}/runs?branch={branch}&status=completed&per_page={RUNS_READ}")["workflow_runs"]
    reds = 0
    for run in sorted(runs, key=lambda r: r["created_at"], reverse=True):
        if run["conclusion"] == "success":
            return run["head_sha"], []
        if run["conclusion"] != "failure":
            continue
        reds += 1
        if reds > REDS_READ:
            break
        jobs = github(f"{base}/runs/{run['id']}/jobs?per_page=50").get("jobs") or []
        if nothing_was_concerned(jobs):
            return run["head_sha"], []
        for job in jobs:
            steps = {step["name"]: step.get("conclusion") for step in job.get("steps") or []}
            if steps.get(PLAYED) not in ("success", "failure"):
                continue
            pytest = [conclusion for name, conclusion in steps.items() if name.startswith(PYTEST)]
            if steps[PLAYED] == "success" and "failure" not in pytest:  # red: the JavaScript, or a guard beside the tests
                return run["head_sha"], []
            log = github.raw(f"{base}/jobs/{job['id']}/logs")
            red = sorted(red_files(log))
            if red and not CUT.search(log):
                return run["head_sha"], red
    return "", []


def known(root: str, sha: str, head: str) -> bool:
    try:
        git(root, "merge-base", "--is-ancestor", sha, head)
    except RuntimeError:
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=["choose"])
    parser.add_argument("--root", default=".")
    parser.add_argument("--app", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--base", default="", help="by hand: judge the change since this commit")
    parser.add_argument("--repo", default="")
    parser.add_argument("--workflow", default="")
    parser.add_argument("--branch", default="")
    parser.add_argument("--before", default="", help="the push's own parent, when no run gave a verdict yet")
    parser.add_argument("--budget", type=int, default=450)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    base, red, since = args.base, [], "the commit given by hand"
    if not base and args.repo and args.workflow:
        try:
            base, red = last_verdict(GitHub(os.environ.get("GITHUB_TOKEN", "")), args.repo, args.workflow, args.branch)
            since = "the last verdict"
        except Exception as error:  # noqa: BLE001 — the push alone is better than nothing
            print(f"::warning::the last verdict could not be read ({type(error).__name__}: {error})")
    if not base or not known(args.root, base, args.head):
        base, since = args.before, "the push alone, no earlier verdict to start from"
    if not base or not known(args.root, base, args.head):
        base, since = f"{args.head}^", "the last commit alone"

    changes = read_changes(git(args.root, "diff", "--unified=0", "--no-renames", "--no-color", base, args.head))
    app = App(args.root, args.app, [change.path for change in changes])

    def read_old(path: str) -> str:
        try:
            return git(args.root, "show", f"{base}:{path}")
        except RuntimeError:
            return ""

    log = git(args.root, "log", f"--since={HISTORY}", "--no-merges", "--no-renames", "--name-only", "--format=@%H", base, "--", args.app)
    ranked = rank(app, changes, read_old, red, changed_together(log, set(app.tests)))
    chosen = pick(app, ranked, args.budget)
    played = sum(app.count[t] for t in chosen)
    with open(args.out, "w") as handle:
        json.dump(
            {
                "base": git(args.root, "rev-parse", base).strip(),
                "since": since,
                "changed": [change.path for change in changes],
                "tests": played,
                "files": chosen,
                "why": {t: ranked[t][1] for t in chosen},
            },
            handle,
        )
    print(
        f"Since {base[:10]} ({since}): {len(changes)} changed file(s). {len(chosen)} test file(s) of {len(app.tests)} are "
        f"played, {played} tests of {sum(app.count.values())}; the others play at night."
    )
    for test in chosen:
        print(f"- `{test}`: {ranked[test][1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
