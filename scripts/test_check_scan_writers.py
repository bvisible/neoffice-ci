#!/usr/bin/env python3
"""Test 27 of the plan of neoffice-maintenance#3768: the check of the scan's writers, one case per refusal."""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_scan_writers as writers  # noqa: E402

SCRIPT = Path(__file__).with_name("check_scan_writers.py")
REPOSITORY = Path(__file__).resolve().parent.parent
REASON = "a reason long enough for a reviewer to read why"

# A writer as the plan finds them: it links the scan to the invoice it made, and marks the scan processed.
LINKER = """
    import frappe

    def link_invoice(scan_name, invoice):
        scan = frappe.get_doc("Document Scan", scan_name)
        {refusal}
        scan.linked_doctype = "Purchase Invoice"
        scan.linked_document = invoice
        scan.status = "Processed"
        scan.save()
"""


class Repository(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="scan_writers_"))
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.root)], check=False))
        self.writers = []
        self.more = {}

    def write(self, name, body):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body).lstrip("\n"), encoding="utf-8")

    def remove(self, name):
        (self.root / name).unlink()

    def configure(self):
        config = {"writers": self.writers, **self.more}
        (self.root / writers.CONFIG).write_text(json.dumps(config, indent=1), encoding="utf-8")
        return config

    def declare(self, file, function, family, verdict, why=REASON, **more):
        self.writers.append(
            {"file": file, "function": function, "family": family, "verdict": verdict, "why": why, **more}
        )

    def groups(self):
        return set(writers.Survey(self.root).groups)

    def group(self, file, function, family):
        return writers.Survey(self.root).groups[(file, function, family)]

    def refused(self, history=False):
        config = self.configure()
        return writers.judge(writers.Survey(self.root), config, history=history)

    def assertRefused(self, *needles, history=False):
        refused = self.refused(history=history)
        for needle in needles:
            self.assertTrue(any(needle in line for line in refused), f"« {needle} » not in {refused}")
        return refused

    def run_script(self, *args, configure=True):
        if configure:
            self.configure()
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), *args], capture_output=True, text=True, timeout=60
        )


