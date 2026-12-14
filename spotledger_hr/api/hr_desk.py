# Copyright (c) 2026, SpotLedger and contributors
# For license information, please see license.txt

"""Everything the Peachtree HR screens call: Employee grid, Change Salaries, End Employment / Rejoin
and the monthly Pay Sheet. The client never sees Salary Structure, Salary Structure Assignment or
Payroll Entry: a pay category picks the structure, a salary change is a new assignment from a chosen
month, and the pay sheet keeps one draft Salary Slip per employee per month, then posts each department
through one Payroll Entry.

All methods take/return plain JSON. Dates are 'YYYY-MM-DD'; a month is any date inside it.
"""

import json

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_first_day, get_last_day, getdate, nowdate, today

from spotledger_hr.utilities.pay_category import sync_employee
from spotledger_hr.utilities.salary_formula_helpers import PAY_BASES, deducts_unpaid_days, get_pay_basis

GRID_FIELDS = ["name", "employee_name", "custom_old_code", "custom_father_name", "custom_gov_id_number",
	"department", "designation", "date_of_joining", "relieving_date", "status", "custom_pay_basis",
	"cell_number", "company", "custom_exit_reason", "custom_previous_employee"]
GRID_EDITABLE = {"custom_old_code", "custom_father_name", "custom_gov_id_number", "cell_number", "department",
	"designation", "date_of_joining"}
INPUT_FIELDS = ("paid_days", "overtime_hours", "gzt_overtime_hours", "short_hours", "deficiency_days",
	"deficiency_amount")
LOCKED_COMPONENTS = {"Advances", "Employee Advance"}  # recovered from Employee Advance Deduction, never typed here

# components that share one sheet column; the amount still posts to its own component
LABELS = {"Gross Salary": "Salary", "Basic": "Salary", "Admin Staff Salary": "Salary",
	"Selling Staff Salary": "Salary", "Directors Remuneration": "Salary", "Base Salary": "Salary",
	"Medical Allowance": "Medical", "Admin Staff Medical Allowance": "Medical",
	"Selling Staff Medical Allowance": "Medical", "Directors Medical Allowance": "Medical",
	"Overtime GZT": "Overtime (gazetted)"}


def _label(component):
	return LABELS.get(component, component)


def _loads(v, default=None):
	if v is None or v == "":
		return default
	return json.loads(v) if isinstance(v, str) else v


def _month(d):
	d = getdate(d)
	return get_first_day(d), get_last_day(d)


def _require(doctype, ptype="read"):
	if not frappe.has_permission(doctype, ptype):
		frappe.throw(_("You do not have {0} permission on {1}.").format(ptype, doctype), frappe.PermissionError)


def _default_company(company=None):
	return company or frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company") or frappe.db.get_value("Company", {}, "name")


# ------------------------------------------------------------------ employees grid

def _assignment_on(employee, on_date):
	return frappe.db.get_value("Salary Structure Assignment",
		{"employee": employee, "docstatus": 1, "from_date": ["<=", on_date]},
		["name", "salary_structure", "base", "from_date", "income_tax_slab", "custom_pay_category"],
		order_by="from_date desc, creation desc", as_dict=True)


def _tax_slab(employee, structure):
	"""Income Tax Slab for a new assignment: the employee's latest one, else any used with this structure."""
	slab = frappe.db.get_value("Salary Structure Assignment", {"employee": employee, "docstatus": 1,
		"income_tax_slab": ["is", "set"]}, "income_tax_slab", order_by="from_date desc")
	return slab or frappe.db.get_value("Salary Structure Assignment", {"salary_structure": structure, "docstatus": 1,
		"income_tax_slab": ["is", "set"]}, "income_tax_slab", order_by="from_date desc")


def _categories():
	"""What the client picks from when assigning a salary: Pay Categories, each with its plain-words summary."""
	return [{"category": c.name, "label": c.name, "structure": c.salary_structure, "description": c.summary,
		"pay_basis": c.pay_basis, "attendance_required": c.attendance_required}
		for c in frappe.get_all("Pay Category", filters={"enabled": 1},
			fields=["name", "salary_structure", "summary", "pay_basis", "attendance_required"], order_by="name")]


def _category_label(assignment, _labels=None):
	if not assignment:
		return None
	return assignment.get("custom_pay_category") or _("(choose a category)")


def _resolve_category(row, cur):
	"""(category, structure) for a requested change. A row may name a category (preferred) or, from older
	callers, a structure. With neither, the employee's current category is kept."""
	cat = row.get("category")
	if cat:
		structure = frappe.db.get_value("Pay Category", cat, "salary_structure")
		if not structure:
			frappe.throw(_("Unknown pay category {0}").format(cat))
		return cat, structure
	structure = row.get("structure") or (cur.salary_structure if cur else None)
	if cur and cur.get("custom_pay_category") and cur.salary_structure == structure:
		return cur.custom_pay_category, structure
	from spotledger_hr.utilities.pay_category import category_for_structure
	return category_for_structure(structure, get_pay_basis(row["employee"])), structure


@frappe.whitelist()
def employee_grid(status="Active", department=None, search=None, company=None):
	"""Rows for the Excel-like employee grid, plus the lists the dropdown cells need."""
	_require("Employee")
	company = _default_company(company)
	filters = {"company": company}
	if status and status != "All":
		filters["status"] = status
	if department:
		filters["department"] = ["descendants of (inclusive)", department]
	or_filters = None
	if search:
		like = f"%{search}%"
		or_filters = {"name": ["like", like], "employee_name": ["like", like], "custom_old_code": ["like", like],
			"custom_gov_id_number": ["like", like]}
	emps = frappe.get_list("Employee", filters=filters, or_filters=or_filters, fields=GRID_FIELDS,
		order_by="employee_name asc", limit_page_length=5000)
	cat = {c.name: c.label for c in frappe.get_all("Salary Structure", fields=["name", "custom_category_label as label"])}
	rows = []
	for e in emps:
		now = _assignment_on(e.name, today())
		fut = frappe.db.get_value("Salary Structure Assignment",
			{"employee": e.name, "docstatus": 1, "from_date": [">", today()]},
			["base", "from_date"], order_by="from_date asc", as_dict=True)
		e.update({"base": flt(now.base) if now else None, "structure": now.salary_structure if now else None,
			"category": _category_label(now, cat), "salary_from": now.from_date if now else None,
			"future_base": flt(fut.base) if fut else None, "future_from": fut.from_date if fut else None,
			"pay_basis": get_pay_basis(e.name)})
		rows.append(e)
	return {"rows": rows, "editable": sorted(GRID_EDITABLE), "pay_bases": list(PAY_BASES), "categories": _categories(),
		"departments": frappe.get_all("Department", filters={"company": company, "is_group": 0}, pluck="name",
			order_by="name"),
		"designations": frappe.get_all("Designation", pluck="name", order_by="name"), "company": company}


