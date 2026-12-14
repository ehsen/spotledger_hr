"""Pay category lookups shared by payroll, attendance and the HR screens."""
import frappe
from frappe.utils import getdate, today


def category_on(employee, on_date=None):
	"""The Pay Category on the salary assignment in force on a date (None when it has none)."""
	if not frappe.get_meta("Salary Structure Assignment").has_field("custom_pay_category"):
		return None
	return frappe.db.get_value("Salary Structure Assignment",
		{"employee": employee, "docstatus": 1, "from_date": ["<=", getdate(on_date or today())]},
		"custom_pay_category", order_by="from_date desc, creation desc")


def basis_from_category(employee, on_date=None):
	"""Pay basis from the assignment's category, or None to fall back to the employee's own field."""
	cat = category_on(employee, on_date)
	return frappe.db.get_value("Pay Category", cat, "pay_basis") if cat else None


def sync_employee(employee):
	"""Mirror today's category onto the Employee, for the screens and Bulk Attendance that read those fields."""
	cat = category_on(employee)
	if not cat:
		return
	c = frappe.db.get_value("Pay Category", cat, ["pay_basis", "attendance_required"], as_dict=True)
	if not c:
		return
	frappe.db.set_value("Employee", employee, {
		"custom_pay_basis": c.pay_basis,
		"custom_attendance_required": 1 if c.attendance_required else 0,
		"custom_generate_salary_based_on_attendance": 1 if c.pay_basis != "Fixed monthly" else 0,
		"custom_deduct_only_absences": 1 if c.pay_basis == "Absences only" else 0,
	}, update_modified=False)


def sync_employees_for_category(category):
	for emp in frappe.get_all("Salary Structure Assignment", filters={"custom_pay_category": category, "docstatus": 1},
			pluck="employee", distinct=True):
		sync_employee(emp)


def sync_all():
	"""Daily: a category that starts today (future-dated assignment) reaches the employee record."""
	for emp in frappe.get_all("Employee", filters={"status": "Active"}, pluck="name"):
		sync_employee(emp)


def category_for_structure(structure, basis=None):
	"""The enabled category that uses this structure, preferring one whose pay basis matches."""
	rows = frappe.get_all("Pay Category", filters={"salary_structure": structure, "enabled": 1},
		fields=["name", "pay_basis"], order_by="name")
	for r in rows:
		if basis and r.pay_basis == basis:
			return r.name
	# no exact match: the same kind (tracked by attendance or not) is the closest honest answer
	same = [r.name for r in rows if basis and (r.pay_basis != "Fixed monthly") == (basis != "Fixed monthly")]
	if len(same) == 1:
		return same[0]
	return rows[0].name if len(rows) == 1 else None