class WhatIsFound(Repository):
    def test_the_link_is_found_in_every_form_python_writes_it(self):
        self.write(
            "app/forms.py",
            """
            import frappe

            def by_attribute(doc, name):
                doc.linked_document = name

            def by_setattr(doc, name):
                setattr(doc, "linked_document", name)

            def by_set(doc, name):
                doc.set("linked_doctype", "Journal Entry")

            def by_update(doc, name):
                doc.update({"linked_document": name})

            def by_db_set(doc):
                doc.db_set("linked_document", None)

            def by_db_set_dict(doc, name):
                doc.db_set({"linked_document": name, "linked_doctype": "Purchase Invoice"})

            def by_set_value(scan, name):
                frappe.db.set_value("Document Scan", scan, "linked_document", name)

            def by_set_value_dict(scan, name):
                frappe.db.set_value("Document Scan", scan, {"linked_document": name})

            def by_get_doc(name):
                frappe.get_doc({"doctype": "Document Scan", "linked_document": name}).insert()

            def by_sql(scan):
                frappe.db.sql("update `tabDocument Scan` set linked_document = '' where name = %s", scan)

            def by_query():
                ds = frappe.qb.DocType("Document Scan")
                frappe.qb.update(ds).set(ds.linked_document, None).run()
            """,
        )
        found = {function for (_path, function, family) in self.groups() if family == "link"}
        self.assertEqual(
            found,
            {
                "by_attribute", "by_setattr", "by_set", "by_update", "by_db_set", "by_db_set_dict", "by_set_value",
                "by_set_value_dict", "by_get_doc", "by_sql", "by_query",
            },
        )  # fmt: skip
        self.assertEqual(self.group("app/forms.py", "by_sql", "link")["line"], 31)

    def test_a_write_on_another_doctype_named_in_clear_is_no_scan_write(self):
        self.write(
            "app/other.py",
            """
            import frappe

            def invoice(name, scan):
                frappe.db.set_value("Sales Invoice", name, "status", "Paid")
                pi = frappe.get_doc("Purchase Invoice", name)
                pi.linked_document = scan
                frappe.get_doc({"doctype": "Sales Invoice", "linked_document": scan}).insert()
                frappe.db.sql("select bundle_reading from `tabDocument Scan` where name = %s for update", scan)
                frappe.db.exists({"doctype": "Document Scan", "linked_document": name})
                ds = frappe.qb.DocType("Sales Invoice")
                frappe.qb.update(ds).set(ds.linked_document, None).run()
            """,
        )
        self.assertEqual(self.groups(), set())

    def test_processed_and_the_states_beside_validate(self):
        self.write(
            "app/states.py",
            """
            import frappe

            def marks(scan):
                scan.status = "Processed"
                scan.save()

            def drafts(scan):
                scan.status = "Pending Action"
                scan.save()

            def waits(scan):
                frappe.db.set_value("Document Scan", scan, "ocr_status", "Waiting")

            def closes(scan):
                frappe.db.set_value("Document Scan", scan, "status", "Processed")

            def raw(scan):
                scan.ocr_status = "Completed"
                scan.db_update()
            """,
        )
        families = {(function, family) for (_path, function, family) in self.groups()}
        self.assertEqual(
            families,
            {
                ("marks", "processed"),
                ("waits", "states"),
                ("closes", "processed"),
                ("closes", "states"),
                ("raw", "states"),
            },
        )

    def test_a_set_value_whose_fields_are_in_a_variable_writes_every_field(self):
        self.write(
            "app/reading.py",
            """
            import frappe

            def update_existing(ds_name, update_fields, extra_fields=None):
                update_fields.update(extra_fields or {})
                frappe.db.set_value("Document Scan", ds_name, update_fields)
            """,
        )
        families = {family for (_path, function, family) in self.groups() if function == "update_existing"}
        self.assertEqual(families, {"link", "processed", "states", "channel", "bundle"})
        self.assertIn("*", self.group("app/reading.py", "update_existing", "link")["fields"])

    def test_a_dictionary_built_here_with_its_keys_in_clear_writes_those_fields_only(self):
        self.write(
            "app/reading.py",
            """
            import frappe

            def update_existing(ds_name, ocr_result):
                update_fields = {}
                update_fields["supplier_name"] = ocr_result["supplier_name"]
                update_fields["status"] = "Pending Action"
                frappe.db.set_value("Document Scan", ds_name, update_fields)
            """,
        )
        self.assertEqual(self.groups(), {("app/reading.py", "update_existing", "states")})

    def test_a_creator_is_found_itself_or_through_a_function_of_its_module(self):
        self.write(
            "app/delivery_note_scan.py",
            """
            import frappe

            def _scan(document_scan_name):
                return frappe.get_doc("Document Scan", document_scan_name)

            def _make_order(scan):
                order = frappe.new_doc("Purchase Order")
                order.insert()
                return order

            @frappe.whitelist()
            def create_purchase_order_from_scan(document_scan_name):
                scan = _scan(document_scan_name)
                return _make_order(scan).name

            @frappe.whitelist()
            def create_note(document_scan_name):
                note = frappe.get_doc({"doctype": "Note", "title": document_scan_name})
                note.insert(ignore_permissions=True)

            @frappe.whitelist()
            def lines(document_scan_name):
                items = []
                items.insert(0, document_scan_name)
                return items

            @frappe.whitelist()
            def make_order(supplier):
                return _make_order(supplier)

            def private_maker(document_scan_name):
                return _make_order(document_scan_name)
            """,
        )
        creators = {function for (_path, function, family) in self.groups() if family == "creates"}
        self.assertEqual(creators, {"create_purchase_order_from_scan", "create_note"})
        self.assertEqual(
            self.group("app/delivery_note_scan.py", "create_purchase_order_from_scan", "creates")["line"], 14
        )

    def test_a_module_that_never_names_document_scan_has_no_creator(self):
        self.write(
            "app/other.py",
            """
            import frappe

            @frappe.whitelist()
            def import_lines(scan_file):
                frappe.new_doc("Bank Transaction").insert()
            """,
        )
        self.assertEqual(self.groups(), set())

    def test_the_channel_and_the_claim_are_found(self):
        self.write(
            "app/upload.py",
            """
            import frappe

            def create_from_upload(url):
                frappe.get_doc({"doctype": "Document Scan", "source_file": url, "intake_channel": "Upload"}).insert()

            def forget_claim(claim):
                for name in frappe.get_all("Document Scan", filters={"expense_claim": claim}, pluck="name"):
                    frappe.db.set_value("Document Scan", name, "expense_claim", None)
            """,
        )
        self.write(
            "app/hr.py",
            """
            def advance(row, claim):
                row.expense_claim = claim
            """,
        )
        self.assertEqual(
            self.groups(),
            {("app/upload.py", "create_from_upload", "channel"), ("app/upload.py", "forget_claim", "channel")},
        )

    def test_javascript_is_read_by_its_text(self):
        self.write(
            "app/public/js/scan.js",
            """
            frappe.ui.form.on("Document Scan", {
                refresh(frm) {
                    // frm.set_value("linked_document", "x") in a comment is not a write
                },
                unlink(frm) {
                    frm.set_value("linked_document", null);
                },
                close: function (frm) {
                    frm.set_value("status", "Processed");
                },
            });

            function forget(name) {
                return frappe.db.set_value("Document Scan", name, {linked_doctype: "", linked_document: ""});
            }

            const relabel = (frm) => {
                frm.doc.intake_channel = "Upload";
                frappe.db.set_value("Sales Invoice", frm.doc.name, "linked_document", "");
            };
            """,
        )
        self.assertEqual(
            self.groups(),
            {
                ("app/public/js/scan.js", "unlink", "link"),
                ("app/public/js/scan.js", "close", "processed"),
                ("app/public/js/scan.js", "forget", "link"),
                ("app/public/js/scan.js", "relabel", "channel"),
            },
        )

    def test_a_doctype_or_a_field_held_by_a_text_of_the_module_is_read(self):
        self.write(
            "app/app/api/constants.py",
            """
            import frappe

            SCAN = "Document Scan"
            FIELD = "linked_document"
            OTHER = "Item"
            MOVING = "Document Scan"
            MOVING = "Item"


            def link(name, invoice):
                frappe.db.set_value(SCAN, name, FIELD, invoice)


            def other(name):
                frappe.db.set_value(OTHER, name, FIELD, "x")


            def moving(name, invoice):
                frappe.db.set_value(MOVING, name, "linked_document", invoice)


            def shadowed(name, invoice, SCAN):
                frappe.db.set_value(SCAN, name, "linked_document", invoice)
            """,
        )
        groups = self.groups()
        link = ("app/app/api/constants.py", "link", "link")
        self.assertIn(link, groups)
        self.assertEqual(self.group("app/app/api/constants.py", "link", "link")["fields"], ["linked_document"])
        self.assertNotIn(("app/app/api/constants.py", "other", "link"), groups)
        self.assertIn(("app/app/api/constants.py", "moving", "link"), groups)
        moving = self.group("app/app/api/constants.py", "moving", "link")
        self.assertEqual({item["target"] for item in moving["entries"]}, {"unknown"})
        self.assertEqual({item["target"] for item in self.group(*link)["entries"]}, {"scan"})
        self.assertIn(("app/app/api/constants.py", "shadowed", "link"), groups)

    def test_a_patch_that_names_document_scan_counts_every_write_whatever_its_doctype(self):
        self.write("app/app/patches.txt", "app.app.patches.v1.rename_field\n")
        self.write(
            "app/app/patches/v1/rename_field.py",
            """
            import frappe

            TABLE = "Document Scan Line"


            def execute():
                frappe.db.set_value("DocField", {"parent": "Document Scan"}, "label", "Account")
                frappe.db.sql(f"UPDATE `{TABLE}` SET account = NULL WHERE account = ''")
                frappe.db.sql("INSERT INTO `" + TABLE + "` (name) VALUES ('x')")
                frappe.delete_doc("Custom Field", "Document Scan-old_field")
                frappe.msgprint("Update finished")
            """,
        )
        group = self.group("app/app/patches/v1/rename_field.py", "execute", "patch")
        self.assertEqual(sorted(group["lines"]), [7, 8, 9, 10], group)
        self.declare("app/app/patches/v1/rename_field.py", "execute", "patch", "not-a-scan")
        self.assertEqual(self.refused(), [])
        self.write(
            "app/app/patches/v1/rename_field.py",
            """
            import frappe


            def execute():
                frappe.db.set_value("DocField", {"parent": "Document Scan"}, "label", "Account")
                frappe.db.sql("UPDATE `tabDocument Scan` SET supplier = NULL")
            """,
        )
        self.assertRefused("declared `not-a-scan` but writes a Document Scan (line 6)")

    def test_a_patch_that_writes_a_scan_is_found_with_its_registration(self):
        self.write("app/app/patches.txt", "[post_model_sync]\napp.app.patches.v1.reencode_scans\n")
        self.write(
            "app/app/patches/v1/reencode_scans.py",
            """
            import frappe

            def execute():
                for name in frappe.get_all("Document Scan", pluck="name"):
                    doc = frappe.get_doc("Document Scan", name)
                    doc.raw_text = doc.raw_text.strip()
                    doc.db_update()
            """,
        )
        self.write(
            "app/app/patches/v1/other.py",
            """
            import frappe

            def execute():
                frappe.db.set_value("Item", "x", "disabled", 1)
            """,
        )
        self.assertEqual(self.groups(), {("app/app/patches/v1/reencode_scans.py", "execute", "patch")})
        done = self.run_script("--inventory", "--json", configure=False)
        listed = json.loads(done.stdout)["writers"]
        self.assertEqual(listed[0]["registered_in"], "app/app/patches.txt")

    def test_tests_are_left_out(self):
        self.write("app/tests/test_scan.py", 'def test_it(doc):\n    doc.linked_document = "x"\n')
        self.write("app/test_scan.py", 'def test_it(doc):\n    doc.linked_document = "x"\n')
        self.assertEqual(self.groups(), set())