@frappe.whitelist(methods=["POST"])
def employee_grid_save(changes):
	"""changes = [{name, values: {field: value}}]. Each row saves on its own; a bad row is reported, not fatal."""
	_require("Employee", "write")
	saved, errors = [], []
	for ch in _loads(changes, []):
		sp = "grid_" + frappe.generate_hash(length=6)
		frappe.db.savepoint(sp)
		try:
			vals = ch.get("values") or {}
			bad = set(vals) - GRID_EDITABLE
			if bad:
				frappe.throw(_("Not editable in the grid: {0}").format(", ".join(sorted(bad))))
			doc = frappe.get_doc("Employee", ch["name"])
			for k, v in vals.items():
				doc.set(k, v or None)
			doc.save()
			saved.append(doc.name)
		except Exception as e:
			frappe.db.rollback(save_point=sp)
			errors.append({"name": ch.get("name"), "error": _plain(e)})
	return {"saved": saved, "errors": errors}


def _plain(e):
	msg = frappe.as_unicode(e)
	return frappe.utils.strip_html_tags(msg) if "<" in msg else msg


# ------------------------------------------------------------------ salary changes

def _last_posted_month(employee):
	return frappe.db.sql("select max(start_date) from `tabSalary Slip` where employee=%s and docstatus=1", employee)[0][0]


def _plan_change(row, effective, mode=None, value=None):
	emp = row["employee"]
	e = frappe.db.get_value("Employee", emp, ["employee_name", "status", "company", "relieving_date"], as_dict=True)
	if not e:
		return {"employee": emp, "blocked": _("Employee not found")}
	cur = _assignment_on(emp, effective) or _assignment_on(emp, today())
	old = flt(cur.base) if cur else 0.0
	new = row.get("new_base")
	if new in (None, ""):
		v = flt(value)
		new = {"set": v, "add": old + v, "percent": old * (1 + v / 100.0)}.get(mode)
		if new is None:
			return {"employee": emp, "blocked": _("Give a new salary or a change")}
	new = round(flt(new))
	category, structure = _resolve_category(row, cur)
	out = {"employee": emp, "employee_name": e.employee_name, "old_base": old, "new_base": new,
		"change": new - old, "old_structure": cur.salary_structure if cur else None, "structure": structure,
		"category": category, "old_category": cur.get("custom_pay_category") if cur else None,
		"effective_month": str(effective), "blocked": None}
	posted = _last_posted_month(emp)
	if not structure:
		out["blocked"] = _("No pay category chosen")
	elif new <= 0:
		out["blocked"] = _("Salary must be above zero")
	elif e.status != "Active":
		out["blocked"] = _("Employee is {0}").format(e.status)
	elif posted and getdate(posted) >= getdate(effective):
		out["blocked"] = _("Payroll for {0} is already posted: choose {1} or later").format(
			getdate(posted).strftime("%B %Y"), add_months_label(posted))
	elif new == old and structure == out["old_structure"] and (category == out["old_category"] or not category):
		out["blocked"] = _("No change")
	return out


def add_months_label(d):
	return frappe.utils.add_months(get_first_day(getdate(d)), 1).strftime("%B %Y")


@frappe.whitelist()
def salary_change_preview(rows, effective_month, mode=None, value=None):
	"""rows = [{employee, new_base?, structure?}]. mode/value (set | add | percent) fill rows without new_base."""
	_require("Salary Structure Assignment")
	eff = get_first_day(getdate(effective_month))
	plans = [_plan_change(r, eff, mode, value) for r in _loads(rows, [])]
	ok = [p for p in plans if not p.get("blocked")]
	return {"rows": plans, "effective_month": str(eff), "old_total": sum(p.get("old_base", 0) for p in ok),
		"new_total": sum(p.get("new_base", 0) for p in ok), "changed": len(ok), "blocked": len(plans) - len(ok)}


@frappe.whitelist(methods=["POST"])
def salary_change_apply(rows, effective_month, mode=None, value=None):
	"""Create the new assignments from the effective month. Rows that cannot change are skipped and reported."""
	_require("Salary Structure Assignment", "create")
	eff = get_first_day(getdate(effective_month))
	changed, skipped = [], []
	for r in _loads(rows, []):
		p = _plan_change(r, eff, mode, value)
		if p.get("blocked"):
			skipped.append({"employee": p["employee"], "reason": p["blocked"]})
			continue
		sp = "sal_" + frappe.generate_hash(length=6)
		frappe.db.savepoint(sp)
		try:
			same = frappe.get_all("Salary Structure Assignment", {"employee": p["employee"], "from_date": eff,
				"docstatus": 1}, pluck="name")
			for n in same:  # re-pricing the same month replaces that month's assignment
				frappe.get_doc("Salary Structure Assignment", n).cancel()
			company = frappe.db.get_value("Employee", p["employee"], "company")
			doj = frappe.db.get_value("Employee", p["employee"], "date_of_joining")
			doc = frappe.get_doc({"doctype": "Salary Structure Assignment", "employee": p["employee"],
				"salary_structure": p["structure"], "custom_pay_category": p.get("category"),
				"from_date": max(eff, getdate(doj)), "base": p["new_base"],
				"company": company, "income_tax_slab": _tax_slab(p["employee"], p["structure"])})
			doc.insert()
			doc.submit()
			sync_employee(p["employee"])
			refresh_draft_slip(p["employee"], eff)
			changed.append({"employee": p["employee"], "assignment": doc.name, "base": p["new_base"]})
		except Exception as e:
			frappe.db.rollback(save_point=sp)
			skipped.append({"employee": p["employee"], "reason": _plain(e)})
	return {"changed": changed, "skipped": skipped}


@frappe.whitelist()
def salary_history(employee):
	_require("Salary Structure Assignment")
	cat = {c.name: c.label for c in frappe.get_all("Salary Structure", fields=["name", "custom_category_label as label"])}
	rows = frappe.get_all("Salary Structure Assignment", {"employee": employee, "docstatus": 1},
		["from_date", "base", "salary_structure", "custom_pay_category"], order_by="from_date desc, creation desc")
	for r in rows:
		r["category"] = r.custom_pay_category or cat.get(r.salary_structure) or r.salary_structure
	return rows


