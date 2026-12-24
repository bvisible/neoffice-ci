"""One DocType, one app: what is refused, and what is left alone."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_one_app_per_type as tool


class OneAppPerTypeCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.apps = Path(folder.name)
        self.define("shop", "Website Item")
        self.define("old_shop", "Wishlist")

    def define(self, app, name, module="stock", said=None):
        scrubbed = name.lower().replace(" ", "_")
        path = self.apps / app / app / module / "doctype" / scrubbed / f"{scrubbed}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(said if said is not None else json.dumps({"doctype": "DocType", "name": name}))

    def judge(self, app="shop"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = tool.main([str(self.apps), "--app", app])
        return code, out.getvalue()

    def test_a_type_of_one_app_passes(self):
        self.assertEqual(self.judge()[0], 0)

    def test_a_type_that_came_back_in_the_app_it_left_is_refused_from_both_sides(self):
        self.define("old_shop", "Website Item", module="another_module")
        for app in ("shop", "old_shop"):
            code, said = self.judge(app)
            self.assertEqual(code, 1)
            self.assertIn("« Website Item »", said)
            self.assertIn("old_shop/another_module/doctype/website_item/website_item.json", said)

    def test_a_pair_of_two_other_apps_is_not_said_here(self):
        self.define("erp", "Payment Gateway")
        self.define("payments", "Payment Gateway")
        self.assertEqual(self.judge()[0], 0)
        self.assertEqual(self.judge("erp")[0], 1)

    def test_a_known_pair_passes(self):
        self.define("old_shop", "Website Item")
        with patch.dict(tool.KNOWN, {("Website Item", "old_shop", "shop"): "both, for a reason"}):
            self.assertEqual(self.judge()[0], 0)

    def test_what_is_no_definition_is_left_alone(self):
        self.define("old_shop", "Website Item", said='[{"doctype": "Website Item"}]')
        self.assertEqual(self.judge()[0], 0)
        self.define("old_shop", "Website Item", said="{ not read")
        self.assertEqual(self.judge()[0], 0)

    def test_a_folder_without_the_app_is_not_judged(self):
        self.assertEqual(self.judge("nowhere")[0], 2)
