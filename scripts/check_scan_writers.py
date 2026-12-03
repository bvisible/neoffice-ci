#!/usr/bin/env python3
"""Every writer of a scan's link, states, channel and bundle fields is declared: found without running anything.

A PDF that holds several documents becomes one scan per document (neoffice-maintenance#3768): the PDF stays as the
origin, its documents are its children, and nothing is ever made from the origin. A purchase invoice made from it
would book every document of the PDF at once. The guard is a refusal, `refuse_split_origin(scan)` (or an exit on
`is_split_origin(scan)`), before every write that links a scan to a document or marks it processed; and the
controller's `validate` refuses what goes through `save()`. What goes beside `validate` (`db_set`, `set_value`, SQL,
a patch run at `migrate`) and every new writer are seen here, at commit time, in every repository that writes scans.

A repository opts in with a `.scan-writers.json` at its root (`{"writers": []}` when it has none):

    {"applied_patches_frozen_on": "2026-12-05",
     "writers": [
      {"file": "app/api/mobile.py", "function": "create_purchase_invoice", "family": ["link", "processed"],
       "verdict": "refuses", "why": "links the scan to the invoice it made; refuses an origin first"},
      {"file": "app/patches/v1/fix_scans.py", "function": "execute", "family": "patch",
       "verdict": "applied-patch", "registered_on": "2026-05-12", "why": "ran on every site before the split"},
      {"file": "app/api/scanner_ingest.py", "function": "ingest", "family": "channel",
       "verdict": "split-accepted", "test": "test_only_the_scanner_the_list_the_mail_and_the_claim_deposit_are_split",
       "why": "the scanner's channel, accepted by condition 2 of the gate"}]}

`file` is the path from the root, `function` the function that writes (`Class.method`, `outer.inner`; `<module>` for
code outside any function; in JavaScript the nearest named function, or `<file>`), `family` one family or a list,
`verdict` and its reason `why` (at least MIN_REASON characters). One declaration per file, function and family.

What it finds, tests left out (`test_*.py`, `*.test.js`, a `tests/` folder):
- in Python, by the syntax tree: an attribute written (`doc.linked_document = …`, `setattr`, `doc.set(…)`,
  `doc.update({…})`); a `db_set`; a `frappe.db.set_value`, `frappe.set_value` or `frappe.client.set_value`; the
  dictionary of a `get_doc`/`new_doc` (or any dictionary whose `doctype` is `Document Scan`, or a name built from
  one in the same function); a `bulk_insert`/`bulk_update`; a query-builder `update(…).set(…)`; a SQL text that
  names `tabDocument Scan`, writes (`update`, `insert`, `replace`) and names one of the fields;
- in JavaScript, by text: a `set_value` on `Document Scan` with these fields, `frm.set_value("linked_document"…)`
  (and the other fields below), `frm.doc.linked_document = …`.
A write whose doctype is another one written in clear (`set_value("Sales Invoice", …)`, an object loaded with
`get_doc("Purchase Invoice", …)`) is not a scan's. A target it cannot tell is counted: it finds too much rather than
too little, and what is no scan is declared `not-a-scan`. `set_value("Document Scan", name, <variable>)` whose fields
are not written in clear in the function (a dictionary built there with constant keys is read) writes every field.
A doctype or a field held by a name the module binds once to a text (`SCAN = "Document Scan"`), and that the
function does not bind, is read like the text.

The families, and the fields that make them:
  link       `linked_document`, `linked_doctype`, written or cleared, anywhere
  processed  `status = "Processed"` anywhere; a `status` whose value is not written in clear, in a module that names
             `Document Scan` (or on an object known to be a scan)
  states     `status` or `ocr_status` written beside `validate`: `db_set`, `set_value`, SQL, query builder, bulk, or
             an attribute in a function that calls `db_update()` (`status` only where `Document Scan` is named)
  creates    a public function (`@frappe.whitelist`) of a module that names `Document Scan`, with an argument whose
             name holds `scan` (or a whitelisted method of `DocumentScan`), that calls `insert`, `submit`,
             `frappe.new_doc`, `get_mapped_doc` or `copy_doc`, itself or through a function of the same module
             (`_scan`, `_act_on`); `list.insert(i, x)` is not one
  channel    `intake_channel` anywhere; `expense_claim` where `Document Scan` is named or on a scan
  bundle     `bundle_reading`, `bundle_of`, `bundle_pages`: only the four paths of the plan write them
  patch      in a file of a `patches/` folder: every write above (bundle fields stay `bundle`), and, in a patch that
             names `Document Scan`, every write WHATEVER its doctype: `db_set`, `db_update`, `save`, `insert`,
             `submit`, `set_value`, `delete_doc`, `rename_doc`, `db.delete`, query-builder update, bulk write, and
             every text shaped like a writing SQL statement (a table built while running included); a patch that
             writes only other doctypes is declared `not-a-scan`

The verdicts, and what the check verifies of each:
  refuses           the function calls `refuse_split_origin(…)`, or exits on `is_split_origin(…)` (an `if` whose
                    test calls it and whose body returns, raises, continues or breaks), on a line BEFORE the first
                    write of the family (before the first creation for `creates`). Both may be imported under
                    another name or reached through `frappe.get_attr("….is_split_origin")`. A `refuse_split_origin`
                    reached through a function of the same module called before the write counts when that function
                    calls it unconditionally (not under an `if`, a loop or a `try`). In a patch, only the exit on
                    `is_split_origin` counts: a refusal would stop `migrate`. In JavaScript: `is_split_origin`,
                    `refuse_split_origin` or `bundle_reading` read before the write in the same function.
  behind-the-gate   only reached in `process_ocr` after the gate (the reason says how; not verified)
  new-scan          the scan the function has just created: the function (or a function of the module it calls)
                    creates a `Document Scan`
  not-a-scan        another doctype: refused where the write names `Document Scan` or targets a scan
  not-these-fields  a write whose fields are not written in clear, whose reason says why this family's fields are
                    never among them; refused on a write that names its fields
for `channel`:
  split-accepted    a channel that condition 2 of the gate names (Scanner, Upload, Expense Claim); it names its
                    `test`; refused when it writes another channel in clear
  excluded-by-kind  a declared kind that condition 6 excludes (the vehicle registration)
  not-accepted      a channel condition 2 never accepts; refused when it writes Scanner, Upload or Expense Claim
  inherited         a child gets its origin's channel: the function names `bundle_split`
  cleared           the field is emptied, never set: refused when a value other than None or "" is written
for `bundle`, one of the four paths (§ 5.4 of the plan), each verified:
  bounds-job        in `ocr_bundle.py`, the function names `bundle_split` (the flag of the job of the bounds)
  gate-skipped      in `ocr_bundle.py`, by `db_set` only, the function names "skipped"
  undo              in `ocr_bundle.py`, the function names `bundle_undo`
  child-trace       in `document_scan.py`, the function `bundle_child_trace`, by `db_set` only, naming
                    `flags.bundle_child_trace`
for `patch`:
  applied-patch     a patch registered in `patches.txt` before the list was frozen: `registered_on` is the day its
                    line entered `patches.txt` and is not after `applied_patches_frozen_on`; where the repository's
                    history can be read, the day is the one `git log` gives, and the list is the one of the first
                    commit that froze it: it may lose lines, never gain one (nor move its day)
  refuses           a new patch exits on `is_split_origin` for every scan it touches, before writing

Refused, each with its line: a write not declared; a declaration the code no longer holds (its file, its function, or
a write of that family in it); a verdict unknown to its family or whose verification fails; a declaration without its
reason, declared twice, or with an unknown family. Like `check_word_lists.py`, it does not guess: whoever adds a
writer declares it in the same commit. What it cannot see is never refused: a write through a name built while
running, in another language, or in a repository that does not run it.

    check_scan_writers.py [--root DIR] [file ...]   judge the repository; with files (pre-commit), only when one
                                                    of them is Python, JavaScript, a patches.txt or the declarations
    check_scan_writers.py --inventory [--json]      every writer found, declared or not; refuses nothing (also
                                                    without a .scan-writers.json)
    check_scan_writers.py --declare                 the declarations still to write, as JSON to complete

Exit 1 when something is refused.
"""

from __future__ import annotations

import argparse
import ast
import bisect
import json
import os
import re
import subprocess
import sys
from pathlib import Path