# ------------------------------------------------------------------ end employment / rejoin

def _final_month_pay_estimate(employee, last_day):
	a = _assignment_on(employee, last_day)
	if not a:
		return None
	start = get_first_day(last_day)
	dim = get_last_day(last_day).day
	days = (getdate(last_day) - start).days + 1
	return {"base": flt(a.base), "days": days, "days_in_month": dim, "estimate": round(flt(a.base) * days / dim)}


@frappe.whitelist()
def end_employment_preview(employee, last_working_day):
	_require("Employee")
	from spotledger_hr.api.advance_entry import _employee_ledger
	e = frappe.db.get_value("Employee", employee, ["employee_name", "status", "date_of_joining", "department"], as_dict=True)
	last = getdate(last_working_day)
	posted = _last_posted_month(employee)
	return {"employee": employee, "employee_name": e.employee_name, "status": e.status,
		"final_month": str(get_first_day(last)), "final_month_posted": bool(posted and getdate(posted) >= get_first_day(last)),
		"final_pay": _final_month_pay_estimate(employee, last),
		"advance_balance": flt(_employee_ledger(employee).balance),
		"pay_basis": get_pay_basis(employee)}


@frappe.whitelist(methods=["POST"])
def end_employment(employee, last_working_day, reason=None):
	"""Last working day is paid in full. Status becomes Left once the final month's payroll is posted
	(a Salary Slip cannot be made for a Left employee), straight away if it already is."""
	_require("Employee", "write")
	doc = frappe.get_doc("Employee", employee)
	last = getdate(last_working_day)
	if doc.status == "Left":
		frappe.throw(_("{0} has already left.").format(doc.employee_name))
	if last < getdate(doc.date_of_joining):
		frappe.throw(_("Last working day is before the joining date."))
	doc.relieving_date = last
	doc.custom_exit_reason = reason
	doc.save()
	posted = _last_posted_month(employee)
	if posted and get_last_day(getdate(posted)) >= last:
		frappe.db.set_value("Employee", employee, "status", "Left")
	# a draft for a month after the last day makes no sense; the final month's draft is recalculated
	for s in frappe.get_all("Salary Slip", {"employee": employee, "docstatus": 0, "start_date": [">", last]}, pluck="name"):
		frappe.delete_doc("Salary Slip", s, force=True)
	refresh_draft_slip(employee, get_first_day(last))
	return {"employee": employee, "relieving_date": str(last),
		"status": frappe.db.get_value("Employee", employee, "status")}


def slip_submitted_mark_leaver(doc, method=None):
	"""Salary Slip on_submit: the final month is posted, so the employee is now Left."""
	rel = frappe.db.get_value("Employee", doc.employee, "relieving_date")
	if rel and getdate(rel) <= getdate(doc.end_date):
		frappe.db.set_value("Employee", doc.employee, "status", "Left")


def slip_cancelled_unmark_leaver(doc, method=None):
	rel = frappe.db.get_value("Employee", doc.employee, "relieving_date")
	if rel and getdate(rel) <= getdate(doc.end_date) and frappe.db.get_value("Employee", doc.employee, "status") == "Left":
		frappe.db.set_value("Employee", doc.employee, "status", "Active")


def _assign_holiday_list(new_emp, old_name, from_date):
	"""HRMS gets an employee's holidays from a Holiday List Assignment; a rejoiner needs a fresh one."""
	hl = frappe.db.get_value("Holiday List Assignment", {"applicable_for": "Employee", "assigned_to": old_name,
		"docstatus": 1}, "holiday_list", order_by="from_date desc")
	hl = hl or new_emp.get("holiday_list") or frappe.db.sql(
		"""select holiday_list from `tabHoliday List Assignment` where docstatus=1 and applicable_for='Employee'
		group by holiday_list order by count(*) desc limit 1""")[0][0]
	doc = frappe.get_doc({"doctype": "Holiday List Assignment", "applicable_for": "Employee",
		"assigned_to": new_emp.name, "from_date": from_date, "holiday_list": hl})
	doc.insert()
	doc.submit()


def employee_default_holiday_list(doc, method=None):
	"""A brand-new employee has no Holiday List Assignment, so pay/attendance fail with 'No Holiday List was
	found'. Give them the company default list from their joining date (rejoin makes its own)."""
	if doc.flags.get("skip_holiday_assignment") or frappe.db.exists("Holiday List Assignment",
			{"applicable_for": "Employee", "assigned_to": doc.name, "docstatus": 1}):
		return
	hl = doc.get("holiday_list") or frappe.db.get_value("Company", doc.company, "default_holiday_list")
	if not hl or not doc.date_of_joining:
		return
	a = frappe.get_doc({"doctype": "Holiday List Assignment", "applicable_for": "Employee",
		"assigned_to": doc.name, "from_date": doc.date_of_joining, "holiday_list": hl})
	a.insert(ignore_permissions=True)
	a.submit()


@frappe.whitelist(methods=["POST"])
def rejoin(employee, joining_date, base=None, structure=None, department=None, designation=None, category=None):
	"""A returning employee gets a NEW Employee record copied from the old one, so each stint keeps its own
	joining/leaving dates, leave and advances. The old record stays closed and is linked."""
	_require("Employee", "create")
	old = frappe.get_doc("Employee", employee)
	if old.status != "Left":
		frappe.throw(_("{0} has not left. End employment first.").format(old.employee_name))
	join = getdate(joining_date)
	if old.relieving_date and join <= getdate(old.relieving_date):
		frappe.throw(_("Rejoining date must be after the last working day ({0}).").format(old.relieving_date))
	last = _assignment_on(employee, old.relieving_date or today())
	category, structure = _resolve_category({"employee": employee, "category": category, "structure": structure}, last)
	base = flt(base) or (flt(last.base) if last else 0)
	if not structure or base <= 0:
		frappe.throw(_("Choose a pay category and a salary."))
	new = frappe.copy_doc(old)
	new.name = None
	new.status = "Active"
	new.date_of_joining = join
	new.relieving_date = None
	new.custom_exit_reason = None
	new.user_id = None
	new.custom_previous_employee = old.name
	new.scheduled_confirmation_date = None
	new.final_confirmation_date = None
	new.contract_end_date = None
	new.notice_number_of_days = None
	if department:
		new.department = department
	if designation:
		new.designation = designation
	new.flags.skip_holiday_assignment = True
	if old.attendance_device_id:
		# the card/biometric ID is unique: it moves to the new stay (the old record keeps its history)
		frappe.db.set_value("Employee", old.name, "attendance_device_id", None, update_modified=False)
	new.insert()
	_assign_holiday_list(new, old.name, join)
	a = frappe.get_doc({"doctype": "Salary Structure Assignment", "employee": new.name, "salary_structure": structure,
		"from_date": join, "base": base, "company": new.company, "custom_pay_category": category,
		"income_tax_slab": (last.income_tax_slab if last else None) or _tax_slab(employee, structure)})
	a.insert()
	a.submit()
	sync_employee(new.name)
	return {"employee": new.name, "employee_name": new.employee_name, "structure": structure, "base": base}


