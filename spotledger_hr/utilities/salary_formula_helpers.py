# Copyright (c) 2026, SpotLedger and contributors
# For license information, please see license.txt

"""
Shared, employee/period-parameterised logic behind the Breeze Wages formula
helpers (days_in_month, hourly_rate, required_hours, the OT multipliers).

Two separate HRMS code paths evaluate these formulas and each needs its own
copy of these functions injected into its own eval namespace:
  - SalarySlip.eval_condition_and_formula(), via self.whitelisted_globals
    (see controllers/salary_slip_controller.py)
  - SalaryStructureAssignment._evaluate_component_table(), via the data dict
    returned by _get_component_eval_context() (see
    controllers/salary_structure_assignment_controller.py)
Both call sites are HRMS core methods we don't own, so the shared math lives
here and each controller binds it into whatever namespace its call site
actually reads from.
"""

import calendar

import frappe
from frappe.utils import flt, get_last_day, getdate


def days_in_month_for(date_str) -> int:
    d = getdate(date_str)
    return calendar.monthrange(d.year, d.month)[1]


def get_attendance_rule(employee):
    rule_name = frappe.get_cached_value("Employee", employee, "custom_attendance_rule")
    if not rule_name:
        return None
    return frappe.get_cached_doc("Attendance Rule", rule_name)


PAY_BASES = ("Fixed monthly", "Absences only", "Full attendance")


def get_pay_basis(employee, on_date=None):
    """The pay basis in force on a date: from the Pay Category on the salary assignment of that date, else
    Employee.custom_pay_basis, else the two legacy flags (so nobody's pay changes silently)."""
    from spotledger_hr.utilities.pay_category import basis_from_category
    basis = basis_from_category(employee, on_date)
    if basis in PAY_BASES:
        return basis
    if frappe.get_meta("Employee").has_field("custom_pay_basis"):
        basis = frappe.db.get_value("Employee", employee, "custom_pay_basis")
        if basis in PAY_BASES:
            return basis
    vals = frappe.db.get_value("Employee", employee,
        ["custom_generate_salary_based_on_attendance", "custom_deduct_only_absences"], as_dict=True) or {}
    if vals.get("custom_deduct_only_absences"):
        return "Absences only"
    return "Full attendance" if vals.get("custom_generate_salary_based_on_attendance") else "Fixed monthly"


def deduct_only_absences_employee(employee, on_date=None):
    """Pay basis 'Absences only': only true absences reduce pay (no OT, no short-hour deficiency)."""
    return get_pay_basis(employee, on_date) == "Absences only"


def absences_reduce_pay(employee, on_date=None):
    """'Fixed monthly' staff never lose pay to attendance; anything to deduct is typed as Deficiency."""
    return get_pay_basis(employee, on_date) != "Fixed monthly"


def deducts_unpaid_days(employee, on_date=None):
    """Do days not worked reduce this employee's pay? Attendance-based pay always does. A fixed monthly salary
    does only when its Pay Category says so (absences and unpaid leave, and typed Deficiency, then deduct
    salary / days in the month per day); fixed monthly staff without a category keep the old behaviour."""
    if absences_reduce_pay(employee, on_date):
        return True
    from spotledger_hr.utilities.pay_category import category_on
    cat = category_on(employee, on_date)
    return bool(cat and frappe.db.get_value("Pay Category", cat, "deduct_unpaid_days"))


def get_pay_override(employee, period_start, field):
    """The typed override for this employee/month/field, or None when payroll should calculate it."""
    if not frappe.db.table_exists("Pay Override"):  # site not migrated yet
        return None
    start = getdate(period_start).replace(day=1)
    row = frappe.db.get_value("Pay Override",
        {"employee": employee, "period_start": start, "field": field}, "value")
    return None if row is None else flt(row)


def deficiency_adjustment(employee, base, start_date):
    """Deficiency typed on the pay sheet: a direct amount wins over days
    (days x monthly salary / days in the month). 0 when nothing is typed."""
    if not deducts_unpaid_days(employee, get_last_day(start_date)):
        return 0.0
    amount = get_pay_override(employee, start_date, "deficiency_amount")
    if amount is not None:
        return amount
    days = get_pay_override(employee, start_date, "deficiency_days")
    if days is not None:
        return flt(base) / days_in_month_for(start_date) * days
    return 0.0


def friday_absence_policy(employee, start_date, end_date):
    """Read-only opt-in: distinct submitted Friday absences, never missing work."""
    rule = get_attendance_rule(employee)
    hours = flt(rule.get("friday_absence_deficiency_hours")) if rule else 0
    effective = rule.get("friday_absence_policy_from_date") if rule else None
    if hours <= 0 or not effective:
        return 0, 0.0
    count = frappe.db.sql(
        """SELECT COUNT(DISTINCT attendance_date) FROM `tabAttendance`
        WHERE employee=%(employee)s AND docstatus=1 AND status='Absent'
          AND attendance_date BETWEEN %(start)s AND %(end)s
          AND attendance_date >= %(effective)s AND DAYOFWEEK(attendance_date)=6""",
        {"employee": employee, "start": start_date, "end": end_date, "effective": effective},
    )[0][0]
    return int(count), hours


def required_wage_hours(employee) -> float:
    """Net hours/day used as the hourly-rate divisor = wage_rate_hours minus
    break. Deliberately independent of required_factory_hours, which drives
    the daily regular/overtime split in the Attendance Rule Engine and may
    differ per rule (e.g. a driver's 9-hour shift)."""
    rule = get_attendance_rule(employee)
    if not rule:
        return 8.0
    net = flt(rule.wage_rate_hours) - flt(rule.break_duration_minutes or 0) / 60
    return net or 8.0


def compute_hourly_rate(employee, base, start_date) -> float:
    days = days_in_month_for(start_date)
    hours = required_wage_hours(employee)
    return flt(base) / (days * hours) if days and hours else 0


def overtime_multiplier(employee) -> float:
    """Per-employee multiplier from the assigned Attendance Rule. `0` is a
    valid, intentional value (e.g. a role ineligible for paid overtime), so
    it must not fall back to the 1.5 default — only the absence of a rule
    should."""
    rule = get_attendance_rule(employee)
    if not rule:
        return 1.5
    return flt(rule.overtime_multiplier)


def gzt_overtime_multiplier(employee) -> float:
    """See overtime_multiplier() — same rationale for not treating `0` as
    falsy."""
    rule = get_attendance_rule(employee)
    if not rule:
        return 2.0
    return flt(rule.gazetted_overtime_multiplier)
