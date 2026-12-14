# Copyright (c) 2026, SpotLedger and contributors
# For license information, please see license.txt

"""One typed exception to what payroll calculates, per employee, month and field.
An absent row means 'use the calculated figure'. Slip recalculation reads these,
so an override survives any number of recalculations."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_first_day


class PayOverride(Document):
	def validate(self):
		self.period_start = get_first_day(self.period_start)
		dup = frappe.db.exists("Pay Override", {"employee": self.employee, "period_start": self.period_start,
			"field": self.field, "name": ["!=", self.name]})
		if dup:
			frappe.throw(_("{0} already has an override for {1} in this month.").format(self.employee, self.field))
		posted = frappe.db.exists("Salary Slip", {"employee": self.employee, "start_date": self.period_start, "docstatus": 1})
		if posted and self.is_new():
			frappe.throw(_("{0}'s payroll for this month is already posted.").format(self.employee))
