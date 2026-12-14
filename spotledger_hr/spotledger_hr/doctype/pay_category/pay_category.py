# Copyright (c) 2026, SpotLedger and contributors
# For license information, please see license.txt

"""A pay category is the answer to four questions about how someone is paid:
attendance required?  fixed shift hours or variable hours?  income tax?  advances recovered from pay?
Each combination is backed by one of the tested Salary Structures. The category also fixes the Pay Basis that
payroll and attendance read, so the client never sets a structure, a pay basis or an attendance flag by hand."""

import frappe
from frappe import _
from frappe.model.document import Document


def structure_capabilities(structure):
	"""What a Salary Structure can do, read from its own rows: {tax, advances, hours}."""
	rows = frappe.get_all("Salary Detail", filters={"parent": structure, "parenttype": "Salary Structure"},
		fields=["parentfield", "salary_component", "formula"])
	text = " ".join((r.formula or "") for r in rows)
	return {
		"tax": any(r.parentfield == "deductions" and r.salary_component == "Income Tax" for r in rows),
		"advances": any(r.parentfield == "deductions" and r.salary_component == "Advances" for r in rows),
		"hours": any(w in text for w in ("overtime_hours", "deficiency_amount", "deficiency_hours")),
	}


def pay_basis_for(attendance_required, shift_hours):
	if not attendance_required:
		return "Fixed monthly"
	return "Full attendance" if shift_hours == "Fixed shift hours" else "Absences only"


def describe(c):
	bits = [_("Fixed monthly salary, nothing deducted automatically") if not c.attendance_required else
		(_("Attendance required, fixed shift hours: short hours deducted, overtime paid")
			if c.shift_hours == "Fixed shift hours" else _("Attendance required, paid for days present"))]
	bits.append(_("income tax deducted") if c.income_tax else _("no income tax"))
	if not c.attendance_required and c.deduct_unpaid_days:
		bits.append(_("days not worked are deducted (salary ÷ days in the month per day)"))
	if c.recover_advances:
		bits.append(_("advances recovered from pay"))
	return "; ".join(bits)


class PayCategory(Document):
	def validate(self):
		if self.attendance_required and not self.shift_hours:
			frappe.throw(_("Choose Fixed shift hours or Variable hours."))
		if not self.attendance_required:
			self.shift_hours = None
		else:
			self.deduct_unpaid_days = 1  # attendance-based pay always deducts days not worked
		caps = structure_capabilities(self.salary_structure)
		if bool(self.income_tax) != caps["tax"]:
			frappe.throw(_("{0} {1} income tax, so it does not fit these answers.").format(
				self.salary_structure, _("deducts") if caps["tax"] else _("does not deduct")))
		if bool(self.recover_advances) != caps["advances"]:
			frappe.throw(_("{0} {1} advances, so it does not fit these answers.").format(
				self.salary_structure, _("recovers") if caps["advances"] else _("does not recover")))
		if self.attendance_required and self.shift_hours == "Fixed shift hours" and not caps["hours"]:
			frappe.throw(_("{0} has no overtime or short-hours rules, so it cannot be used for fixed shift hours.")
				.format(self.salary_structure))
		self.pay_basis = pay_basis_for(self.attendance_required, self.shift_hours)
		self.summary = describe(self)

	def on_update(self):
		# anyone already on this category picks up a changed pay basis
		from spotledger_hr.utilities.pay_category import sync_employees_for_category
		sync_employees_for_category(self.name)

	def on_trash(self):
		if frappe.db.exists("Salary Structure Assignment", {"custom_pay_category": self.name, "docstatus": 1}):
			frappe.throw(_("Salary assignments use this category; switch it off instead of deleting it."))


@frappe.whitelist()
def structure_options(attendance_required=0, shift_hours=None, income_tax=0, recover_advances=0):
	"""Structures that can do what the answers ask: the list the form offers."""
	out = []
	for s in frappe.get_all("Salary Structure", filters={"docstatus": 1, "is_active": "Yes", "custom_selectable": 1},
			pluck="name"):
		caps = structure_capabilities(s)
		if bool(int(income_tax)) != caps["tax"] or bool(int(recover_advances)) != caps["advances"]:
			continue
		if int(attendance_required) and shift_hours == "Fixed shift hours" and not caps["hours"]:
			continue
		out.append(s)
	return out


@frappe.whitelist()
def structure_query(doctype, txt, searchfield, start, page_len, filters):
	names = structure_options(**{k: v for k, v in (filters or {}).items()})
	txt = (txt or "").lower()
	return [[n] for n in names if txt in n.lower()]
