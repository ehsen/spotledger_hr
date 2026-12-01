"""Tie Employee Advance Deductions to the salary slip that recovers them.

An Employee Advance Deduction only schedules a deduction; the ADV component
(round(pending_advance())) recovers it when the salary slip is submitted. On
submit the slip's name and Payroll Entry are written onto the deductions it
took, so each deduction shows where it was processed, and pending_advance()
(which skips rows with a salary_slip) never counts one twice. Cancelling the
slip clears the link so a corrected slip picks the deductions up again.
"""

import frappe
from frappe import _


def _deductions_in(doc):
	return frappe.get_all("Employee Advance Deduction", filters={
		"employee": doc.employee, "docstatus": 1,
		"posting_date": ["between", [doc.start_date, doc.end_date]]}, fields=["name", "salary_slip"])


def link_deductions(doc, method=None):
	"""Salary Slip on_submit: mark this period's scheduled deductions as processed."""
	for d in _deductions_in(doc):
		if not d.salary_slip:
			frappe.db.set_value("Employee Advance Deduction", d.name,
				{"salary_slip": doc.name, "payroll_entry": doc.get("payroll_entry")}, update_modified=False)


def unlink_deductions(doc, method=None):
	"""Salary Slip on_cancel: the deductions are scheduled again."""
	for d in _deductions_in(doc):
		if d.salary_slip == doc.name:
			frappe.db.set_value("Employee Advance Deduction", d.name,
				{"salary_slip": None, "payroll_entry": None}, update_modified=False)


def block_cancel_if_processed(doc, method=None):
	"""Employee Advance Deduction before_cancel: payroll already took it."""
	if doc.salary_slip and frappe.db.get_value("Salary Slip", doc.salary_slip, "docstatus") == 1:
		frappe.throw(_("{0} was deducted in salary slip {1}. Cancel the salary slip first.").format(
			doc.name, doc.salary_slip))
