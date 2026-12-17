#!/usr/bin/env python3
"""No new site_config key switches a feature: found without running anything.

A feature that ships behind a key (`frappe.conf.get("app_new_thing")`) ships off, then runs on the test instance and
nowhere else: the clients are updated, find nothing, and the team tells them it exists. On 15.12.2026 the owners said
it for good: what goes out is switched on for everybody, once its tests pass and a measure shows it does at least as
well as before. A key stays only for what belongs to one client or one instance: a secret, an address, the identity of
the instance, a setting a client chooses, the offer, a business app (`<app>_active`) and a kill switch (`..._off`, which
stops what already runs).

A repository opts in with a `.site-keys.json` at its root (without the file this check does nothing):

    {"owners":    ["Alice", "Bob"],
     "stock_day": "2026-12-17",
     "ignore":    [{"path": "app/scripts/bench_*.py", "why": "benches run by hand, never by a client"}],
     "keys": [{"key": "app_api_key", "kind": "secret", "why": "the key of the speech service",
               "inherited_on": "2026-12-17"},
              {"key": "app_new_reading", "kind": "feature", "why": "switches the new reading of a scan",
               "inherited_on": "2026-12-17", "until": "the removal of the keys, lot 3"},
              {"key": "shop_active", "kind": "business-app", "why": "shows the shop to the clients who bought it",
               "accepted_by": "Alice (rule N4)", "accepted_on": "2026-12-20"}],
     "dynamic": [{"path": "app/api/switch.py", "function": "_on", "why": "reads the key its caller names",
                  "accepted_by": "Alice", "accepted_on": "2026-12-20"}],
     "tables":  [{"path": "app/api/tools.py", "name": "KEYED_TOOLS", "part": "values",
                  "why": "the site key that holds each tool", "inherited_on": "2026-12-17"}]}

In every `.py` file of the repository (tests, `ignore`d paths and vendored folders left out), the check finds each read
of the site's configuration:

  `frappe.conf.get("k")`, `frappe.conf["k"]`, `frappe.conf.k`, `"k" in frappe.conf`, `getattr(frappe.conf, "k")`,
  the same on `frappe.local.conf`, `frappe.get_site_config()`, `frappe.get_conf()`, on a name assigned from one of them
  (`conf = frappe.local.conf`) and on the loop variable of `for source in (frappe.flags, frappe.conf)`.

A key given by a name is read as the string it was assigned (a constant of the module, or an upper-case constant of
another module). A key it cannot read (built, passed in, looked up) is a **dynamic read**: the function that makes it
is declared in `dynamic`, and then every call of that function with a key as its first argument counts as a read of
that key, in the file that declares it and in the files that import it (`"follow": false` for a function whose callers
do not pass keys). A dictionary that
holds keys (a tool and its key) is declared in `tables`, with the `part` that holds them (`values` or `keys`): every
string of it counts as a read (an empty table stays declared: it is the place a new key would be added).

Every key read is declared in `keys` with its `kind`, a `why`, and one of two standings:

  accepted   `accepted_by` names one of the `owners`, and `accepted_on` the day. Only the owners decide a new key:
             a session asks them, and never signs for them.
  inherited  the stock found the day the repository opted in (`inherited_on`, not after `stock_day`): accepted by
             nobody. A key of the kind `feature` is never accepted, only inherited, and says in `until` what removes it.

Kinds: secret, endpoint (an address or a path of a service), identity (what the instance is), setting (a value a client
or the instance chooses), offer (`neoffice_offer...`), kill-switch (a name that ends in `_off`, `_disable` or `_disabled`, or starts with `disable_`),
business-app (a name that ends in `_active`), frappe (a key of Frappe itself), feature (switches what the product does: to be removed).

Refused, each with its line: a key read and not declared; a declared key read nowhere (the declaration goes with the
last read); a dynamic read whose function is not declared; a declaration with an unknown kind, a reason of fewer than
MIN_REASON characters, no standing or both, a day that is not a date, an acceptance by someone who is not an owner, a
`feature` that is accepted or has no `until`, an inheritance later than `stock_day`, or a name that does not fit its kind.

What it cannot see is never refused: a key read from a file, a database or a Single doctype (a setting a client ticks
in the interface has its place, and its path: rule #11), and a key built in a way no declared reader names.
"""

import argparse
import ast
import fnmatch
import json
import os
import re
import sys
from pathlib import Path