CONFIG = ".scan-writers.json"
DOCTYPE = "Document Scan"
MIN_REASON = 20
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
FROZEN = "applied_patches_frozen_on"
LINK = ("linked_document", "linked_doctype")
STATE = ("status", "ocr_status")
BUNDLE = ("bundle_reading", "bundle_of", "bundle_pages")
CHANNEL = ("intake_channel", "expense_claim")
FIELDS = LINK + STATE + BUNDLE + CHANNEL
EVERY = "*"  # the field of a write that does not name its fields in clear
ANY = "any"  # the field of a patch's write on a scan (any field)


class Unknown:
    """A value not written in clear."""

    def __repr__(self) -> str:
        return "<not in clear>"


UNKNOWN = Unknown()
COMMON = ("refuses", "behind-the-gate", "new-scan", "not-a-scan")
PATHS = ("bounds-job", "gate-skipped", "undo", "child-trace")
VERDICTS = {
    "link": COMMON + ("not-these-fields",),
    "processed": COMMON + ("not-these-fields",),
    "states": COMMON + ("not-these-fields",),
    "creates": COMMON,
    "channel": (
        "split-accepted", "excluded-by-kind", "not-accepted", "inherited", "cleared", "not-a-scan", "not-these-fields",
    ),
    "bundle": PATHS + ("not-these-fields",),
    "patch": ("applied-patch", "refuses", "not-a-scan"),
}  # fmt: skip
FAMILIES = tuple(VERDICTS)
ACCEPTED_CHANNELS = ("Scanner", "Upload", "Expense Claim")
BYPASS = ("db_set", "set_value", "sql", "query", "bulk", "js-set_value")
CREATE_CALLS = ("insert", "submit", "new_doc", "get_mapped_doc", "copy_doc")
LOADS = ("get_doc", "get_cached_doc", "new_doc", "get_last_doc")
READS = ("exists", "get_value", "get_all", "get_list", "count", "get_cached_value", "get_values", "delete")
EXITS = (ast.Return, ast.Raise, ast.Continue, ast.Break)
CONDITIONAL = (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.BoolOp, ast.ExceptHandler, ast.Lambda)
TOKENS = ("Document Scan", "DocumentScan", "Processed", "linked_document", "linked_doctype", "ocr_status", "bundle_")
TOKENS += ("intake_channel", "expense_claim")
SKIP_DIRS = {
    "node_modules",
    "dist",
    "build",
    "locale",
    "translations",
    "__pycache__",
    "vendor",
    ".git",
    ".venv",
    "venv",
}
SQL_TABLE = re.compile(r"tabDocument Scan")
SQL_ON_SCAN = re.compile(r"\b(?:update|insert\s+(?:ignore\s+)?into|replace\s+into)\s+`?tabDocument Scan", re.I)
SQL_WRITE = re.compile(r"\b(?:update|insert|replace)\b", re.I)
SQL_PATCH_WRITE = re.compile(r"\b(?:update|insert|replace|delete)\b", re.I)
SQL_PATCH_STATEMENT = re.compile(
    r"\b(?:update\b[\s\S]{0,200}?\bset|insert\s+(?:ignore\s+)?into|replace\s+into|delete\s+from"
    r"|alter\s+table|truncate|drop\s+table|rename\s+table)\b",
    re.I,
)
SQL_OTHER_TABLE = re.compile(r"`?tab[A-Z]")
SQL_LOCK = re.compile(r"\bfor\s+update\b|\block\s+in\s+share\s+mode\b", re.I)
SQL_PLACEHOLDER = re.compile(r"\{|%s|%\(")
MODULE, FILE = "<module>", "<file>"
JS_STRING = r"""(?:"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`)"""
JS_COMMENT_OR_STRING = re.compile(r"(?P<comment>//[^\n]*|/\*.*?\*/)|(?P<string>" + JS_STRING + r")", re.S)
JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "function", "return", "else", "do", "try", "with", "typeof"}
JS_HEADER = re.compile(
    r"(?:\bfunction\s*\*?\s*(?P<a>[A-Za-z_$][\w$]*)\s*\([^()]*\)"
    r"|(?P<b>[A-Za-z_$][\w$]*)\s*[:=]\s*(?:async\s+)?function\b\s*\*?\s*[\w$]*\s*\([^()]*\)"
    r"|(?P<c>[A-Za-z_$][\w$]*)\s*[:=]\s*(?:async\s*)?(?:\([^()]*\)|[A-Za-z_$][\w$]*)\s*=>"
    r"|(?<![\w$.])(?:async\s+)?(?P<d>[A-Za-z_$][\w$]*)\s*\([^()]*\))\s*\{"
)
JS_FIELD_ASSIGN = re.compile(r"\.(?P<field>" + "|".join(FIELDS) + r")\s*=(?![=>])\s*(?P<value>[^;\n]*)")
JS_MARKERS = re.compile(r"\b(?:refuse_split_origin|is_split_origin|bundle_reading)\b")


def is_test(relative: Path) -> bool:
    return relative.name.startswith("test_") or ".test." in relative.name or "tests" in relative.parts


def is_patch(relative: str) -> bool:
    return "patches" in Path(relative).parts[:-1]


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def walk(root: Path):
    """The Python and JavaScript sources of the repository (tests left out) and its patches.txt files."""
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS and not name.startswith("."))
        for name in sorted(names):
            relative = (Path(folder) / name).relative_to(root)
            if name == "patches.txt":
                yield relative
            elif name.endswith((".py", ".js")) and not name.endswith((".min.js", ".bundle.js")):
                if not is_test(relative):
                    yield relative


def sources(root: Path):
    """The files git tracks (a commit holds nothing else; a build's output is not read), or every file outside git."""
    listed = git(root, "ls-files", "-z", "--cached")
    if listed is None:
        yield from walk(root)
        return
    for name in sorted(set(filter(None, listed.split("\0")))):
        relative = Path(name)
        folders = set(relative.parts[:-1])
        if SKIP_DIRS & folders or any(part.startswith(".") for part in folders):
            continue
        if relative.name == "patches.txt":
            yield relative
        elif relative.suffix in (".py", ".js") and not relative.name.endswith((".min.js", ".bundle.js")):
            if not is_test(relative):
                yield relative


def names_scan(source: str, relative: str = "") -> bool:
    """Whether a file is about scans: it names the doctype or its controller, or its path says document_scan."""
    return DOCTYPE in source or "DocumentScan" in source or "document_scan" in relative


def shown(value) -> str:
    return "?" if isinstance(value, Unknown) else repr(value)


# ------------------------------------------------------------------------------------------------------- Python


def call_name(func: ast.AST) -> str:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def text_of(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def value_of(node):
    if isinstance(node, Unknown):
        return node
    if node is None:
        return None
    return node.value if isinstance(node, ast.Constant) else UNKNOWN


def own_nodes(root: ast.AST) -> list[ast.AST]:
    """The nodes of a function (or of the module's own code) in the order of the source, nested functions left out."""
    found = []
    stack = list(ast.iter_child_nodes(root))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        found.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return sorted(found, key=lambda node: (getattr(node, "lineno", 0), getattr(node, "col_offset", 0)))


def guard_kind(node: ast.AST, aliases: dict[str, str]) -> str:
    """'is' or 'refuse' for a call that reaches is_split_origin or refuse_split_origin, '' otherwise."""
    if not isinstance(node, ast.Call):
        return ""
    func = node.func
    for kind in ("is", "refuse"):
        if call_name(func) == f"{kind}_split_origin" or (isinstance(func, ast.Name) and aliases.get(func.id) == kind):
            return kind
    if isinstance(func, ast.Call):
        return attr_kind(func)
    return ""


def attr_kind(value: ast.AST | None) -> str:
    """'is' / 'refuse' for frappe.get_attr('….is_split_origin') (or refuse_split_origin), '' otherwise."""
    if isinstance(value, ast.Call) and call_name(value.func) == "get_attr" and value.args:
        path = text_of(value.args[0]) or ""
        for kind in ("is", "refuse"):
            if path.endswith(f"{kind}_split_origin"):
                return kind
    return ""


def aliases_of(nodes) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                for kind in ("is", "refuse"):
                    if alias.name == f"{kind}_split_origin" and alias.asname:
                        aliases[alias.asname] = kind
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            kind = attr_kind(node.value)
            if kind:
                aliases[node.targets[0].id] = kind
    return aliases


def tables_of(nodes, known: dict[str, str]) -> dict[str, str]:
    """Names bound to a query-builder table: `ds = frappe.qb.DocType("Document Scan")`."""
    tables = dict(known)
    for node in nodes:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = node.value
            if isinstance(value, ast.Call) and call_name(value.func) in ("DocType", "Table") and value.args:
                tables[node.targets[0].id] = text_of(value.args[0]) or "?"
    return tables


def literal_dict(node: ast.Dict) -> tuple[bool, dict, str | None]:
    """(clear, {field: value node}, doctype) of a dictionary written in the source."""
    clear, fields, doctype = True, {}, None
    for key, value in zip(node.keys, node.values):
        name = text_of(key) if key is not None else None
        if name is None:
            clear = False
        elif name == "doctype":
            doctype = text_of(value) or "?"
        else:
            fields[name] = value
    return clear, fields, doctype


def doctype_of(doctype: str | None) -> str:
    """'scan', 'other' or 'unknown' for the doctype a write names (None or '?' when it cannot be told)."""
    if doctype in (None, "?"):
        return "unknown"
    return "scan" if doctype == DOCTYPE else "other"


def is_throw(statement: ast.AST) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Call)
        and call_name(statement.value.func) == "throw"
    )


