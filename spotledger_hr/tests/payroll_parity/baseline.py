"""Baseline: recalculate posted salary slips with the CURRENT code and compare with what was posted.

Replica only (bfi.local). Nothing is saved: every slip is rebuilt in memory and the transaction is
rolled back at the end. Usage (inside the backend container, from the sites folder):
    ../env/bin/python /tmp/baseline.py <site> <from> <to> <out.csv>

Harness adjustment: _pending_advance() ignores the 'already linked to a slip' filter, because the
deductions of a posted month are linked to that month's slip and would otherwise read as zero.
"""
import csv, sys, collections
import frappe
from frappe.utils import flt

site, d_from, d_to, out = sys.argv[1:5]
frappe.init(site=site, sites_path=".")
frappe.connect()
frappe.set_user("Administrator")

from spotledger_hr.controllers import salary_slip_controller as ctl

def pending_advance_any(self):
    return flt(frappe.db.sql(
        """SELECT IFNULL(SUM(deduction_amount),0) FROM `tabEmployee Advance Deduction`
        WHERE employee=%(e)s AND posting_date BETWEEN %(s)s AND %(t)s AND docstatus=1""",
        {"e": self.employee, "s": self.start_date, "t": self.end_date})[0][0])
ctl.CustomSalarySlip._pending_advance = pending_advance_any

slips = frappe.get_all("Salary Slip", filters={"docstatus": 1, "start_date": ["between", [d_from, d_to]]},
                       fields=["name"], order_by="start_date, employee")
rows, errors = [], []
for s in slips:
    posted = frappe.get_doc("Salary Slip", s.name)
    book = collections.OrderedDict()
    for t in ("earnings", "deductions"):
        for r in posted.get(t):
            book[(t, r.salary_component)] = flt(r.amount)
    try:
        doc = frappe.get_doc("Salary Slip", s.name)
        doc.set("earnings", []); doc.set("deductions", [])
        doc.flags.ignore_permissions = True
        doc.validate()
    except Exception as e:
        errors.append((s.name, posted.employee, str(e)[:200])); continue
    new = collections.OrderedDict()
    for t in ("earnings", "deductions"):
        for r in doc.get(t):
            new[(t, r.salary_component)] = flt(r.amount)
    for key in sorted(set(book) | set(new)):
        a, b = book.get(key, 0.0), new.get(key, 0.0)
        rows.append([posted.start_date, posted.employee, posted.employee_name, posted.department,
                     posted.salary_structure, s.name, key[0], key[1], a, b, round(b - a, 2)])
    for label, a, b in (("gross_pay", posted.gross_pay, doc.gross_pay), ("net_pay", posted.net_pay, doc.net_pay),
                        ("payment_days", posted.payment_days, doc.payment_days)):
        rows.append([posted.start_date, posted.employee, posted.employee_name, posted.department,
                     posted.salary_structure, s.name, "total", label, flt(a), flt(b), round(flt(b) - flt(a), 2)])
frappe.db.rollback()
with open(out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["month", "employee", "name", "department", "structure", "slip", "section", "component", "posted", "recalc", "diff"])
    w.writerows(rows)
print("slips", len(slips), "errors", len(errors))
for e in errors[:30]: print("ERR", e)
