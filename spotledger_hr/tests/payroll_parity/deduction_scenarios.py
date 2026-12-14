"""Deduction option and Holiday List scenarios on the replica (bfi.local).
Everything runs in one transaction that is ROLLED BACK at the end.
    ../env/bin/python /tmp/deduction_scenarios.py bfi.local
"""
import sys, traceback
import frappe
from frappe.utils import flt

frappe.init(site=sys.argv[1], sites_path=".")
frappe.connect()
frappe.set_user("Administrator")
frappe.flags.in_test = True
frappe.in_test = True

from spotledger_hr.api import hr_desk as H

results = []


def check(name, cond, detail=""):
	results.append((name, bool(cond), detail))
	print(("PASS " if cond else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""), flush=True)


def run(name, fn):
	sp = "t_" + frappe.generate_hash(length=5)
	frappe.db.savepoint(sp)
	try:
		fn()
	except Exception:
		check(name + " (no exception)", False, traceback.format_exc().splitlines()[-1])
	finally:
		frappe.db.rollback(save_point=sp)


def row_of(sheet, emp):
	return next((r for r in sheet["rows"] if r["employee"] == emp), None)


from frappe.utils import getdate
from spotledger_hr.utilities.holidays import weekly_off_dates
from spotledger_hr.utilities.salary_formula_helpers import deducts_unpaid_days

NOV = "2026-11-01"


def draft_slip(emp, start="2026-11-01", end="2026-11-30"):
	from hrms.payroll.doctype.salary_slip.salary_slip import make_salary_slip_from_salary_structure  # noqa: F401
	row = H._ensure_slip(emp, getdate(start), getdate(end)) if hasattr(H, "_ensure_slip") else None
	return row


def set_cat(emp, cat):
	name = frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "name", order_by="from_date desc, creation desc")
	frappe.db.set_value("Salary Structure Assignment", name, "custom_pay_category", cat)
	from spotledger_hr.utilities.pay_category import sync_employee
	sync_employee(emp)


def t_categories():
	cats = {c.name: c for c in frappe.get_all("Pay Category", fields=["name", "deduct_unpaid_days", "attendance_required", "pay_basis"])}
	check("attendance categories always deduct days not worked", all(c.deduct_unpaid_days for c in cats.values() if c.attendance_required))
	check("new 'days not worked deducted' categories exist", "Flat monthly, days not worked deducted" in cats and "Flat monthly + advances, days not worked deducted" in cats)
	check("plain Flat monthly does not deduct", not cats["Flat monthly"].deduct_unpaid_days)
	new = cats["Flat monthly, days not worked deducted"]
	check("deducting flat category stays fixed monthly (no overtime or short hours)", new.pay_basis == "Fixed monthly" and not new.attendance_required)
	c = frappe.get_doc({"doctype": "Pay Category", "category_name": "Test attendance", "attendance_required": 1, "shift_hours": "Variable hours",
		"income_tax": 0, "recover_advances": 1, "salary_structure": "Breeze Wages", "deduct_unpaid_days": 0}).insert()
	check("an attendance category is saved with deduction on", c.deduct_unpaid_days == 1)


def t_gate():
	emp = "321"
	set_cat(emp, "Flat monthly + advances")
	check("flat category: days not worked not deducted", not deducts_unpaid_days(emp, "2026-11-30"))
	set_cat(emp, "Flat monthly + advances, days not worked deducted")
	check("deducting category: days not worked deducted", deducts_unpaid_days(emp, "2026-11-30"))
	check("pay basis stays fixed monthly", frappe.db.get_value("Employee", emp, "custom_pay_basis") == "Fixed monthly")


def t_lwp_and_absent():
	emp = "321"
	base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "base", order_by="from_date desc, creation desc"))
	for cat, expect in [("Flat monthly + advances", base), ("Flat monthly + advances, days not worked deducted", base * 27 / 30)]:
		set_cat(emp, cat)
		frappe.db.delete("Attendance", {"employee": emp, "attendance_date": ["between", ["2026-11-01", "2026-11-30"]]})
		for d in ("2026-11-10", "2026-11-11", "2026-11-12"):  # Tue-Thu, no holidays
			frappe.get_doc({"doctype": "Attendance", "employee": emp, "attendance_date": d, "status": "On Leave", "leave_type": "Leave Without Pay",
				"docstatus": 1, "company": frappe.db.get_value("Employee", emp, "company")}).insert(ignore_permissions=True)
		dept = frappe.db.get_value("Employee", emp, "department")
		for n in frappe.get_all("Salary Slip", filters={"employee": emp, "start_date": NOV, "docstatus": 0}, pluck="name"):
			frappe.delete_doc("Salary Slip", n, force=1)
		r = next((x for x in H.pay_sheet(NOV, department=dept, recalc=1)["rows"] if x["employee"] == emp), None)
		check(f"3 days unpaid leave: {cat}", r and abs(r["gross"] - expect) < 1.5, r and (r["gross"], expect))


