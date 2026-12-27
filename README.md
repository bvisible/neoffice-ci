# neoffice-ci

The reusable GitHub Actions workflow every Neoffice fleet app calls for its CI.
It lives in a **public** repository on purpose: GitHub only lets public callers
use reusable workflows hosted in public repositories, and the fleet mixes
private apps with public forks. **Nothing sensitive lives here** — the recipe
(bench init on the fleet's frappe fork, dependency apps, blocking build,
`bench run-tests`, report to the hub) carries no secret; each caller passes its
own via `secrets: inherit`.

## Usage (in an app repository, `.github/workflows/tests.yml`)

```yaml
jobs:
  ci:
    uses: bvisible/neoffice-ci/.github/workflows/frappe-app-ci.yml@main
    with:
      app: my_app                       # python package name
      install_apps: "erpnext,payments"  # dependency apps, bvisible forks
    secrets: inherit                    # CI_REPORT_SECRET, FLEET_READ_TOKEN
```

Inputs: `app`, `install_apps`, `python-version`, `test_args` (`--debug-records[:Doctype]`
walks `make_test_records` with a spy), `pytest_paths` (informative pytest pass for
module-level suites), `upstream_preview` (bench on upstream `frappe/frappe` +
`frappe/erpnext` instead of the forks — measures the cost of the pending fork upgrade).

Secrets expected from the caller: `CI_REPORT_SECRET` (report to the hub, which opens /
closes the repo's `[CI]` issue in the fleet tracker) and `FLEET_READ_TOKEN` (read access
to the private bvisible dependency repositories).

The workflow refuses a new test that creates or submits a business document as Administrator
(`scripts/check_test_roles.py`, the tool to act as a real role being `frappe/tests/roles.py` of the fork). The same
check runs at commit time from `.pre-commit-config.yaml`:

```yaml
  - repo: https://github.com/bvisible/neoffice-ci
    rev: main
    hooks:
      - id: check-test-roles
```

The workflow also refuses a new or changed `@frappe.whitelist` method that holds no permission check, a new
`allow_guest=True` that does not say why, and a parameter with no annotation that reaches a query as a filter
(`scripts/check_whitelist_permissions.py`; its docstring gives the rule and how to write a reason). The stock blocks
nobody until someone touches it. At commit time, in `.pre-commit-config.yaml`:

```yaml
      - id: check-whitelist-permissions
```

The workflow also refuses a new or touched window of the desk that leaves its model (design system §6.18, drawn by
our fork of Frappe): a `frappe.ui.Dialog` of more than four fields with no `size`, an action labelled « OK »,
« Valider » or « Submit » where it should be named by its verb, a veil or a Bootstrap modal made by hand, a width set
outside `size` (`scripts/check_dialogs.py`; its docstring gives the rules and how to write a reason). The stock blocks
nobody until someone touches it, and `--inventory --json` lists it. At commit time, in `.pre-commit-config.yaml`:

```yaml
      - id: check-dialogs
```

