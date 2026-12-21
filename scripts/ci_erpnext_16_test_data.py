"""The test data of ERPNext on a new Frappe 16 site, for the suite of an app that is not ERPNext.

Run by the build + tests jobs of frappe-app-ci.yml when a caller asks for `frappe_major`, from the `sites` folder of the
bench:  ../env/bin/python ci_erpnext_16_test_data.py test_site

On Frappe 15 the workflow calls erpnext.setup.utils.before_tests: the setup wizard (a company, warehouse types, a fiscal
year), every role to Administrator, the defaults of the tests. The records of the tests themselves (_Test Company, _Test
Item…) come from the test_records.json files, which the test runner reads. ERPNext 16 removed both: its own suite makes
everything in BootStrapTestData, from a class that only its own tests inherit. The suite of another app then finds a site
with no company and no record. This does the two in the order of Frappe 15.
"""

import os
import sys


def wizard(year):
    """What before_tests of ERPNext 15 gave the setup wizard: the site of a Frappe 16 run starts as the other one does."""
    return {
        "currency": "USD",
        "full_name": "Test User",
        "company_name": "Wind Power LLC",
        "timezone": "America/New_York",
        "company_abbr": "WP",
        "industry": "Manufacturing",
        "country": "United States",
        "fy_start_date": f"{year}-01-01",
        "fy_end_date": f"{year}-12-31",
        "language": "english",
        "company_tagline": "Testing",
        "email": "test@erpnext.com",
        "password": "test",
        "chart_of_accounts": "Standard",
    }


def make(site):
    import frappe

    frappe.init(site=site, sites_path=".")
    frappe.connect()
    try:
        frappe.flags.in_test = True
        frappe.in_test = True
        frappe.set_user("Administrator")
        if not frappe.db.a_row_exists("Company"):
            from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

            setup_complete(wizard(frappe.utils.now_datetime().year))
        frappe.db.commit()

        from erpnext.tests.utils import BootStrapTestData

        BootStrapTestData()
        frappe.db.commit()

        roles = set(frappe.get_all("Role", pluck="name")) - set(frappe.permissions.AUTOMATIC_ROLES)
        frappe.get_doc("User", "Administrator").add_roles(*sorted(roles))
        # set_defaults_for_tests of our ERPNext 15: a customer group that is not a group, the root territory
        defaults = {
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name", order_by="lft asc"),
            "territory": frappe.db.get_value("Territory", {"parent_territory": ("is", "not set")}, "name"),
        }
        frappe.db.set_single_value("Selling Settings", defaults)
        for key, value in defaults.items():
            frappe.db.set_default(key, value)
        frappe.db.set_single_value("Stock Settings", "auto_insert_price_list_rate_if_missing", 0)
        frappe.db.commit()
        frappe.clear_cache()
        print("companies:", ", ".join(frappe.get_all("Company", pluck="name")))
    finally:
        frappe.destroy()


if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.path.isdir(sys.argv[1]):
        sys.exit("usage, from the sites folder of a bench: ci_erpnext_16_test_data.py <site>")
    make(sys.argv[1])
