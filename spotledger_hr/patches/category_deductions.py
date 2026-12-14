"""Holiday List fallback and the 'Deduct days not worked' category option. Idempotent; posted slips untouched."""
import frappe

NEW = [  # name, structure, advances
	("Flat monthly, days not worked deducted", "BFI Flat Taxfree 562", 0),
	("Flat monthly + advances, days not worked deducted", "BFI Flat Taxfree Base with Advances", 1),
]


def execute():
	frappe.reload_doc("spotledger_hr", "doctype", "pay_category")
	# attendance-based categories always deduct days not worked
	frappe.db.sql("update `tabPay Category` set deduct_unpaid_days=1 where attendance_required=1")
	for name, structure, adv in NEW:
		if frappe.db.exists("Pay Category", name) or not frappe.db.exists("Salary Structure", structure):
			continue
		frappe.get_doc({"doctype": "Pay Category", "category_name": name, "attendance_required": 0, "income_tax": 0,
			"recover_advances": adv, "salary_structure": structure, "deduct_unpaid_days": 1,
			"enabled": 1}).insert(ignore_permissions=True)
	ensure_holiday_lists()
	move_deducted_staff()
	frappe.db.commit()


def ensure_holiday_lists():
	"""Every company gets a default Holiday List (the one most employees use), and anyone without one gets it."""
	rows = frappe.db.sql("select holiday_list, count(*) c from tabEmployee where ifnull(holiday_list,'')!='' "
		"and holiday_list not like '\\_%%' group by holiday_list order by c desc limit 1")
	if not rows:
		return
	default = rows[0][0]
	for co in frappe.get_all("Company", filters={"default_holiday_list": ["in", ["", None]], "name": ["not like", "\\_%"]},
			pluck="name"):
		frappe.db.set_value("Company", co, "default_holiday_list", default, update_modified=False)
	frappe.db.sql("""update tabEmployee set holiday_list=%s where ifnull(holiday_list,'')='' and status='Active'
		and company in (select name from tabCompany where default_holiday_list=%s)""", (default, default))


def move_deducted_staff():
	"""A fixed-monthly employee whose posted slips already lost pay to unpaid days keeps that treatment:
	they go to the matching 'days not worked deducted' category."""
	pairs = {"Flat monthly": NEW[0][0], "Flat monthly + advances": NEW[1][0]}
	for emp in frappe.db.sql_list("""select distinct employee from `tabSalary Slip` where docstatus=1
			and start_date>='2026-07-01' and (leave_without_pay>0 or absent_days>0)"""):
		rows = frappe.get_all("Salary Structure Assignment", filters={"employee": emp, "docstatus": 1},
			fields=["name", "custom_pay_category"], order_by="from_date desc, creation desc", limit=1)
		if rows and rows[0].custom_pay_category in pairs and frappe.db.exists("Pay Category", pairs[rows[0].custom_pay_category]):
			frappe.db.set_value("Salary Structure Assignment", rows[0].name, "custom_pay_category",
				pairs[rows[0].custom_pay_category], update_modified=False)
			from spotledger_hr.utilities.pay_category import sync_employee
			sync_employee(emp)