def whitelisted(node: ast.AST) -> bool:
    return any(
        call_name(decorator.func if isinstance(decorator, ast.Call) else decorator) == "whitelist"
        for decorator in getattr(node, "decorator_list", [])
    )


def string_text(node: ast.AST, loose: bool = False) -> str | None:
    """The text of a string written in the source: a literal, an f-string, a concatenation.

    `loose` reads a concatenation whose parts are not all texts, the others written `{}`."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(text_of(part) if text_of(part) is not None else "{}" for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        left = string_text(node.left, loose)
        if isinstance(node.op, ast.Mod):
            return left
        right = string_text(node.right, loose)
        if loose and (left is not None or right is not None):
            return (left if left is not None else "{}") + (right if right is not None else "{}")
        return left + right if left is not None and right is not None else None
    return None


def constants_of(tree: ast.AST) -> dict[str, str]:
    """The module's own texts: a name bound once, at the top of the file, to a text (`SCAN = "Document Scan"`)."""
    bound: dict[str, list] = {}
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for element in ast.walk(target):
                    if isinstance(element, ast.Name):
                        single = element is target and not isinstance(node, ast.AugAssign)
                        bound.setdefault(element.id, []).append(node.value if single else None)
    return {name: text_of(values[0]) for name, values in bound.items() if len(values) == 1 and text_of(values[0])}


class Module:
    """A Python file: its functions by qualified name, its helpers, its aliases of the refusal."""

    def __init__(self, relative: str, source: str, tree: ast.AST):
        self.relative = relative
        self.source = source
        self.lines = source.splitlines()
        self.names_scan = names_scan(source, relative)
        self.patch = is_patch(relative)
        self.functions: dict[str, tuple[ast.AST, str | None]] = {}
        self.top: dict[str, str] = {}
        self.methods: dict[tuple[str, str], str] = {}
        self._visit(tree, "", None)
        top_nodes = own_nodes(tree)
        self.constants = constants_of(tree)
        self.aliases = aliases_of(top_nodes)
        self.tables = tables_of(top_nodes, {})
        self.scopes: dict[str, Scope] = {MODULE: Scope(self, MODULE, tree, None)}
        for qualname, (node, cls) in self.functions.items():
            self.scopes[qualname] = Scope(self, qualname, node, cls)

    def _visit(self, node: ast.AST, prefix: str, cls: str | None) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname = f"{prefix}.{child.name}" if prefix else child.name
                self.functions[qualname] = (child, cls)
                if not prefix:
                    self.top[child.name] = qualname
                elif cls and prefix == cls:
                    self.methods[(cls, child.name)] = qualname
                self._visit(child, qualname, None)
            elif isinstance(child, ast.ClassDef):
                qualname = f"{prefix}.{child.name}" if prefix else child.name
                self._visit(child, qualname, qualname)
            else:
                self._visit(child, prefix, cls)

    def helper(self, call: ast.Call, scope: Scope) -> Scope | None:
        """The function of this module a call reaches: `helper(…)` or `self.method(…)`; None otherwise."""
        func = call.func
        found = None
        if isinstance(func, ast.Name) and func.id in self.top:
            found = self.scopes.get(self.top[func.id])
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "self":
            if scope.cls and (scope.cls, func.attr) in self.methods:
                found = self.scopes.get(self.methods[(scope.cls, func.attr)])
        return None if found is scope else found


