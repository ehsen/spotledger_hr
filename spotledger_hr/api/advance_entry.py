# Copyright (c) 2026, SpotLedger and contributors
# For license information, please see license.txt
"""Advance Entry: one call gives an employee an advance, pays it and books this
month's deduction.

Behind the scenes it creates and submits three ordinary documents:
  1. Employee Advance        (advance_amount, advance_account = company default)
  2. Payment Entry           (Dr Employee Advances / party, Cr the chosen Cash/Bank account)
  3. Employee Advance Deduction (deduction_amount, dated the last day of the payroll
     month, picked up by pending_advance() in the ADV salary component)

The employee's advance ledger is built from those documents (advances given and
deductions booked), the same way the old Advance Entry screen kept it. Payroll
journal lines are not part of it.

Everything runs inside the request's transaction, so a failure part-way leaves
nothing posted.
"""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, flt, get_first_day, get_last_day, getdate, money_in_words, now_datetime, today

PAID_FROM_DEFAULT_KEY = "spotledger_hr_advance_paid_from"
EMPLOYEE_FIELDS = ["name", "employee_name", "custom_old_code", "custom_father_name", "custom_gov_id_number",
	"department", "designation", "image", "company", "status", "date_of_joining"]


# ----------------------------------------------------------------- reading

def _balances(employees):
	"""{employee: (total_advance, total_deduction)} from submitted documents."""
	if not employees:
		return {}
	adv = dict(frappe.db.sql(
		"""select employee, sum(advance_amount) from `tabEmployee Advance`
		where docstatus=1 and employee in %(e)s group by employee""", {"e": tuple(employees)}))
	ded = dict(frappe.db.sql(
		"""select employee, sum(deduction_amount) from `tabEmployee Advance Deduction`
		where docstatus=1 and employee in %(e)s group by employee""", {"e": tuple(employees)}))
	return {e: (flt(adv.get(e)), flt(ded.get(e))) for e in employees}


@frappe.whitelist()
def search_employees(txt="", company=None, limit=20):
	"""Quick-find: active employees matching salary no., card no. (custom_old_code),
	name, father name or CNIC, with their current advance balance."""
	frappe.has_permission("Employee", "read", throw=True)
	txt = (txt or "").strip()
	limit = min(cint(limit) or 20, 50)
	filters = {"status": "Active"}
	if company:
		filters["company"] = company
	or_filters = None
	if txt:
		like = f"%{txt}%"
		digits = txt.replace("-", "")
		or_filters = [["name", "like", like], ["custom_old_code", "like", like], ["employee_name", "like", like],
			["custom_father_name", "like", like]]
		if digits.isdigit() and len(digits) >= 5:
			or_filters.append(["custom_gov_id_number", "like", f"%{digits}%"])
	rows = frappe.get_list("Employee", filters=filters, or_filters=or_filters,
		fields=["name", "employee_name", "custom_old_code", "custom_father_name", "department", "designation"],
		limit_page_length=200, order_by="employee_name asc")

	low = txt.lower()

	def rank(r):
		keys = [(r.name or "").lower(), (r.custom_old_code or "").lower()]
		name = (r.employee_name or "").lower()
		if low and low in keys:
			return 0
		if low and any(k.startswith(low) for k in keys):
			return 1
		if low and name.startswith(low):
			return 2
		if low and low in name:
			return 3
		return 4

	rows.sort(key=lambda r: (rank(r), (r.employee_name or "").lower()))
	rows = rows[:limit]
	bal = _balances([r.name for r in rows])
	for r in rows:
		a, d = bal.get(r.name, (0, 0))
		r["balance"] = a - d
	return rows


def _ledger(employee):
	"""Advances and deductions in date order with a running balance."""
	rows = frappe.db.sql(
		"""
		select posting_date, 'Employee Advance' as doctype, name, advance_amount as advance, 0 as deduction,
			status, purpose as details, creation
		from `tabEmployee Advance` where employee=%(e)s and docstatus=1
		union all
		select posting_date, 'Employee Advance Deduction', name, 0, deduction_amount,
			'', '', creation
		from `tabEmployee Advance Deduction` where employee=%(e)s and docstatus=1
		order by posting_date, advance desc, creation
		""", {"e": employee}, as_dict=True)
	bal = 0
	for r in rows:
		bal += flt(r.advance) - flt(r.deduction)
		r.balance = bal
		if r.doctype == "Employee Advance":
			r.details = (r.details or "").strip() or _("Advance")
			if r.status in ("Unpaid", "Draft"):
				r.details += f" ({_(r.status)})"
		else:
			r.details = _("Deduction")
		r.pop("creation", None)
	return rows


def _paid_from_accounts(company):
	return frappe.get_all("Account", filters={"company": company, "is_group": 0, "disabled": 0,
		"account_type": ["in", ["Cash", "Bank"]]}, fields=["name", "account_type"], order_by="name asc")