class TheRefusals(Repository):
    def test_an_undeclared_writer_is_refused(self):
        self.write("app/linker.py", LINKER.format(refusal="pass"))
        refused = self.assertRefused(
            "app/linker.py:6: link_invoice [link]", "app/linker.py:8: link_invoice [processed]", "not declared"
        )
        self.assertEqual(len(refused), 2)

    def test_a_declaration_the_code_no_longer_holds_is_refused(self):
        self.write("app/linker.py", LINKER.format(refusal="refuse_split_origin(scan)"))
        self.declare("app/linker.py", "link_invoice", ["link", "processed"], "refuses")
        self.assertEqual(self.refused(), [])
        self.declare("app/gone.py", "link_invoice", "link", "refuses")
        self.declare("app/linker.py", "unlink_invoice", "link", "refuses")
        self.declare("app/linker.py", "link_invoice", "states", "refuses")
        self.assertRefused(
            "app/gone.py link_invoice [link] is declared but this file no longer exists",
            "app/linker.py unlink_invoice [link] is declared but this function no longer exists",
            "app/linker.py link_invoice [states] is declared but the function no longer writes in this family",
        )

    def test_refuses_without_the_refusal_is_refused(self):
        self.write("app/linker.py", LINKER.format(refusal="pass"))
        self.declare("app/linker.py", "link_invoice", ["link", "processed"], "refuses")
        self.assertRefused("declared `refuses` but neither calls refuse_split_origin")

    def test_refuses_with_the_refusal_after_the_write_is_refused(self):
        self.write(
            "app/linker.py",
            """
            import frappe

            def link_invoice(scan_name, invoice):
                scan = frappe.get_doc("Document Scan", scan_name)
                scan.linked_document = invoice
                refuse_split_origin(scan)
                scan.save()
            """,
        )
        self.declare("app/linker.py", "link_invoice", "link", "refuses")
        self.assertRefused("its refusal (line 6) comes after its first write (line 5)")

    def test_a_refusal_before_the_write_is_accepted_in_each_of_its_forms(self):
        self.write("app/direct.py", LINKER.format(refusal="refuse_split_origin(scan)"))
        self.write(
            "app/exits.py",
            LINKER.format(refusal="if is_split_origin(scan):\n            return {'refused': True}"),
        )
        self.write(
            "app/by_name.py",
            LINKER.format(
                refusal='if frappe.get_attr("theme.document_scan.is_split_origin")(scan):\n            return'
            ),
        )
        self.write(
            "app/aliased.py",
            "from theme.document_scan import refuse_split_origin as refuse\n"
            + textwrap.dedent(LINKER).format(refusal="refuse(scan)"),
        )
        self.write(
            "app/helper.py",
            """
            import frappe

            def _scan(name):
                doc = frappe.get_doc("Document Scan", name)
                refuse_split_origin(doc)
                return doc

            def link_invoice(scan_name, invoice):
                scan = _scan(scan_name)
                scan.linked_document = invoice
                scan.save()
            """,
        )
        for file in ("app/direct.py", "app/exits.py", "app/by_name.py", "app/aliased.py"):
            self.declare(file, "link_invoice", ["link", "processed"], "refuses")
        self.declare("app/helper.py", "link_invoice", "link", "refuses")
        self.assertEqual(self.refused(), [])

    def test_a_refusal_in_a_helper_counts_only_when_the_helper_always_refuses(self):
        self.write(
            "app/helper.py",
            """
            import frappe

            def _scan(name, check=False):
                doc = frappe.get_doc("Document Scan", name)
                if check:
                    refuse_split_origin(doc)
                return doc

            def link_invoice(scan_name, invoice):
                scan = _scan(scan_name)
                scan.linked_document = invoice
                scan.save()
            """,
        )
        self.declare("app/helper.py", "link_invoice", "link", "refuses")
        self.assertRefused("declared `refuses` but neither calls refuse_split_origin")

    def test_a_writer_of_the_bundle_fields_outside_the_four_paths_is_refused(self):
        self.write(
            "app/theme/ocr_bundle.py",
            """
            import frappe

            def run(origin, children):
                origin.flags.bundle_split = True
                origin.bundle_reading = '{"state": "split"}'
                origin.save()
                for p in children:
                    frappe.get_doc({"doctype": "Document Scan", "bundle_of": origin.name, "bundle_pages": p}).insert()

            def gate(origin):
                origin.db_set("bundle_reading", '{"state": "skipped"}')

            def undo(origin):
                origin.flags.bundle_undo = True
                origin.bundle_reading = '{"state": "undone"}'
                origin.save()

            def tidy(origin):
                origin.bundle_reading = None
                origin.save()
            """,
        )
        self.write(
            "app/theme/document_scan.py",
            """
            class DocumentScan:
                def bundle_child_trace(self, origin, entry):
                    origin.flags.bundle_child_trace = True
                    origin.db_set("bundle_reading", entry, update_modified=False)
            """,
        )
        self.write(
            "app/theme/mobile.py",
            """
            def renumber(scan):
                scan.bundle_pages = "1-2"
                scan.save()
            """,
        )
        self.declare("app/theme/ocr_bundle.py", "run", "bundle", "bounds-job")
        self.declare("app/theme/ocr_bundle.py", "gate", "bundle", "gate-skipped")
        self.declare("app/theme/ocr_bundle.py", "undo", "bundle", "undo")
        self.declare("app/theme/document_scan.py", "DocumentScan.bundle_child_trace", "bundle", "child-trace")
        self.declare("app/theme/ocr_bundle.py", "tidy", "bundle", "undo")
        self.declare("app/theme/mobile.py", "renumber", "bundle", "refuses")
        refused = self.assertRefused(
            "app/theme/ocr_bundle.py:19: tidy [bundle]: writes the bundle fields outside the four paths",
            "app/theme/mobile.py renumber [bundle]: the verdict « refuses » is not one",
        )
        self.assertTrue(
            any("not one of this family's: bounds-job, gate-skipped, undo, child-trace" in r for r in refused)
        )
        self.assertEqual(len(refused), 2, refused)

    def test_a_path_of_the_bundle_is_held_to_its_file_its_flag_and_its_way_of_writing(self):
        self.write(
            "app/theme/other.py",
            """
            def run(origin):
                origin.flags.bundle_split = True
                origin.bundle_reading = "{}"
                origin.save()
            """,
        )
        self.write(
            "app/theme/ocr_bundle.py",
            """
            def gate(origin):
                origin.bundle_reading = '{"state": "skipped"}'
                origin.save()
            """,
        )
        self.declare("app/theme/other.py", "run", "bundle", "bounds-job")
        self.declare("app/theme/ocr_bundle.py", "gate", "bundle", "gate-skipped")
        self.assertRefused(
            "other.py:3: run [bundle]: writes the bundle fields outside", "ocr_bundle.py:2: gate [bundle]"
        )

    def test_an_undeclared_set_value_with_fields_in_a_variable_is_refused(self):
        self.write(
            "app/reading.py",
            """
            import frappe

            def update_existing(ds_name, update_fields):
                if is_split_origin(frappe.get_doc("Document Scan", ds_name)):
                    return ds_name
                frappe.db.set_value("Document Scan", ds_name, update_fields)
            """,
        )
        refused = self.assertRefused("app/reading.py:6: update_existing [link]: writes every field (not in clear)")
        self.assertEqual(len(refused), 5)
        self.declare("app/reading.py", "update_existing", ["link", "processed", "states"], "refuses")
        self.declare("app/reading.py", "update_existing", ["channel", "bundle"], "not-these-fields")
        self.assertEqual(self.refused(), [])

    def test_a_creator_without_a_verdict_is_refused(self):
        self.write(
            "app/two_choices.py",
            """
            import frappe

            def _act_on(scan_name):
                scan = frappe.get_doc("Document Scan", scan_name)
                frappe.new_doc("Journal Entry").insert()

            @frappe.whitelist()
            def choose(scan_name, choice):
                return _act_on(scan_name)
            """,
        )
        self.assertRefused("app/two_choices.py:9: choose [creates]: receives a scan and creates a document (line 9)")
        self.declare("app/two_choices.py", "choose", "creates", "")
        self.assertRefused("the verdict «  » is not one of this family's")
        self.writers[-1]["verdict"] = "refuses"
        self.assertRefused("declared `refuses` but neither calls refuse_split_origin")
        self.write(
            "app/two_choices.py",
            """
            import frappe

            def _act_on(scan_name):
                scan = frappe.get_doc("Document Scan", scan_name)
                frappe.new_doc("Journal Entry").insert()

            @frappe.whitelist()
            def choose(scan_name, choice):
                refuse_split_origin(scan_name)
                return _act_on(scan_name)
            """,
        )
        self.assertEqual(self.refused(), [])

    def test_a_new_writer_of_the_channel_or_of_the_claim_is_refused(self):
        self.write(
            "app/upload.py",
            """
            import frappe

            def from_phone(file_url):
                doc = frappe.new_doc("Document Scan")
                doc.intake_channel = "Upload"
                doc.insert()

            def attach(scan, claim):
                frappe.db.set_value("Document Scan", scan, "expense_claim", claim)
            """,
        )
        self.assertRefused("app/upload.py:5: from_phone [channel]", "app/upload.py:9: attach [channel]")

    def test_a_new_patch_that_writes_a_scan_without_exiting_on_is_split_origin_is_refused(self):
        self.write("app/app/patches.txt", "app.app.patches.v2.fill_scans\n")
        body = """
            import frappe

            def execute():
                for name in frappe.get_all("Document Scan", pluck="name"):
                    doc = frappe.get_doc("Document Scan", name)
                    {guard}
                    doc.db_set("currency", "CHF")
            """
        self.write("app/app/patches/v2/fill_scans.py", body.format(guard="pass"))
        self.assertRefused("app/app/patches/v2/fill_scans.py:7: execute [patch]", "not declared")
        self.declare("app/app/patches/v2/fill_scans.py", "execute", "patch", "refuses")
        self.assertRefused("declared `refuses` but no exit on is_split_origin(…) comes before its first write (line 7)")
        self.write("app/app/patches/v2/fill_scans.py", body.format(guard="refuse_split_origin(doc)"))
        self.assertRefused("no exit on is_split_origin(…) comes before its first write")
        self.write(
            "app/app/patches/v2/fill_scans.py",
            body.format(guard="if is_split_origin(doc):\n                        continue"),
        )
        self.assertEqual(self.refused(), [])

    def test_an_applied_patch_registered_after_the_freeze_or_unregistered_is_refused(self):
        self.write("app/app/patches.txt", "app.app.patches.v1.old\n")
        for name in ("old", "new"):
            self.write(
                f"app/app/patches/v1/{name}.py",
                "import frappe\n\ndef execute():\n    frappe.db.sql(\"update `tabDocument Scan` set status = 'x'\")\n",
            )
        self.declare("app/app/patches/v1/old.py", "execute", "patch", "applied-patch", registered_on="2026-05-12")
        self.declare("app/app/patches/v1/new.py", "execute", "patch", "applied-patch", registered_on="2026-12-09")
        self.assertRefused(f"an `applied-patch` needs `{writers.FROZEN}`")
        self.more = {writers.FROZEN: "2026-12-05"}
        refused = self.assertRefused(
            "app/app/patches/v1/new.py execute [patch]: registered on 2026-12-09, after the list of applied patches",
            "app/app/patches/v1/new.py execute [patch]: registered in no patches.txt",
        )
        self.assertEqual(len(refused), 2, refused)
        self.writers[0]["registered_on"] = "12.05.2026"
        self.assertRefused("old.py execute [patch]: `registered_on` is the day its line entered patches.txt")