class Scope:
    """A function (or the module's own code): its writes, its refusals, what it creates."""

    def __init__(self, module: Module, name: str, node: ast.AST, cls: str | None):
        self.module = module
        self.name = name
        self.node = node
        self.cls = cls
        self.nodes = own_nodes(node)
        self.params: set[str] = set()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args
            every = arguments.posonlyargs + arguments.args + arguments.kwonlyargs
            every += [arg for arg in (arguments.vararg, arguments.kwarg) if arg is not None]
            self.params = {arg.arg for arg in every}
        self.aliases = {**module.aliases, **aliases_of(self.nodes)}
        self.tables = tables_of(self.nodes, module.tables)
        self.events: dict[str, list[tuple]] = {}
        self.calls_db_update = any(isinstance(n, ast.Call) and call_name(n.func) == "db_update" for n in self.nodes)
        self.makes_scan_here = False
        self._collect_events()
        if name == MODULE:
            self.text = ""
        else:
            start = min([node.lineno] + [decorator.lineno for decorator in node.decorator_list])
            self.text = "\n".join(module.lines[start - 1 : node.end_lineno])

    def _collect_events(self) -> None:
        """What is stored in each local name, in the order of the source: to read a dictionary built here."""

        def event(name: str, *payload) -> None:
            self.events.setdefault(name, []).append(payload)

        for node in self.nodes:
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        event(target.id, "assign", node.value)
                    elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
                        key = text_of(target.slice)
                        event(target.value.id, *(("key", key, node.value) if key is not None else ("unclear",)))
                    elif isinstance(target, (ast.Tuple, ast.List, ast.Starred)):
                        for element in ast.walk(target):
                            if isinstance(element, ast.Name):
                                event(element.id, "unclear")
            elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
                event(node.target.id, "unclear")
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                for element in ast.walk(node.target):
                    if isinstance(element, ast.Name):
                        event(element.id, "unclear")
            elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                for element in ast.walk(node.optional_vars):
                    if isinstance(element, ast.Name):
                        event(element.id, "unclear")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                owner, method = node.func.value, node.func.attr
                if not isinstance(owner, ast.Name):
                    continue
                if method == "update":
                    if node.args and isinstance(node.args[0], ast.Dict):
                        event(owner.id, "dict", node.args[0])
                    elif node.args:
                        event(owner.id, "unclear")
                    for keyword in node.keywords:
                        event(owner.id, *(("key", keyword.arg, keyword.value) if keyword.arg else ("unclear",)))
                elif method == "setdefault" and node.args:
                    key = text_of(node.args[0])
                    value = node.args[1] if len(node.args) > 1 else None
                    event(owner.id, *(("key", key, value) if key is not None else ("unclear",)))

    def fields_of(self, node: ast.AST | None) -> tuple[bool, dict, str | None]:
        """(clear, {field: value}, doctype) of a dictionary written here, a dict() call, or a name built from one."""
        if isinstance(node, ast.Dict):
            return literal_dict(node)
        if isinstance(node, ast.Call) and call_name(node.func) in ("dict", "_dict"):
            clear, fields, doctype = True, {}, None
            for argument in node.args:
                inner = self.fields_of(argument)
                clear, doctype = clear and inner[0], inner[2] or doctype
                fields.update(inner[1])
            for keyword in node.keywords:
                if keyword.arg is None:
                    clear = False
                elif keyword.arg == "doctype":
                    doctype = text_of(keyword.value) or "?"
                else:
                    fields[keyword.arg] = keyword.value
            return clear, fields, doctype
        if isinstance(node, ast.Name):
            events = self.events.get(node.id)
            if node.id in self.params or not events:
                return False, {}, None
            clear, fields, doctype = True, {}, None
            for payload in events:
                if payload[0] == "assign" and (
                    isinstance(payload[1], ast.Dict)
                    or (isinstance(payload[1], ast.Call) and call_name(payload[1].func) in ("dict", "_dict"))
                ):
                    inner = self.fields_of(payload[1])
                    clear, doctype = clear and inner[0], inner[2] or doctype
                    fields.update(inner[1])
                elif payload[0] == "dict":
                    inner = literal_dict(payload[1])
                    clear, doctype = clear and inner[0], inner[2] or doctype
                    fields.update(inner[1])
                elif payload[0] == "key":
                    if payload[1] == "doctype":
                        doctype = text_of(payload[2]) or "?"
                    else:
                        fields[payload[1]] = payload[2]
                else:
                    clear = False
            return clear, fields, doctype
        return False, {}, None

    def doctype_loaded(self, value: ast.AST | None) -> str | None:
        """The doctype of an object loaded or made by an expression (get_doc, new_doc…), or None."""
        if not isinstance(value, ast.Call):
            return None
        name = call_name(value.func)
        if name in LOADS:
            for keyword in value.keywords:
                if keyword.arg == "doctype":
                    return self.doctype_named(keyword.value) or "?"
            if value.args:
                first = value.args[0]
                if self.doctype_named(first) is not None:
                    return self.doctype_named(first)
                if not isinstance(first, ast.Constant):
                    return self.fields_of(first)[2]
        if name in ("insert", "save", "reload", "submit") and isinstance(value.func, ast.Attribute):
            return self.doctype_loaded(value.func.value)
        return None

    def target(self, node: ast.AST) -> str:
        """'scan', 'other' or 'unknown': what the object written to is."""
        if isinstance(node, ast.Name):
            if node.id == "self" and self.cls:
                cls = self.cls.split(".")[-1]
                return "scan" if cls == "DocumentScan" else ("unknown" if "Scan" in cls else "other")
            if node.id in self.params:
                return "unknown"
            kinds = set()
            for payload in self.events.get(node.id, []):
                doctype = self.doctype_loaded(payload[1]) if payload[0] == "assign" else None
                kinds.add("unknown" if doctype in (None, "?") else ("scan" if doctype == DOCTYPE else "other"))
            if "scan" in kinds:
                return "scan"
            return "other" if kinds == {"other"} else "unknown"
        doctype = self.doctype_loaded(node)
        if doctype not in (None, "?"):
            return "scan" if doctype == DOCTYPE else "other"
        return "unknown"

    def constant(self, node: ast.AST | None) -> str | None:
        """The text a name holds when the function does not bind it and the module binds it once to a text."""
        if isinstance(node, ast.Name) and node.id not in self.params and node.id not in self.events:
            return self.module.constants.get(node.id)
        return None

    def doctype_named(self, node: ast.AST | None) -> str | None:
        """The doctype a call names: a text, or a name bound only to that text here; None when it cannot be told."""
        if text_of(node) is not None:
            return text_of(node)
        if self.constant(node) is not None:
            return self.constant(node)
        if isinstance(node, ast.Name) and node.id not in self.params:
            values = [payload[1] for payload in self.events.get(node.id, []) if payload[0] == "assign"]
            texts = {text_of(value) for value in values}
            if values and None not in texts and len(texts) == 1:
                return texts.pop()
        return None

    # -- refusals

    def refusals(self, memo: dict | None = None) -> list[tuple[int, str]]:
        """(line, how) of every refusal of this function: 'refuse', 'exit' or 'helper'."""
        memo = {} if memo is None else memo
        found = []
        for node in self.nodes:
            if isinstance(node, ast.Call):
                if guard_kind(node, self.aliases) == "refuse":
                    found.append((node.lineno, "refuse"))
                else:
                    helper = self.module.helper(node, self)
                    if helper is not None and helper.refuses_unconditionally(memo):
                        found.append((node.lineno, "helper"))
            elif isinstance(node, ast.If):
                tested = any(guard_kind(part, self.aliases) == "is" for part in ast.walk(node.test))
                if tested and any(isinstance(statement, EXITS) or is_throw(statement) for statement in node.body):
                    found.append((node.lineno, "exit"))
        return found

    def refusal_lines(self, patch: bool) -> list[int]:
        return [line for line, how in self.refusals() if how == "exit" or not patch]

    def refuses_unconditionally(self, memo: dict) -> bool:
        """Whether this function calls refuse_split_origin whatever happens (not under an if, a loop or a try)."""
        if self.name in memo:
            return memo[self.name]
        memo[self.name] = False  # a cycle refuses nothing
        parents = {}
        for node in ast.walk(self.node):
            for child in ast.iter_child_nodes(node):
                parents[child] = node

        def unconditional(node: ast.AST) -> bool:
            while node in parents:
                node = parents[node]
                if node is self.node:
                    return True
                if isinstance(node, CONDITIONAL):
                    return False
            return True

        result = False
        for node in self.nodes:
            if isinstance(node, ast.Call) and unconditional(node):
                helper = self.module.helper(node, self)
                if guard_kind(node, self.aliases) == "refuse" or (
                    helper is not None and helper.refuses_unconditionally(memo)
                ):
                    result = True
                    break
        memo[self.name] = result
        return result

    # -- creations

    def create_lines(self, memo: dict) -> list[int]:
        """Lines of this function that create a document, itself or through a function of the module."""
        if self.name in memo:
            return memo[self.name]
        memo[self.name] = []
        lines = []
        for node in self.nodes:
            if not isinstance(node, ast.Call):
                continue
            name = call_name(node.func)
            if name in CREATE_CALLS and not (name == "insert" and len(node.args) == 2):
                lines.append(node.lineno)
                continue
            helper = self.module.helper(node, self)
            if helper is not None and helper.create_lines(memo):
                lines.append(node.lineno)
        memo[self.name] = lines
        return lines

    def makes_scan(self, memo: dict | None = None) -> bool:
        """Whether this function (or a function of the module it calls) creates a Document Scan."""
        memo = {} if memo is None else memo
        if self.name in memo:
            return memo[self.name]
        memo[self.name] = self.makes_scan_here
        if not self.makes_scan_here:
            for node in self.nodes:
                if isinstance(node, ast.Call):
                    helper = self.module.helper(node, self)
                    if helper is not None and helper.makes_scan(memo):
                        memo[self.name] = True
                        break
        return memo[self.name]


def families_of(field: str, form: str, value, target: str, module_names_scan: bool, db_update: bool) -> set[str]:
    """The families a write of one field falls in."""
    near = target == "scan" or (target == "unknown" and module_names_scan)
    bypass = form in BYPASS or (form == "attribute" and db_update)
    if field in LINK:
        return {"link"}
    if field in BUNDLE:
        return {"bundle"}
    if field == "intake_channel":
        return {"channel"}
    if field == "expense_claim":
        return {"channel"} if near else set()
    families = set()
    if field == "status":
        if value == "Processed" or (isinstance(value, Unknown) and near):
            families.add("processed")
        if bypass and near:
            families.add("states")
    elif field == "ocr_status" and bypass:
        families.add("states")
    return families