def _deduction_month_end(employee, posting_date):
	"""Last day of the payroll month the deduction should land in: the month of the
	advance, or the next month whose payroll isn't already done for this employee."""
	month_end = get_last_day(posting_date)
	for _i in range(12):
		done = frappe.db.exists("Salary Slip", {"employee": employee, "docstatus": 1,
			"start_date": ["<=", month_end], "end_date": [">=", month_end]})
		if not done:
			return month_end
		month_end = get_last_day(add_months(get_first_day(month_end), 1))
	frappe.throw(_("Could not find an open payroll month for the deduction"))


@frappe.whitelist()
def get_advance_summary(employee, posting_date=None):
	"""Everything the Advance Entry window shows for one employee."""
	frappe.has_permission("Employee", "read", employee, throw=True)
	emp = frappe.db.get_value("Employee", employee, EMPLOYEE_FIELDS, as_dict=True)
	if not emp:
		frappe.throw(_("Employee {0} not found").format(employee))
	posting_date = getdate(posting_date or today())
	ledger = _ledger(employee)
	total_adv = sum(flt(r.advance) for r in ledger)
	total_ded = sum(flt(r.deduction) for r in ledger)
	last_ded = frappe.db.get_value("Employee Advance Deduction", {"employee": employee, "docstatus": 1},
		"deduction_amount", order_by="posting_date desc, creation desc")
	month_end = _deduction_month_end(employee, posting_date)
	month_ded = frappe.get_all("Employee Advance Deduction", filters={"employee": employee, "docstatus": 1,
		"posting_date": ["between", [get_first_day(month_end), month_end]]},
		fields=["name", "deduction_amount"])
	accounts = _paid_from_accounts(emp.company)
	remembered = frappe.defaults.get_user_default(PAID_FROM_DEFAULT_KEY)
	if remembered not in [a.name for a in accounts]:
		remembered = frappe.db.get_value("Mode of Payment Account", {"parent": "Cash", "company": emp.company}, "default_account")
	return {
		"employee": emp,
		"ledger": ledger,
		"total_advance": total_adv,
		"total_deduction": total_ded,
		"balance": total_adv - total_ded,
		"last_deduction": flt(last_ded),
		"deduction_month_end": month_end,
		"month_deductions": month_ded,
		"paid_from_accounts": accounts,
		"default_paid_from": remembered,
		"currency": frappe.get_cached_value("Company", emp.company, "default_currency"),
	}


# ----------------------------------------------------------------- posting

def _mode_of_payment(company, account, account_type):
	mop = frappe.db.get_value("Mode of Payment Account", {"company": company, "default_account": account}, "parent")
	if mop:
		return mop
	return "Cash" if account_type == "Cash" else frappe.db.get_value("Mode of Payment", {"type": "Bank", "enabled": 1}, "name")


@frappe.whitelist(methods=["POST"])
def post_advance(employee, posting_date, advance_amount, deduction_amount, paid_from, description=None,
		reference_no=None, reference_date=None, allow_duplicate=0):
	"""Create and submit Employee Advance, Payment Entry and Employee Advance Deduction."""
	for dt in ("Employee Advance", "Payment Entry", "Employee Advance Deduction"):
		frappe.has_permission(dt, "submit", throw=True)

	advance_amount, deduction_amount = flt(advance_amount), flt(deduction_amount)
	posting_date = getdate(posting_date)
	emp = frappe.db.get_value("Employee", employee, ["name", "company", "status", "department"], as_dict=True)
	if not emp:
		frappe.throw(_("Employee {0} not found").format(employee))
	if emp.status != "Active":
		frappe.throw(_("Employee {0} is not Active").format(employee))
	if advance_amount <= 0:
		frappe.throw(_("Advance Amount must be more than zero"))
	if deduction_amount <= 0:
		frappe.throw(_("Deduction Amount must be more than zero"))

	bal = _balances([employee])[employee]
	closing = bal[0] - bal[1] + advance_amount
	if deduction_amount > closing:
		frappe.throw(_("Deduction Amount {0} is more than the closing balance {1}").format(
			frappe.format(deduction_amount, "Currency"), frappe.format(closing, "Currency")))

	acc = frappe.db.get_value("Account", paid_from, ["company", "account_type", "is_group", "disabled"], as_dict=True)
	if not acc or acc.company != emp.company or acc.is_group or acc.disabled or acc.account_type not in ("Cash", "Bank"):
		frappe.throw(_("Paid From must be a Cash or Bank account of {0}").format(emp.company))
	if acc.account_type == "Bank" and not reference_no:
		frappe.throw(_("Cheque / Reference No. is required when paying from a bank account"))

	if not cint(allow_duplicate):
		dup = frappe.db.get_value("Employee Advance", {"employee": employee, "posting_date": posting_date,
			"advance_amount": advance_amount, "docstatus": 1,
			"creation": [">", add_days(now_datetime(), -1)]}, "name")
		if dup:
			frappe.throw(_("{0} already has an advance of {1} on this date ({2}). Post again only if this is a second advance.").format(
				employee, frappe.format(advance_amount, "Currency"), dup), title=_("Possible double entry"),
				exc=DuplicateAdvanceError)

	advance_account = frappe.get_cached_value("Company", emp.company, "default_employee_advance_account")
	if not advance_account:
		frappe.throw(_("Set the Default Employee Advance Account on Company {0}").format(emp.company))
	mop = _mode_of_payment(emp.company, paid_from, acc.account_type)

	# 1. Employee Advance
	ea = frappe.get_doc({
		"doctype": "Employee Advance",
		"employee": employee,
		"company": emp.company,
		"department": emp.department,
		"posting_date": posting_date,
		"purpose": (description or "").strip() or _("Advance"),
		"advance_amount": advance_amount,
		"advance_account": advance_account,
		"mode_of_payment": mop,
		"exchange_rate": 1,
	})
	ea.insert()
	ea.submit()

	# 2. Payment Entry (HRMS builds the reference rows; we set account and date)
	from hrms.overrides.employee_payment_entry import get_payment_entry_for_employee
	pe = get_payment_entry_for_employee("Employee Advance", ea.name)
	pe.posting_date = posting_date
	pe.mode_of_payment = mop
	pe.paid_from = paid_from
	pe.paid_from_account_currency = frappe.get_cached_value("Account", paid_from, "account_currency")
	if reference_no:
		pe.reference_no = reference_no
		pe.reference_date = getdate(reference_date or posting_date)
	pe.remarks = _("Advance {0} paid to {1}").format(ea.name, employee)
	pe.insert()
	pe.submit()

	# 3. This month's deduction
	month_end = _deduction_month_end(employee, posting_date)
	ead = frappe.get_doc({
		"doctype": "Employee Advance Deduction",
		"employee": employee,
		"company": emp.company,
		"posting_date": month_end,
		"deduction_amount": deduction_amount,
		"employee_advance": ea.name,
	})
	ead.insert()
	ead.submit()

	frappe.defaults.set_user_default(PAID_FROM_DEFAULT_KEY, paid_from)
	return {
		"employee_advance": ea.name,
		"payment_entry": pe.name,
		"employee_advance_deduction": ead.name,
		"deduction_month_end": month_end,
		"moved_to_next_month": getdate(month_end) != get_last_day(posting_date),
	}


