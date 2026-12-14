import frappe
from hrms.payroll.doctype.payroll_entry.payroll_entry import PayrollEntry

from spotledger_hr.utilities.department_split import split_percentages


class CustomPayrollEntry(PayrollEntry):
	def get_payroll_cost_centers_for_employee(self, employee, salary_structure):
		"""A mid-month transfer is booked to each department's cost centre in proportion to the days spent there.
		Departments sharing one cost centre (the usual case here) leave the standard behaviour untouched."""
		cache = self.__dict__.setdefault("_dept_split_cc", {})
		if employee not in cache:
			cache[employee] = self._transfer_cost_centers(employee)
		return cache[employee] or super().get_payroll_cost_centers_for_employee(employee, salary_structure)

	def _transfer_cost_centers(self, employee):
		split = split_percentages(employee, self.start_date, self.end_date)
		if not split:
			return None
		own = frappe.db.get_value("Employee", employee, "payroll_cost_center")
		out = {}
		for dept, pct in split.items():
			cc = frappe.db.get_value("Department", dept, "payroll_cost_center") or own or self.cost_center
			out[cc] = out.get(cc, 0) + pct
		return out if len(out) > 1 else None