class Writes:
    """Every write of the watched fields in one function of a Python file."""

    def __init__(self, module: Module, scope: Scope):
        self.module = module
        self.scope = scope
        self.raw: list[tuple] = []  # (line, field, form, value, target, clear)
        self.patch_writes: list[tuple] = []  # (line, form, target): a patch's write on a scan, any field
        self.consumed: set[int] = set()
        for node in scope.nodes:
            if isinstance(node, ast.Expr) and text_of(node.value) is not None:
                self.consumed.add(id(node.value))  # a docstring, or a text standing alone
            elif isinstance(node, ast.JoinedStr):
                self.consumed |= {id(part) for part in node.values}
            elif isinstance(node, ast.BinOp):
                self.consumed |= {id(node.left), id(node.right)}
        for node in scope.nodes:
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                self.assignment(node)
            elif isinstance(node, ast.Call):
                self.call(node)
            elif isinstance(node, ast.Dict) and id(node) not in self.consumed:
                clear, fields, doctype = literal_dict(node)
                if doctype == DOCTYPE:
                    scope.makes_scan_here = True
                    self.write(node.lineno, fields if clear else EVERY, "document", "scan")
            if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)) and id(node) not in self.consumed:
                self.sql(node)

    def write(self, line: int, fields, form: str, target: str, clear: bool = True) -> None:
        if target == "other":
            return
        if fields == EVERY:
            for field in FIELDS:
                self.raw.append((line, field, form, UNKNOWN, target, False))
            return
        for field, value in fields.items():
            if field in FIELDS:
                self.raw.append((line, field, form, value_of(value), target, clear))

    def written(self, node: ast.Call, fields_node, value_node, form: str, target: str) -> None:
        """A write that names its fields by a text, a dictionary, or a name built from one in the function."""
        if target == "other":
            return
        field = text_of(fields_node) or self.scope.constant(fields_node)
        if field is not None:
            self.write(node.lineno, {field: value_node}, form, target)
            return
        if isinstance(fields_node, ast.Dict):
            self.consumed.add(id(fields_node))
        clear, fields, _doctype = self.scope.fields_of(fields_node)
        if clear:
            self.write(node.lineno, fields, form, target)
        elif target == "scan" or self.module.names_scan:
            self.write(node.lineno, EVERY, form, target)

    def on_patch(self, node: ast.AST, form: str, target: str) -> None:
        """A write in a patch that names Document Scan: every write counts, whatever its doctype."""
        if self.module.patch and self.module.names_scan:
            self.patch_writes.append((node.lineno, form, target))

    def assignment(self, node: ast.AST) -> None:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            elements = list(ast.walk(target)) if isinstance(target, (ast.Tuple, ast.List)) else [target]
            for element in elements:
                if isinstance(element, ast.Attribute) and element.attr in FIELDS:
                    single = element is target and not isinstance(node, ast.AugAssign)
                    value = node.value if single else UNKNOWN
                    self.write(element.lineno, {element.attr: value}, "attribute", self.scope.target(element.value))

    def call(self, node: ast.Call) -> None:
        scope, func, args = self.scope, node.func, node.args
        name = call_name(func)
        keywords = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}
        if name in READS:
            for argument in [*args, *keywords.values()]:
                if isinstance(argument, ast.Dict):
                    self.consumed.add(id(argument))
            if name == "delete" and args and isinstance(func, ast.Attribute) and call_name(func.value) == "db":
                self.on_patch(node, "delete", doctype_of(scope.doctype_named(args[0])))
        elif name == "setattr" and len(args) >= 3 and text_of(args[1]) in FIELDS:
            self.write(node.lineno, {text_of(args[1]): args[2]}, "attribute", scope.target(args[0]))
        elif name == "db_set" and isinstance(func, ast.Attribute):
            target = scope.target(func.value)
            first = args[0] if args else keywords.get("fieldname")
            value = args[1] if len(args) > 1 else keywords.get("value", keywords.get("val", ast.Constant(None)))
            self.written(node, first, value, "db_set", target)
            self.on_patch(node, "db_set", target)
        elif name == "set_value" and (len(args) >= 3 or "doctype" in keywords):
            doctype = scope.doctype_named(args[0] if args else keywords.get("doctype"))
            if doctype is not None and doctype != DOCTYPE:
                self.on_patch(node, "set_value", "other")
                return
            target = doctype_of(doctype)
            first = args[2] if len(args) > 2 else keywords.get("fieldname")
            value = args[3] if len(args) > 3 else keywords.get("value", ast.Constant(None))
            self.written(node, first, value, "set_value", target)
            self.on_patch(node, "set_value", target)
        elif name == "set_value" and len(args) == 2 and text_of(args[0]) in FIELDS and isinstance(func, ast.Attribute):
            self.write(node.lineno, {text_of(args[0]): args[1]}, "attribute", scope.target(func.value))
        elif name in ("get_doc", "new_doc"):
            self.document(node, name, keywords)
        elif name == "set" and isinstance(func, ast.Attribute):
            table = self.query_table(func.value)
            if table is not False:
                if table not in (None, "?") and table != DOCTYPE:
                    self.on_patch(node, "query", "other")
                    return
                target = doctype_of(table)
                first = args[0] if args else None
                field = first.attr if isinstance(first, ast.Attribute) else text_of(first)
                if field is not None:
                    self.write(node.lineno, {field: args[1] if len(args) > 1 else UNKNOWN}, "query", target)
                elif target == "scan" or self.module.names_scan:
                    self.write(node.lineno, EVERY, "query", target)
                self.on_patch(node, "query", target)
            elif args and text_of(args[0]) in FIELDS:
                value = args[1] if len(args) > 1 else UNKNOWN
                self.write(node.lineno, {text_of(args[0]): value}, "attribute", scope.target(func.value))
        elif name == "update" and isinstance(func, ast.Attribute) and args and isinstance(args[0], ast.Dict):
            self.consumed.add(id(args[0]))
            _clear, fields, _doctype = literal_dict(args[0])
            self.write(node.lineno, fields, "attribute", scope.target(func.value))
        elif name in ("bulk_insert", "bulk_update"):
            doctype = scope.doctype_named(args[0] if args else keywords.get("doctype"))
            if doctype is not None and doctype != DOCTYPE:
                self.on_patch(node, "bulk", "other")
                return
            target = doctype_of(doctype)
            listed = keywords.get("fields") or (args[1] if name == "bulk_insert" and len(args) > 1 else None)
            if isinstance(listed, (ast.List, ast.Tuple)) and all(text_of(e) is not None for e in listed.elts):
                self.write(node.lineno, {text_of(e): UNKNOWN for e in listed.elts}, "bulk", target)
            elif target == "scan" or self.module.names_scan:
                self.write(node.lineno, EVERY, "bulk", target)
            self.on_patch(node, "bulk", target)
        elif name in ("delete_doc", "rename_doc") and args:
            self.on_patch(node, name, doctype_of(scope.doctype_named(args[0])))
        elif name in ("db_update", "save", "insert", "submit") and isinstance(func, ast.Attribute):
            if not (name == "insert" and len(args) == 2):
                self.on_patch(node, name, scope.target(func.value))

    def document(self, node: ast.Call, name: str, keywords: dict) -> None:
        """The dictionary of a get_doc / new_doc: a new document's fields."""
        first = node.args[0] if node.args else None
        if text_of(first) is not None:
            if name == "new_doc" and text_of(first) == DOCTYPE:
                self.scope.makes_scan_here = True
            return
        if first is not None and not isinstance(first, ast.Constant):
            if isinstance(first, ast.Dict):
                self.consumed.add(id(first))
            clear, fields, doctype = self.scope.fields_of(first)
        elif keywords:
            fields = {key: value for key, value in keywords.items() if key != "doctype"}
            doctype = (text_of(keywords["doctype"]) or "?") if "doctype" in keywords else None
            clear = all(keyword.arg for keyword in node.keywords)
        else:
            return
        if doctype not in (None, "?") and doctype != DOCTYPE:
            return
        if doctype == DOCTYPE:
            self.scope.makes_scan_here = True
        if clear:
            self.write(node.lineno, fields, "document", doctype_of(doctype))
        elif doctype == DOCTYPE:
            self.write(node.lineno, EVERY, "document", "scan")

    def query_table(self, node: ast.AST):
        """The doctype of a query-builder `update(<table>)` a `.set(…)` is chained to; False when there is none."""
        while isinstance(node, ast.Call):
            func = node.func
            if not isinstance(func, ast.Attribute):
                return False
            if func.attr == "update" and (
                (isinstance(func.value, ast.Attribute) and func.value.attr == "qb")
                or (isinstance(func.value, ast.Name) and func.value.id == "qb")
            ):
                table = node.args[0] if node.args else None
                if isinstance(table, ast.Call) and call_name(table.func) in ("DocType", "Table") and table.args:
                    return text_of(table.args[0]) or "?"
                if isinstance(table, ast.Name):
                    return self.scope.tables.get(table.id, "?")
                return "?"
            node = func.value
        return False

    def sql(self, node: ast.AST) -> None:
        """A SQL text that writes a Document Scan's fields; in a patch that names Document Scan, any writing SQL."""
        if self.module.patch and self.module.names_scan:
            shape = SQL_LOCK.sub(" ", string_text(node, loose=True) or "")
            if SQL_TABLE.search(shape) and SQL_PATCH_WRITE.search(shape):
                self.on_patch(node, "sql", "scan")
            elif SQL_PATCH_STATEMENT.search(shape):
                self.on_patch(node, "sql", "other" if SQL_OTHER_TABLE.search(shape) else "unknown")
        text = string_text(node)
        if not text or not SQL_TABLE.search(text):
            return
        if isinstance(node, ast.BinOp):
            self.consumed |= {id(child) for child in ast.walk(node)}
        statement = SQL_LOCK.sub(" ", text)
        if not SQL_WRITE.search(statement):
            return
        target = "scan" if SQL_ON_SCAN.search(statement) else "unknown"
        fields = {}
        for field in FIELDS:
            if re.search(rf"\b{field}\b", statement):
                given = re.search(rf"\b{field}\s*=\s*['\"]([^'\"]*)['\"]", statement)
                fields[field] = ast.Constant(given.group(1)) if given else UNKNOWN
        if fields:
            self.write(node.lineno, fields, "sql", target)
        elif SQL_PLACEHOLDER.search(statement) and target == "scan":
            self.write(node.lineno, EVERY, "sql", target)