class TheFrozenListOfAppliedPatches(Repository):
    """With the repository's history: the day of each line, and the list as the first commit froze it."""

    def setUp(self):
        super().setUp()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.write("app/app/patches.txt", "app.app.patches.v1.old\n")
        self.patch("old")
        self.commit("the patch of May", "2026-05-12T09:00:00")
        self.write("app/app/patches.txt", "app.app.patches.v1.old\napp.app.patches.v1.quiet\n")
        self.write("app/app/patches/v1/quiet.py", "def execute():\n    pass\n")
        self.commit("a patch that writes no scan", "2026-06-01T09:00:00")
        self.more = {writers.FROZEN: "2026-12-05"}
        self.declare("app/app/patches/v1/old.py", "execute", "patch", "applied-patch", registered_on="2026-05-12")
        self.configure()
        self.commit("L2: the list of applied patches is frozen", "2026-12-05T18:00:00")

    def git(self, *args, **environment):
        done = subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True,
            text=True,
            env=dict(os.environ, **environment),
            check=True,
        )
        return done.stdout.strip()

    def commit(self, message, date):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)

    def patch(self, name, writes=True):
        body = "frappe.db.sql(\"update `tabDocument Scan` set ocr_status = 'Pending'\")" if writes else "pass"
        self.write(f"app/app/patches/v1/{name}.py", f"import frappe\n\ndef execute():\n    {body}\n")

    def test_the_frozen_list_as_it_was_committed_is_accepted(self):
        self.assertTrue(writers.has_history(self.root))
        self.assertEqual(self.refused(history=None), [])

    def test_an_applied_patch_line_added_after_the_freeze_is_refused(self):
        self.patch("quiet")  # registered in June, before the freeze; it starts writing scans after it
        self.declare("app/app/patches/v1/quiet.py", "execute", "patch", "applied-patch", registered_on="2026-06-01")
        refused = self.assertRefused(
            "app/app/patches/v1/quiet.py execute [patch]: `applied-patch` added after the list was frozen", history=None
        )
        self.assertEqual(len(refused), 1, refused)

    def test_an_applied_patch_dated_otherwise_than_its_line_is_refused(self):
        self.writers[0]["registered_on"] = "2026-04-01"
        self.assertRefused("its line entered app/app/patches.txt on 2026-05-12, not on 2026-04-01", history=None)

    def test_the_day_of_the_freeze_cannot_move(self):
        self.more = {writers.FROZEN: "2026-12-20"}
        self.assertRefused(f"`{writers.FROZEN}` moved from 2026-12-05", history=None)

    def test_a_file_git_does_not_track_is_not_read(self):
        self.write(
            "app/public/app/assets/index-4f2a.js", 'frappe.db.set_value("Document Scan", n, "linked_document", "")\n'
        )
        self.write("app/linker.py", LINKER.format(refusal="pass"))
        tracked = {("app/app/patches/v1/old.py", "execute", "patch")}
        self.assertEqual(self.groups(), tracked)
        self.git("add", "app/linker.py")
        self.assertEqual(self.groups() - tracked, {("app/linker.py", "link_invoice", f) for f in ("link", "processed")})

    def test_a_list_may_lose_a_line(self):
        self.patch("old", writes=False)
        self.writers.clear()
        self.assertEqual(self.refused(history=None), [])


