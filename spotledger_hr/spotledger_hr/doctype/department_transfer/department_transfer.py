# Copyright (c) 2026, SpotLedger and contributors
# For license information, please see license.txt

"""A move of one employee to another department from a given day.

The employee record shows the new department from that day. Payroll keeps a single slip per month; the slip's
cost is shared between the departments by days spent in each (see utilities/department_split.py)."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, nowdate

from spotledger_hr.utilities.department_split import department_on


class DepartmentTransfer(Document):
	def validate(self):
		self.effective_date = getdate(self.effective_date)
		emp = frappe.db.get_value("Employee", self.employee, ["department", "date_of_joining", "relieving_date", "status"], as_dict=True)
		if self.is_new():
			self.from_department = department_on(self.employee, self.effective_date, emp.department)
			if self.from_department == self.to_department:
				frappe.throw(_("{0} is already in {1} on that date.").format(self.employee, self.to_department))
			if emp.date_of_joining and self.effective_date < getdate(emp.date_of_joining):
				frappe.throw(_("The transfer date is before {0} joined.").format(self.employee))
			if emp.relieving_date and self.effective_date > getdate(emp.relieving_date):
				frappe.throw(_("{0} leaves on {1}; transfer them before that.").format(self.employee, emp.relieving_date))
			if frappe.db.exists("Salary Slip", {"employee": self.employee, "docstatus": 1, "end_date": [">=", self.effective_date]}):
				frappe.throw(_("{0}'s payroll for that month is already posted. Choose a date in a month that is still open.")
					.format(self.employee))
			later = frappe.db.exists("Department Transfer", {"employee": self.employee, "effective_date": [">", self.effective_date]})
			if later:
				frappe.throw(_("{0} has a later transfer already. Undo that one first.").format(self.employee))

	def after_insert(self):
		if self.effective_date <= getdate(nowdate()):
			self.apply()

	def apply(self):
		"""Move the employee record, and refresh a draft slip so it follows the new department."""
		if self.applied:
			return
		frappe.db.set_value("Employee", self.employee, "department", self.to_department)
		cc = frappe.db.get_value("Department", self.to_department, "payroll_cost_center")
		if cc:
			frappe.db.set_value("Employee", self.employee, "payroll_cost_center", cc)
		self.db_set({"applied": 1})
		from spotledger_hr.api.hr_desk import refresh_draft_slip
		refresh_draft_slip(self.employee, self.effective_date)
		# a draft slip of a later month cannot exist yet, but the current month's may differ from the move month
		refresh_draft_slip(self.employee, nowdate())