@frappe.whitelist(methods=["POST"])
def close_out_leavers():
	"""Active employees whose last day has passed and whose final month is already posted become Left.
	Returns those still waiting for their final payroll."""
	_require("Employee", "write")
	done, waiting = [], []
	for e in frappe.get_all("Employee", {"status": "Active", "relieving_date": ["<", today()]},
			["name", "employee_name", "relieving_date"]):
		posted = _last_posted_month(e.name)
		if posted and get_last_day(getdate(posted)) >= getdate(e.relieving_date):
			frappe.db.set_value("Employee", e.name, "status", "Left")
			done.append(e.name)
		else:
			waiting.append({"employee": e.name, "employee_name": e.employee_name, "relieving_date": e.relieving_date})
	return {"closed": done, "waiting_for_final_payroll": waiting}


# ------------------------------------------------------------------ pay sheet

def refresh_draft_slip(employee, month):
	"""Recalculate the employee's draft slip for the month, if there is one."""
	start, _end = _month(month)
	name = frappe.db.get_value("Salary Slip", {"employee": employee, "start_date": start, "docstatus": 0})
	if name:
		return _recalc(name)


def _recalc(name):
	doc = frappe.get_doc("Salary Slip", name)
	doc.set("earnings", [])
	doc.set("deductions", [])
	doc.save()
	return doc


def _eligible(start, end, company, department):
	"""Employees on the sheet for this month: employed during it, with a draft or posted slip or able to get one."""
	cond = ["e.company = %(company)s", "e.date_of_joining <= %(end)s",
		"(e.relieving_date is null or e.relieving_date >= %(start)s)",
		"(e.status = 'Active' or exists (select 1 from `tabSalary Slip` s where s.employee = e.name "
		" and s.start_date = %(start)s and s.docstatus < 2))"]
	args = {"company": company, "start": start, "end": end}
	if department:
		lft, rgt = frappe.db.get_value("Department", department, ["lft", "rgt"])
		cond.append("e.department in (select name from tabDepartment where lft >= %(lft)s and rgt <= %(rgt)s)")
		args.update({"lft": lft, "rgt": rgt})
	return frappe.db.sql(f"""select e.name, e.employee_name, e.custom_old_code, e.department, e.designation,
			e.date_of_joining, e.relieving_date, e.status, e.custom_attendance_required
		from tabEmployee e where {' and '.join(cond)} order by e.department, e.employee_name""", args, as_dict=True)


NO_ATTENDANCE = _("Attendance missing: this employee is paid from attendance and has none for the month. Generate it (or enter it in Bulk Attendance) first.")


def _no_attendance(emp, start, end):
	"""True for an employee paid from attendance who has no submitted Attendance at all in their working part
	of the month: a salary cannot be worked out from nothing, so none is made."""
	if not emp.custom_attendance_required:
		return False
	first = max(getdate(start), getdate(emp.date_of_joining))
	last = min(getdate(end), getdate(emp.relieving_date)) if emp.relieving_date else getdate(end)
	if first > last:
		return False
	return not frappe.db.exists("Attendance", {"employee": emp.name, "docstatus": 1,
		"attendance_date": ["between", [first, last]]})


def _ensure_slip(emp, start, end, company, create=True):
	name = frappe.db.get_value("Salary Slip", {"employee": emp.name, "start_date": start, "docstatus": ["<", 2]})
	if name:
		return name, None
	if not create:
		return None, _("No slip for this month")
	asg = _assignment_on(emp.name, end)
	if not asg or flt(asg.base) <= 0 or not frappe.db.exists("Salary Detail",
			{"parent": asg.salary_structure, "parenttype": "Salary Structure"}):
		return None, _("No salary assigned")
	try:
		doc = frappe.get_doc({"doctype": "Salary Slip", "employee": emp.name, "start_date": start, "end_date": end,
			"posting_date": end, "company": company, "payroll_frequency": "Monthly"})
		doc.insert()
		return doc.name, None
	except Exception as e:
		return None, _plain(e)


def _structure_columns(structures):
	"""Sheet columns from the structures' own components, earnings then deductions, in structure order."""
	cols = {"earnings": [], "deductions": []}
	seen = {"earnings": set(), "deductions": set()}
	for s in structures:
		for sec in ("earnings", "deductions"):
			for d in frappe.get_all("Salary Detail", {"parent": s, "parenttype": "Salary Structure", "parentfield": sec},
					["salary_component"], order_by="idx"):
				lab = _label(d.salary_component)
				if lab not in seen[sec]:
					seen[sec].add(lab)
					cols[sec].append({"key": lab, "label": lab, "locked": d.salary_component in LOCKED_COMPONENTS})
	return cols


def _inputs(slip_doc, start):
	"""Calculated value (what payroll would work out) and the typed override, per input field."""
	calc_doc = frappe.get_doc("Salary Slip", slip_doc.name)
	calc_doc.flags.ignore_pay_overrides = True
	calc = {"paid_days": calc_doc._paid_days(), "overtime_hours": calc_doc._overtime_hours(),
		"gzt_overtime_hours": calc_doc._gzt_overtime_hours(), "short_hours": calc_doc._deficiency_hours(),
		"deficiency_days": None, "deficiency_amount": None}
	ov = {r.field: r for r in frappe.get_all("Pay Override", {"employee": slip_doc.employee, "period_start": start},
		["field", "value", "reason"])}
	return {f: {"calc": calc[f], "override": ov[f].value if f in ov else None, "reason": ov[f].reason if f in ov else None}
		for f in INPUT_FIELDS}