CONFIG = ".site-keys.json"
MIN_REASON = 20
KINDS = ("secret", "endpoint", "identity", "setting", "offer", "kill-switch", "business-app", "frappe", "feature")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
SKIP_DIRS = {"node_modules", "dist", "build", "locale", "translations", "__pycache__", "vendor", ".git", "tests", "test"}
DICT_METHODS = set(dir(dict))
CONF_NAMES = {"frappe.conf", "frappe.local.conf", "frappe.local.site_config"}
CONF_CALLS = {"frappe.get_site_config", "frappe.get_conf", "get_site_config", "get_conf"}
MODULE = "<module>"
EXPLAIN = (
    "A change never ships behind a key: it goes out switched on for every client once its tests pass and a measure "
    "shows it does at least as well as before (rule N4, 15.12.2026). Only a secret, an address, the identity of the "
    "instance, a setting a client chooses, the offer, a business app (`<app>_active`) or a kill switch (`..._off`) is "
    "a key, and only the owners accept one: a session asks them. The rule and the file: the docstring of this check."
)


def dotted(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def is_conf(node: ast.AST, aliases: set[str]) -> bool:
    """Whether the expression is the configuration of the site."""
    if isinstance(node, ast.Name):
        return node.id in aliases
    if isinstance(node, ast.Attribute):
        return dotted(node) in CONF_NAMES
    if isinstance(node, ast.Call):
        return dotted(node.func) in CONF_CALLS
    if isinstance(node, ast.BoolOp):
        return any(is_conf(value, aliases) for value in node.values)
    if isinstance(node, ast.IfExp):
        return is_conf(node.body, aliases) or is_conf(node.orelse, aliases)
    return False


def own_nodes(root: ast.AST):
    """The nodes of one scope: those of the functions defined in it belong to their own."""
    stack = list(ast.iter_child_nodes(root))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(node))


def aliases_of(scope: ast.AST, outer: set[str]) -> set[str]:
    """The names that hold the site's configuration in a scope: assigned from it, imported as it, or looped over with it."""
    names: set[str] = set(outer)
    nodes = list(own_nodes(scope))
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module == "frappe":
            names.update(alias.asname or alias.name for alias in node.names if alias.name == "conf")
    for _ in range(3):
        for node in nodes:
            if isinstance(node, ast.Assign) and is_conf(node.value, names):
                names.update(target.id for target in node.targets if isinstance(target, ast.Name))
            elif isinstance(node, ast.AnnAssign) and node.value and is_conf(node.value, names):
                if isinstance(node.target, ast.Name):
                    names.add(node.target.id)
            elif isinstance(node, (ast.For, ast.comprehension)) and isinstance(node.iter, (ast.Tuple, ast.List)):
                if any(is_conf(element, names) for element in node.iter.elts) and isinstance(node.target, ast.Name):
                    names.add(node.target.id)
    return names


