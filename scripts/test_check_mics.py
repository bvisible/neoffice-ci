#!/usr/bin/env python3
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_mics as mics  # noqa: E402

JS = "app/public/js/x.js"
OPEN = 'navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => record(stream));\n'


def rules(text: str, base: str | None = None, path: str = JS) -> list[str]:
    return [f.rule for f in mics.new_findings(path, text, base)]


class AMicrophoneMadeByHand(unittest.TestCase):
    def test_opening_the_microphone_by_hand_is_refused(self):
        self.assertEqual(rules(OPEN), ["hand-made-mic"])

    def test_a_recorder_the_browsers_recognition_and_the_transcription_are_refused(self):
        for line in (
            "const rec = new MediaRecorder(stream);\n",
            "const R = window.SpeechRecognition || window.webkitSpeechRecognition;\n",
            'fetch("/api/method/nora.api.stt.transcribe", { method: "POST", body });\n',
            'requests.post("https://stt.example/v1/audio/transcriptions")\n',
        ):
            with self.subTest(line=line):
                self.assertEqual(rules(line), ["hand-made-mic"])

    def test_the_camera_is_no_microphone(self):
        self.assertEqual(rules('navigator.mediaDevices.getUserMedia({ video: { facingMode: "user" } });\n'), [])

    def test_a_microphone_drawn_by_hand_is_refused(self):
        for line in (
            '<use href="#icon-lucide-mic"></use>\n',
            '<i data-lucide="mic"></i>\n',
            'html += frappe.utils.icon("mic", "sm");\n',
            "return <Mic size={16} />;\n",
            '<path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/>\n',
            'label: "🎙 Dictate",\n',
        ):
            with self.subTest(line=line):
                self.assertEqual(rules(line), ["mic-icon"])

    def test_other_icons_of_the_family_are_not_a_microphone(self):
        for line in ('<use href="#icon-lucide-mic-off"></use>\n', "return <MicOff />;\n", 'icon("message")\n'):
            with self.subTest(line=line):
                self.assertEqual(rules(line), [])


class TheOneMicrophone(unittest.TestCase):
    def test_calling_the_one_microphone_is_not_refused(self):
        text = "frappe.neo_dictation.listen($mic, (text) => entry.val(text), { where: 'garage' });\n"
        self.assertEqual(rules(text), [])

    def test_its_own_files_are_not_read(self):
        for path in (
            "neoffice_theme/public/js/dictation.js",
            "neoffice_theme/public/js/bar_dictation.js",
            "components/forms/Dictation.jsx",
        ):
            with self.subTest(path=path):
                self.assertEqual(rules(OPEN, path=path), [])

    def test_tests_bundles_and_the_server_are_not_read(self):
        self.assertEqual(rules(OPEN, path="app/tests/js/a.test.js"), [])
        self.assertEqual(rules(OPEN, path="app/public/frontend/assets/index-abc.js"), [])
        self.assertEqual(rules('requests.post(url + "/v1/audio/transcriptions")\n', path="app/work.py"), [])
        self.assertEqual(rules(OPEN * 3 + "x" * 3000), [], "a bundler's line")


class TheStockAndTheReasons(unittest.TestCase):
    def test_only_what_the_push_adds_is_judged(self):
        before = "// a recorder of before\n" + OPEN
        self.assertEqual(rules(before + "const a = 1;\n", before), [], "the stock blocks nobody")
        self.assertEqual(rules(before + OPEN, before), ["hand-made-mic"], "a second one added is")

    def test_a_change_of_indentation_is_no_change(self):
        self.assertEqual(rules("\t\t" + OPEN, OPEN), [])

    def test_a_microphone_that_is_no_dictation_says_why(self):
        self.assertEqual(rules("// neo-mic-ok: a meeting recorded, not a dictation\n" + OPEN), [])
        self.assertEqual(rules(OPEN.rstrip("\n") + "  // neo-mic-ok: the remote assistance call\n"), [])

    def test_a_comment_that_names_the_transcription_is_no_microphone(self):
        self.assertEqual(rules("// the words go through nora.api.stt.transcribe, our servers\n"), [])

    def test_a_reason_of_fewer_than_three_words_is_none(self):
        self.assertEqual(rules("// neo-mic-ok: meeting\n" + OPEN), ["hand-made-mic"])


class TheCommandLine(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        run = lambda *a: subprocess.run(["git", "-C", self.root, *a], check=True, capture_output=True)  # noqa: E731
        run("init", "-q")
        run("config", "user.email", "ci@example.com")
        run("config", "user.name", "ci")
        os.makedirs(os.path.join(self.root, "app/public/js"))
        with open(os.path.join(self.root, JS), "w") as handle:
            handle.write("const a = 1;\n")
        run("add", "-A")
        run("commit", "-q", "-m", "base")
        self.run_git = run

    def check(self, *arguments):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check_mics.py")
        return subprocess.run([sys.executable, script, "--root", self.root, *arguments], capture_output=True, text=True)

    def test_a_push_that_adds_a_microphone_by_hand_is_refused_and_says_how(self):
        with open(os.path.join(self.root, JS), "a") as handle:
            handle.write(OPEN)
        self.run_git("commit", "-q", "-am", "a mic")
        done = self.check("--base", "HEAD~1")
        self.assertEqual(done.returncode, 1)
        self.assertIn("hand-made-mic", done.stdout)
        self.assertIn("frappe.neo_dictation", done.stdout)

    def test_the_inventory_lists_the_stock_and_refuses_nothing(self):
        with open(os.path.join(self.root, JS), "a") as handle:
            handle.write(OPEN)
        self.run_git("commit", "-q", "-am", "a mic")
        done = self.check("--inventory")
        self.assertEqual(done.returncode, 0)
        self.assertIn("1 line(s) made by hand", done.stdout)


if __name__ == "__main__":
    unittest.main()