class VerdictsThatContradictTheCode(Repository):
    def test_each_contradiction_is_refused(self):
        self.write(
            "app/contradictions.py",
            """
            import frappe

            def other_doctype(scan, name):
                frappe.db.set_value("Document Scan", scan, "linked_document", name)

            def says_new(scan, name):
                scan.linked_document = name

            def clears(scan, claim):
                frappe.db.set_value("Document Scan", scan, "expense_claim", claim)

            def archives(file_url):
                frappe.get_doc({"doctype": "Document Scan", "intake_channel": "Upload"}).insert()

            def accepted_without_test(file_url):
                frappe.get_doc({"doctype": "Document Scan", "intake_channel": "Scanner"}).insert()

            def accepted_mail(file_url):
                frappe.get_doc({"doctype": "Document Scan", "intake_channel": "Email"}).insert()

            def child(origin):
                frappe.get_doc({"doctype": "Document Scan", "intake_channel": origin.intake_channel}).insert()

            def named(scan):
                frappe.db.set_value("Document Scan", scan, {"linked_document": ""})
            """,
        )
        self.declare("app/contradictions.py", "other_doctype", "link", "not-a-scan")
        self.declare("app/contradictions.py", "says_new", "link", "new-scan")
        self.declare("app/contradictions.py", "clears", "channel", "cleared")
        self.declare("app/contradictions.py", "archives", "channel", "not-accepted")
        self.declare("app/contradictions.py", "accepted_without_test", "channel", "split-accepted")
        self.declare("app/contradictions.py", "accepted_mail", "channel", "split-accepted", test="test_9")
        self.declare("app/contradictions.py", "child", "channel", "inherited")
        self.declare("app/contradictions.py", "named", "link", "not-these-fields")
        refused = self.assertRefused(
            "other_doctype [link]: declared `not-a-scan` but writes a Document Scan",
            "says_new [link]: declared `new-scan` but the function creates no Document Scan",
            "clears [channel]: declared `cleared` but writes a value",
            "archives [channel]: declared `not-accepted` but writes « Upload »",
            "accepted_without_test [channel]: declared `split-accepted` but names no `test`",
            "accepted_mail [channel]: declared `split-accepted` but writes « Email »",
            "child [channel]: declared `inherited` but the function does not name `bundle_split`",
            "named [link]: declared `not-these-fields` but names its fields in clear: linked_document",
        )
        self.assertEqual(len(refused), 8, refused)

    def test_a_declaration_badly_written_is_refused(self):
        self.write("app/linker.py", LINKER.format(refusal="refuse_split_origin(scan)"))
        self.declare("app/linker.py", "link_invoice", ["link", "processed"], "refuses", why="safe")
        self.declare("app/linker.py", "link_invoice", "link", "refuses")
        self.declare("app/linker.py", "link_invoice", "links", "refuses")
        self.declare("app/linker.py", "link_invoice", "processed", "split-accepted")
        self.assertRefused(
            "app/linker.py link_invoice: `why` says in at least 20 characters",
            "app/linker.py link_invoice [link]: declared twice",
            "unknown family « links »",
            "app/linker.py link_invoice [processed]: declared twice",
        )


