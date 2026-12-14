"""Where an employee worked, day by day, from the Department Transfer log.

One salary slip is made per employee and month, so a mid-month transfer is handled by splitting the slip's
cost between the departments by calendar days worked in each. These helpers are the single source of that
split; the Payroll Entry cost centres and the department cost report both read it."""

import frappe
from frappe.utils import add_days, date_diff, getdate


def department_on(employee, on_date, current=None, history=None):
	"""The department the employee belonged to on a date, from the transfer log (else their current one)."""
	on_date = getdate(on_date)
	rows = history if history is not None else _history(employee)
	dept = None
	for r in rows:  # ascending by date
		if getdate(r.effective_date) <= on_date:
			dept = r.to_department
		elif dept is None:
			return r.from_department  # before the first transfer: where they came from
	return dept or current or frappe.db.get_value("Employee", employee, "department")


def _history(employee):
	return frappe.get_all("Department Transfer", filters={"employee": employee},
		fields=["effective_date", "from_department", "to_department", "creation"], order_by="effective_date asc, creation asc")


def segments(employee, start, end):
	"""[{department, from_date, to_date, days}] covering the days of [start, end] the employee was employed.
	Consecutive days in the same department are merged."""
	start, end = getdate(start), getdate(end)
	emp = frappe.db.get_value("Employee", employee, ["date_of_joining", "relieving_date", "department"], as_dict=True)
	if not emp:
		return []
	first = max(start, getdate(emp.date_of_joining)) if emp.date_of_joining else start
	last = min(end, getdate(emp.relieving_date)) if emp.relieving_date else end
	if last < first:
		return []
	history = _history(employee)
	out = []
	day = first
	while day <= last:
		dept = department_on(employee, day, emp.department, history)
		if out and out[-1]["department"] == dept:
			out[-1]["to_date"], out[-1]["days"] = day, out[-1]["days"] + 1
		else:
			out.append({"department": dept, "from_date": day, "to_date": day, "days": 1})
		day = add_days(day, 1)
	return out


def split_percentages(employee, start, end):
	"""{department: percentage}, summing to exactly 100, or {} when the employee stayed in one department."""
	segs = segments(employee, start, end)
	if len({s["department"] for s in segs}) < 2:
		return {}
	total = sum(s["days"] for s in segs)
	pct = {}
	for s in segs:
		pct[s["department"]] = pct.get(s["department"], 0) + s["days"]
	items = list(pct.items())
	out, used = {}, 0.0
	for dept, days in items[:-1]:
		out[dept] = round(days * 100.0 / total, 4)
		used += out[dept]
	out[items[-1][0]] = round(100.0 - used, 4)
	return out