def _sheet_row(emp, slip_name, start, end, err=None):
	row = {"employee": emp.name, "employee_name": emp.employee_name, "code": emp.custom_old_code or emp.name,
		"department": emp.department, "designation": emp.designation, "date_of_joining": emp.date_of_joining,
		"relieving_date": emp.relieving_date, "emp_status": emp.status, "slip": slip_name, "error": err,
		"pay_basis": get_pay_basis(emp.name, end)}
	if not slip_name:
		row.update({"status": "Error", "amounts": {}, "inputs": {}, "gross": 0, "deductions": 0, "net": 0})
		return row
	s = frappe.get_doc("Salary Slip", slip_name)
	amounts = {}
	comp_of = {}
	for sec in ("earnings", "deductions"):
		for d in s.get(sec):
			lab = _label(d.salary_component)
			amounts[lab] = flt(amounts.get(lab)) + flt(d.amount)
			comp_of[lab] = d.salary_component
	structure_components = {}
	for sec in ("earnings", "deductions"):
		for d in frappe.get_all("Salary Detail", {"parent": s.salary_structure, "parenttype": "Salary Structure",
				"parentfield": sec}, ["salary_component"], order_by="idx"):
			structure_components[_label(d.salary_component)] = d.salary_component
			amounts.setdefault(_label(d.salary_component), 0.0)
	asal = {r.salary_component: r.amount for r in frappe.get_all("Additional Salary",
		{"employee": emp.name, "payroll_date": ["between", [start, end]], "docstatus": 1, "custom_pay_sheet": 1,
		"overwrite_salary_structure_amount": 1}, ["salary_component", "amount"])}
	row.update({"status": "Posted" if s.docstatus == 1 else "Draft", "docstatus": s.docstatus,
		"structure": s.salary_structure,
		"category": frappe.db.get_value("Salary Structure", s.salary_structure, "custom_category_label"),
		"base": flt(frappe.db.get_value("Salary Structure Assignment", s.get("salary_structure_assignment"), "base"))
			if s.get("salary_structure_assignment") else flt((_assignment_on(emp.name, end) or {}).get("base")),
		"days_in_month": get_last_day(start).day, "payment_days": s.payment_days, "amounts": amounts,
		"components": structure_components, "gross": flt(s.gross_pay), "deductions": flt(s.total_deduction),
		"net": flt(s.net_pay), "amount_overrides": {_label(c): a for c, a in asal.items()},
		"inputs": _inputs(s, start), "payroll_entry": s.payroll_entry})
	return row


@frappe.whitelist()
def pay_sheet_plan(month, department=None, company=None):
	"""Who is on the month's sheet, without building any slip: the screen loads them in chunks and shows progress."""
	_require("Salary Slip")
	start, end = _month(month)
	company = _default_company(company)
	return {"employees": [e.name for e in _eligible(start, end, company, department)]}


@frappe.whitelist()
def pay_sheet(month, department=None, company=None, recalc=0, employees=None):
	"""The month's sheet: one row per employee, columns from the salary structures. Creates the draft slips
	that are missing; recalc=1 rebuilds every draft from the latest attendance, salary and overrides.
	employees (optional list) loads just those people, for the chunked loading with a progress bar."""
	_require("Salary Slip")
	start, end = _month(month)
	company = _default_company(company)
	emps = _eligible(start, end, company, department)
	only = _loads(employees, None)
	if only is not None:
		keep = set(only)
		emps = [e for e in emps if e.name in keep]
	# Drafts are only made for the latest payroll month onwards: opening an older, finished month must not
	# invent slips for people who were deliberately not paid then.
	latest = frappe.db.sql("select max(start_date) from `tabSalary Slip` where docstatus=1 and company=%s", company)[0][0]
	create = not latest or start >= getdate(latest)
	rows, structures = [], []
	for e in emps:
		have = frappe.db.get_value("Salary Slip", {"employee": e.name, "start_date": start, "docstatus": ["<", 2]},
			["name", "docstatus"], as_dict=True)
		if (not have or have.docstatus == 0) and (have or create) and _no_attendance(e, start, end):
			r = _sheet_row(e, None, start, end, NO_ATTENDANCE)
			r["att_missing"] = True
			rows.append(r)
			continue
		name, err = _ensure_slip(e, start, end, company, create)
		if name and cint(recalc) and frappe.db.get_value("Salary Slip", name, "docstatus") == 0:
			try:
				_recalc(name)
			except Exception as ex:
				err = _plain(ex)
		try:
			r = _sheet_row(e, name, start, end, err)
		except Exception as ex:
			r = _sheet_row(e, None, start, end, _plain(ex))
		if r.get("structure") and r["structure"] not in structures:
			structures.append(r["structure"])
		rows.append(r)
	totals = {"gross": sum(r["gross"] for r in rows), "deductions": sum(r["deductions"] for r in rows),
		"net": sum(r["net"] for r in rows)}
	depts = sorted({r["department"] for r in rows if r["department"]})
	return {"month": str(start), "company": company, "columns": _structure_columns(structures), "rows": rows,
		"totals": totals, "departments": depts, "drafts": sum(1 for r in rows if r["status"] == "Draft"),
		"posted": sum(1 for r in rows if r["status"] == "Posted"),
		"errors": sum(1 for r in rows if r["status"] == "Error")}


def _attendance_scope(start, end, company, department, employees=None):
	"""People on the sheet whose pay comes from attendance (and whose month is still open), plus the last
	day attendance can be judged: yesterday at the latest, and never past the last check-in on file, because
	a day after the last check-in only means the machine has not been read yet, not that nobody came."""
	emps = {e.name: e for e in _eligible(start, end, company, department)}
	if employees is not None:
		keep = set(_loads(employees, []))
		emps = {k: v for k, v in emps.items() if k in keep}
	need = frappe.get_all("Employee", {"name": ["in", list(emps)], "custom_attendance_required": 1},
		pluck="name") if emps else []
	posted = set(frappe.get_all("Salary Slip", {"employee": ["in", need or [""]], "start_date": start, "docstatus": 1},
		pluck="employee"))
	need = [n for n in need if n not in posted]
	last_in = frappe.db.sql("""select max(date(time)) from `tabEmployee Checkin`
		where time between %s and %s""", (f"{start} 00:00:00", f"{end} 23:59:59"))[0][0]
	through = min(getdate(end), getdate(add_days(today(), -1)), getdate(last_in)) if last_in else None
	return emps, need, through, last_in


def _attendance_state(emp, start, through, days_fn):
	"""What is missing for one person: working days with no Attendance yet, split into days with a full
	check-in/out pair (become Present), days with no check-ins at all (become Absent) and days with only
	one punch (need fixing first)."""
	first = max(getdate(start), getdate(emp.date_of_joining))
	last = min(getdate(through), getdate(emp.relieving_date)) if emp.relieving_date else getdate(through)
	out = {"present": 0, "absent": 0, "incomplete": 0, "marked": 0, "no_rule": False}
	if first > last:
		return out
	data = days_fn(emp.name, first, last)
	out["no_rule"] = not data["attendance_rule"]
	for d in data["days"]:
		if d["attendance"]:
			out["marked"] += 1
		elif d["status"] == "Present":
			out["present"] += 1
		elif d["status"] == "Missing":
			out["absent"] += 1
		elif d["status"] == "Incomplete":
			out["incomplete"] += 1
	return out