class DuplicateAdvanceError(frappe.ValidationError):
	pass


@frappe.whitelist(methods=["POST"])
def void_advance(employee_advance):
	"""Cancel an advance posted by Advance Entry: its deduction, payment and the advance.
	Refused once the deduction's payroll month has a submitted salary slip."""
	ea = frappe.get_doc("Employee Advance", employee_advance)
	if ea.docstatus != 1:
		frappe.throw(_("{0} is not submitted").format(ea.name))
	deductions = frappe.get_all("Employee Advance Deduction",
		filters={"employee_advance": ea.name, "docstatus": 1}, fields=["name", "posting_date"])
	for d in deductions:
		if frappe.db.exists("Salary Slip", {"employee": ea.employee, "docstatus": 1,
				"start_date": ["<=", d.posting_date], "end_date": [">=", d.posting_date]}):
			frappe.throw(_("The deduction {0} is already in a submitted salary slip, so this advance can't be voided here").format(d.name))
	for d in deductions:
		frappe.get_doc("Employee Advance Deduction", d.name).cancel()
	pes = frappe.get_all("Payment Entry Reference", filters={"reference_doctype": "Employee Advance",
		"reference_name": ea.name, "docstatus": 1}, pluck="parent")
	for name in set(pes):
		frappe.get_doc("Payment Entry", name).cancel()
	ea.reload()
	ea.cancel()
	return {"cancelled": [ea.name, *set(pes), *[d.name for d in deductions]]}


# ----------------------------------------------------------------- print

def get_advance_slip_data(employee_advance):
	"""Figures for the Advance Slip print format (jinja method)."""
	ea = frappe.get_doc("Employee Advance", employee_advance)
	emp = frappe.db.get_value("Employee", ea.employee, EMPLOYEE_FIELDS, as_dict=True)
	ledger = _ledger(ea.employee)
	# balance before this advance: everything up to it in ledger order
	previous = 0
	for r in ledger:
		if r.doctype == "Employee Advance" and r.name == ea.name:
			break
		previous = r.balance
	if ea.docstatus != 1:
		previous = ledger[-1].balance if ledger else 0
	deduction = frappe.db.get_value("Employee Advance Deduction",
		{"employee_advance": ea.name, "docstatus": 1}, ["name", "deduction_amount", "posting_date"], as_dict=True)
	pe = frappe.db.get_value("Payment Entry Reference", {"reference_doctype": "Employee Advance",
		"reference_name": ea.name, "docstatus": 1}, "parent")
	paid_from = frappe.db.get_value("Payment Entry", pe, "paid_from") if pe else None
	department = emp.department or ""
	abbr = frappe.get_cached_value("Company", ea.company, "abbr")
	if abbr and department.endswith(f" - {abbr}"):
		department = department[: -len(abbr) - 3]
	return frappe._dict({
		"employee": emp,
		"department": department,
		"previous_balance": previous,
		"total": previous + flt(ea.advance_amount),
		"deduction": deduction,
		"payment_entry": pe,
		"paid_from": paid_from,
		"in_words": money_in_words(ea.advance_amount, frappe.get_cached_value("Company", ea.company, "default_currency")),
	})