The workflow also refuses a new microphone made by hand (design system §6.21, 30.11.2026): a microphone opened
(`getUserMedia` with audio, `MediaRecorder`, the browser's speech recognition, a call to the transcription) or drawn
(Lucide's `mic`, an emoji) outside the one microphone, the theme's `frappe.neo_dictation` (`scripts/check_mics.py`;
its docstring gives the rules and how to write the reason of a microphone that is no dictation). The stock blocks
nobody until someone touches it, and `--inventory` lists it. At commit time, in `.pre-commit-config.yaml`:

```yaml
      - id: check-mics
```

In a repository that holds a `.decision-paths.json` (the paths where its assistant decides, each with its reason), the
workflow refuses a list of everyday words that decides in the assistant's place: a tuple, a table, a pattern with
alternatives or a single word looked for in a text, in a watched file, that is not declared in that file with its
members, what it does and why it is there. A declaration is accepted (who, when) or inherited (the stock found the day
the repository opted in, which nobody accepted, with the issue that follows it); either way the list is frozen: a
declared list that gains a word is refused, it may lose words freely (`scripts/check_word_lists.py`; `--inventory`
lists the stock, `--declare` prints the declarations to write). The stock is judged too: an old list is the model the
next one is copied from. The key line a commit once had to hold on such a path is retired (15.12.2026): a change
ships switched on everywhere once its tests pass and a measure shows it does at least as well as before, with no site
key; `scripts/check_key_line.py` is a stub that always succeeds, so that an older gate does not block a push. A
repository without the file sees nothing change. At commit time, in `.pre-commit-config.yaml`:

```yaml
      - id: check-word-lists
```

In a repository that holds a `.scan-writers.json` (the writers of a `Document Scan`; `{"writers": []}` when it has
none), the workflow refuses a writer of a scan that is not declared there with its verdict and reason: a write of the
link (`linked_document`, `linked_doctype`), of `status = "Processed"`, of `status` or `ocr_status` beside `validate`,
of the channel (`intake_channel`, `expense_claim`) or of the bundle fields (`bundle_reading`, `bundle_of`,
`bundle_pages`, which four paths only write); a public function that receives a scan and creates a document; a patch
that writes scans. A writer declared `refuses` calls `refuse_split_origin` or exits on `is_split_origin` before it
writes, a new patch exits on `is_split_origin`, and the list of applied patches, frozen on the day
`applied_patches_frozen_on` names, may lose lines, never gain one (`scripts/check_scan_writers.py`; its docstring
gives the families, the verdicts and what is verified of each; `--inventory` lists every writer, declared or not,
`--declare` prints the declarations to write). A PDF that holds several documents becomes one scan per document
(neoffice-maintenance#3768), and nothing is ever made from the PDF itself. At commit time, in
`.pre-commit-config.yaml`:

```yaml
      - id: check-scan-writers
```

In a repository that holds a `.site-keys.json`, the workflow refuses a read of the site's configuration that is not
declared there (rule N4, 15.12.2026: no key switches a feature, what goes out is switched on for every client). Every
key the code reads (`frappe.conf.get("k")`, `frappe.conf["k"]`, `frappe.conf.k`, `"k" in frappe.conf`, the same on
`frappe.local.conf` and `frappe.get_site_config()`, on a name that holds them, and on a key held in a constant or a
table) is declared with its kind (secret, endpoint, identity, setting, offer, kill-switch, business-app, frappe or
feature) and its reason. A key is either accepted by an owner named in the file, or inherited: the stock the repository
had on the day it opted in, accepted by nobody; a `feature` key is never accepted, only inherited, with what removes it. A key
read with a name the check cannot see is a dynamic read: its function is declared too, and its callers' literal keys are
judged (`scripts/check_site_keys.py`; its docstring gives the file, `--inventory` lists every key, declared or not).
At commit time, in `.pre-commit-config.yaml`:

```yaml
      - id: check-site-keys
```

A push whose files, since the last green run of its branch, are all documentation or translation catalogues
(`*.md`, `docs/**`, `.claude/**`, `**/locale/*.po|pot`) does not run the heavy suite: a light job reads its
catalogues the way `bench compile-po-to-mo` does (`scripts/ci_light_change.py`, `scripts/check_po_reads.py`). Any
doubt — no green run known, a forced push, a re-run, a list the API may have cut — runs the suite, and a skipped push
reports nothing, so the next nightly still runs the whole suite on it.

The workflow also refuses a new or changed French translation that holds a plain space before « ? ! : ; » » or after « « »:
French sets a non-breaking space (U+00A0) there, or the browser cuts the line at the plain one and the sign starts the next
line alone (`scripts/french_spaces.py`; #3680). On a push or a pull request only the translations it adds or changes are
judged, against the catalogue as it was (old damage is a warning), and a fork of an upstream app is not judged. The nightly
translator (`scripts/translate_po.py`) typesets what it writes with the same rule, and its workflow runs the same check
before the commit. `french_spaces.py FILE.po` and `french_spaces.py --base SHA` run it by hand. The CI says it after the
push, when the commit is made; at commit time, in `.pre-commit-config.yaml`:

```yaml
  - repo: https://github.com/bvisible/neoffice-ci
    rev: <commit>
    hooks:
      - id: check-french-spaces
```

A red run's report names what failed: `scripts/ci_test_summary.py` reads the logs of the server suite, of the
blocking pytest pass and of `node --test`, and the hub posts on the repository's `[CI]` issue each suite's verdict
and its failing tests by name (never a traceback, an error message or a parameter). The end of the log is sent only
when no failing test is found, or when the script cannot run.

## The tests a change concerns, first (`concerned_only`)

The whole suite of a big app takes hours, and a branch pushed every ten minutes never gets a verdict from it. A workflow of
its own plays, on each push, only the test files that what changed concerns (`scripts/ci_concerned_tests.py` says how they are
chosen and what past red runs say of the choice; `scripts/ci_run_concerned.py` plays them in one process). The whole suite
keeps its workflow, without `push`: at night, by hand, and before a wave.

```yaml
name: Concerned tests
on:
  push:
    branches: [version-15]
permissions:
  contents: read
  actions: read          # reads the last verdict of this workflow: what changed since then is what is judged
concurrency:
  group: concerned-tests # one plays, one waits; a replaced run is covered by the next one
  cancel-in-progress: false
jobs:
  ci:
    uses: bvisible/neoffice-ci/.github/workflows/frappe-app-ci.yml@main
    with:
      app: my_app
      install_apps: erpnext
      concerned_only: true
      concerned_budget: 450   # tests that need a site, what the app plays in five to ten minutes
      lane: concerned
    secrets: inherit
```

Its green never stands for the suite's: it reports in its own lane, and the hub keeps no green commit of a lane.

The night of a repository whose suite no longer plays on a push is started by our CI machine, through `start-night.yml`: the
machine sends a `repository_dispatch`, and the repository starts its `tests.yml`, then its `tests-16.yml`, with its own token
(the caller to copy is in the head of the file). A repository without that caller keeps a `schedule:`.

## A targeted fix (`hotfix-overlay.yml`)

One fix, already on the deploy branch and tried, laid on the base an instance already runs, with no wave: the commits are
cherry-picked (`-x`) onto that base, the front end is rebuilt on it when they touch it (the base's own build is the witness that
the build is reproducible: it must give the files the base committed, fingerprints aside), the specs of the front end run, and
the result is published as a TAG `hotfix/<app>/<base7>-<n>`, never a branch. The caller, in the app's repository, is started by
hand with a base, some commits and an opaque identifier (`HF-0001`); it never takes a name of an instance, of a host or of a client,
and the inputs are validated (`scripts/hotfix_overlay.py`) and never written into a shell command.

```yaml
jobs:
  overlay:
    permissions:
      contents: write
    uses: bvisible/neoffice-ci/.github/workflows/hotfix-overlay.yml@<full hash of a neoffice-ci commit>
    with:
      ci_ref: <the same full hash>   # the script is run from it; never a branch
      app: my_app
      base: ${{ inputs.base }}
      commits: ${{ inputs.commits }}
      hotfix_id: ${{ inputs.hotfix_id }}
      front_sources: |      # the sources of the front end: the build runs only when the fix touches one
        frontend/src/
      artifact_paths: |     # everything the build writes and the repository commits
        my_app/public/frontend/
      install_command: cd frontend && yarn install --frozen-lockfile
      build_command: BUILD_TIME_VERSION="$BUILD_VERSION" yarn build   # BUILD_VERSION is set by the workflow
      specs_command: cd frontend && yarn vitest run
```

What the hub does with the tag (judging it against a white list, trying it on a copy of the client's instance, laying it under
maintenance with a way back) is in `bvisible/neoffice-devops`, `neoffice_devops/cloud/hotfix/`. The tag's message and a notice
of the run say which run made which commit (`hotfix-overlay HF-0001 tag=… sha=… run=…`), for the hub to read back. The hub believes a run only if the three files that ran (the caller, the workflow, the script) are versions it knows (`neoffice_devops/cloud/hotfix/trust.py`).
Two jobs: `build` holds a read token (it runs third-party code) and hands over a git bundle, `publish` holds the write token and pushes one annotated tag.
A ruleset of the app's repository keeps a `hotfix/*` tag from being moved.

Source of truth: this file. The fleet tooling (`bvisible/neoffice-devops`) documents the
chain; the tracker is `bvisible/neoffice-maintenance`.

## Licence

MIT, see [LICENSE](LICENSE).