def python_writes(module: Module) -> list[dict]:
    """Every write of a Python file, one entry per field and family; a patch's writes fall in the family `patch`."""
    found: list[dict] = []
    for scope in module.scopes.values():
        writes = Writes(module, scope)
        for line, field, form, value, target, clear in writes.raw:
            for family in families_of(field, form, value, target, module.names_scan, scope.calls_db_update):
                shown_field = field if clear else EVERY
                found.append(entry(module.relative, scope.name, family, line, shown_field, form, value, target, clear))
        for line, form, target in writes.patch_writes:
            found.append(entry(module.relative, scope.name, "patch", line, ANY, form, UNKNOWN, target, False))
    if module.names_scan:
        memo: dict = {}
        for qualname, (node, cls) in module.functions.items():
            scope = module.scopes[qualname]
            receives = any("scan" in name.lower() for name in scope.params)
            receives = receives or bool(cls and cls.split(".")[-1] == "DocumentScan")
            if whitelisted(node) and receives:
                lines = scope.create_lines(memo)
                if lines:
                    found.append(
                        entry(module.relative, qualname, "creates", min(lines), "", "creator", UNKNOWN, "unknown", True)
                    )
    if module.patch:
        for item in found:
            if item["family"] != "bundle":
                item["family"] = "patch"
    return found


def entry(path, function, family, line, field, form, value, target, clear) -> dict:
    return {
        "path": path,
        "function": function,
        "family": family,
        "line": line,
        "field": field,
        "form": form,
        "value": value,
        "target": target,
        "clear": clear,
    }


# --------------------------------------------------------------------------------------------------- JavaScript


def js_code(source: str) -> str:
    """The source with its comments blanked (lines kept), its strings untouched."""
    return JS_COMMENT_OR_STRING.sub(
        lambda found: re.sub(r"[^\n]", " ", found.group("comment")) if found.group("comment") else found.group(0),
        source,
    )


def js_flat(code: str) -> str:
    """The code with the inside of its strings blanked: braces and parentheses that count are the code's."""
    return re.sub(
        JS_STRING,
        lambda found: found.group(0)[0] + re.sub(r"[^\n]", " ", found.group(0)[1:-1]) + found.group(0)[-1],
        code,
    )


def closing(flat: str, start: int, opening: str, closing_char: str, limit: int = 20000) -> int:
    depth = 0
    for index in range(start, min(len(flat), start + limit)):
        char = flat[index]
        if char == opening:
            depth += 1
        elif char == closing_char:
            depth -= 1
            if depth == 0:
                return index
    return min(len(flat), start + limit) - 1


def unquote(token: str) -> str:
    return token[1:-1].replace("\\'", "'").replace('\\"', '"')


class JsScope:
    """A named JavaScript function (or the whole file): its text and where it reads the refusal."""

    def __init__(self, name: str):
        self.name = name
        self.text = ""
        self.markers: list[int] = []
        self.makes = False

    def refusal_lines(self, patch: bool) -> list[int]:
        return self.markers

    def makes_scan(self) -> bool:
        return self.makes


def js_writes(relative: str, source: str) -> tuple[list[dict], dict[str, JsScope]]:
    code = js_code(source)
    flat = js_flat(code)
    starts = [0] + [match.end() for match in re.finditer(r"\n", code)]

    def line_of(position: int) -> int:
        return bisect.bisect_right(starts, position)

    ranges = []
    for match in JS_HEADER.finditer(flat):
        name = next(group for group in match.group("a", "b", "c", "d") if group)
        if name not in JS_KEYWORDS:
            opening = match.end() - 1
            ranges.append((opening, closing(flat, opening, "{", "}", limit=len(flat)), name))

    def function_at(position: int) -> str:
        inside = [item for item in ranges if item[0] <= position <= item[1]]
        return max(inside)[2] if inside else FILE

    scopes: dict[str, JsScope] = {}
    for opening, end, name in ranges:
        scope = scopes.setdefault(name, JsScope(name))
        scope.text += code[opening : end + 1] + "\n"
    scopes[FILE] = JsScope(FILE)
    scopes[FILE].text = code
    for name, scope in scopes.items():
        scope.makes = DOCTYPE in scope.text and bool(re.search(r"\b(?:insert|new_doc)\b", scope.text))
    for match in JS_MARKERS.finditer(code):
        scopes[function_at(match.start())].markers.append(line_of(match.start()))

    module_names_scan = names_scan(source, relative)
    found: list[dict] = []

    def write(position: int, fields, form: str, target: str) -> None:
        function, line = function_at(position), line_of(position)
        if fields == EVERY:
            fields, clear = {field: UNKNOWN for field in FIELDS}, False
        else:
            clear = True
        for field, value in fields.items():
            for family in families_of(field, form, value, target, module_names_scan, False):
                found.append(
                    entry(relative, function, family, line, field if clear else EVERY, form, value, target, clear)
                )

    def value_after(text: str, field: str):
        given = re.search(r"""["'`]?\b""" + field + r"""\b["'`]?\s*[:,]\s*(""" + JS_STRING + ")", text)
        return unquote(given.group(1)) if given else UNKNOWN

    for match in re.finditer(r"\bset_value\b", code):
        in_string = flat[match.start()] == " "
        paren = re.match(r"\s*\(", flat[match.end() :])
        if in_string:
            args = code[match.end() : match.end() + 800]
        elif paren:
            opening = match.end() + paren.end() - 1
            end = closing(flat, opening, "(", ")")
            if re.match(r"\s*\{", flat[end + 1 :]):
                continue  # a method named set_value, not a call
            args = code[opening + 1 : end]
        else:
            continue
        if DOCTYPE in args:
            named = [
                field
                for field in FIELDS
                if re.search(r"""["'`]""" + field + r"""["'`]|\b""" + field + r"""\s*:""", args)
            ]
            if named:
                write(match.start(), {field: value_after(args, field) for field in named}, "js-set_value", "scan")
            else:
                write(match.start(), EVERY, "js-set_value", "scan")
            continue
        if in_string:
            continue
        first = re.match(r"\s*(" + JS_STRING + r")\s*(?:,\s*(" + JS_STRING + r"))?", args)
        if first and unquote(first.group(1)) in FIELDS:
            value = unquote(first.group(2)) if first.group(2) else UNKNOWN
            write(match.start(), {unquote(first.group(1)): value}, "js-form", "unknown")
        elif re.match(r"\s*\{", args):
            keys = re.findall(r"""["']?\b(""" + "|".join(FIELDS) + r""")\b["']?\s*:""", args)
            if keys:
                write(match.start(), {key: value_after(args, key) for key in keys}, "js-form", "unknown")
    for match in JS_FIELD_ASSIGN.finditer(code):
        if flat[match.start()] != ".":
            continue  # inside a string
        field, value = match.group("field"), match.group("value").strip()
        quoted = re.fullmatch(JS_STRING, value)
        value = unquote(value) if quoted else UNKNOWN
        if field == "status" and value != "Processed":
            continue
        write(match.start(), {field: value}, "js-form", "unknown")
    return found, scopes


def js_functions(source: str) -> set[str]:
    flat = js_flat(js_code(source))
    names = {next(g for g in match.group("a", "b", "c", "d") if g) for match in JS_HEADER.finditer(flat)}
    return (names - JS_KEYWORDS) | {FILE}


# ------------------------------------------------------------------------------------------------- the repository


