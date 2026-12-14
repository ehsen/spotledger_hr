"""Throwaway data for the Peachtree HR GUI tests (peachtree_ui/tests/gui/hr_*.test.mjs).

    bench --site bfi.local execute spotledger_hr.tests.gui_fixture.setup      -> JSON with the names created
    bench --site bfi.local execute spotledger_hr.tests.gui_fixture.teardown   -> removes everything created/left by the tests

Everything is recognisable by the prefix "GUI Test": two departments, a handful of employees (and any employee
that Rejoin copies from them), their salary assignments, attendance, check-ins, slips, Payroll Entries and the
Journal Entries a posting made. The Pay Employees sheet is always opened for the "GUI Test Dept" department, so
real employees' drafts are never touched."""
import json

import frappe
from frappe.utils import add_days, get_first_day, getdate, today

PREFIX = "GUI Test"
COMPANY = "Breeze Frost Industries (Pvt) Limited"
MONTH = None  # the month the tests pay: the current one (drafts exist only from the latest payroll month on)


def _month():
	return str(get_first_day(getdate(today())))


def _dept(name):
	full = f"{name} - BFI"
	if not frappe.db.exists("Department", full):
		frappe.get_doc({"doctype": "Department", "department_name": name, "company": COMPANY,
			"parent_department": "All Departments"}).insert(ignore_permissions=True)
	return full


def _employee(first, dept, category, base, joined, rule=None):
	from spotledger_hr.utilities.pay_category import sync_employee
	cat = frappe.get_doc("Pay Category", category)
	e = frappe.get_doc({"doctype": "Employee", "first_name": first, "last_name": "", "employee_name": first,
		"gender": "Male", "date_of_birth": "1990-01-01", "date_of_joining": joined, "company": COMPANY, "status": "Active",
		"department": dept, "custom_father_name": "GUI Father", "cell_number": "03001234567"})
	e.insert(ignore_permissions=True)
	from spotledger_hr.api.hr_desk import _tax_slab
	a = frappe.get_doc({"doctype": "Salary Structure Assignment", "employee": e.name, "salary_structure": cat.salary_structure,
		"from_date": joined, "base": base, "company": COMPANY, "custom_pay_category": category,
		"income_tax_slab": _tax_slab(e.name, cat.salary_structure)})
	a.insert(ignore_permissions=True)
	a.submit()
	sync_employee(e.name)
	if rule:
		frappe.db.set_value("Employee", e.name, "custom_attendance_rule", rule)
	return e.name


def setup(month=None):
	frappe.set_user("Administrator")
	teardown()  # a failed earlier run must not leave anything behind
	d1, d2 = _dept(PREFIX + " Dept"), _dept(PREFIX + " Dept 2")
	joined = "2026-01-01"
	out = {"month": month or _month(), "dept": d1, "dept2": d2, "employees": {}}
	emp = out["employees"]
	emp["flat"] = _employee(PREFIX + " Flat", d1, "Flat monthly", 30000, joined)
	emp["wages"] = _employee(PREFIX + " Wages", d1, "Wages (days present only)", 24000, joined, "RegularProfile")
	emp["noatt"] = _employee(PREFIX + " NoAtt", d1, "Wages (days present only)", 24000, joined, "RegularProfile")
	emp["mover"] = _employee(PREFIX + " Mover", d1, "Flat monthly", 20000, joined)
	emp["leaver"] = _employee(PREFIX + " Leaver", d1, "Flat monthly", 18000, joined)
	# someone who left last month (for Rejoin), with a card ID that Rejoin has to move to the new record
	emp["gone"] = _employee(PREFIX + " Gone", d1, "Flat monthly", 18000, joined)
	frappe.db.set_value("Employee", emp["gone"], {"status": "Left", "relieving_date": "2026-11-30", "attendance_device_id": "GUIGONE1"})
	# check-ins for the wages employee on Mon-Sat of the first days: Generate attendance turns them into Present days
	start = getdate(out["month"])
	days = []
	d = start
	while d < getdate(today()) and len(days) < 9:
		if d.weekday() != 6:
			days.append(d)
		d = add_days(d, 1)
	for day in days:
		for hh, typ in ((9, "IN"), (18, "OUT")):
			c = frappe.get_doc({"doctype": "Employee Checkin", "employee": emp["wages"], "log_type": typ,
				"time": f"{day} {hh:02d}:00:00", "custom_attendance_date": str(day)})
			c.insert(ignore_permissions=True)
	out["checkin_days"] = [str(x) for x in days]
	frappe.db.commit()
	print(json.dumps(out))
	return out


def _all_employees():
	return frappe.get_all("Employee", filters={"employee_name": ["like", PREFIX + "%"]}, pluck="name")


def _try(fn, *a, **k):
	try:
		fn(*a, **k)
		return True
	except Exception:
		frappe.db.rollback()
		return False


def _purge(doctype, name):
	"""delete a (cancelled) voucher together with the ledger rows it left behind"""
	_try(frappe.delete_doc, doctype, name, force=1, ignore_permissions=True)
	for t in ("GL Entry", "Payment Ledger Entry"):
		frappe.db.sql(f"delete from `tab{t}` where voucher_no=%s", name)