@frappe.whitelist()
def pay_sheet_attendance(month, department=None, company=None, employees=None):
	"""For the people paid from attendance: how many days of the month still have no Attendance, so the
	sheet can warn before the slips are trusted. Optional employees list for chunked loading."""
	_require("Salary Slip")
	from spotledger_hr.spotledger_hr.doctype.bulk_attendance.bulk_attendance import _employee_days
	start, end = _month(month)
	company = _default_company(company)
	emps, need, through, last_in = _attendance_scope(start, end, company, department, employees)
	res = {}
	if through:
		for n in need:
			st = _attendance_state(emps[n], start, through, _employee_days)
			if st["present"] or st["absent"] or st["incomplete"] or st["no_rule"] or not st["marked"]:
				res[n] = st
	return {"through": str(through) if through else None, "last_checkin": str(last_in) if last_in else None,
		"required": len(need), "employees": res}


@frappe.whitelist(methods=["POST"])
def pay_sheet_generate_attendance(month, department=None, company=None, employees=None):
	"""Create and submit the missing Attendance from the check-ins, through the same per-employee routine
	the Bulk Attendance window uses (so the Attendance Rule checks apply). Present for a full IN/OUT day,
	Absent for a working day with no check-ins, one-punch days are left for fixing."""
	_require("Attendance", "create")
	from spotledger_hr.spotledger_hr.doctype.bulk_attendance.bulk_attendance import (
		_employee_days, create_employee_attendance)
	start, end = _month(month)
	company = _default_company(company)
	emps, need, through, last_in = _attendance_scope(start, end, company, department, employees)
	tot = {"people": 0, "present": 0, "absent": 0, "incomplete": 0, "failed": [], "through": str(through) if through else None}
	if not through:
		return tot
	for n in need:
		e = emps[n]
		st = _attendance_state(e, start, through, _employee_days)
		if not (st["present"] or st["absent"] or st["incomplete"]):
			continue
		first = max(getdate(start), getdate(e.date_of_joining))
		last = min(getdate(through), getdate(e.relieving_date)) if e.relieving_date else getdate(through)
		try:
			r = create_employee_attendance(n, first, last)
		except Exception as ex:
			frappe.clear_messages()
			tot["failed"].append({"employee": n, "employee_name": e.employee_name, "error": _plain(ex)})
			continue
		tot["people"] += 1
		tot["present"] += r["present"]
		tot["absent"] += r["absent"]
		tot["incomplete"] += len(r["incomplete"])
		for f in r["failed"]:
			tot["failed"].append({"employee": n, "employee_name": e.employee_name, "error": f"{f['date']}: {f['error']}"})
	return tot


def _set_override(employee, start, field, value, reason=None):
	existing = frappe.db.get_value("Pay Override", {"employee": employee, "period_start": start, "field": field})
	if value in (None, ""):
		if existing:
			frappe.delete_doc("Pay Override", existing, force=True)
		return
	if existing:
		doc = frappe.get_doc("Pay Override", existing)
		doc.value, doc.reason = flt(value), reason
		doc.save()
	else:
		frappe.get_doc({"doctype": "Pay Override", "employee": employee, "period_start": start, "field": field,
			"value": flt(value), "reason": reason}).insert()


def _set_component_amount(employee, slip, start, end, label, value):
	"""A typed amount for one component is a sheet-owned Additional Salary that overwrites the structure."""
	comp = None
	for sec in ("earnings", "deductions"):
		for d in frappe.get_all("Salary Detail", {"parent": slip.salary_structure, "parenttype": "Salary Structure",
				"parentfield": sec}, ["salary_component"]):
			if _label(d.salary_component) == label:
				comp = d.salary_component
	if not comp:
		frappe.throw(_("{0} is not part of this employee's pay.").format(label))
	if comp in LOCKED_COMPONENTS:
		frappe.throw(_("{0} comes from Advance Deductions; change it in Advance Entry.").format(comp))
	for n in frappe.get_all("Additional Salary", {"employee": employee, "salary_component": comp,
			"payroll_date": ["between", [start, end]], "docstatus": 1, "custom_pay_sheet": 1}, pluck="name"):
		frappe.get_doc("Additional Salary", n).cancel()
	if value in (None, ""):
		return
	doc = frappe.get_doc({"doctype": "Additional Salary", "employee": employee, "salary_component": comp,
		"amount": flt(value), "payroll_date": end, "company": slip.company, "overwrite_salary_structure_amount": 1,
		"custom_pay_sheet": 1})
	doc.insert()
	doc.submit()


@frappe.whitelist(methods=["POST"])
def pay_sheet_save(month, edits, company=None):
	"""edits = [{employee, field, value, reason?}]. field is one of the input fields or 'amount:<column>'.
	An empty value clears the override. Returns the refreshed rows of the employees touched."""
	_require("Salary Slip", "write")
	start, end = _month(month)
	touched, errors = [], []
	for ed in _loads(edits, []):
		emp = ed["employee"]
		sp = "ps_" + frappe.generate_hash(length=6)
		frappe.db.savepoint(sp)
		try:
			slip_name = frappe.db.get_value("Salary Slip", {"employee": emp, "start_date": start, "docstatus": ["<", 2]})
			if not slip_name:
				frappe.throw(_("No slip for this month."))
			slip = frappe.get_doc("Salary Slip", slip_name)
			if slip.docstatus == 1:
				frappe.throw(_("Payroll for this employee is already posted."))
			f = ed["field"]
			if f in ("deficiency_days", "deficiency_amount") and ed.get("value") not in (None, "") \
					and not deducts_unpaid_days(emp, end):
				frappe.throw(_("{0} is paid a fixed salary and the category does not deduct days not worked. "
					"Switch it on in the Pay Category first.").format(_category_label(_assignment_on(emp, end))))
			if f in INPUT_FIELDS:
				_set_override(emp, start, f, ed.get("value"), ed.get("reason"))
			elif f.startswith("amount:"):
				_set_component_amount(emp, slip, start, end, f[7:], ed.get("value"))
			else:
				frappe.throw(_("Unknown field {0}").format(f))
			if emp not in touched:
				touched.append(emp)
		except Exception as e:
			frappe.db.rollback(save_point=sp)
			errors.append({"employee": emp, "field": ed.get("field"), "error": _plain(e)})
	rows = []
	for emp in touched:
		_recalc_for(emp, start)
		e = frappe.db.get_value("Employee", emp, ["name", "employee_name", "custom_old_code", "department", "designation",
			"date_of_joining", "relieving_date", "status"], as_dict=True)
		name = frappe.db.get_value("Salary Slip", {"employee": emp, "start_date": start, "docstatus": ["<", 2]})
		rows.append(_sheet_row(e, name, start, end))
	return {"rows": rows, "errors": errors}