def strings_of(node: ast.AST, lookup=lambda name: None) -> set[str] | None:
    """The strings an expression stands for: a string, a name that holds some, a tuple of them."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name):
        return lookup(node.id) or None
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and node.elts:
        found = [strings_of(element, lookup) for element in node.elts]
        if all(found):
            return set().union(*found)
    return None


def constants_of(scope: ast.AST, outer=lambda name: None) -> dict[str, set[str]]:
    """Every name of a scope given a string (or a tuple of strings), with the strings it was given."""
    table: dict[str, set[str]] = {}

    def lookup(name):
        return table.get(name) or outer(name)

    for _ in range(2):  # twice: `for key in KEYS` reads the table the first pass built
        for node in own_nodes(scope):
            targets, value = [], None
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value:
                targets, value = [node.target], node.value
            elif isinstance(node, (ast.For, ast.comprehension)):
                targets, value = [node.target], node.iter
            strings = strings_of(value, lookup) if value is not None else None
            if strings:
                for target in targets:
                    if isinstance(target, ast.Name):
                        table.setdefault(target.id, set()).update(strings)
    return table


class Reads(ast.NodeVisitor):
    """The reads of the site's configuration in one file: [(key, line, function)] and the ones whose key is unseen."""

    def __init__(self, tree, relative, shared, imports, readers):
        self.relative, self.shared, self.imports, self.readers = relative, shared, imports, readers
        self.origin: dict[str, set[str]] = {}  # a name the file imports -> the modules it may be (their last segment)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    module = (node.module or "").split(".")[-1]
                    self.origin.setdefault(alias.asname or alias.name, set()).update({module, alias.name})
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.asname or alias.name.split(".")[0]
                    self.origin.setdefault(name, set()).add(alias.name.split(".")[-1])
        self.found: list[tuple[str, int, str]] = []
        self.unseen: list[tuple[int, str]] = []
        self.stack: list[tuple[str, set[str], dict[str, set[str]]]] = []
        self.enter(tree, MODULE)
        self.generic_visit(tree)

    def enter(self, node, name):
        aliases = aliases_of(node, self.stack[-1][1] if self.stack else set())
        consts = constants_of(node, self.lookup)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):  # a parameter hides what an outer scope holds
            arguments = node.args
            for arg in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg):
                if arg is not None:
                    consts.setdefault(arg.arg, set())
        self.stack.append((name, aliases, consts))

    @property
    def aliases(self):
        return self.stack[-1][1]

    def lookup(self, name: str) -> set[str] | None:
        """What a name holds: the nearest scope that binds it, then the upper-case constants of the repository."""
        for _, _, consts in reversed(self.stack):
            if name in consts:
                return consts[name] or None
        name = self.imports.get(name, name)
        return self.shared.get(name) if name.isupper() else None

    def resolve(self, node) -> set[str] | None:
        strings = strings_of(node, self.lookup)
        if strings:
            return strings
        if isinstance(node, ast.Attribute):  # `module.KEY`
            return self.lookup(node.attr)
        return None

    def record(self, key_node, line):
        keys = self.resolve(key_node) if key_node is not None else None
        if keys:
            self.found.extend((key, line, self.stack[-1][0]) for key in sorted(keys))
        elif key_node is not None:
            self.unseen.append((line, self.stack[-1][0]))

    def visit_FunctionDef(self, node):
        self.enter(node, node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "get" and is_conf(func.value, self.aliases) and node.args:
            self.record(node.args[0], node.lineno)
        elif isinstance(func, ast.Name) and func.id == "getattr" and len(node.args) >= 2:
            if is_conf(node.args[0], self.aliases):
                self.record(node.args[1], node.lineno)
        if self.calls_a_reader(func) and node.args:
            keys = self.resolve(node.args[0])
            if keys:
                self.found.extend((key, node.lineno, self.stack[-1][0]) for key in sorted(keys))
        self.generic_visit(node)

    def calls_a_reader(self, func) -> bool:
        """Whether a call is one of a declared reader: the same file, or a file that imports the one that declares it."""
        called = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        paths = self.readers.get(called)
        if not paths:
            return False
        if self.relative in paths:
            return True
        owner = func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else called
        return bool(self.origin.get(owner, set()) & {Path(path).stem for path in paths})

    def visit_Subscript(self, node):
        if isinstance(node.ctx, ast.Load) and is_conf(node.value, self.aliases):
            self.record(node.slice, node.lineno)
        self.generic_visit(node)

    def visit_Attribute(self, node):
        if isinstance(node.ctx, ast.Load) and node.attr not in DICT_METHODS and is_conf(node.value, self.aliases):
            self.found.append((node.attr, node.lineno, self.stack[-1][0]))
        self.generic_visit(node)

    def visit_Compare(self, node):
        for operator, other in zip(node.ops, node.comparators):
            if isinstance(operator, (ast.In, ast.NotIn)) and is_conf(other, self.aliases):
                self.record(node.left, node.lineno)
        self.generic_visit(node)


def sources(root: Path, config: dict):
    ignored = [entry.get("path", "") for entry in config.get("ignore") or []]
    for folder, names, files in os.walk(root):
        names[:] = sorted(name for name in names if name not in SKIP_DIRS)
        for name in sorted(files):
            relative = (Path(folder) / name).relative_to(root).as_posix()
            if name.endswith(".py") and not name.startswith("test_") and name != "conftest.py":
                if not any(fnmatch.fnmatch(relative, pattern) for pattern in ignored):
                    yield relative


def parsed(path: Path) -> ast.AST | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
        return None


def reads_of(root: Path, config: dict) -> tuple[list[dict], list[dict]]:
    """Every read of a key in the repository, and every read whose key cannot be seen."""
    trees = {relative: parsed(root / relative) for relative in sources(root, config)}
    shared: dict[str, set[str]] = {}
    for tree in trees.values():
        if tree is not None:
            for name, strings in constants_of(tree).items():
                if name.isupper():
                    shared.setdefault(name, set()).update(strings)
    readers: dict[str, set[str]] = {}
    for entry in config.get("dynamic") or []:
        if entry.get("follow", True):
            readers.setdefault(entry.get("function"), set()).add(entry.get("path"))
    found, unseen = [], []
    for relative, tree in trees.items():
        if tree is None:
            continue
        imports = {  # `from module import KEY as OTHER`: OTHER holds what KEY holds elsewhere
            alias.asname: alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
            if alias.asname
        }
        reads = Reads(tree, relative, shared, imports, readers)
        found += [{"key": key, "path": relative, "line": line, "function": scope} for key, line, scope in reads.found]
        unseen += [{"path": relative, "line": line, "function": scope} for line, scope in reads.unseen]
    for entry in config.get("tables") or []:
        found += table_reads(entry, trees.get(entry.get("path"))) or []
    return found, unseen


def table_reads(entry: dict, tree: ast.AST | None) -> list[dict] | None:
    """The strings of a module-level dictionary that holds site keys, one read each; None when it is not there."""
    for node in ast.iter_child_nodes(tree) if tree is not None else ():
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(target, ast.Name) and target.id == entry.get("name") for target in targets):
            if isinstance(node.value, ast.Dict):
                parts = node.value.keys if entry.get("part") == "keys" else node.value.values
                return [
                    {"key": part.value, "path": entry["path"], "line": part.lineno, "function": f"table {entry['name']}"}
                    for part in parts
                    if isinstance(part, ast.Constant) and isinstance(part.value, str)
                ]
    return None


