"""Pay Categories: one choice that sets the salary structure, the pay basis and whether attendance is needed.

Idempotent. Creates the categories the existing staff need, puts each employee's current salary assignment
on the matching category and mirrors it to the Employee. Posted slips are never touched."""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

MODULE = "Spotledger Hr"
# name, attendance required, working hours, income tax, advances, salary structure
CATEGORIES = [
	("Admin staff", 0, None, 1, 0, "Breeze Admin Staff"),
	("Selling staff", 0, None, 1, 0, "Breeze Selling Staff"),
	("Director", 0, None, 1, 0, "Breeze Director"),
	("Flat monthly", 0, None, 0, 0, "BFI Flat Taxfree 562"),
	("Flat monthly + advances", 0, None, 0, 1, "BFI Flat Taxfree Base with Advances"),
	("Flat, paid for days present", 1, "Variable hours", 0, 0, "BFI Flat Taxfree 562"),
	("Wages (fixed shift hours)", 1, "Fixed shift hours", 0, 1, "Breeze Wages"),
	("Wages (days present only)", 1, "Variable hours", 0, 1, "Breeze Wages"),
	("Wages (fixed monthly)", 0, None, 0, 1, "Breeze Wages"),
]
LEGACY_FLAGS = ["custom_attendance_required", "custom_generate_salary_based_on_attendance",
	"custom_deduct_only_absences", "custom_pay_basis"]


def execute():
	create_custom_fields({"Salary Structure Assignment": [
		{"fieldname": "custom_pay_category", "label": "Pay Category", "fieldtype": "Link", "options": "Pay Category",
			"module": MODULE, "insert_after": "salary_structure", "in_list_view": 0,
			"description": "Decides the salary structure and how attendance affects pay."}]})
	frappe.clear_cache(doctype="Salary Structure Assignment")
	seed_categories()
	assign_current_categories()
	lock_legacy_fields()
	drop_empty_drafts()
	frappe.db.commit()


def seed_categories():
	for name, att, shift, tax, adv, structure in CATEGORIES:
		if frappe.db.exists("Pay Category", name) or not frappe.db.exists("Salary Structure", structure):
			continue
		frappe.get_doc({"doctype": "Pay Category", "category_name": name, "attendance_required": att,
			"shift_hours": shift, "income_tax": tax, "recover_advances": adv, "salary_structure": structure,
			"enabled": 1}).insert(ignore_permissions=True)


def effective_basis(emp):
	"""What payroll really did for this person. With no attendance kept for them they were paid the full month,
	whatever their basis said, so that is the fixed-monthly category."""
	if not emp.custom_attendance_required:
		return "Fixed monthly"
	return emp.custom_pay_basis or "Full attendance"


def assign_current_categories():
	"""The latest assignment, and the latest one with a real salary (a leaver's closing assignment has none),
	so a rejoin offers the category they last worked under."""
	from spotledger_hr.utilities.pay_category import category_for_structure, sync_employee
	for emp in frappe.get_all("Employee", fields=["name", "custom_attendance_required", "custom_pay_basis"]):
		for extra in ({}, {"base": [">", 0]}):
			a = frappe.db.get_value("Salary Structure Assignment", {"employee": emp.name, "docstatus": 1, **extra},
				["name", "salary_structure", "custom_pay_category"], order_by="from_date desc, creation desc", as_dict=True)
			if not a or a.custom_pay_category:
				continue
			cat = category_for_structure(a.salary_structure, effective_basis(emp))
			if cat:
				frappe.db.set_value("Salary Structure Assignment", a.name, "custom_pay_category", cat, update_modified=False)
		sync_employee(emp.name)


def lock_legacy_fields():
	"""The category now sets these; nobody edits them on the employee any more."""
	for f in LEGACY_FLAGS:
		make_property_setter("Employee", f, "read_only", 1, "Check")
		make_property_setter("Employee", f, "description",
			"Set by the Pay Category on the salary assignment. Change it in Change Salaries.", "Small Text")


def drop_empty_drafts():
	"""Draft slips made for an employee whose structure has no components are empty: remove them."""
	for s in frappe.get_all("Salary Slip", filters={"docstatus": 0}, fields=["name", "salary_structure", "gross_pay"]):
		if flt0(s.gross_pay) == 0 and not frappe.db.exists("Salary Detail",
				{"parent": s.salary_structure, "parenttype": "Salary Structure"}):
			frappe.delete_doc("Salary Slip", s.name, force=1, ignore_permissions=True)


def flt0(v):
	return float(v or 0)