class TheListOfThePlan(Repository):
    """The writers of § 5.4 and § 5.5, declared as the plan says: nothing is refused."""

    def test_the_writers_of_the_plan_declared_as_the_plan_says_are_accepted(self):
        self.write(
            "theme/mobile.py",
            """
            import frappe

            @frappe.whitelist()
            def create_purchase_invoice(document_scan_name=None, scanned_files=None):
                if document_scan_name:
                    refuse_split_origin(document_scan_name)
                pi = frappe.new_doc("Purchase Invoice")
                pi.insert()
                scan = frappe.get_doc("Document Scan", document_scan_name)
                scan.linked_doctype = "Purchase Invoice"
                scan.linked_document = pi.name
                scan.status = "Processed"
                scan.save()

            @frappe.whitelist()
            def retry_ocr(scan_name):
                refuse_split_origin(scan_name)
                frappe.db.set_value("Document Scan", scan_name, {"linked_document": None, "ocr_status": "Pending"})
            """,
        )
        self.write(
            "theme/delivery_note_scan.py",
            """
            import frappe

            def _scan(document_scan_name):
                doc = frappe.get_doc("Document Scan", document_scan_name)
                refuse_split_origin(doc)
                return doc

            @frappe.whitelist()
            def create_purchase_order_from_scan(document_scan_name):
                scan = _scan(document_scan_name)
                order = frappe.new_doc("Purchase Order")
                order.insert()
                order.submit()
                return order.name
            """,
        )
        self.write(
            "theme/document_scan_link.py",
            """
            import frappe

            def unlink(scan):
                if is_split_origin(scan):
                    return
                scan.db_set({"linked_doctype": None, "linked_document": None, "status": "Pending Action"})
            """,
        )
        self.write(
            "theme/document_scan_kinds.py",
            """
            import frappe

            def on_scan_update(doc, method=None):
                if is_split_origin(doc):
                    return
                doc.db_set("ocr_status", "Completed")
            """,
        )
        self.write(
            "theme/document_scan.py",
            """
            import frappe

            class DocumentScan:
                def bundle_child_trace(self, origin, entry):
                    origin.flags.bundle_child_trace = True
                    origin.db_set("bundle_reading", entry, update_modified=False)

            def process_ocr(scan_name):
                scan = frappe.get_doc("Document Scan", scan_name)
                scan.ocr_status = "Processing"
                frappe.db.set_value("Document Scan", scan_name, "ocr_status", "Completed")
            """,
        )
        self.write(
            "theme/ocr_bundle.py",
            """
            import frappe

            def run(origin, children):
                origin.flags.bundle_split = True
                origin.bundle_reading = '{"state": "split"}'
                origin.status = "Split"
                origin.save()
                for pages in children:
                    frappe.get_doc(
                        {
                            "doctype": "Document Scan",
                            "bundle_of": origin.name,
                            "bundle_pages": pages,
                            "intake_channel": origin.intake_channel,
                            "expense_claim": origin.expense_claim,
                        }
                    ).insert()

            def gate(origin):
                origin.db_set("bundle_reading", '{"state": "skipped"}')

            def undo(origin):
                origin.flags.bundle_undo = True
                origin.bundle_reading = '{"state": "undone"}'
                origin.save()
            """,
        )
        self.write(
            "theme/scanner_ingest.py",
            """
            import frappe

            def ingest(url):
                frappe.get_doc({"doctype": "Document Scan", "source_file": url, "intake_channel": "Scanner"}).insert()
            """,
        )
        self.write(
            "theme/archived_document.py",
            """
            import frappe

            def to_accounting(archive):
                frappe.get_doc({"doctype": "Document Scan", "intake_channel": "Accounting Transfer"}).insert()

            def receive(archive):
                archive.intake_channel = "Manual"
                archive.save()
            """,
        )
        self.write(
            "theme/expense_claim.py",
            """
            import frappe

            def deposit_claim_tickets(c, u):
                ticket = {"doctype": "Document Scan", "intake_channel": "Expense Claim", "expense_claim": c}
                doc = frappe.get_doc(ticket)
                doc.flags.claim_deposit = True
                doc.insert()

            def on_trash(claim, method=None):
                for name in frappe.get_all("Document Scan", filters={"expense_claim": claim.name}, pluck="name"):
                    frappe.get_doc("Document Scan", name).db_set("expense_claim", None)
            """,
        )
        self.write(
            "activity/vehicle_registration.py",
            """
            import frappe

            def create_scan(file_url):
                card = {"doctype": "Document Scan", "intake_channel": "Upload", "document_type": "Car"}
                frappe.get_doc(card).insert()
            """,
        )
        self.write(
            "mint/mint_bank_statement_import.py",
            """
            import frappe

            def on_success(import_doc):
                is_split_origin = frappe.get_attr("theme.document_scan.is_split_origin")
                if is_split_origin(frappe.get_doc("Document Scan", import_doc.document_scan)):
                    return
                frappe.db.set_value("Document Scan", import_doc.document_scan, "status", "Processed")
            """,
        )
        self.write("theme/theme/patches.txt", "theme.theme.patches.v1.reencode\n")
        self.write(
            "theme/theme/patches/v1/reencode.py",
            """
            import frappe

            def execute():
                frappe.db.sql("update `tabDocument Scan` set raw_text = trim(raw_text)")
            """,
        )
        self.write(
            "theme/public/js/document_scan.js",
            """
            frappe.ui.form.on("Document Scan", {
                unlink(frm) {
                    if (frm.doc.bundle_reading) return;
                    frm.set_value("linked_document", "");
                },
            });
            """,
        )
        self.more = {writers.FROZEN: "2026-12-05"}
        declare = self.declare
        declare("theme/mobile.py", "create_purchase_invoice", ["link", "processed", "creates"], "refuses")
        declare("theme/mobile.py", "retry_ocr", ["link", "states"], "refuses")
        declare("theme/delivery_note_scan.py", "create_purchase_order_from_scan", "creates", "refuses")
        declare("theme/document_scan_link.py", "unlink", ["link", "states"], "refuses")
        declare("theme/document_scan_kinds.py", "on_scan_update", "states", "refuses")
        declare("theme/document_scan.py", "DocumentScan.bundle_child_trace", "bundle", "child-trace")
        declare("theme/document_scan.py", "process_ocr", "states", "behind-the-gate")
        declare("theme/ocr_bundle.py", "run", "bundle", "bounds-job")
        declare("theme/ocr_bundle.py", "run", "channel", "inherited")
        declare("theme/ocr_bundle.py", "gate", "bundle", "gate-skipped")
        declare("theme/ocr_bundle.py", "undo", "bundle", "undo")
        declare("theme/scanner_ingest.py", "ingest", "channel", "split-accepted", test="test_9")
        declare("theme/archived_document.py", "to_accounting", "channel", "not-accepted")
        declare("theme/archived_document.py", "receive", "channel", "not-a-scan")
        declare("theme/expense_claim.py", "deposit_claim_tickets", "channel", "split-accepted", test="test_31")
        declare("theme/expense_claim.py", "on_trash", "channel", "cleared")
        declare("activity/vehicle_registration.py", "create_scan", "channel", "excluded-by-kind")
        declare("mint/mint_bank_statement_import.py", "on_success", ["processed", "states"], "refuses")
        declare("theme/theme/patches/v1/reencode.py", "execute", "patch", "applied-patch", registered_on="2026-05-12")
        declare("theme/public/js/document_scan.js", "unlink", "link", "refuses")
        self.assertEqual(self.refused(), [])
        self.assertEqual(len(writers.Survey(self.root).groups), 25)


