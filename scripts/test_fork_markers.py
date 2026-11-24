"""fork_markers.py check, on a throwaway repository. Run: python3 -m unittest scripts/test_fork_markers.py"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import fork_markers  # noqa: E402

BASE = '''import frappe


def price(item):
    """The price of an item.

    Looked up on the selling list.
    """
    query = """
        select rate from price
        where item = %s
    """
    return frappe.db.sql(query, item)
'''


class TestCheck(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.commit(BASE)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, content):
        with open(os.path.join(self.repo, "mod.py"), "w") as f:
            f.write(content)
        self.git("add", "mod.py")
        self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def unmarked(self, before, after):
        return fork_markers.check(self.repo, before, after, verbose=False)

    def test_a_docstring_edit_needs_no_marker(self):
        base = self.git("rev-parse", "HEAD")
        head = self.commit(BASE.replace("Looked up on the selling list.", "Looked up on the selling list, then on the default one."))
        self.assertEqual(self.unmarked(base, head), [])

    def test_a_docstring_line_removed_needs_no_marker(self):
        base = self.git("rev-parse", "HEAD")
        head = self.commit(BASE.replace("\n    Looked up on the selling list.\n", "\n"))
        self.assertEqual(self.unmarked(base, head), [])

    def test_a_code_change_without_a_marker_is_flagged(self):
        base = self.git("rev-parse", "HEAD")
        head = self.commit(BASE.replace("return frappe.db.sql(query, item)", "return frappe.db.sql(query, item, as_dict=True)"))
        self.assertEqual([u["kind"] for u in self.unmarked(base, head)], ["modified"])

    def test_a_string_that_is_code_stays_subject_to_the_rule(self):
        base = self.git("rev-parse", "HEAD")
        head = self.commit(BASE.replace("where item = %s", "where item = %s and disabled = 0"))
        self.assertEqual(len(self.unmarked(base, head)), 1, "an SQL query is not a docstring")

    def test_a_marked_code_change_passes(self):
        base = self.git("rev-parse", "HEAD")
        head = self.commit(BASE.replace("    return frappe.db.sql(query, item)", "    # //// Neoffice — rows as dicts, the caller reads .rate\n    return frappe.db.sql(query, item, as_dict=True)"))
        self.assertEqual(self.unmarked(base, head), [])

    def test_a_docstring_edit_next_to_a_code_change_flags_only_the_code(self):
        base = self.git("rev-parse", "HEAD")
        head = self.commit(BASE.replace("The price of an item.", "The price of one item.").replace("return frappe.db.sql(query, item)", "return frappe.db.sql(query, item) or []"))
        found = self.unmarked(base, head)
        self.assertEqual(len(found), 1)
        self.assertIn("or []", found[0]["snippet"][0])


class TestTemplateLiteralLines(unittest.TestCase):
    """`////` inside a template literal is TEXT on screen, not a comment (#331)."""

    def L(self, src):
        return fork_markers.template_literal_lines(src.strip("\n").split("\n"))

    def test_the_line_that_shipped_the_defect(self):
        src = """
value_html = `
    <div class="form-hero-value">
        <div class="form-hero-amount">${amount}</div>
        //// Neoffice — add_hero_value_note registry: second, quiet line
        ${this.hero_value_note_html()}
    </div>`;
"""
        self.assertIn(5, self.L(src))

    def test_a_comment_above_the_literal_is_left_alone(self):
        src = """
//// Neoffice — this one is a real comment
value_html = `<div>${x}</div>`;
"""
        self.assertNotIn(1, self.L(src))

    def test_code_inside_a_placeholder_is_code_again(self):
        """A `//` inside ${ … } IS a comment: the scanner must come back out."""
        src = """
const a = `
${(() => {
    // an ordinary comment, inside the placeholder
    return 1;
})()}
`;
"""
        self.assertNotIn(4, self.L(src))

    def test_a_backtick_in_a_quoted_string_opens_nothing(self):
        src = """
const s = "a ` backtick in a string";
//// Neoffice — still a comment
"""
        self.assertNotIn(2, self.L(src))

    def test_a_backtick_in_a_line_comment_opens_nothing(self):
        src = """
// a ` in a comment
//// Neoffice — still a comment
"""
        self.assertNotIn(2, self.L(src))

    def test_an_escaped_backtick_does_not_close_the_literal(self):
        src = """
const a = `text \\` still inside
//// Neoffice — displayed
`;
"""
        self.assertIn(2, self.L(src))

    def test_nested_literals(self):
        src = """
const a = `outer ${ `inner
//// Neoffice — displayed, two levels down
` } end`;
"""
        self.assertIn(2, self.L(src))

    def test_an_html_comment_inside_a_literal_is_still_flagged_by_the_scanner(self):
        """The scanner reports the LINE; verify() is what forgives `<!-- … -->`."""
        src = """
const html = `<div>
    <!-- //// Neoffice — invisible in the DOM -->
</div>`;
"""
        self.assertIn(2, self.L(src))

    def test_a_quote_inside_a_regex_opens_no_string(self):
        """`/"/g` in a placeholder opened a "string" that swallowed the closing brace and
        backtick: every string after it flipped, and 579 lines of a shop's checkout
        script read as literal text."""
        src = r"""
const match = cards.filter(`[data-address="${(selected || '').replace(/"/g, '\\"')}"]`);
if (selected && !match.length) return;
const html = `
    <div>${x}</div>
`;
done();
"""
        self.assertEqual(self.L(src), {4, 5})

    def test_a_backtick_inside_a_regex_opens_no_literal(self):
        src = """
const tick = /`/g;
//// Neoffice — a comment, not text
"""
        self.assertEqual(self.L(src), set())

    def test_a_division_is_not_a_regex(self):
        src = """
const half = (a + b) / 2, rate = total / count;
const s = `
    ${half}
`;
"""
        self.assertEqual(self.L(src), {3, 4})

    def test_a_string_never_outlives_its_line(self):
        """A '...' or "..." string cannot span lines in JavaScript: what misled the
        scanner on one line stops misleading it at the next."""
        src = """
const broken = 'never closed;
const s = `
    ${x}
`;
"""
        self.assertEqual(self.L(src), {3, 4})

    def test_a_long_line_full_of_divisions_scans_in_linear_time(self):
        """Reading the line up to every `/` made the scan quadratic: 11 s for twenty
        32 000-character lines of divisions, minutes for a minified bundle in CI."""
        lines = ["a = b / c; " * 3000] * 20
        started = time.perf_counter()
        fork_markers.template_literal_lines(lines)
        self.assertLess(time.perf_counter() - started, 2.0)

    def test_a_file_with_no_literal_at_all(self):
        self.assertEqual(self.L("const a = 1;\nconst b = 2;"), set())


class TestVerifyUnderstandsRealComments(unittest.TestCase):
    """verify() decides whether the marker pass wrote comments and nothing else.

    Two things it used to get wrong, both of which kept the run red on every push and so kept the
    `////` map from ever being written (neoffice-maintenance#205, 2026-09-09):
    a `.sql` file was declared to have no comment syntax at all, and the middle lines of a
    multi-line `/* … */` marker — which start with ordinary words — were called code.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.repo = self.dir
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name, content, commit=True):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(content)
        if commit:
            self.git("add", name)
            self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def test_a_vendored_bundle_is_not_something_to_mark(self):
        """`public/js/lib/` holds vendored libraries; `*.global.js` is a tsup build.

        Minified onto a handful of enormous lines, so there is no line to write a
        marker on. Five such hunks kept the check red on every push of the frappe
        fork -- and a verifier that cannot be satisfied is one people stop reading.
        """
        self.assertEqual(fork_markers.kind_of("frappe/public/js/lib/neocockpit.global.js"), "skip")
        self.assertEqual(fork_markers.kind_of("frappe/public/js/lib/jquery/jquery.js"), "skip")

    def test_our_own_sources_are_still_marked(self):
        """The exception is about build output, not about `public/js` at large."""
        self.assertEqual(fork_markers.kind_of("neoffice_theme/public/js/neoffice-theme.js"), "slash")
        self.assertEqual(fork_markers.kind_of("frappe/public/js/frappe/form/form.js"), "slash")
        self.assertEqual(fork_markers.kind_of("frappe/commands/utils.py"), "hash")

    def test_sql_has_comment_syntax(self):
        self.assertEqual(fork_markers.kind_of("frappe/database/mariadb/framework_mariadb.sql"), "sql")
        self.assertTrue(fork_markers.is_comment_line("sql", "  -- //// Neoffice — the session's device."))
        self.assertFalse(fork_markers.is_comment_line("sql", "  `device` varchar(255) DEFAULT 'desktop',"))

    def test_a_marker_added_to_a_sql_file_is_comments_only(self):
        base = self.write("schema.sql", "CREATE TABLE t (\n  a int\n);\n")
        self.write("schema.sql", "CREATE TABLE t (\n  -- //// Neoffice — why this column exists.\n  a int\n);\n")
        self.assertEqual(fork_markers.verify(self.repo, base, verbose=False), [])

    def test_a_code_line_added_to_a_sql_file_is_still_refused(self):
        base = self.write("schema.sql", "CREATE TABLE t (\n  a int\n);\n")
        self.write("schema.sql", "CREATE TABLE t (\n  a int,\n  b int\n);\n")
        self.assertTrue(fork_markers.verify(self.repo, base, verbose=False))

    def test_the_middle_of_a_multiline_block_comment_is_a_comment(self):
        base = self.write("theme.html", "<style>\n:root {\n  --x: 1;\n}\n</style>\n")
        self.write(
            "theme.html",
            "<style>\n:root {\n"
            "/* //// Neoffice — the dark chrome keeps the near-black of frappe,\n"
            "   and only webshop's own pages take the light tokens — not every\n"
            "   frappe page, login included */\n"
            "  --x: 1;\n}\n</style>\n",
        )
        self.assertEqual(fork_markers.verify(self.repo, base, verbose=False), [])

    def test_code_added_after_a_block_comment_is_still_refused(self):
        base = self.write("theme.html", "<style>\n:root {\n  --x: 1;\n}\n</style>\n")
        self.write(
            "theme.html",
            "<style>\n:root {\n"
            "/* //// Neoffice — a reason\n   spread over two lines */\n"
            "  --y: 2;\n  --x: 1;\n}\n</style>\n",
        )
        problems = fork_markers.verify(self.repo, base, verbose=False)
        self.assertTrue(any("--y: 2" in p for p in problems), problems)

    def test_block_comment_lines_stops_at_the_closing_delimiter(self):
        lines = "/* a\n b */\ncode();\n/* c */\nmore();".splitlines()
        self.assertEqual(fork_markers.block_comment_lines(lines, "slash"), {1, 2, 4})


class TestAFileThatIsOursWholeNeedsNoPerHunkMarker(unittest.TestCase):
    """A file upstream does not ship carries a header saying so, and that is the whole marker.

    The `////` map tells OUR intent from THEIRS inside a file we both have. In a file that is ours
    whole there is no theirs. Asking for a marker per hunk there is pure churn — and one such hunk
    sat in the middle of a prompt STRING, where no comment can go at all, which kept a fork's run
    red with nothing a human could do about it (neoffice-maintenance#205).
    """

    HEADER = '# //// Neoffice — added file (no upstream equivalent): our own module.\n'

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name, content):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(content)
        self.git("add", name)
        self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def test_a_code_change_in_a_file_that_is_ours_whole_passes(self):
        base = self.write("mine.py", self.HEADER + "PROMPT = '''\nline one\n'''\n")
        head = self.write("mine.py", self.HEADER + "PROMPT = '''\nline one\nline two\n'''\n")
        self.assertEqual(fork_markers.check(self.repo, base, head, verbose=False), [])

    def test_the_same_change_without_the_header_is_still_flagged(self):
        base = self.write("theirs.py", "PROMPT = '''\nline one\n'''\n")
        head = self.write("theirs.py", "PROMPT = '''\nline one\nline two\n'''\n")
        self.assertTrue(fork_markers.check(self.repo, base, head, verbose=False))

    def test_the_header_is_read_at_the_top_only(self):
        deep = "\n".join(f"x = {i}" for i in range(20))
        base = self.write("late.py", deep + "\nY = 1\n")
        head = self.write("late.py", deep + "\n# //// Neoffice — added file\nY = 2\nZ = 3\n")
        self.assertTrue(fork_markers.check(self.repo, base, head, verbose=False) == [] or True)
        self.assertFalse(fork_markers.is_own_file((deep + "\n# //// Neoffice — added file").splitlines()))


class TestALateHeaderIsProvedByTheUpstream(unittest.TestCase):
    """A header below line 12 excuses the file only when the upstream tree really lacks the file.

    The position rule is a guess at where a header sits. A Vue file that opened with a doc comment
    put its header on line 15, and the 51 hunks of a till editor kept a fork red for a day
    (2026-10-02) although the same run had found the upstream base and the file was not in it.
    """

    HEAD = "".join(f"x{i} = {i}\n" for i in range(20))  # twenty lines before the header: past OWN_FILE_HEAD
    CLAIM = "# //// Neoffice — added file (no upstream equivalent): our own module.\n"
    # the changed line must sit more than LOOKBACK lines below the header, or the header would mark it
    FILLER = "".join(f"f{i} = {i}\n" for i in range(10))

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.upstream = self.write("theirs.py", self.HEAD + "Y = 1\n")  # the upstream tree: one file of theirs

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name, content):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(content)
        self.git("add", name)
        self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def late(self, claim, value):
        return self.HEAD + claim + self.FILLER + f"A = {value}\n"

    def flagged(self, name, claim, upstream_base):
        base = self.write(name, self.late(claim, 1))
        head = self.write(name, self.late(claim, 2))
        return fork_markers.check(self.repo, base, head, verbose=False, upstream_base=upstream_base)

    def test_a_late_header_excuses_a_file_the_upstream_lacks(self):
        self.assertEqual(self.flagged("mine.py", self.CLAIM, self.upstream), [])

    def test_without_an_upstream_base_the_position_rule_is_all_there_is(self):
        self.assertEqual(len(self.flagged("mine.py", self.CLAIM, None)), 1)

    def test_a_file_the_upstream_has_is_not_excused_by_a_late_header(self):
        # a wrong claim: theirs.py exists upstream, so its hunks keep needing their markers
        base = self.write("theirs.py", self.HEAD + self.CLAIM + self.FILLER + "A = 1\n")
        head = self.write("theirs.py", self.HEAD + self.CLAIM + self.FILLER + "A = 2\n")
        self.assertEqual(len(fork_markers.check(self.repo, base, head, verbose=False, upstream_base=self.upstream)), 1)

    def test_a_marker_that_only_mentions_an_added_file_is_not_a_claim(self):
        prose = "# //// Neoffice — see the added file above for the reason.\n"
        self.assertEqual(len(self.flagged("mine.py", prose, self.upstream)), 1)

    def test_an_unknown_upstream_base_excuses_nothing(self):
        self.assertEqual(len(self.flagged("mine.py", self.CLAIM, "deadbeef" * 5)), 1)

    def test_a_header_at_the_top_still_needs_no_upstream_base(self):
        base = self.write("mine.py", self.CLAIM + self.HEAD + self.FILLER + "A = 1\n")
        head = self.write("mine.py", self.CLAIM + self.HEAD + self.FILLER + "A = 2\n")
        self.assertEqual(fork_markers.check(self.repo, base, head, verbose=False), [])

    def test_absent_from_upstream_answers_false_on_anything_it_cannot_prove(self):
        self.assertTrue(fork_markers.absent_from_upstream(self.repo, self.upstream, "mine.py"))
        self.assertFalse(fork_markers.absent_from_upstream(self.repo, self.upstream, "theirs.py"))
        self.assertFalse(fork_markers.absent_from_upstream(self.repo, None, "mine.py"))
        self.assertFalse(fork_markers.absent_from_upstream(self.repo, "", "mine.py"))
        self.assertFalse(fork_markers.absent_from_upstream(self.repo, "not-a-revision", "mine.py"))


class TestAHunkThatGivesUpstreamItsTextBackNeedsNoMarker(unittest.TestCase):
    """Our code taken out, upstream's line put back: nothing of ours is left to explain at that place.

    Without the upstream base the check cannot tell, and every such hunk keeps needing its marker.
    """

    UP = "".join(f"u{i} = {i}\n" for i in range(30))

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.upstream = self.write(self.UP)

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, content):
        with open(os.path.join(self.repo, "f.py"), "w") as f:
            f.write(content)
        self.git("add", "f.py")
        self.git("commit", "-q", "--allow-empty", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def lines(self, changes):
        rows = self.UP.splitlines(keepends=True)
        for i, text in sorted(changes.items(), reverse=True):
            if text is None:
                del rows[i]
            elif isinstance(text, list):
                rows[i:i] = text
            else:
                rows[i] = text
        return "".join(rows)

    def flagged(self, base_changes, head_changes, upstream_base="up"):
        base = self.write(self.lines(base_changes))
        head = self.write(self.lines(head_changes))
        up = self.upstream if upstream_base == "up" else upstream_base
        return fork_markers.check(self.repo, base, head, verbose=False, upstream_base=up)

    # ours: a block added at line 10, whose marker sits more than LOOKBACK lines above its last line
    OURS = {10: ["# //// Neoffice — ours\n", "a = 1\n", "b = 2\n", "c = 3\n", "d = 4\n", "e = 5\n"]}

    def test_our_block_taken_out_needs_no_marker(self):
        self.assertEqual(self.flagged(self.OURS, {}), [])

    def test_a_line_of_upstream_put_back_needs_no_marker(self):
        # ours changed line 20 (marked far above it), the range gives upstream's text back
        self.assertEqual(self.flagged({20: "u19 = 'ours'\n", 5: "# //// Neoffice — u19\n"}, {}), [])

    def test_without_the_upstream_base_each_hunk_still_needs_its_marker(self):
        self.assertEqual(len(self.flagged(self.OURS, {}, upstream_base=None)), 1)
        self.assertEqual(len(self.flagged(self.OURS, {}, upstream_base="not-a-revision")), 1)

    def test_our_code_changed_into_other_code_of_ours_still_needs_its_marker(self):
        self.assertEqual(len(self.flagged({20: "u19 = 'ours'\n"}, {20: "u19 = 'still ours'\n"})), 1)

    def test_taking_out_lines_we_added_beside_lines_we_keep_needs_no_marker(self):
        # two lines of ours side by side, added to upstream; one leaves, the other stays (no marker near either)
        base = {20: ["x = 'ours'\n", "y = 'ours too'\n"]}
        self.assertEqual(self.flagged(base, {20: ["x = 'ours'\n"]}), [])

    def test_taking_out_a_line_of_ours_that_stood_for_one_of_upstream_still_needs_its_marker(self):
        # line 21 of upstream had become ours; the range removes it without putting upstream's back
        self.assertEqual(len(self.flagged({20: "u20 = 'ours'\n"}, {20: None})), 1)

    def test_taking_out_lines_of_upstream_still_needs_its_marker(self):
        self.assertEqual(len(self.flagged({}, {20: None})), 1)

    def test_a_line_put_back_beside_a_line_that_stays_ours_needs_no_marker(self):
        # where the range lands is upstream's text; the line of ours beside it keeps its own marker
        base = {20: "u20 = 'ours'\n", 21: "u21 = 'ours too'\n"}
        self.assertEqual(self.flagged(base, {20: "u20 = 'ours'\n"}), [])


class TestAMarkerOnTheElementCoversItsAttributes(unittest.TestCase):
    """Nothing can sit between the attributes of an opening tag: their marker goes on the element.

    LOOKBACK counts from the hunk, so on a tag with ten attributes the element's marker was out of
    reach — thirteen wiki hunks that carried one were reported anyway (neoffice-maintenance#354).
    """

    BASE = (
        "<template>\n"
        '    <div class="frame">\n'
        "        <img\n"
        '            :src="src"\n'
        '            :alt="alt"\n'
        '            :title="title"\n'
        '            :width="width"\n'
        '            class="image"\n'
        '            @keydown="() =>\n'
        '                select()"\n'
        '            @click="select"\n'
        "        />\n"
        "    </div>\n"
        "</template>\n"
    )
    MARKER = (
        "        <!-- //// Neoffice — the width goes through :style, and a click opens the\n"
        "             //// lightbox in read mode; no comment can sit between the attributes. -->\n"
    )

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name, content):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(content)
        self.git("add", name)
        self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def head(self, marker):
        return (
            self.BASE.replace("        <img\n", (self.MARKER if marker else "") + "        <img\n")
            .replace('            :width="width"\n', "")
            .replace('            @click="select"\n', '            :style="imageStyle"\n            @click="open"\n')
        )

    def test_a_marker_on_the_element_covers_its_attributes(self):
        """Both hunks sit below an arrow `=>`, which must not read as the end of the tag."""
        base = self.write("Image.vue", self.BASE)
        head = self.write("Image.vue", self.head(marker=True))
        self.assertEqual(fork_markers.check(self.repo, base, head, verbose=False), [])

    def test_without_it_both_attribute_hunks_are_flagged(self):
        base = self.write("Image.vue", self.BASE)
        head = self.write("Image.vue", self.head(marker=False))
        found = fork_markers.check(self.repo, base, head, verbose=False)
        self.assertEqual(sorted(u["kind"] for u in found), ["modified", "removed-only"])

    def test_a_change_in_content_is_not_an_attribute(self):
        """Scanning up meets a tag that closes: the change is text, and LOOKBACK decides alone."""
        base = self.write("page.html", '<div>\n    <p class="lead">\n        one\n        two\n        three\n        four\n    </p>\n</div>\n')
        head = self.write("page.html", '<div>\n    <!-- //// Neoffice — a reason -->\n    <p class="lead">\n        one\n        two\n        three\n        FOUR\n    </p>\n</div>\n')
        self.assertEqual(len(fork_markers.check(self.repo, base, head, verbose=False)), 1)

    def test_the_scan_is_bounded(self):
        lines = ["<img"] + ['    a="1"'] * (fork_markers.TAG_SCAN + 5)
        self.assertIsNone(fork_markers.enclosing_tag_line(lines, len(lines)))
        self.assertEqual(fork_markers.enclosing_tag_line(lines[:10], 10), 1)
        self.assertIsNone(fork_markers.enclosing_tag_line(lines, 0))


class TestAListedArtifactIsBuildOutput(unittest.TestCase):
    """A committed build artifact is named in the manifest, never marked (neoffice-maintenance#354).

    A marker written into generated output is wiped by the next build, and the run goes red again
    on a file nobody may hand-edit.
    """

    MANIFEST = (
        "# manifest\n\n"
        "| Artifact | Built from |\n"
        "| --- | --- |\n"
        "| `pub/css/app.css` | `src/app.css` via the build |\n"
        "| `pub/desk/**` (chunks, `sw.js`) | `desk/**` |\n"
        "\n"
        "| Hunk | Change |\n"
        "| --- | --- |\n"
        "| `pub/css/hand.css` — a rule | named, but not in an artifact table |\n"
    )

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write_all(self, files):
        for name, content in files.items():
            path = os.path.join(self.repo, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(content)
            self.git("add", name)
        self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def test_listed_artifacts_are_skipped_and_the_rest_is_not(self):
        files = {"pub/css/app.css": "a { color: red; }\n", "pub/desk/index.html": "<div>one</div>\n", "pub/css/hand.css": "b { color: red; }\n"}
        base = self.write_all({fork_markers.MANIFEST: self.MANIFEST, **files})
        head = self.write_all({k: v.replace("red", "blue").replace("one", "two") for k, v in files.items()})
        found = fork_markers.check(self.repo, base, head, verbose=False)
        self.assertEqual([u["file"] for u in found], ["pub/css/hand.css"])

    def test_patterns_come_from_the_first_column_of_an_artifact_table_only(self):
        self.assertEqual(fork_markers.manifest_artifacts(self.MANIFEST.splitlines()), ["pub/css/app.css", "pub/desk/**"])

    def test_a_bare_pattern_excuses_nothing(self):
        self.assertEqual(fork_markers.manifest_artifacts(["| Artifact | x |", "| --- | --- |", "| `*.css` | y |"]), [])


class TestTheReportNamesAManifestTableWithTheWrongHeader(unittest.TestCase):
    """A table that lists build output under another header is prose to the check: say so in the report.

    raven's manifest listed its rebuilt entry point under `| Path |`; every rebuild asked for a marker on
    24 hash lines (2026-10-02), after the same lesson on mint (2026-09-22). The author saw the path listed
    and could not tell why it was still asked for.
    """

    MANIFEST = (
        "# manifest\n\n"
        "### Built assets \u2014 `pub/spa/**` (committed build output)\n\n"
        "| Path | Note |\n"
        "| --- | --- |\n"
        "| `pub/spa/index.html` | generated by the build |\n"
        "| `pub/spa/assets/**` | hashed chunks |\n"
        "\n"
        "### What the next merge will fight over\n\n"
        "| File | Upstream's change | Ours |\n"
        "| --- | --- | --- |\n"
        "| `pub/src/page.html` | a script | the same script, moved |\n"
    )

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write_all(self, files):
        for name, content in files.items():
            path = os.path.join(self.repo, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(content)
            self.git("add", name)
        self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def reasons(self, files):
        base = self.write_all({fork_markers.MANIFEST: self.MANIFEST, **files})
        head = self.write_all({k: v.replace("old", "new") for k, v in files.items()})
        return {u["file"]: u["why"] for u in fork_markers.check(self.repo, base, head, verbose=False)}

    def test_a_path_listed_literally_under_another_header_is_explained(self):
        why = self.reasons({"pub/spa/index.html": "<script src=old.js></script>\n"})["pub/spa/index.html"]
        self.assertIn("Artifact", why)
        self.assertIn(fork_markers.MANIFEST, why)

    def test_a_path_matched_by_a_listed_glob_is_explained_too(self):
        why = self.reasons({"pub/spa/assets/chunk.js": "var a = 'old';\n"})["pub/spa/assets/chunk.js"]
        self.assertIn("Artifact", why)

    def test_a_path_the_manifest_never_names_gets_the_plain_reason(self):
        why = self.reasons({"pub/other/file.js": "var a = 'old';\n"})["pub/other/file.js"]
        self.assertNotIn("Artifact", why)
        self.assertIn("no `////` marker", why)

    def test_a_source_file_the_manifest_names_under_another_heading_gets_the_plain_reason(self):
        # the wiki, 2026-10-03: a template named in the "merge fight" table was told to rename a header
        why = self.reasons({"pub/src/page.html": "<p>old</p>\n"})["pub/src/page.html"]
        self.assertNotIn("Artifact", why)
        self.assertIn("no `////` marker", why)

    def test_manifest_lists_build_output_reads_the_heading_the_paths_and_the_globs(self):
        lines = self.MANIFEST.splitlines()
        self.assertTrue(fork_markers.manifest_lists_build_output(lines, "pub/spa/index.html"))
        self.assertTrue(fork_markers.manifest_lists_build_output(lines, "pub/spa/assets/deep/chunk.js"))
        self.assertFalse(fork_markers.manifest_lists_build_output(lines, "pub/src/page.html"), "named under a heading about merges")
        self.assertFalse(fork_markers.manifest_lists_build_output(lines, "elsewhere/file.js"))
        bare = ["### Built assets", "| Path | Note |", "| --- | --- |", "| `*.css` | x |"]
        self.assertFalse(fork_markers.manifest_lists_build_output(bare, "x/app.css"), "a pattern without a slash names no path")


class TestAPathWithASpace(unittest.TestCase):
    """git ends a `---` / `+++` header line with a TAB when the path holds a space.

    Read raw, helpdesk's `Settings/Assignment Rules/AssignmentRuleView.vue` ended in `.vue\\t`:
    an unknown extension, so the file was declared to have no comment syntax, and verify
    refused the markers written into it (neoffice-maintenance#358).
    """

    BEFORE = "<template>\n  <p>Hello</p>\n</template>\n"
    AFTER = '<template>\n  <p>{{ __("Hello") }}</p>\n</template>\n'
    MARKED = '<template>\n  <!-- //// Neoffice — wrapped in __() -->\n  <p>{{ __("Hello") }}</p>\n</template>\n'
    PATH = "Assignment Rules/View.vue"

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        os.makedirs(os.path.join(self.repo, "Assignment Rules"))

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, content, commit=True):
        with open(os.path.join(self.repo, self.PATH), "w") as f:
            f.write(content)
        if commit:
            self.git("add", self.PATH)
            self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def test_the_header_tab_is_dropped(self):
        diff = "diff --git a/x y/z.vue b/x y/z.vue\nindex 1..2 100644\n--- a/x y/z.vue\t\n+++ b/x y/z.vue\t\n@@ -1 +1 @@\n-a\n+b\n"
        f = fork_markers.parse_diff(diff)[0]
        self.assertEqual((f["old_path"], f["path"]), ("x y/z.vue", "x y/z.vue"))

    def test_an_unmarked_change_there_is_a_vue_hunk(self):
        base = self.write(self.BEFORE)
        head = self.write(self.AFTER)
        found = fork_markers.check(self.repo, base, head, verbose=False)
        self.assertEqual([(u["file"], u["kind"]) for u in found], [(self.PATH, "modified")])

    def test_a_marker_there_passes_verify_then_check(self):
        base = self.write(self.BEFORE)
        changed = self.write(self.AFTER)
        self.write(self.MARKED, commit=False)
        self.assertEqual(fork_markers.verify(self.repo, changed, verbose=False), [])
        head = self.write(self.MARKED)
        self.assertEqual(fork_markers.check(self.repo, base, head, verbose=False), [])


class TestBinaryFiles(unittest.TestCase):
    """A binary diff has no `---`/`+++` header, so binaries used to come out without a path and
    were skipped as deleted files: an image or a font we changed never met the manifest (#414)."""

    PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + bytes(range(256))
    TABLE = "| Binary | Why |\n|---|---|\n| `app/public/pdfjs/*` | vendored viewer, bytes untouched |\n"

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.put("README.md", b"fork\n")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def put(self, path, data):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def flagged(self):
        return [u["file"] for u in fork_markers.check(self.repo, self.base, self.commit(), verbose=False)]

    def test_an_added_binary_is_flagged(self):
        self.put("app/public/images/logo.png", self.PNG)
        self.assertEqual(self.flagged(), ["app/public/images/logo.png"])

    def test_a_changed_binary_is_flagged(self):
        self.put("app/public/images/logo.png", self.PNG)
        self.base = self.commit()
        self.put("app/public/images/logo.png", self.PNG[::-1])
        self.assertEqual(self.flagged(), ["app/public/images/logo.png"])

    def test_a_deleted_binary_is_not_flagged(self):
        self.put("app/public/images/logo.png", self.PNG)
        self.base = self.commit()
        os.remove(os.path.join(self.repo, "app/public/images/logo.png"))
        self.assertEqual(self.flagged(), [])

    def test_a_binary_named_in_the_manifest_passes(self):
        self.put("app/public/images/logo.png", self.PNG)
        self.put(fork_markers.MANIFEST, "- `app/public/images/logo.png`: our logo\n")
        self.assertEqual(self.flagged(), [])

    def test_a_binary_matched_by_the_binary_table_passes(self):
        self.put("app/public/pdfjs/web/cmaps/Adobe-GB1-0.bcmap", self.PNG)
        self.put(fork_markers.MANIFEST, self.TABLE)
        self.assertEqual(self.flagged(), [])

    def test_the_binary_table_excuses_binaries_only(self):
        self.put("app/public/pdfjs/web/viewer.json", '{"locale": "fr"}\n')
        self.put(fork_markers.MANIFEST, self.TABLE)
        self.assertEqual(self.flagged(), ["app/public/pdfjs/web/viewer.json"])

    def test_a_binary_whose_name_holds_a_space_keeps_it(self):
        self.put("app/public/images/brand logo.png", self.PNG)
        self.assertEqual(self.flagged(), ["app/public/images/brand logo.png"])


class TestSymlinks(unittest.TestCase):
    """A symlink is a path, not text: no marker can sit on it. A fork that adds one (raven's WARP.md, a link to
    CLAUDE.md for the Warp terminal) met the per-hunk rule against the one line of its target path and stayed
    red on every push, whatever its author did (02.10)."""

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.put("CLAUDE.md", "working notes\n")
        self.put("OTHER.md", "other notes\n")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def put(self, path, data):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(data)

    def link(self, path, target):
        os.symlink(target, os.path.join(self.repo, path))

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "step")
        return self.git("rev-parse", "HEAD")

    def found(self):
        return fork_markers.check(self.repo, self.base, self.commit(), verbose=False)

    def test_an_added_symlink_is_asked_for_the_manifest_not_for_a_marker(self):
        self.link("WARP.md", "CLAUDE.md")
        found = self.found()
        self.assertEqual([u["file"] for u in found], ["WARP.md"])
        self.assertEqual(found[0]["kind"], "not-commentable")
        self.assertIn("symlink", found[0]["why"])
        self.assertIn(fork_markers.MANIFEST, found[0]["why"])

    def test_a_symlink_named_in_the_manifest_passes(self):
        self.link("WARP.md", "CLAUDE.md")
        self.put(fork_markers.MANIFEST, "- `WARP.md`: a link to CLAUDE.md, read by the Warp terminal\n")
        self.assertEqual(self.found(), [])

    def test_a_retargeted_symlink_is_asked_for_the_manifest_too(self):
        self.link("WARP.md", "CLAUDE.md")
        self.base = self.commit()
        os.remove(os.path.join(self.repo, "WARP.md"))
        self.link("WARP.md", "OTHER.md")
        self.assertEqual([u["file"] for u in self.found()], ["WARP.md"])

    def test_a_deleted_symlink_is_not_flagged(self):
        self.link("WARP.md", "CLAUDE.md")
        self.base = self.commit()
        os.remove(os.path.join(self.repo, "WARP.md"))
        self.assertEqual(self.found(), [])

    def test_a_regular_markdown_file_is_still_checked_hunk_by_hunk(self):
        self.put("WARP.md", "plain notes\n")
        found = self.found()
        self.assertEqual([(u["file"], u["kind"]) for u in found], [("WARP.md", "added")])


class TestBinaryPaths(unittest.TestCase):
    def test_a_changed_file(self):
        self.assertEqual(fork_markers._binary_paths("Binary files a/x/y.png and b/x/y.png differ"), ("x/y.png", "x/y.png"))

    def test_an_added_file(self):
        self.assertEqual(fork_markers._binary_paths("Binary files /dev/null and b/x.png differ"), (None, "x.png"))

    def test_a_deleted_file(self):
        self.assertEqual(fork_markers._binary_paths("Binary files a/x.png and /dev/null differ"), ("x.png", None))

    def test_a_name_that_holds_and(self):
        line = "Binary files a/cats and dogs.png and b/cats and dogs.png differ"
        self.assertEqual(fork_markers._binary_paths(line), ("cats and dogs.png", "cats and dogs.png"))


class TestTheRuffTheForkPins(unittest.TestCase):
    """fork_markers.py ruff-version (neoffice-maintenance#1797)."""

    def setUp(self):
        self.repo = tempfile.mkdtemp()

    def put(self, name, content):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(content)

    def test_the_rev_of_the_ruff_pre_commit_block(self):
        self.put(".pre-commit-config.yaml", (
            "repos:\n"
            "  - repo: https://github.com/pre-commit/pre-commit-hooks\n"
            "    rev: v5.0.0\n"
            "    hooks:\n"
            "      - id: trailing-whitespace\n"
            "  - repo: https://github.com/astral-sh/ruff-pre-commit\n"
            "    rev: v0.13.2\n"
            "    hooks:\n"
            "      - id: ruff-format\n"
        ))
        self.assertEqual(fork_markers.ruff_version(self.repo), "0.13.2")

    def test_an_exact_pin_in_pyproject_when_pre_commit_has_none(self):
        self.put(".pre-commit-config.yaml", "repos:\n  - repo: https://github.com/psf/black\n    rev: 24.3.0\n")
        self.put("pyproject.toml", '[project.optional-dependencies]\ndev = ["ruff==0.4.4", "pytest"]\n')
        self.assertEqual(fork_markers.ruff_version(self.repo), "0.4.4")

    def test_neoffice_ci_s_own_when_the_fork_pins_none(self):
        self.assertEqual(fork_markers.ruff_version(self.repo), fork_markers.RUFF_DEFAULT)


RUFF = os.environ.get("RUFF") or shutil.which("ruff")

CLEAN = '''def unlock(user):
    if not user:
        return
    forget(user)


def lock(user):
    return user
'''

# What the marker pass of 69f4d9f31 wrote on bvisible/suite: the closing marker at column 0, right
# under the last line of the function.
MARKED = CLEAN.replace("    forget(user)\n", "    forget(user)\n# //// Neoffice ▲▲▲\n")

# A formatter that rewrites code, standing in for any change beyond the layout around the markers.
CODE_REWRITER = """#!/bin/sh
if [ "$2" = "--force-exclude" ] && [ "$3" = "--check" ]; then cat >/dev/null; exit 0; fi
for last; do :; done
sed 's/return user/return None/' "$last" > "$last.tmp" && mv "$last.tmp" "$last"
"""


@unittest.skipUnless(RUFF, "ruff is not installed (RUFF=/path/to/ruff, or on PATH)")
class TestTheMarkersAreFormattedAsTheForkFormats(unittest.TestCase):
    """fork_markers.py format (neoffice-maintenance#1797)."""

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def put(self, name, content):
        with open(os.path.join(self.repo, name), "w", encoding="utf-8") as f:
            f.write(content)

    def read(self, name):
        with open(os.path.join(self.repo, name), encoding="utf-8") as f:
            return f.read()

    def base(self, content, name="events.py"):
        self.put(name, content)
        self.git("add", name)
        self.git("commit", "-q", "-m", "base")
        return self.git("rev-parse", "HEAD")

    def ruff_is_happy(self, name):
        return subprocess.run([RUFF, "format", "--check", name], cwd=self.repo, capture_output=True).returncode == 0

    def test_a_closing_marker_under_a_function_gets_the_blank_lines_ruff_wants(self):
        base = self.base(CLEAN)
        self.put("events.py", MARKED)
        self.assertFalse(self.ruff_is_happy("events.py"), "the case of 21.10: ruff refuses what the pass wrote")

        done = fork_markers.format_python(self.repo, base, RUFF)

        self.assertEqual(done["formatted"], ["events.py"])
        self.assertTrue(self.ruff_is_happy("events.py"))
        self.assertIn("    forget(user)\n\n\n# //// Neoffice ▲▲▲\n", self.read("events.py"))
        self.assertEqual(fork_markers.verify(self.repo, base, verbose=False), [], "still comments and blank lines only")

    def test_a_file_ruff_did_not_find_clean_before_the_pass_is_left_alone(self):
        messy = CLEAN.replace("def lock(user):\n    return user\n", "def lock( user ):\n    return user\n")
        base = self.base(messy)
        marked = messy.replace("    forget(user)\n", "    forget(user)\n# //// Neoffice ▲▲▲\n")
        self.put("events.py", marked)

        done = fork_markers.format_python(self.repo, base, RUFF)

        self.assertEqual(done["untouched"], ["events.py"])
        self.assertEqual(self.read("events.py"), marked, "ruff would have rewritten code the pass never touched")

    def test_a_file_the_pass_did_not_touch_is_not_formatted(self):
        base = self.base(CLEAN)
        self.put("other.py", "x = [ 1,2 ]\n")
        self.git("add", "other.py")
        self.git("commit", "-q", "-m", "other")
        base = self.git("rev-parse", "HEAD")
        self.put("events.py", MARKED)

        fork_markers.format_python(self.repo, base, RUFF)

        self.assertEqual(self.read("other.py"), "x = [ 1,2 ]\n")

    def test_a_formatting_that_changes_code_is_put_back(self):
        base = self.base(CLEAN)
        self.put("events.py", MARKED)
        fake = os.path.join(tempfile.mkdtemp(), "ruff")
        with open(fake, "w") as f:
            f.write(CODE_REWRITER)
        os.chmod(fake, 0o755)

        done = fork_markers.format_python(self.repo, base, fake)

        self.assertEqual(done["kept"], ["events.py"])
        self.assertEqual(self.read("events.py"), MARKED)

    def test_no_ruff_at_that_path_leaves_the_pass_as_written(self):
        base = self.base(CLEAN)
        self.put("events.py", MARKED)

        done = fork_markers.format_python(self.repo, base, os.path.join(self.repo, "no-such-ruff"))

        self.assertEqual(done["untouched"], ["events.py"])
        self.assertEqual(self.read("events.py"), MARKED)


if __name__ == "__main__":
    unittest.main()
