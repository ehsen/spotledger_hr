"""Weekly offs for payroll, read from the employee's Holiday List (company default as the fallback)."""
import frappe
from frappe.utils import add_days, getdate

from spotledger_hr.utilities.employee_utils import get_holiday_list_for_employee


def weekly_off_dates(employee, start, end):
	"""Set of dates in [start, end] that are weekly offs for this employee.

	Read from the Holiday List rows flagged weekly off. Where no list applies, or the list stops before the
	period ends (a year that has not been generated yet), Sunday stays the weekly off, the client's convention,
	so a missing list can never turn every Sunday into an unpaid day."""
	start, end = getdate(start), getdate(end)
	hl = get_holiday_list_for_employee(employee, raise_exception=False)
	offs, covered_to = set(), None
	if hl:
		offs = {getdate(d) for d in frappe.get_all("Holiday",
			filters={"parent": hl, "weekly_off": 1, "holiday_date": ["between", [start, end]]}, pluck="holiday_date")}
		covered_to = frappe.get_cached_value("Holiday List", hl, "to_date")
		covered_to = getdate(covered_to) if covered_to else None
	first_uncovered = start if not hl else (add_days(covered_to, 1) if covered_to else start)
	day = max(start, getdate(first_uncovered))
	while day <= end:
		if day.weekday() == 6:
			offs.add(day)
		day = add_days(day, 1)
	return offs