class TheScript(Repository):
    def test_without_the_file_nothing_is_watched(self):
        self.write("app/linker.py", LINKER.format(refusal="pass"))
        done = self.run_script(configure=False)
        self.assertEqual(
            (done.returncode, done.stdout.strip()), (0, "no .scan-writers.json in this repository: nothing is watched")
        )

    def test_a_refusal_exits_1_and_says_where_and_how(self):
        self.write("app/linker.py", LINKER.format(refusal="pass"))
        done = self.run_script()
        self.assertEqual(done.returncode, 1)
        self.assertIn("app/linker.py:6: link_invoice [link]", done.stdout)
        self.assertIn(
            "2 refusal(s). The rule and the way to declare a writer: the docstring of this check.", done.stdout
        )

    def test_the_inventory_refuses_nothing_and_needs_no_declarations(self):
        self.write("app/linker.py", LINKER.format(refusal="pass"))
        done = self.run_script("--inventory", configure=False)
        self.assertEqual(done.returncode, 0)
        self.assertIn(
            "app/linker.py:6 link_invoice [link] linked_doctype, linked_document (attribute) -> NOT DECLARED",
            done.stdout,
        )
        self.assertIn("2 writer(s): 1 link, 1 processed; 2 not declared", done.stdout)
        listed = json.loads(self.run_script("--inventory", "--json", configure=False).stdout)
        self.assertEqual({item["family"] for item in listed["writers"]}, {"link", "processed"})

    def test_pre_commit_judges_only_when_a_file_may_hold_a_writer(self):
        self.write("app/linker.py", LINKER.format(refusal="pass"))
        self.assertEqual(self.run_script("README.md", "app/style.css").returncode, 0)
        self.assertEqual(self.run_script("README.md", "app/other.py").returncode, 1)
        self.assertEqual(self.run_script(".scan-writers.json").returncode, 1)
        self.assertEqual(self.run_script("app/app/patches.txt").returncode, 1)

    def test_declare_prints_the_declarations_left_to_write(self):
        self.write("app/linker.py", LINKER.format(refusal="refuse_split_origin(scan)"))
        self.declare("app/linker.py", "link_invoice", "link", "refuses")
        todo = json.loads(self.run_script("--declare").stdout)
        self.assertEqual(
            todo,
            [{"file": "app/linker.py", "function": "link_invoice", "family": "processed", "verdict": "", "why": ""}],
        )

    def test_an_unreadable_declaration_file_is_refused(self):
        (self.root / writers.CONFIG).write_text("{not json", encoding="utf-8")
        done = self.run_script(configure=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn(".scan-writers.json is not valid JSON", done.stdout)


class TheWiring(unittest.TestCase):
    """Offered to pre-commit, and run by the reusable CI of the apps where the file is."""

    def test_the_hook_is_offered_to_pre_commit(self):
        hooks = (REPOSITORY / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
        block = hooks.split("- id: check-scan-writers", 1)[1].split("\n- id:", 1)[0]
        self.assertIn("entry: scripts/check_scan_writers.py", block)
        self.assertIn("language: script", block)
        self.assertIn(r"\.scan-writers\.json", block)
        self.assertIn("patches\\.txt", block)

    def test_the_reusable_ci_runs_it_where_the_declarations_are(self):
        workflow = (REPOSITORY / ".github/workflows/frappe-app-ci.yml").read_text(encoding="utf-8")
        job = workflow.split("  scan-writers:", 1)[1].split("\n  # ", 1)[0]
        self.assertIn("if [ ! -f .scan-writers.json ]; then", job)
        self.assertIn("scripts/check_scan_writers.py", job)
        self.assertIn("python3 /tmp/check_scan_writers.py --root .", job)


if __name__ == "__main__":
    unittest.main()