def flaws_of(entry: dict, config: dict, label: str, kinds: bool) -> list[str]:
    """What is wrong with one declaration: its kind, its reason, its standing, its name."""
    flaws = []
    kind = entry.get("kind")
    if kinds and kind not in KINDS:
        flaws.append(f"{label}: kind `{kind}` is unknown (one of {', '.join(KINDS)})")
    if len((entry.get("why") or "").strip()) < MIN_REASON:
        flaws.append(f"{label}: `why` must say in {MIN_REASON} characters or more what it is for")
    accepted, inherited = bool(entry.get("accepted_by")), bool(entry.get("inherited_on"))
    if accepted == inherited:
        flaws.append(f"{label}: it is either accepted (`accepted_by`, `accepted_on`) or inherited (`inherited_on`)")
    if accepted:
        if not DAY.fullmatch(str(entry.get("accepted_on") or "")):
            flaws.append(f"{label}: `accepted_on` must be a day (YYYY-MM-DD)")
        owners = [owner.lower() for owner in config.get("owners") or []]
        if owners and not any(owner in entry["accepted_by"].lower() for owner in owners):
            flaws.append(f"{label}: `accepted_by` must name an owner ({', '.join(config['owners'])}), not a session")
        if kind == "feature":
            flaws.append(f"{label}: a feature key is never accepted (rule N4): ship the feature switched on")
    if inherited:
        stock_day = str(config.get("stock_day") or "")
        if not DAY.fullmatch(str(entry["inherited_on"])):
            flaws.append(f"{label}: `inherited_on` must be a day (YYYY-MM-DD)")
        elif entry["inherited_on"] > stock_day:
            flaws.append(f"{label}: inherited on {entry['inherited_on']}, after the stock day {stock_day}: a new key is accepted, never inherited")
        if kind == "feature" and len((entry.get("until") or "").strip()) < 3:
            flaws.append(f"{label}: an inherited feature key says in `until` what removes it")
    return flaws


def shape_flaws(entry: dict) -> list[str]:
    key, kind = entry.get("key") or "", entry.get("kind")
    expected = {
        "kill-switch": key.endswith(("_off", "_disabled", "_disable")) or key.startswith("disable_"),
        "business-app": key.endswith("_active"),
    }
    if kind in expected and not expected[kind]:
        shape = "ends in `_off`, `_disable` or `_disabled`, or starts with `disable_`" if kind == "kill-switch" else "ends in `_active`"
        return [f"`{key}`: a {kind} key has a name that {shape}"]
    if kind == "offer" and not key.startswith("neoffice_offer"):
        return [f"`{key}`: an offer key has a name that starts with `neoffice_offer`"]
    return []