def _recalc_for(emp, start):
	name = frappe.db.get_value("Salary Slip", {"employee": emp, "start_date": start, "docstatus": 0})
	if name:
		_recalc(name)


def _payroll_entry_for(department, start, end, company, employees):
	"""The department's Payroll Entry for the month: an existing one is reused, otherwise made like last month's."""
	pe = frappe.db.get_value("Payroll Entry", {"department": department, "start_date": start, "end_date": end,
		"company": company, "docstatus": ["<", 2]})
	if pe:
		doc = frappe.get_doc("Payroll Entry", pe)
	else:
		tmpl = frappe.db.get_value("Payroll Entry", {"department": department, "company": company, "docstatus": ["<", 2]},
			["payroll_payable_account", "cost_center", "currency", "exchange_rate", "payroll_frequency", "project"],
			order_by="start_date desc", as_dict=True) or {}
		doc = frappe.get_doc({"doctype": "Payroll Entry", "company": company, "department": department,
			"posting_date": end, "start_date": start, "end_date": end, "payroll_frequency": "Monthly",
			"payroll_payable_account": tmpl.get("payroll_payable_account") or frappe.db.get_value("Company", company,
				"default_payroll_payable_account"),
			"cost_center": tmpl.get("cost_center") or frappe.db.get_value("Company", company, "cost_center"),
			"currency": tmpl.get("currency") or frappe.db.get_value("Company", company, "default_currency"),
			"exchange_rate": tmpl.get("exchange_rate") or 1, "project": tmpl.get("project")})
	have = {r.employee for r in doc.get("employees")}
	for emp in employees:
		if emp not in have:
			doc.append("employees", {"employee": emp})
	doc.flags.ignore_mandatory = True
	doc.save() if doc.get("name") else doc.insert()
	return doc


@frappe.whitelist(methods=["POST"])
def pay_sheet_post(month, department=None, company=None):
	"""Post the month: every draft slip is rebuilt, tied to its department's Payroll Entry and submitted, and the
	accrual Journal Entry is made. Rows with an error are left out and reported."""
	_require("Salary Slip", "submit")
	from hrms.payroll.doctype.payroll_entry.payroll_entry import submit_salary_slips_for_employees
	start, end = _month(month)
	company = _default_company(company)
	by_dept = {}
	skipped = []
	for e in _eligible(start, end, company, department):
		name = frappe.db.get_value("Salary Slip", {"employee": e.name, "start_date": start, "docstatus": 0})
		if name and _no_attendance(e, start, end):
			skipped.append({"employee": e.name, "reason": NO_ATTENDANCE})
			continue
		if not name:
			if not frappe.db.exists("Salary Slip", {"employee": e.name, "start_date": start, "docstatus": 1}):
				skipped.append({"employee": e.name, "reason": _("No draft slip")})
			continue
		try:
			doc = _recalc(name)
			if flt(doc.net_pay) < 0:
				skipped.append({"employee": e.name, "reason": _("Net pay is negative")})
				continue
		except Exception as ex:
			skipped.append({"employee": e.name, "reason": _plain(ex)})
			continue
		by_dept.setdefault(e.department, []).append((e.name, name, doc.salary_structure))
	results = []
	frappe.flags.enqueue_payroll_entry = False
	for dept, items in by_dept.items():
		pe = _payroll_entry_for(dept, start, end, company, [i[0] for i in items])
		for emp, slip, _s in items:
			frappe.db.set_value("Salary Slip", slip, "payroll_entry", pe.name, update_modified=False)
		pe.db_set({"salary_slips_created": 1, "status": "Submitted", "number_of_employees": len(pe.employees)})
		pe.reload()
		slip_list = [(i[1], i[2]) for i in items]
		submit_salary_slips_for_employees(pe, slip_list, publish_progress=False)
		pe.reload()
		submitted = frappe.db.count("Salary Slip", {"payroll_entry": pe.name, "docstatus": 1, "start_date": start})
		failed = [i[0] for i in items if frappe.db.get_value("Salary Slip", i[1], "docstatus") != 1]
		for emp in failed:
			skipped.append({"employee": emp, "reason": _("Could not be submitted; see the Error Log")})
		jv = frappe.db.get_value("Salary Slip", {"payroll_entry": pe.name, "docstatus": 1, "start_date": start},
			"journal_entry")
		results.append({"department": dept, "payroll_entry": pe.name, "submitted": submitted, "journal_entry": jv})
	return {"posted": results, "skipped": skipped}


# ------------------------------------------------------------------ department transfers

def apply_due_transfers():
	"""Daily job: transfers dated in the future are applied on their day."""
	for name in frappe.get_all("Department Transfer", filters={"applied": 0, "effective_date": ["<=", nowdate()]}, pluck="name"):
		frappe.get_doc("Department Transfer", name).apply()


def _transfer_blockers(employee, effective):
	emp = frappe.db.get_value("Employee", employee, ["status", "date_of_joining", "relieving_date"], as_dict=True)
	if emp.status == "Left":
		return _("Has left the company")
	if frappe.db.exists("Salary Slip", {"employee": employee, "docstatus": 1, "end_date": [">=", effective]}):
		return _("That month is already posted")
	if frappe.db.exists("Department Transfer", {"employee": employee, "effective_date": [">", effective]}):
		return _("Has a later transfer; undo it first")
	if emp.date_of_joining and getdate(effective) < getdate(emp.date_of_joining):
		return _("Date is before joining")
	if emp.relieving_date and getdate(effective) > getdate(emp.relieving_date):
		return _("Date is after the leaving date")