def t_weekly_offs():
	emp = "321"
	sun = weekly_off_dates(emp, "2026-11-01", "2026-11-30")
	check("weekly offs come from the Holiday List (5 Sundays in Nov 2026)", sorted(d.isoformat() for d in sun) == ["2026-11-01", "2026-11-08", "2026-11-15", "2026-11-22", "2026-11-29"], sorted(sun))
	# a list that stops before the period still pays Sundays as weekly off
	check("period beyond the list falls back to Sundays", len(weekly_off_dates(emp, "2027-07-01", "2027-07-31")) == 4)
	# a Saturday weekly-off list is honoured
	hl = frappe.get_doc({"doctype": "Holiday List", "holiday_list_name": "Test Saturday Off", "from_date": "2026-11-01", "to_date": "2026-11-30",
		"weekly_off": "Saturday"})
	hl.get_weekly_off_dates()
	hl.insert()
	frappe.db.set_value("Employee", emp, "holiday_list", hl.name)
	frappe.clear_cache(doctype="Employee")
	offs = weekly_off_dates(emp, "2026-11-01", "2026-11-30")
	check("Saturday weekly off list is honoured", all(d.weekday() == 5 for d in offs) and len(offs) == 4, sorted(offs))
	# no list at all (employee and company): Sunday
	frappe.db.set_value("Employee", emp, "holiday_list", None)
	co = frappe.db.get_value("Employee", emp, "company")
	frappe.db.set_value("Company", co, "default_holiday_list", None)
	frappe.clear_cache(doctype="Employee")
	frappe.clear_cache(doctype="Company")
	check("no Holiday List anywhere: Sunday is the weekly off", len(weekly_off_dates(emp, "2026-11-01", "2026-11-30")) == 5)


def t_defaults():
	active = frappe.db.sql("select count(*) from tabEmployee e where status='Active' and ifnull(holiday_list,'')='' and company='Breeze Frost Industries (Pvt) Limited'")[0][0]
	check("every active BFI employee has a Holiday List", active == 0, active)
	check("company has a default Holiday List", bool(frappe.db.get_value("Company", "Breeze Frost Industries (Pvt) Limited", "default_holiday_list")))


def t_missing_attendance():
	emp = frappe.db.sql("select name from tabEmployee where status='Active' and custom_attendance_required=1 and company='Breeze Frost Industries (Pvt) Limited' limit 1")[0][0]
	dept = frappe.db.get_value("Employee", emp, "department")
	frappe.db.delete("Attendance", {"employee": emp, "attendance_date": ["between", ["2026-12-01", "2026-12-31"]]})
	r = row_of(H.pay_sheet("2026-12-01", department=dept), emp)
	check("no attendance: no salary, row says so", r and r["status"] == "Error" and r.get("att_missing") and "Attendance missing" in (r["error"] or ""), r and r.get("error"))
	post = H.pay_sheet_post("2026-12-01", department=dept)
	check("post leaves the employee out with the reason", any(x["employee"] == emp and "Attendance missing" in x["reason"] for x in post["skipped"]), post["skipped"][:2])
	att = H.pay_sheet_attendance("2026-12-01", employees=[emp])
	check("attendance check reports no check-ins for December", att["through"] is None and att["required"] == 1, att)
	# no rollback here: run() rolls back to its own savepoint, and a full rollback would destroy that savepoint


for name, fn in [("categories", t_categories), ("gate", t_gate), ("lwp", t_lwp_and_absent), ("weekly offs", t_weekly_offs), ("defaults", t_defaults), ("missing attendance", t_missing_attendance)]:
	print("==", name, flush=True)
	run(name, fn)

frappe.db.rollback()
print("\nSUMMARY", sum(1 for r in results if r[1]), "passed,", sum(1 for r in results if not r[1]), "failed")