def judge(root: Path, config: dict) -> list[str]:
    if not DAY.fullmatch(str(config.get("stock_day") or "")):
        return [f"{CONFIG}: `stock_day` must be the day the repository opted in (YYYY-MM-DD)"]
    found, unseen = reads_of(root, config)
    refused: list[str] = []
    declared: dict[str, dict] = {}
    for entry in config.get("keys") or []:
        key = entry.get("key") or ""
        if not key or key in declared:
            refused.append(f"`{key}`: declared twice or without a name")
            continue
        declared[key] = entry
        refused += flaws_of(entry, config, f"`{key}`", True) + shape_flaws(entry)
    where: dict[str, list[dict]] = {}
    for read in found:
        where.setdefault(read["key"], []).append(read)
    for key, reads in sorted(where.items()):
        if key not in declared:
            first, more = reads[0], len(reads) - 1
            refused.append(
                f"{first['path']}:{first['line']} reads the site key `{key}`, which no declaration names"
                + (f" ({more} more read(s))" if more else "")
            )
    for key in sorted(set(declared) - set(where)):
        refused.append(f"`{key}` is declared and read nowhere: take its declaration away")
    readers = {(entry.get("path"), entry.get("function")): entry for entry in config.get("dynamic") or []}
    for entry in readers.values():
        refused += flaws_of(entry, config, f"reader {entry.get('path')}::{entry.get('function')}", False)
    seen = set()
    for read in unseen:
        point = (read["path"], read["function"])
        if point not in readers and point not in seen:
            seen.add(point)
            refused.append(
                f"{read['path']}:{read['line']} reads a site key whose name the check cannot see, in "
                f"`{read['function']}`: read a literal key, or declare the reader in `dynamic`"
            )
    for point in sorted(set(readers) - {(read["path"], read["function"]) for read in unseen}, key=str):
        refused.append(f"reader {point[0]}::{point[1]} is declared and reads no unseen key: take it away")
    for entry in config.get("tables") or []:
        label = f"table {entry.get('path')}::{entry.get('name')}"
        refused += flaws_of(entry, config, label, False)
        if entry.get("part") not in ("keys", "values"):
            refused.append(f"{label}: `part` is `keys` or `values`")
        elif table_reads(entry, parsed(root / (entry.get("path") or "."))) is None:
            refused.append(f"{label} is declared and is not there: take it away")
    for entry in config.get("ignore") or []:
        if len((entry.get("why") or "").strip()) < MIN_REASON:
            refused.append(f"ignore {entry.get('path')}: `why` must say in {MIN_REASON} characters or more why")
    return refused


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="*", help="pre-commit: judge only when one of these is read by the check")
    parser.add_argument("--root", default=".", help="the repository (default: the current directory)")
    parser.add_argument("--inventory", action="store_true", help="list every key read, refuse nothing")
    parser.add_argument("--json", action="store_true", help="with --inventory: one JSON document")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if not (root / CONFIG).is_file():
        print(f"no {CONFIG} in this repository: nothing is watched")
        return 0
    try:
        config = json.loads((root / CONFIG).read_text(encoding="utf-8"))
    except ValueError as error:
        print(f"{CONFIG} is not valid JSON: {error}")
        return 1
    if args.files and not any(name == CONFIG or name.endswith(".py") for name in args.files):
        return 0
    if args.inventory:
        found, unseen = reads_of(root, config)
        declared = {entry.get("key"): entry for entry in config.get("keys") or []}
        keys: dict[str, list[dict]] = {}
        for read in found:
            keys.setdefault(read["key"], []).append(read)
        table = [
            {
                "key": key,
                "state": "accepted" if declared.get(key, {}).get("accepted_by") else "inherited" if key in declared else "",
                "kind": declared.get(key, {}).get("kind", ""),
                "reads": [f"{read['path']}:{read['line']} ({read['function']})" for read in reads],
            }
            for key, reads in sorted(keys.items())
        ]
        if args.json:
            print(json.dumps({"keys": table, "unseen": unseen}, indent=1, ensure_ascii=False))
        else:
            for row in table:
                state = f"{row['state']} {row['kind']}".strip() or "NOT DECLARED"
                print(f"{row['key']} [{state}] {len(row['reads'])} read(s): {', '.join(row['reads'][:3])}")
            print(f"{len(table)} key(s) read, {len(unseen)} read(s) of a key the check cannot see")
        return 0
    refused = judge(root, config)
    for line in refused:
        print(line)
    if refused:
        print(f"\n{len(refused)} refusal(s). {EXPLAIN}")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
