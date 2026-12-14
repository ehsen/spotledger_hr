"""Payroll redesign: pay basis, proration for fixed-formula structures, Deficiency everywhere.

Idempotent. Pay amounts for every month already posted stay reproducible: the new formulas give
the same numbers when nothing is overridden and nobody joined or left mid-month.
"""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

MODULE = "Spotledger Hr"
PRORATED = "base * paid_days() / days_in_month()"
FIXED = {
	"Breeze Admin Staff": {"Admin Staff Salary": f"{PRORATED} / 1.1",
		"Admin Staff Medical Allowance": f"{PRORATED} - {PRORATED} / 1.1"},
	"Breeze Selling Staff": {"Selling Staff Salary": f"{PRORATED} / 1.1",
		"Selling Staff Medical Allowance": f"{PRORATED} - {PRORATED} / 1.1"},
	"Breeze Director": {"Directors Remuneration": f"{PRORATED} / 1.1",
		"Directors Medical Allowance": f"{PRORATED} - {PRORATED} / 1.1"},
	"Breeze Official": {"Basic": PRORATED},
	"Breeze": {"Gross Salary": PRORATED},
	"BFI Flat Taxfree 562": {"Gross Salary": PRORATED},
}
ADD_DEFICIENCY = ["Breeze Admin Staff", "Breeze Selling Staff", "Breeze Director", "BFI Flat Taxfree 562",
	"BFI Flat Taxfree Base with Advances"]
CATEGORIES = {  # structure -> (label shown to the client, selectable)
	"Breeze Wages": ("Wages", 1), "BFI Flat Taxfree Base with Advances": ("Flat monthly + advances", 1),
	"BFI Flat Taxfree 562": ("Flat monthly", 1), "Breeze Admin Staff": ("Admin staff", 1),
	"Breeze Selling Staff": ("Selling staff", 1), "Breeze Director": ("Director", 1),
	"Breeze Official": ("Official", 0), "Breeze": ("Breeze (old)", 0), "BFI Migration": ("Migration", 0),
}


def execute():
	create_fields()
	backfill_pay_basis()
	update_structures()
	frappe.db.commit()


def create_fields():
	create_custom_fields({
		"Employee": [
			{"fieldname": "custom_pay_basis", "label": "Pay Basis", "fieldtype": "Select", "module": MODULE,
				"options": "\nFixed monthly\nAbsences only\nFull attendance",
				"insert_after": "custom_attendance_required", "in_list_view": 0,
				"description": "Fixed monthly: no automatic deductions. Absences only: absent days reduce pay. "
					"Full attendance: absent days, overtime and short hours."},
			{"fieldname": "custom_previous_employee", "label": "Previous Employee Record", "fieldtype": "Link",
				"options": "Employee", "module": MODULE, "insert_after": "custom_old_code", "read_only": 1},
			{"fieldname": "custom_exit_reason", "label": "Exit Reason", "fieldtype": "Data", "module": MODULE,
				"insert_after": "relieving_date"},
		],
		"Salary Structure": [
			{"fieldname": "custom_category_label", "label": "Pay Category Name", "fieldtype": "Data", "module": MODULE,
				"insert_after": "company"},
			{"fieldname": "custom_selectable", "label": "Offer In Pay Category List", "fieldtype": "Check",
				"module": MODULE, "insert_after": "custom_category_label"},
		],
		"Additional Salary": [
			{"fieldname": "custom_pay_sheet", "label": "Entered On Pay Sheet", "fieldtype": "Check", "module": MODULE,
				"read_only": 1, "insert_after": "company"},
		],
	})


def backfill_pay_basis():
	frappe.db.sql("""update tabEmployee set custom_pay_basis = case
		when custom_deduct_only_absences = 1 then 'Absences only'
		when custom_generate_salary_based_on_attendance = 1 then 'Full attendance'
		else 'Fixed monthly' end""")


def update_structures():
	for name, (label, selectable) in CATEGORIES.items():
		if frappe.db.exists("Salary Structure", name):
			frappe.db.set_value("Salary Structure", name,
				{"custom_category_label": label, "custom_selectable": selectable}, update_modified=False)
	for structure, comps in FIXED.items():
		for comp, formula in comps.items():
			frappe.db.sql("""update `tabSalary Detail` set formula=%s, amount_based_on_formula=1
				where parent=%s and parenttype='Salary Structure' and salary_component=%s""",
				(formula, structure, comp))
	for structure in ADD_DEFICIENCY:
		if frappe.db.exists("Salary Structure", structure) and not frappe.db.exists("Salary Detail",
				{"parent": structure, "parenttype": "Salary Structure", "salary_component": "Deficiency"}):
			doc = frappe.get_doc("Salary Structure", structure)
			doc.append("deductions", {"salary_component": "Deficiency", "amount_based_on_formula": 1,
				"formula": "round(deficiency_adjustment())"})
			doc.flags.ignore_validate_update_after_submit = True
			doc.flags.ignore_permissions = True
			doc.save()
	frappe.db.sql("""update `tabSalary Detail` set formula='round(deficiency_adjustment())', amount_based_on_formula=1
		where parenttype='Salary Structure' and salary_component='Deficiency'
		and parent in ('Breeze Official','Breeze','Breeze Admin Staff','Breeze Selling Staff','Breeze Director',
			'BFI Flat Taxfree 562','BFI Flat Taxfree Base with Advances')""")
	frappe.db.sql("""update `tabSalary Detail` set formula='round(deficiency_amount())', amount_based_on_formula=1
		where parenttype='Salary Structure' and salary_component='Deficiency' and parent='Breeze Wages'""")
	frappe.clear_cache()