class Survey:
    """Every writer of a repository, grouped by file, function and family, with what the verdicts need."""

    def __init__(self, root: Path):
        self.root = root
        self.found: list[dict] = []
        self.scopes: dict[tuple[str, str], object] = {}
        self.registry: dict[str, tuple[str, str]] = {}  # patch module -> (patches.txt, its line)
        for relative in sources(root):
            path = relative.as_posix()
            source = read(root / relative)
            if relative.name == "patches.txt":
                for module, line in registered(source):
                    self.registry.setdefault(module, (path, line))
                continue
            if not any(token in source for token in TOKENS) and "document_scan" not in path:
                continue
            if relative.suffix == ".py":
                try:
                    tree = ast.parse(source)
                except (SyntaxError, ValueError):
                    continue
                module = Module(path, source, tree)
                found = python_writes(module)
                scopes = module.scopes
            else:
                found, scopes = js_writes(path, source)
            if found:
                self.found += found
                for name, scope in scopes.items():
                    self.scopes[(path, name)] = scope
        self.groups: dict[tuple[str, str, str], dict] = {}
        for item in sorted(self.found, key=lambda item: (item["path"], item["line"])):
            group = self.groups.setdefault(
                (item["path"], item["function"], item["family"]),
                {
                    "path": item["path"],
                    "function": item["function"],
                    "family": item["family"],
                    "line": item["line"],
                    "lines": [],
                    "fields": [],
                    "forms": [],
                    "entries": [],
                },
            )
            group["entries"].append(item)
            for key, value in (("lines", item["line"]), ("fields", item["field"]), ("forms", item["form"])):
                if value not in group[key] and value != "":
                    group[key].append(value)
            group["line"] = min(group["line"], item["line"])


def registered(source: str):
    """(module, line) of every patch a patches.txt registers."""
    for raw in source.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "[", "execute:", "finally:")):
            continue
        yield line.split()[0], line


def module_of(path: str) -> str:
    return Path(path).with_suffix("").as_posix().replace("/", ".")


def functions_in(root: Path, path: str) -> set[str]:
    source = read(root / path)
    if path.endswith(".js"):
        return js_functions(source)
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    return {MODULE} | set(Module(path, source, tree).functions)


# ---------------------------------------------------------------------------------------------------- git history