def _split_view(employee, start, end, gross, net):
	"""How the month's cost is shared between departments, with amounts when a slip figure is given."""
	from spotledger_hr.utilities.department_split import segments
	segs = segments(employee, start, end)
	total = sum(s["days"] for s in segs) or 1
	out = {}
	for s in segs:
		d = out.setdefault(s["department"], {"department": s["department"], "days": 0})
		d["days"] += s["days"]
	rows = list(out.values())
	used_g = used_n = 0.0
	for i, d in enumerate(rows):
		last = i == len(rows) - 1
		d["gross"] = flt(gross - used_g, 2) if last else flt(gross * d["days"] / total, 2)
		d["net"] = flt(net - used_n, 2) if last else flt(net * d["days"] / total, 2)
		used_g += d["gross"]
		used_n += d["net"]
	return rows


@frappe.whitelist()
def transfer_preview(employees, to_department, effective_date):
	"""For each employee: what the transfer does this month, whether it is allowed, and how the cost is shared."""
	_require("Employee")
	employees = _loads(employees, [])
	eff = getdate(effective_date)
	start, end = _month(eff)
	out = []
	for emp in employees:
		e = frappe.db.get_value("Employee", emp, ["employee_name", "department", "custom_old_code"], as_dict=True)
		block = _transfer_blockers(emp, eff)
		if not block and e.department == to_department and not frappe.db.exists(
				"Department Transfer", {"employee": emp, "applied": 0}):
			block = _("Already in that department")
		slip = frappe.db.get_value("Salary Slip", {"employee": emp, "start_date": start, "docstatus": ["<", 2]},
			["name", "gross_pay", "net_pay"], as_dict=True)
		split = []
		if not block:
			# preview the split as if the transfer existed: days before the date stay where they were
			from spotledger_hr.utilities.department_split import department_on, _history
			emp_row = frappe.db.get_value("Employee", emp, ["date_of_joining", "relieving_date"], as_dict=True)
			first = max(start, getdate(emp_row.date_of_joining)) if emp_row.date_of_joining else start
			last = min(end, getdate(emp_row.relieving_date)) if emp_row.relieving_date else end
			history = _history(emp)
			by, day = {}, first
			while day <= last:
				d = department_on(emp, day, e.department, history) if day < eff else to_department
				by[d] = by.get(d, 0) + 1
				day = add_days(day, 1)
			total = sum(by.values()) or 1
			g, n = (flt(slip.gross_pay), flt(slip.net_pay)) if slip else (0, 0)
			items = list(by.items())
			ug = un = 0.0
			for i, (d, days) in enumerate(items):
				lastrow = i == len(items) - 1
				gg = flt(g - ug, 2) if lastrow else flt(g * days / total, 2)
				nn = flt(n - un, 2) if lastrow else flt(n * days / total, 2)
				ug += gg
				un += nn
				split.append({"department": d, "days": days, "gross": gg, "net": nn})
		out.append({"employee": emp, "employee_name": e.employee_name, "old_code": e.custom_old_code,
			"from_department": e.department, "to_department": to_department, "blocked": block,
			"has_slip": bool(slip), "split": split})
	return {"effective_date": str(eff), "rows": out}


@frappe.whitelist(methods=["POST"])
def transfer_apply(employees, to_department, effective_date, reason=None):
	_require("Employee", "write")
	employees = _loads(employees, [])
	eff = getdate(effective_date)
	done, failed = [], []
	for emp in employees:
		block = _transfer_blockers(emp, eff)
		if block:
			failed.append({"employee": emp, "reason": block})
			continue
		try:
			frappe.get_doc({"doctype": "Department Transfer", "employee": emp, "to_department": to_department,
				"effective_date": eff, "reason": reason}).insert()
			done.append(emp)
		except Exception as ex:
			failed.append({"employee": emp, "reason": _plain(ex)})
	return {"done": done, "failed": failed, "pending": eff > getdate(nowdate())}


@frappe.whitelist()
def transfer_history(employee=None, limit=200):
	_require("Employee")
	filters = {"employee": employee} if employee else {}
	rows = frappe.get_all("Department Transfer", filters=filters, order_by="effective_date desc, creation desc",
		fields=["name", "employee", "employee_name", "effective_date", "from_department", "to_department", "reason", "applied"],
		limit=cint(limit))
	for r in rows:
		r["can_undo"] = not frappe.db.exists("Department Transfer", {"employee": r["employee"],
			"effective_date": [">", r["effective_date"]]}) and not frappe.db.exists("Salary Slip",
			{"employee": r["employee"], "docstatus": 1, "end_date": [">=", r["effective_date"]]})
	return rows


@frappe.whitelist(methods=["POST"])
def transfer_undo(name):
	"""Take back the employee's latest transfer, while its month is still open."""
	_require("Employee", "write")
	t = frappe.get_doc("Department Transfer", name)
	if frappe.db.exists("Department Transfer", {"employee": t.employee, "effective_date": [">", t.effective_date]}):
		frappe.throw(_("Undo the later transfer first."))
	if frappe.db.exists("Salary Slip", {"employee": t.employee, "docstatus": 1, "end_date": [">=", t.effective_date]}):
		frappe.throw(_("That month is already posted."))
	if t.applied:
		frappe.db.set_value("Employee", t.employee, "department", t.from_department)
	eff = t.effective_date
	frappe.delete_doc("Department Transfer", name, force=1)
	refresh_draft_slip(t.employee, eff)
	refresh_draft_slip(t.employee, nowdate())
	return {"ok": 1}


@frappe.whitelist()
def department_cost(month, company=None):
	"""The month's cost by department, with mid-month transfers shared by days. Reads posted and draft slips."""
	_require("Salary Slip")
	start, end = _month(month)
	company = _default_company(company)
	slips = frappe.get_all("Salary Slip", filters={"start_date": start, "docstatus": ["<", 2], "company": company},
		fields=["name", "employee", "employee_name", "department", "gross_pay", "net_pay", "docstatus"])
	by = {}
	moved = []
	for s in slips:
		parts = _split_view(s.employee, start, end, flt(s.gross_pay), flt(s.net_pay)) or [
			{"department": s.department, "days": 0, "gross": flt(s.gross_pay), "net": flt(s.net_pay)}]
		if len(parts) > 1:
			moved.append({"employee": s.employee, "employee_name": s.employee_name, "parts": parts})
		for p in parts:
			d = by.setdefault(p["department"] or "-", {"department": p["department"] or "-", "employees": 0, "gross": 0.0, "net": 0.0})
			d["gross"] += p["gross"]
			d["net"] += p["net"]
			d["employees"] += 1
	rows = sorted(by.values(), key=lambda d: d["department"])
	return {"month": str(start), "rows": rows, "moved": moved,
		"total_gross": sum(r["gross"] for r in rows), "total_net": sum(r["net"] for r in rows)}
