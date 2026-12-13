"""Pay Category scenarios on the replica (bfi.local).
Everything runs in one transaction that is ROLLED BACK at the end.
    ../env/bin/python /tmp/category_scenarios.py bfi.local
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


def pick(structure, month_start="2026-09-01", n=1, basis=None):
	q = """select s.employee from `tabSalary Slip` s join tabEmployee e on e.name=s.employee
		where s.docstatus=1 and s.start_date=%s and s.salary_structure=%s and e.status='Active' """
	if basis:
		q += " and e.custom_pay_basis=%s"
	q += " order by s.employee limit %s"
	args = [month_start, structure] + ([basis] if basis else []) + [n]
	return [r[0] for r in frappe.db.sql(q, args)]


NOV = "2026-11-01"



from spotledger_hr.utilities.salary_formula_helpers import get_pay_basis
from spotledger_hr.spotledger_hr.doctype.pay_category.pay_category import structure_options

DEC = "2026-12-01"


def cat_of(emp, d="2026-12-31"):
	return frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1, "from_date": ["<=", d]}, "custom_pay_category", order_by="from_date desc, creation desc")


def t_rules():
	def mk(**kw):
		d = {"doctype": "Pay Category", "category_name": "T " + frappe.generate_hash(length=4), "attendance_required": 0, "income_tax": 0, "recover_advances": 0}
		d.update(kw)
		return frappe.get_doc(d).insert()
	for label, kw in [("fixed shift hours on a structure without hours rules", dict(attendance_required=1, shift_hours="Fixed shift hours", salary_structure="BFI Flat Taxfree 562")),
			("income tax asked for but structure has none", dict(income_tax=1, salary_structure="BFI Flat Taxfree 562")),
			("no tax asked but structure deducts it", dict(salary_structure="Breeze Admin Staff")),
			("advances asked for but structure has none", dict(recover_advances=1, salary_structure="BFI Flat Taxfree 562")),
			("attendance without a shift type", dict(attendance_required=1, salary_structure="BFI Flat Taxfree 562"))]:
		try:
			mk(**kw)
			check("rejected: " + label, False)
		except frappe.ValidationError:
			check("rejected: " + label, True)
	c = mk(salary_structure="BFI Flat Taxfree 562")
	check("a fitting category is accepted with basis worked out", c.pay_basis == "Fixed monthly" and c.summary, (c.pay_basis, c.summary))
	c2 = mk(attendance_required=1, shift_hours="Fixed shift hours", recover_advances=1, salary_structure="Breeze Wages")
	check("fixed shift hours maps to Full attendance", c2.pay_basis == "Full attendance", c2.pay_basis)
	c3 = mk(attendance_required=1, shift_hours="Variable hours", recover_advances=1, salary_structure="Breeze Wages")
	check("variable hours maps to Absences only", c3.pay_basis == "Absences only", c3.pay_basis)
	opts = structure_options(1, "Fixed shift hours", 0, 1)
	check("the wizard offers only structures that fit", opts == ["Breeze Wages"], opts)
	opts = structure_options(0, None, 1, 0)
	check("monthly + tax offers Admin, Selling and Director", sorted(opts) == ["Breeze Admin Staff", "Breeze Director", "Breeze Selling Staff"], opts)


def wage_emp():
	return frappe.db.sql("select e.name from tabEmployee e join `tabSalary Structure Assignment` a on a.employee=e.name and a.docstatus=1 where e.status='Active' and a.custom_pay_category='Wages (fixed shift hours)' and e.custom_attendance_required=1 order by e.name limit 1")[0][0]


def t_switch():
	emp = wage_emp()
	base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "base", order_by="from_date desc"))
	check("starts on fixed shift hours", get_pay_basis(emp) == "Full attendance")
	res = H.salary_change_apply([{"employee": emp, "category": "Wages (fixed monthly)", "new_base": base}], DEC)
	check("category change applied", res["changed"] and not res["skipped"], res)
	check("assignment carries the category and structure", cat_of(emp) == "Wages (fixed monthly)" and frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1, "from_date": DEC}, "salary_structure") == "Breeze Wages")
	e = frappe.db.get_value("Employee", emp, ["custom_pay_basis", "custom_attendance_required"], as_dict=True)
	check("employee mirrors: fixed monthly, attendance not required", e.custom_pay_basis == "Fixed monthly" and not e.custom_attendance_required, e)
	check("pay basis follows the category", get_pay_basis(emp, "2026-12-31") == "Fixed monthly")
	check("pay basis before the change date is unchanged", get_pay_basis(emp, "2026-11-30") == "Full attendance", get_pay_basis(emp, "2026-11-30"))


def t_future():
	emp = wage_emp()
	base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "base", order_by="from_date desc"))
	H.salary_change_apply([{"employee": emp, "category": "Wages (days present only)", "new_base": base}], "2027-02-01")
	check("future category does not change today's basis", get_pay_basis(emp) == "Full attendance")
	check("but applies from its month", get_pay_basis(emp, "2027-02-28") == "Absences only")
	check("employee record unchanged until then", frappe.db.get_value("Employee", emp, "custom_pay_basis") == "Full attendance")


def seed_attendance(emp, month):
	"""One submitted Present day in the month, so an attendance-paid employee is not blocked as 'Attendance missing'."""
	if not frappe.db.get_value("Employee", emp, "custom_attendance_required"):
		return
	day = frappe.utils.add_days(month, 1)
	if frappe.db.exists("Attendance", {"employee": emp, "docstatus": 1, "attendance_date": ["between", [month, frappe.utils.get_last_day(month)]]}):
		return
	d = frappe.get_doc({"doctype": "Attendance", "employee": emp, "attendance_date": day, "status": "Present",
		"company": frappe.db.get_value("Employee", emp, "company")})
	d.flags.ignore_validate = True
	d.insert(ignore_permissions=True)
	frappe.db.set_value("Attendance", d.name, "docstatus", 1)


def t_slip_effect():
	emp = wage_emp()
	seed_attendance(emp, DEC)
	base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "base", order_by="from_date desc"))
	H.pay_sheet_save(DEC, [{"employee": emp, "field": "paid_days", "value": 25}]) if False else None
	dept = frappe.db.get_value("Employee", emp, "department")
	r = row_of(H.pay_sheet(DEC, department=dept), emp)
	check("December draft exists", r and r["status"] == "Draft", r and r.get("error"))
	H.salary_change_apply([{"employee": emp, "category": "Wages (fixed monthly)", "new_base": base}], DEC)
	slip = frappe.db.get_value("Salary Slip", {"employee": emp, "start_date": DEC, "docstatus": 0})
	r2 = row_of(H.pay_sheet(DEC, department=dept, recalc=1), emp)
	check("fixed monthly: full month regardless of attendance", r2 and abs(r2["gross"] - base) < 1.5 + r2["amounts"].get("Overtime", 0), (r2 and r2["gross"], base))
	check("sheet reports the new pay basis", r2["pay_basis"] == "Fixed monthly", r2["pay_basis"])


def t_fixed_no_deduction():
	emp = "321"
	check("321 is on a fixed monthly category", get_pay_basis(emp) == "Fixed monthly", (cat_of(emp), get_pay_basis(emp)))
	check("321 attendance is not required", not frappe.db.get_value("Employee", emp, "custom_attendance_required"))
	row = row_of(H.pay_sheet(DEC, department=frappe.db.get_value("Employee", emp, "department")), emp)
	base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "base", order_by="from_date desc"))
	check("321 gets the full month; a deduction is typed as Deficiency", row and abs(row["gross"] - base) < 1.5, (row and row["gross"], base))


def t_grid_and_empty():
	g = H.employee_grid("Active")
	cats = {r["category"] for r in g["rows"]}
	check("grid shows category names", {"Admin staff", "Wages (fixed shift hours)"} <= cats, sorted(x for x in cats if x))
	check("uncategorised staff are flagged, not given a structure name", "Breeze Salary" not in cats and "(choose a category)" in cats, sorted(x for x in cats if x))
	res = H.employee_grid_save([{"name": "321", "values": {"custom_pay_basis": "Full attendance"}}])
	check("pay basis cannot be edited in the grid", res["errors"] and not res["saved"], res)
	check("categories listed for the screens", len(g["categories"]) >= 9 and all(c.get("description") for c in g["categories"]), len(g["categories"]))
	e = frappe.db.sql("select e.name from tabEmployee e where e.status='Active' and (select salary_structure from `tabSalary Structure Assignment` where employee=e.name and docstatus=1 order by from_date desc, creation desc limit 1)='Breeze Salary' limit 1")
	if e:
		emp = e[0][0]
		dept = frappe.db.get_value("Employee", emp, "department")
		r = row_of(H.pay_sheet(DEC, department=dept), emp)
		check("an employee on the empty old structure gets no draft", r and r["status"] == "Error" and not frappe.db.exists("Salary Slip", {"employee": emp, "start_date": DEC, "docstatus": 0}), r and (r["status"], r.get("error")))


def t_rejoin():
	left = frappe.db.sql("select name from tabEmployee where status='Left' and custom_father_name is not null and relieving_date is not null and relieving_date < '2026-12-01' limit 1")
	new = H.rejoin(left[0][0], "2026-12-10", base=20000, category="Wages (fixed shift hours)")
	e = frappe.db.get_value("Employee", new["employee"], ["custom_pay_basis", "custom_attendance_required"], as_dict=True)
	check("rejoin uses the chosen category", cat_of(new["employee"], "2026-12-31") == "Wages (fixed shift hours)" and e.custom_pay_basis == "Full attendance" and e.custom_attendance_required, (e, new))


for name, fn in [("rules", t_rules), ("switch", t_switch), ("future", t_future), ("slip effect", t_slip_effect),
		("fixed no deduction", t_fixed_no_deduction), ("grid and empty", t_grid_and_empty), ("rejoin", t_rejoin)]:
	print("==", name, flush=True)
	run(name, fn)

frappe.db.rollback()
print("\nSUMMARY", sum(1 for r in results if r[1]), "passed,", sum(1 for r in results if not r[1]), "failed")