def teardown():
	frappe.set_user("Administrator")
	emps = _all_employees()
	depts = [d for d in frappe.get_all("Department", filters={"department_name": ["like", PREFIX + "%"]}, pluck="name")]
	# payments made to the test people (advances): by name, so they are found even after the employee is gone
	for pe in frappe.get_all("Payment Entry", {"party_name": ["like", PREFIX + "%"]}, pluck="name"):
		doc = frappe.get_doc("Payment Entry", pe)
		if doc.docstatus == 1:
			_try(doc.cancel)
		_purge("Payment Entry", pe)
	if emps:
		E = {"employee": ["in", emps]}
		# advances: payments, deductions, additional salaries
		for dt in ("Employee Advance Deduction",):
			for n in frappe.get_all(dt, E, pluck="name"):
				doc = frappe.get_doc(dt, n)
				if doc.docstatus == 1:
					_try(doc.cancel)
				_try(frappe.delete_doc, dt, n, force=1, ignore_permissions=True)
		for n in frappe.get_all("Employee Advance", E, pluck="name"):
			for pe in frappe.get_all("Payment Entry", {"party": ["in", emps]}, pluck="name"):
				doc = frappe.get_doc("Payment Entry", pe)
				if doc.docstatus == 1:
					_try(doc.cancel)
			doc = frappe.get_doc("Employee Advance", n)
			if doc.docstatus == 1:
				_try(doc.cancel)
			_try(frappe.delete_doc, "Employee Advance", n, force=1, ignore_permissions=True)
		for n in frappe.get_all("Additional Salary", E, pluck="name"):
			doc = frappe.get_doc("Additional Salary", n)
			if doc.docstatus == 1:
				_try(doc.cancel)
			_try(frappe.delete_doc, "Additional Salary", n, force=1, ignore_permissions=True)
		# slips, then their Payroll Entries and Journal Entries
		slips = frappe.get_all("Salary Slip", E, ["name", "docstatus", "payroll_entry", "journal_entry"])
		pes = {s.payroll_entry for s in slips if s.payroll_entry}
		jes = {s.journal_entry for s in slips if s.journal_entry}
		for pe in frappe.get_all("Payroll Entry", {"department": ["in", depts or ["-"]]}, pluck="name"):
			pes.add(pe)
		for s in slips:
			frappe.db.set_value("Salary Slip", s.name, {"payroll_entry": None, "journal_entry": None}, update_modified=False)
			doc = frappe.get_doc("Salary Slip", s.name)
			if doc.docstatus == 1:
				doc.flags.ignore_links = True
				_try(doc.cancel)
		for je in jes | set(frappe.get_all("Journal Entry", {"user_remark": ["like", "%" + "|".join(pes or ["-"]) + "%"]}, pluck="name")):
			doc = frappe.get_doc("Journal Entry", je)
			if doc.docstatus == 1:
				doc.flags.ignore_links = True
				_try(doc.cancel)
		for je in jes:
			_purge("Journal Entry", je)
		for pe in pes:
			frappe.db.set_value("Payroll Entry", pe, {"docstatus": 0}, update_modified=False)
			_try(frappe.delete_doc, "Payroll Entry", pe, force=1, ignore_permissions=True, ignore_missing=True)
		for s in slips:
			_try(frappe.delete_doc, "Salary Slip", s.name, force=1, ignore_permissions=True)
		for dt in ("Attendance", "Employee Checkin"):
			for n in frappe.get_all(dt, E, ["name", "docstatus"]):
				if dt == "Attendance" and n.docstatus == 1:
					_try(frappe.get_doc(dt, n.name).cancel)
				_try(frappe.delete_doc, dt, n.name, force=1, ignore_permissions=True)
		for dt in ("Salary Structure Assignment", "Holiday List Assignment"):
			f = E if dt == "Salary Structure Assignment" else {"assigned_to": ["in", emps]}
			for n in frappe.get_all(dt, f, ["name", "docstatus"]):
				if n.docstatus == 1:
					_try(frappe.get_doc(dt, n.name).cancel)
				_try(frappe.delete_doc, dt, n.name, force=1, ignore_permissions=True)
		for dt, fld in (("Department Transfer", "employee"), ("Employee Pay Override", "employee")):
			if frappe.db.exists("DocType", dt):
				for n in frappe.get_all(dt, {fld: ["in", emps]}, pluck="name"):
					_try(frappe.delete_doc, dt, n, force=1, ignore_permissions=True)
		# rejoin links the employees to each other: break the links first
		frappe.db.sql("update tabEmployee set custom_previous_employee=null where name in %s", (emps,))
		for n in emps:
			_try(frappe.delete_doc, "Employee", n, force=1, ignore_permissions=True)
	# masters the Holiday List / Payroll Year / Income Tax Slab tests create
	for dt in ("Holiday List", "Fiscal Year", "Income Tax Slab"):
		for n in frappe.get_all(dt, {"name": ["like", PREFIX + "%"]}, ["name", "docstatus"] if dt == "Income Tax Slab" else ["name"]):
			if n.get("docstatus") == 1:
				_try(frappe.get_doc(dt, n.name).cancel)
			_try(frappe.delete_doc, dt, n.name, force=1, ignore_permissions=True)
	for d in sorted(depts, key=lambda x: -len(x)):
		_try(frappe.delete_doc, "Department", d, force=1, ignore_permissions=True)
	frappe.db.commit()
	left = {"masters": [n for dt in ("Holiday List", "Fiscal Year", "Income Tax Slab") for n in frappe.get_all(dt, {"name": ["like", PREFIX + "%"]}, pluck="name")],
		"employees": _all_employees(), "departments": frappe.get_all("Department", {"department_name": ["like", PREFIX + "%"]}, pluck="name")}
	print(json.dumps({"left": left}))
	return {"left": left}


if __name__ == "__main__":
	import sys
	frappe.init(site="bfi.local", sites_path=".")
	frappe.connect()
	frappe.flags.in_test = True
	if sys.argv[1] == "exists":  # exists "Journal Entry:ABC" ... -> the ones still in the database
		print(json.dumps({"still": [a for a in sys.argv[2:] if frappe.db.exists(*a.split(":", 1))]}))
	else:
		{"setup": setup, "teardown": teardown}[sys.argv[1]]()
	frappe.db.commit()
	frappe.destroy()