def git(root: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def has_history(root: Path) -> bool:
    """Whether the repository's whole history can be read here (not a shallow clone, root at its top)."""
    top = git(root, "rev-parse", "--show-toplevel")
    shallow = git(root, "rev-parse", "--is-shallow-repository")
    if top is None or shallow is None or shallow.strip() != "false":
        return False
    return Path(top.strip()).resolve() == root.resolve()


def registration_day(root: Path, patches_txt: str, module: str) -> str | None:
    """The day (YYYY-MM-DD, author's date) a patch's line entered patches.txt, from git log."""
    pattern = r"^[[:space:]]*" + re.escape(module) + r"([[:space:]#].*)?$"
    out = git(root, "log", "--reverse", "--format=%as", f"-G{pattern}", "--", patches_txt)
    days = (out or "").split()
    return days[0] if days else None


def frozen_list(root: Path) -> tuple[str, str, set[tuple[str, str]]] | None:
    """(commit, day, {(file, function)}) of the applied patches as the first commit that froze them declared them."""
    out = git(root, "log", "--reverse", "--format=%H", f'-G"{FROZEN}"', "--", CONFIG)
    for commit in (out or "").split():
        text = git(root, "show", f"{commit}:{CONFIG}")
        try:
            config = json.loads(text or "")
        except ValueError:
            continue
        if isinstance(config, dict) and config.get(FROZEN):
            applied = {
                (str(item.get("file")), str(item.get("function")))
                for item in config.get("writers") or []
                if isinstance(item, dict) and item.get("verdict") == "applied-patch"
            }
            return commit, str(config.get(FROZEN)), applied
    return None


# ---------------------------------------------------------------------------------------------------- the verdicts


def declarations(config: dict) -> tuple[dict[tuple[str, str, str], dict], list[str]]:
    """The declarations by (file, function, family), and what is wrong in their writing."""
    problems = []
    declared: dict[tuple[str, str, str], dict] = {}
    writers = config.get("writers")
    if not isinstance(writers, list):
        return declared, [f"{CONFIG}: `writers` is a list (empty when the repository writes no scan)"]
    frozen = config.get(FROZEN)
    if frozen is not None and not DAY.fullmatch(str(frozen)):
        problems.append(f"{CONFIG}: `{FROZEN}` is the day the list of applied patches was frozen (YYYY-MM-DD)")
    for index, item in enumerate(writers, 1):
        if not isinstance(item, dict):
            problems.append(f"{CONFIG}: writer {index} is not an object")
            continue
        file, function = str(item.get("file") or ""), str(item.get("function") or "")
        if not file or not function:
            problems.append(f"{CONFIG}: writer {index} names no `file` or no `function`")
            continue
        where = f"{CONFIG}: {file} {function}"
        families = item.get("family")
        families = [families] if isinstance(families, str) else families
        if not isinstance(families, list) or not families:
            problems.append(f"{where}: `family` is one of {', '.join(FAMILIES)}, or a list of them")
            continue
        if len(str(item.get("why") or "").strip()) < MIN_REASON:
            problems.append(f"{where}: `why` says in at least {MIN_REASON} characters why this writer is safe")
        for family in families:
            if family not in VERDICTS:
                problems.append(f"{where}: unknown family « {family} » (one of {', '.join(FAMILIES)})")
                continue
            key = (file, function, family)
            if key in declared:
                problems.append(f"{where} [{family}]: declared twice")
                continue
            declared[key] = item
            if item.get("verdict") not in VERDICTS[family]:
                problems.append(
                    f"{where} [{family}]: the verdict « {item.get('verdict') or ''} » is not one of this family's: "
                    f"{', '.join(VERDICTS[family])}"
                )
    return declared, problems


def verify(group: dict, declaration: dict, scope) -> str:
    """What is wrong with the verdict of a declared writer, or ''."""
    verdict, family, entries = declaration.get("verdict"), group["family"], group["entries"]
    first, path, function = group["line"], group["path"], group["function"]
    text = getattr(scope, "text", "") or ""
    forms = {item["form"] for item in entries}
    if verdict not in VERDICTS[family]:
        return ""  # said with the declaration
    if verdict == "refuses":
        lines = scope.refusal_lines(family == "patch") if scope is not None else []
        if any(line < first for line in lines):
            return ""
        if family == "patch":
            return (
                f"declared `refuses` but no exit on is_split_origin(…) comes before its first write (line {first}): "
                "a patch exits for every scan it touches (`if is_split_origin(doc): continue`) before writing"
            )
        if lines:
            return f"declared `refuses` but its refusal (line {min(lines)}) comes after its first write (line {first})"
        return (
            f"declared `refuses` but neither calls refuse_split_origin(…) nor exits on is_split_origin(…) before "
            f"its first write (line {first})"
        )
    if verdict == "not-a-scan":
        on_scan = [item["line"] for item in entries if item["target"] == "scan"]
        return f"declared `not-a-scan` but writes a Document Scan (line {min(on_scan)})" if on_scan else ""
    if verdict == "new-scan":
        made = scope is not None and scope.makes_scan()
        return "" if made else "declared `new-scan` but the function creates no Document Scan"
    if verdict == "not-these-fields":
        named = sorted({item["field"] for item in entries if item["clear"]})
        return f"declared `not-these-fields` but names its fields in clear: {', '.join(named)}" if named else ""
    if verdict == "cleared":
        bad = [item["line"] for item in entries if item["value"] not in (None, "")]
        return f"declared `cleared` but writes a value (line {min(bad)})" if bad else ""
    if verdict == "not-accepted":
        bad = [item for item in entries if item["field"] == "intake_channel" and item["value"] in ACCEPTED_CHANNELS]
        if bad:
            value, line = bad[0]["value"], bad[0]["line"]
            return f"declared `not-accepted` but writes « {value} », a channel the gate accepts (line {line})"
        return ""
    if verdict == "split-accepted":
        if not str(declaration.get("test") or "").strip():
            return "declared `split-accepted` but names no `test`: a channel the gate splits comes with its test"
        bad = [
            item
            for item in entries
            if item["field"] == "intake_channel"
            and isinstance(item["value"], str)
            and item["value"] not in ACCEPTED_CHANNELS
        ]
        if bad:
            value, line = bad[0]["value"], bad[0]["line"]
            return f"declared `split-accepted` but writes « {value} », a channel the gate never accepts (line {line})"
        return ""
    if verdict == "inherited":
        return "" if "bundle_split" in text else "declared `inherited` but the function does not name `bundle_split`"
    if verdict in PATHS:
        base, short = Path(path).name, function.split(".")[-1]
        checks = {
            "bounds-job": base == "ocr_bundle.py" and "bundle_split" in text,
            "gate-skipped": base == "ocr_bundle.py"
            and forms == {"db_set"}
            and bool(re.search(r"""['"]skipped['"]""", text)),
            "undo": base == "ocr_bundle.py" and "bundle_undo" in text,
            "child-trace": base == "document_scan.py"
            and short == "bundle_child_trace"
            and forms == {"db_set"}
            and "flags.bundle_child_trace" in text,
        }
        if not checks[verdict]:
            return (
                f"writes the bundle fields outside the four paths (§ 5.4): `{verdict}` is "
                + {
                    "bounds-job": "a function of ocr_bundle.py that names `bundle_split`",
                    "gate-skipped": 'a function of ocr_bundle.py that writes by db_set only and names "skipped"',
                    "undo": "a function of ocr_bundle.py that names `bundle_undo`",
                    "child-trace": "bundle_child_trace in document_scan.py, by db_set only, naming "
                    "flags.bundle_child_trace",
                }[verdict]
            )
    return ""


def verify_patches(root: Path, declared: dict, config: dict, registry: dict, history: bool) -> list[str]:
    """The applied patches: registered, dated, and in the list frozen at its first commit."""
    applied = {
        key: item for key, item in declared.items() if key[2] == "patch" and item.get("verdict") == "applied-patch"
    }
    if not applied:
        return []
    refused = []
    frozen_on = str(config.get(FROZEN) or "")
    if not DAY.fullmatch(frozen_on):
        refused.append(f"{CONFIG}: an `applied-patch` needs `{FROZEN}`, the day the list of applied patches was frozen")
        frozen_on = ""
    for (file, function, _family), item in sorted(applied.items()):
        where = f"{CONFIG}: {file} {function} [patch]"
        day = str(item.get("registered_on") or "")
        if not DAY.fullmatch(day):
            refused.append(f"{where}: `registered_on` is the day its line entered patches.txt (YYYY-MM-DD)")
            continue
        if frozen_on and day > frozen_on:
            refused.append(
                f"{where}: registered on {day}, after the list of applied patches was frozen ({frozen_on}): a new "
                "patch is no applied patch, it exits on is_split_origin before writing (verdict `refuses`)"
            )
        found = registry.get(module_of(file))
        if found is None:
            refused.append(f"{where}: registered in no patches.txt: it is no applied patch")
        elif history:
            real = registration_day(root, found[0], module_of(file))
            if real and real != day:
                refused.append(f"{where}: its line entered {found[0]} on {real}, not on {day}")
    if history:
        frozen = frozen_list(root)
        if frozen:
            commit, day0, keys0 = frozen
            if frozen_on and frozen_on != day0:
                refused.append(f"{CONFIG}: `{FROZEN}` moved from {day0} (commit {commit[:9]}) to {frozen_on}")
            for file, function, _family in sorted(applied):
                if (file, function) not in keys0:
                    refused.append(
                        f"{CONFIG}: {file} {function} [patch]: `applied-patch` added after the list was frozen "
                        f"(commit {commit[:9]}): the list may lose lines, never gain one"
                    )
    return refused


def judge(survey: Survey, config: dict, history: bool | None = None) -> list[str]:
    declared, refused = declarations(config)
    for key, group in survey.groups.items():
        where = f"{group['path']}:{group['line']}: {group['function']} [{group['family']}]"
        declaration = declared.get(key)
        if declaration is None:
            if group["family"] == "creates":
                what = f"receives a scan and creates a document (line {group['line']})"
            else:
                fields = ", ".join(
                    field if field not in (EVERY, ANY) else "every field (not in clear)" for field in group["fields"]
                )
                what = f"writes {fields} ({', '.join(group['forms'])})"
            refused.append(
                f"{where}: {what}, not declared in {CONFIG}. Declare it with its verdict and reason in this commit "
                "(--declare prints the declaration to complete)"
            )
            continue
        problem = verify(group, declaration, survey.scopes.get((group["path"], group["function"])))
        if problem:
            refused.append(f"{where}: {problem}")
    for key in declared:
        if key in survey.groups:
            continue
        file, function, family = key
        if not (survey.root / file).is_file():
            refused.append(f"{CONFIG}: {file} {function} [{family}] is declared but this file no longer exists")
        elif function not in functions_in(survey.root, file):
            refused.append(f"{CONFIG}: {file} {function} [{family}] is declared but this function no longer exists")
        else:
            refused.append(
                f"{CONFIG}: {file} {function} [{family}] is declared but the function no longer writes in this family"
            )
    if history is None:
        history = any(key[2] == "patch" for key in declared) and has_history(survey.root)
    refused += verify_patches(survey.root, declared, config, survey.registry, history)
    return refused


# ----------------------------------------------------------------------------------------------------------- main


def inventory(survey: Survey, declared: dict, history: bool) -> list[dict]:
    listed = []
    for key, group in sorted(survey.groups.items(), key=lambda item: (item[1]["path"], item[1]["line"])):
        declaration = declared.get(key) or {}
        item = {
            "path": group["path"],
            "function": group["function"],
            "family": group["family"],
            "line": group["line"],
            "lines": sorted(group["lines"]),
            "fields": group["fields"],
            "forms": group["forms"],
            "on_scan": any(entry["target"] == "scan" for entry in group["entries"]),
            "values": sorted(
                {shown(entry["value"]) for entry in group["entries"] if entry["field"] in ("status", "intake_channel")}
            ),
            "verdict": declaration.get("verdict") or "",
        }
        if group["family"] == "patch" or is_patch(group["path"]):
            found = survey.registry.get(module_of(group["path"]))
            item["registered_in"] = found[0] if found else ""
            item["registered_on"] = (
                registration_day(survey.root, found[0], module_of(group["path"])) if found and history else ""
            )
        listed.append(item)
    return listed


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("files", nargs="*", help="pre-commit: judge only when one of these may hold a writer")
    parser.add_argument("--root", default=".", help="the repository (default: the current directory)")
    parser.add_argument("--inventory", action="store_true", help="list every writer, refuse nothing")
    parser.add_argument("--json", action="store_true", help="with --inventory: one JSON document")
    parser.add_argument("--declare", action="store_true", help="print the declarations still to write")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    config: dict = {}
    if (root / CONFIG).is_file():
        try:
            config = json.loads((root / CONFIG).read_text(encoding="utf-8"))
        except ValueError as error:
            print(f"{CONFIG} is not valid JSON: {error}")
            return 1
        if not isinstance(config, dict):
            print(f"{CONFIG} is an object with `writers`")
            return 1
    elif not (args.inventory or args.declare):
        print(f"no {CONFIG} in this repository: nothing is watched")
        return 0
    if args.files and not any(
        Path(name).suffix in (".py", ".js") or Path(name).name in (CONFIG, "patches.txt") for name in args.files
    ):
        return 0
    survey = Survey(root)
    declared = declarations(config)[0] if config else {}
    if args.declare:
        todo = []
        for key, group in survey.groups.items():
            if key in declared:
                continue
            item = {
                "file": group["path"],
                "function": group["function"],
                "family": group["family"],
                "verdict": "",
                "why": "",
            }
            if group["family"] == "patch":
                item["registered_on"] = ""
            todo.append(item)
        print(json.dumps(todo, indent=2, ensure_ascii=False))
        return 0
    if args.inventory:
        history = has_history(root)
        listed = inventory(survey, declared, history)
        if args.json:
            print(json.dumps({"history": history, "writers": listed}, indent=1, ensure_ascii=False))
            return 0
        for item in listed:
            values = f" values {', '.join(item['values'])}" if item["values"] else ""
            registered_text = ""
            if "registered_in" in item:
                registered_text = (
                    f" | registered in {item['registered_in']} on {item['registered_on'] or '(history not here)'}"
                    if item["registered_in"]
                    else " | registered in no patches.txt"
                )
            print(
                f"{item['path']}:{item['line']} {item['function']} [{item['family']}] {', '.join(item['fields'])} "
                f"({', '.join(item['forms'])}){values} -> {item['verdict'] or 'NOT DECLARED'}{registered_text}"
            )
        counts = {family: sum(item["family"] == family for item in listed) for family in FAMILIES}
        print(
            f"{len(listed)} writer(s): "
            + ", ".join(f"{count} {family}" for family, count in counts.items() if count)
            + f"; {sum(not item['verdict'] for item in listed)} not declared"
        )
        return 0
    refused = judge(survey, config)
    for line in refused:
        print(line)
    if refused:
        print(f"\n{len(refused)} refusal(s). The rule and the way to declare a writer: the docstring of this check.")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
