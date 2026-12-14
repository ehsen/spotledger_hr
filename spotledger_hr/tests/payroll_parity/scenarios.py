"""Scenario tests for the pay sheet / salary change / exit APIs on the replica (bfi.local).
Everything runs in one transaction that is ROLLED BACK at the end.
    ../env/bin/python /tmp/scenarios.py bfi.local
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


# 1 -------------------------------------------------------------- posted months reproduce on the sheet
def t_posted_sheet():
	sh = H.pay_sheet("2026-09-01")
	bad = []
	for r in sh["rows"]:
		if r["status"] != "Posted":
			continue
		net = frappe.db.get_value("Salary Slip", r["slip"], "net_pay")
		if abs(flt(net) - flt(r["net"])) > 0.5:
			bad.append(r["employee"])
	check("sheet shows posted September slips unchanged", not bad and sh["posted"] > 100, f"posted={sh['posted']} bad={bad[:3]}")
	before = frappe.db.count("Salary Slip", {"start_date": "2026-09-01", "docstatus": 0})
	H.pay_sheet("2026-09-01")
	check("opening a finished month creates no drafts", frappe.db.count("Salary Slip", {"start_date": "2026-09-01", "docstatus": 0}) == before == 0, before)
	cols = [c["key"] for c in sh["columns"]["earnings"]] + [c["key"] for c in sh["columns"]["deductions"]]
	check("columns follow structure components", "Salary" in cols and "Deficiency" in cols and "Advances" in cols, cols)


# 2 -------------------------------------------------------------- fixed salary: overrides, proration
def t_fixed_overrides():
	emp = pick("Breeze Admin Staff")[0]
	base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1, "from_date": ["<=", NOV]}, "base", order_by="from_date desc"))
	sh = H.pay_sheet(NOV, department=frappe.db.get_value("Employee", emp, "department"))
	r = row_of(sh, emp)
	check("Nov draft created, full month for fixed staff", r and r["status"] == "Draft" and abs(r["gross"] - base) < 1, r and (r["gross"], base))
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "paid_days", "value": 32, "reason": "2 extra days"}])
	r = row_of(H.pay_sheet(NOV, department=frappe.db.get_value("Employee", emp, "department")), emp)
	check("extra days pay more than the month (32 of 30)", abs(r["gross"] - base * 32 / 30) < 1.5, (r["gross"], base * 32 / 30))
	check("extra days: absent days not negative", frappe.db.get_value("Salary Slip", r["slip"], "absent_days") >= 0)
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "paid_days", "value": 20}])
	r = row_of(H.pay_sheet(NOV, department=frappe.db.get_value("Employee", emp, "department")), emp)
	check("fewer days prorates fixed salary (20 of 30)", abs(r["gross"] - base * 20 / 30) < 1.5, (r["gross"], base * 20 / 30))
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "paid_days", "value": None}])
	# a fixed salary only loses pay to Deficiency when its Pay Category says days not worked are deducted
	cat = frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "custom_pay_category", order_by="from_date desc")
	res = H.pay_sheet_save(NOV, [{"employee": emp, "field": "deficiency_days", "value": 2}])
	check("category without 'deduct days not worked' refuses typed Deficiency", res["errors"] and "does not deduct" in res["errors"][0]["error"], res["errors"][:1])
	frappe.db.set_value("Pay Category", cat, "deduct_unpaid_days", 1)
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "deficiency_days", "value": 2}])
	r = row_of(H.pay_sheet(NOV, department=frappe.db.get_value("Employee", emp, "department"), recalc=1), emp)
	exp = round(base / 30 * 2)
	check("Deficiency by days = salary/30 x days", abs(r["amounts"].get("Deficiency", 0) - exp) <= 1 and abs(r["net"] - (r["gross"] - r["deductions"])) <= 1.5 and r["deductions"] >= exp, (r["amounts"].get("Deficiency"), exp, r["net"], r["deductions"]))
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "deficiency_amount", "value": 1234}])
	r = row_of(H.pay_sheet(NOV, department=frappe.db.get_value("Employee", emp, "department"), recalc=1), emp)
	check("Deficiency amount wins over days, survives recalculation", abs(r["amounts"].get("Deficiency", 0) - 1234) <= 0.5, r["amounts"].get("Deficiency"))
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "deficiency_amount", "value": None}, {"employee": emp, "field": "deficiency_days", "value": None}])
	r = row_of(H.pay_sheet(NOV, department=frappe.db.get_value("Employee", emp, "department"), recalc=1), emp)
	check("clearing overrides restores the calculated pay", abs(r["gross"] - base) < 1 and not r["amounts"].get("Deficiency"), (r["gross"], r["amounts"].get("Deficiency")))
	# component amount override via Additional Salary
	comp_label = "Salary"
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "amount:" + comp_label, "value": 50000}])
	r = row_of(H.pay_sheet(NOV, department=frappe.db.get_value("Employee", emp, "department")), emp)
	check("typed component amount overrides the structure amount", abs(r["amounts"].get("Salary", 0) - 50000) < 1, r["amounts"].get("Salary"))
	res = H.pay_sheet_save(NOV, [{"employee": emp, "field": "amount:Advances", "value": 5}])
	check("Advances cannot be typed on the sheet", res["errors"], res["errors"][:1])


# 3 -------------------------------------------------------------- pay basis: fixed ignores absences
def t_pay_basis():
	rows = frappe.db.sql("""select s.employee from `tabSalary Slip` s join tabEmployee e on e.name=s.employee
		where s.docstatus=1 and s.start_date='2026-09-01' and s.salary_structure='Breeze Wages' and s.absent_days>=3
		and e.custom_pay_basis='Full attendance' order by s.employee limit 1""")
	emp = rows[0][0]
	slip = frappe.db.get_value("Salary Slip", {"employee": emp, "start_date": "2026-09-01", "docstatus": 1})
	before = frappe.db.get_value("Salary Slip", slip, ["payment_days", "gross_pay"], as_dict=True)
	# the Pay Category on the assignment decides the basis now: move this employee to the fixed-monthly category
	frappe.db.set_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "custom_pay_category", "Wages (fixed monthly)")
	frappe.db.set_value("Employee", emp, "custom_pay_basis", "Fixed monthly")
	frappe.clear_document_cache("Employee", emp)
	doc = frappe.get_doc("Salary Slip", slip)
	doc.set("earnings", []); doc.set("deductions", [])
	doc.validate()
	check("Fixed monthly ignores recorded absences", doc.payment_days == 30 and doc.payment_days > before.payment_days, (before.payment_days, "->", doc.payment_days))


# 4 -------------------------------------------------------------- joiner and leaver proration, all categories
def t_join_leave():
	for structure in ("Breeze Admin Staff", "Breeze Director", "BFI Flat Taxfree Base with Advances", "Breeze Wages"):
		emp = pick(structure)[0]
		dept = frappe.db.get_value("Employee", emp, "department")
		base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1, "from_date": ["<=", NOV]}, "base", order_by="from_date desc"))
		frappe.db.set_value("Employee", emp, "relieving_date", "2026-11-20")
		frappe.clear_document_cache("Employee", emp)
		r = row_of(H.pay_sheet(NOV, department=dept, recalc=1), emp)
		gross = r["gross"] if r else None
		basis = frappe.db.get_value("Employee", emp, "custom_pay_basis")
		# attendance can reduce wage staff further; fixed staff never
		if basis == "Fixed monthly":
			check(f"{structure}: leaver on 20th pays 20/30", r and abs(gross - base * 20 / 30) < 1.5, (gross, base * 20 / 30))
		else:
			check(f"{structure}: leaver on 20th pays at most 20/30", r and gross <= base * 20 / 30 + 1.5, (gross, base * 20 / 30))
		frappe.db.set_value("Employee", emp, "relieving_date", None)


# 5 -------------------------------------------------------------- wages: hours override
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


def t_hours():
	emp = pick("Breeze Wages", n=1, basis="Full attendance")[0]
	seed_attendance(emp, NOV)
	dept = frappe.db.get_value("Employee", emp, "department")
	r0 = row_of(H.pay_sheet(NOV, department=dept), emp)
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "overtime_hours", "value": 10}])
	r1 = row_of(H.pay_sheet(NOV, department=dept), emp)
	rate = flt(frappe.get_doc("Salary Slip", r1["slip"])._hourly_rate())
	rule = frappe.db.get_value("Employee", emp, "custom_attendance_rule")
	mult = flt(frappe.db.get_value("Attendance Rule", rule, "overtime_multiplier")) if rule else 1.5
	check("typed overtime hours drive the Overtime column", abs(r1["amounts"].get("Overtime", 0) - round(10 * rate * mult)) <= 1, (r1["amounts"].get("Overtime"), round(10 * rate * mult)))
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "short_hours", "value": 3}])
	r2 = row_of(H.pay_sheet(NOV, department=dept), emp)
	check("typed short hours drive Deficiency", abs(r2["amounts"].get("Deficiency", 0) - round(3 * rate)) <= 1, (r2["amounts"].get("Deficiency"), round(3 * rate)))
	H.pay_sheet_save(NOV, [{"employee": emp, "field": "deficiency_days", "value": 1}])
	r3 = row_of(H.pay_sheet(NOV, department=dept), emp)
	base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1, "from_date": ["<=", NOV]}, "base", order_by="from_date desc"))
	res = H.pay_sheet_save(NOV, [{"employee": emp, "field": "amount:Advances", "value": 5}])
	check("Advances cannot be typed on the sheet (wage staff)", res["errors"] and "Advance" in res["errors"][0]["error"], res["errors"][:1])
	check("typed Deficiency days override short hours for wage staff", abs(r3["amounts"].get("Deficiency", 0) - round(base / 30)) <= 1, (r3["amounts"].get("Deficiency"), round(base / 30)))


# 6 -------------------------------------------------------------- salary changes
def t_salary_change():
	emp = pick("Breeze Admin Staff")[0]
	pv = H.salary_change_preview([{"employee": emp}], "2026-09-01", "percent", 10)
	check("change in an already posted month is blocked", pv["rows"][0]["blocked"], pv["rows"][0]["blocked"])
	old = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "base", order_by="from_date desc"))
	pv = H.salary_change_preview([{"employee": emp}], "2026-12-01", "percent", 10)
	check("preview computes +10%", abs(pv["rows"][0]["new_base"] - round(old * 1.1)) <= 1 and not pv["rows"][0]["blocked"], pv["rows"][0])
	res = H.salary_change_apply([{"employee": emp}], "2026-12-01", "percent", 10)
	check("apply creates assignment from December", len(res["changed"]) == 1, res)
	a = frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1, "from_date": "2026-12-01"}, "base")
	check("new assignment carries the new base", a and abs(a - round(old * 1.1)) <= 1, a)
	check("November unaffected by December raise", abs(flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1, "from_date": ["<=", NOV]}, "base", order_by="from_date desc")) - old) < 1)
	res = H.salary_change_apply([{"employee": emp, "new_base": old * 1.2}], "2026-12-01")
	check("re-pricing the same month replaces it", len(res["changed"]) == 1 and frappe.db.count("Salary Structure Assignment", {"employee": emp, "docstatus": 1, "from_date": "2026-12-01"}) == 1, res)
	hist = H.salary_history(emp)
	check("history lists the change", hist and str(hist[0].from_date) == "2026-12-01", hist[:1])


# 7 -------------------------------------------------------------- grid
def t_grid():
	g = H.employee_grid()
	check("grid returns active employees with salary", len(g["rows"]) > 100 and any(r["base"] for r in g["rows"]), len(g["rows"]))
	emp = g["rows"][0]["name"]
	res = H.employee_grid_save([{"name": emp, "values": {"cell_number": "0300-1234567"}}])
	check("grid save changes an editable field", res["saved"] == [emp] and frappe.db.get_value("Employee", emp, "cell_number") == "0300-1234567", res)
	res = H.employee_grid_save([{"name": emp, "values": {"custom_pay_basis": "Nonsense"}}, {"name": emp, "values": {"status": "Left"}}])
	check("grid rejects bad values and non-editable fields", len(res["errors"]) == 2, res["errors"])


# 8 -------------------------------------------------------------- posting
def t_post():
	dept = "Breeze Directors - BFI"
	sh = H.pay_sheet(NOV, department=dept)
	n = sh["drafts"]
	net = sh["totals"]["net"]
	res = H.pay_sheet_post(NOV, department=dept)
	p = res["posted"][0] if res["posted"] else {}
	check("post submits every draft in the department", p.get("submitted") == n and not res["skipped"], (p, res["skipped"]))
	jv = p.get("journal_entry")
	check("accrual journal entry created", bool(jv), jv)
	if jv:
		d = frappe.db.sql("select sum(debit), sum(credit) from `tabJournal Entry Account` where parent=%s", jv)[0]
		check("journal entry balances", abs(flt(d[0]) - flt(d[1])) < 0.5, d)
		pay = flt(frappe.db.sql("select sum(credit_in_account_currency) from `tabJournal Entry Account` where parent=%s and account like '%%Payroll Payable%%'", jv)[0][0])
		check("Payroll Payable credit equals total net pay", abs(pay - net) < 1, (pay, net))
	sh2 = H.pay_sheet(NOV, department=dept)
	check("sheet shows the department as posted", sh2["posted"] == n and sh2["drafts"] == 0, (sh2["posted"], sh2["drafts"]))
	emp = sh2["rows"][0]["employee"]
	res = H.pay_sheet_save(NOV, [{"employee": emp, "field": "paid_days", "value": 10}])
	check("posted rows cannot be edited", res["errors"], res["errors"][:1])


# 9 -------------------------------------------------------------- leaver flow and rejoin
def t_exit_rejoin():
	dept = "Breeze Directors - BFI"
	emp = pick("Breeze Director")[0]
	base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": emp, "docstatus": 1}, "base", order_by="from_date desc"))
	pv = H.end_employment_preview(emp, "2026-11-20")
	check("exit preview estimates final pay", pv["final_pay"] and abs(pv["final_pay"]["estimate"] - round(base * 20 / 30)) <= 1, pv["final_pay"])
	res = H.end_employment(emp, "2026-11-20", "Resigned")
	check("end employment sets the last day, stays Active until final payroll", res["status"] == "Active" and str(res["relieving_date"]) == "2026-11-20", res)
	r = row_of(H.pay_sheet(NOV, department=dept), emp)
	check("final month prorated on the sheet", r and abs(r["gross"] - base * 20 / 30) < 1.5, (r and r["gross"], base * 20 / 30))
	H.pay_sheet_post(NOV, department=dept)
	check("employee becomes Left once final payroll is posted", frappe.db.get_value("Employee", emp, "status") == "Left")
	nxt = H.pay_sheet("2026-12-01", department=dept)
	check("a Left employee is not on the next month's sheet", row_of(nxt, emp) is None)
	new = H.rejoin(emp, "2026-12-15")
	check("rejoin makes a new employee record linked to the old one", new["employee"] != emp and frappe.db.get_value("Employee", new["employee"], "custom_previous_employee") == emp and frappe.db.get_value("Employee", new["employee"], "status") == "Active", new)
	r = row_of(H.pay_sheet("2026-12-01", department=dept), new["employee"])
	check("rejoiner prorated from the joining day (17 of 31)", r and abs(r["gross"] - base * 17 / 31) < 1.5, (r and (r["gross"], r["status"], r.get("error"), r["amounts"]), base * 17 / 31))
	try:
		H.rejoin(new["employee"], "2027-01-01")
		check("cannot rejoin someone who has not left", False)
	except frappe.ValidationError:
		check("cannot rejoin someone who has not left", True)


# 10 ------------------------------------------------------------- existing October drafts load
def t_october():
	sh = H.pay_sheet("2026-10-01")
	check("October sheet loads existing drafts and posted rows", sh["drafts"] + sh["posted"] > 100, (sh["drafts"], sh["posted"], sh["errors"]))
	errs = [(r["employee"], r["error"]) for r in sh["rows"] if r["status"] == "Error"]
	print("   october error rows:", errs[:6])


for name, fn in [("posted sheet", t_posted_sheet), ("fixed overrides", t_fixed_overrides), ("pay basis", t_pay_basis),
		("join/leave", t_join_leave), ("hours", t_hours), ("salary change", t_salary_change), ("grid", t_grid),
		("post", t_post), ("exit/rejoin", t_exit_rejoin), ("october", t_october)]:
	print("==", name, flush=True)
	run(name, fn)

frappe.db.rollback()
print("\nSUMMARY", sum(1 for r in results if r[1]), "passed,", sum(1 for r in results if not r[1]), "failed")
