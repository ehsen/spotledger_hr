"""Department transfer scenarios on the replica (bfi.local).
Everything runs in one transaction that is ROLLED BACK at the end.
    ../env/bin/python /tmp/transfer_scenarios.py bfi.local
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



from spotledger_hr.utilities.department_split import split_percentages, segments

DIRS, STAFF = "Breeze Directors - BFI", "Breeze Staff - BFI"
NOV = "2026-11-01"
MOVE = "2026-11-16"


def mover():
	return pick("Breeze Director")[0]


def t_basic():
	emp = mover()
	H.pay_sheet(NOV, department=DIRS)
	slip = frappe.db.get_value("Salary Slip", {"employee": emp, "start_date": NOV, "docstatus": 0})
	pv = H.transfer_preview([emp], STAFF, MOVE)
	row = pv["rows"][0]
	days = {s["department"]: s["days"] for s in row["split"]}
	check("preview: 15 days in each department", days == {DIRS: 15, STAFF: 15}, days)
	check("preview: amounts add up to the slip", abs(sum(s["gross"] for s in row["split"]) - frappe.db.get_value("Salary Slip", slip, "gross_pay")) < 0.01)
	res = H.transfer_apply([emp], STAFF, MOVE, "test")
	check("transfer applied", res["done"] == [emp] and not res["failed"], res)
	check("employee shows the new department", frappe.db.get_value("Employee", emp, "department") == STAFF)
	check("draft slip follows the new department", frappe.db.get_value("Salary Slip", slip, "department") == STAFF, frappe.db.get_value("Salary Slip", slip, "department"))
	check("still exactly one slip for the month", frappe.db.count("Salary Slip", {"employee": emp, "start_date": NOV, "docstatus": ["<", 2]}) == 1)
	check("split is 50/50", split_percentages(emp, NOV, "2026-11-30") == {DIRS: 50.0, STAFF: 50.0}, split_percentages(emp, NOV, "2026-11-30"))
	check("December has no split", split_percentages(emp, "2026-12-01", "2026-12-31") == {})
	check("October has no split", split_percentages(emp, "2026-10-01", "2026-10-31") == {})
	rep = H.department_cost(NOV)
	moved = [m for m in rep["moved"] if m["employee"] == emp]
	check("cost report shows the mover shared", moved and {p["department"] for p in moved[0]["parts"]} == {DIRS, STAFF}, moved)
	tot = frappe.db.sql("select sum(gross_pay) from `tabSalary Slip` where start_date=%s and docstatus<2", NOV)[0][0]
	check("cost report totals equal the slips' gross", abs(rep["total_gross"] - flt(tot)) < 0.05, (rep["total_gross"], tot))
	hist = H.transfer_history(emp)
	check("history lists the move and allows undo", hist and hist[0]["can_undo"] and hist[0]["from_department"] == DIRS, hist[:1])
	H.transfer_undo(hist[0]["name"])
	check("undo puts the employee back", frappe.db.get_value("Employee", emp, "department") == DIRS and not H.transfer_history(emp))
	check("undo restores the slip department", frappe.db.get_value("Salary Slip", slip, "department") == DIRS)


def t_blocked():
	emp = mover()
	res = H.transfer_apply([emp], STAFF, "2026-09-10")
	check("cannot transfer inside a posted month", res["failed"] and not res["done"], res)
	res = H.transfer_apply([emp], DIRS, MOVE)
	check("cannot transfer to the department they are in", res["failed"] and not res["done"], res)
	left = frappe.db.sql("select name from tabEmployee where status='Left' limit 1")[0][0]
	pv = H.transfer_preview([left], STAFF, MOVE)
	check("a Left employee is blocked in the preview", pv["rows"][0]["blocked"], pv["rows"][0]["blocked"])
	H.transfer_apply([emp], STAFF, "2026-11-20")
	res = H.transfer_apply([emp], DIRS, "2026-11-10")
	check("cannot insert a transfer before a later one", res["failed"] and not res["done"], res)


def t_chain():
	emp = mover()
	H.transfer_apply([emp], STAFF, "2026-11-11")
	H.transfer_apply([emp], DIRS, "2026-11-21")
	p = split_percentages(emp, NOV, "2026-11-30")
	check("there and back: days 10 / 10 / 10 add up per department", p == {DIRS: 66.6667, STAFF: 33.3333}, p)
	check("percentages sum to exactly 100", abs(sum(p.values()) - 100) < 1e-9, sum(p.values()))


def t_future():
	emp = mover()
	res = H.transfer_apply([emp], STAFF, "2026-12-28")
	check("future transfer is stored but pending", res["done"] == [emp] and res["pending"], res)
	check("employee unchanged until the day", frappe.db.get_value("Employee", emp, "department") == DIRS)
	frappe.db.sql("update `tabDepartment Transfer` set effective_date='2026-12-01' where employee=%s", emp)
	H.apply_due_transfers()
	check("the daily job applies it when due", frappe.db.get_value("Employee", emp, "department") == STAFF)


def t_posting():
	emp = mover()
	frappe.db.set_value("Department", DIRS, "payroll_cost_center", "Out Of Books - BFI")
	frappe.db.set_value("Department", STAFF, "payroll_cost_center", "Main - BFI")
	H.pay_sheet(NOV, department=DIRS)
	H.transfer_apply([emp], STAFF, MOVE)
	gross = flt(frappe.db.get_value("Salary Slip", {"employee": emp, "start_date": NOV, "docstatus": 0}, "gross_pay"))
	H.pay_sheet(NOV, department=STAFF)
	res = H.pay_sheet_post(NOV, department=STAFF)
	p = res["posted"][0] if res["posted"] else {}
	check("posted with the mover included", p.get("submitted") and not [s for s in res["skipped"] if s["employee"] == emp], res["skipped"])
	jv = p.get("journal_entry")
	check("accrual journal entry created", bool(jv), jv)
	if jv:
		d = frappe.db.sql("select sum(debit), sum(credit) from `tabJournal Entry Account` where parent=%s", jv)[0]
		check("journal entry balances", abs(flt(d[0]) - flt(d[1])) < 0.5, d)
		oob = flt(frappe.db.sql("select sum(debit_in_account_currency) from `tabJournal Entry Account` where parent=%s and cost_center='Out Of Books - BFI'", jv)[0][0])
		g = flt(frappe.db.get_value("Salary Slip", {"employee": emp, "start_date": NOV, "docstatus": 1}, "gross_pay"))
		check("old department's cost centre carries 15/30 of the gross", abs(oob - g * 15 / 30) < 1.5, (oob, g * 15 / 30))
		pay = flt(frappe.db.sql("select sum(credit_in_account_currency) from `tabJournal Entry Account` where parent=%s and account like '%%Payroll Payable%%'", jv)[0][0])
		net = flt(frappe.db.sql("select sum(net_pay) from `tabSalary Slip` where payroll_entry=%s and docstatus=1", p["payroll_entry"])[0][0])
		check("Payroll Payable equals total net pay", abs(pay - net) < 1, (pay, net))
	check("one submitted slip for the mover", frappe.db.count("Salary Slip", {"employee": emp, "start_date": NOV, "docstatus": 1}) == 1)


def t_same_cc():
	"""Both departments on one cost centre: payroll books exactly as before, nothing split."""
	emp = mover()
	frappe.db.set_value("Department", DIRS, "payroll_cost_center", "Main - BFI")
	frappe.db.set_value("Department", STAFF, "payroll_cost_center", "Main - BFI")
	H.transfer_apply([emp], STAFF, MOVE)
	pe = frappe.new_doc("Payroll Entry")
	pe.start_date, pe.end_date, pe.cost_center = NOV, "2026-11-30", "Main - BFI"
	ccs = pe.get_payroll_cost_centers_for_employee(emp, "Breeze Director")
	check("same cost centre gives the standard single entry", len(ccs) == 1, ccs)


for name, fn in [("basic", t_basic), ("blocked", t_blocked), ("chain", t_chain), ("future", t_future),
		("posting", t_posting), ("same cost centre", t_same_cc)]:
	print("==", name, flush=True)
	run(name, fn)

frappe.db.rollback()
print("\nSUMMARY", sum(1 for r in results if r[1]), "passed,", sum(1 for r in results if not r[1]), "failed")
