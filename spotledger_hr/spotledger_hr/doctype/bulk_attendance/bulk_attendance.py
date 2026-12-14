# -*- coding: utf-8 -*-
# Copyright (c) 2025, SpotLedger and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, getdate, get_datetime, cstr, get_time, strip_html_tags
from datetime import datetime, timedelta
import json
from spotledger_hr.utilities.employee_utils import absent_blocked_by_holiday, get_holiday_list_for_employee


class BulkAttendance(Document):
    def validate(self):
        if self.from_date and self.to_date and self.from_date > self.to_date:
            frappe.throw("From Date cannot be greater than To Date")
            
    @frappe.whitelist()
    def load_data(self, docname=None):
        """Load employee checkin data based on filters"""
        # Get the document if docname is provided, otherwise use self
        if docname:
            doc = frappe.get_doc("Bulk Attendance", docname)
        else:
            doc = self

        # Load the document to ensure we have the latest data
        doc.reload()

        doc.clear_attendance_data()

        # Get list of employees to process (only those with custom_attendance_required = 1)
        employee_filters = {
            "custom_attendance_required": 1
        }
        if doc.employee:
            employee_filters["name"] = doc.employee
        
        employees = frappe.get_all("Employee", filters=employee_filters, fields=["name", "employee_name", "employee_number"])
        
        if not employees:
            frappe.msgprint("No employees found matching the filter criteria.")
            return {"message": "No employees found", "count": 0}

        # Build filters for Employee Checkin
        checkin_filters = {
            "time": ["between", [doc.get_datetime_from_date(doc.from_date), doc.get_datetime_to_date(doc.to_date)]]
        }

        if doc.employee:
            checkin_filters["employee"] = doc.employee

        # Get all checkin records
        checkin_records = frappe.get_all(
            "Employee Checkin",
            filters=checkin_filters,
            fields=["name", "employee", "employee_name", "time", "log_type", "shift"],
            order_by="employee, time"
        )

        # Group records by employee and date
        employee_date_map = {}
        for record in checkin_records:
            date_key = getdate(record.time).strftime("%Y-%m-%d")
            employee_key = record.employee

            if employee_key not in employee_date_map:
                employee_date_map[employee_key] = {}

            if date_key not in employee_date_map[employee_key]:
                employee_date_map[employee_key][date_key] = {
                    "checkin": None,
                    "checkout": None,
                    "checkin_doc": None,
                    "checkout_doc": None,
                    "employee_name": record.employee_name
                }

            # Take the first IN and last OUT of the day
            if record.log_type == "IN":
                if not employee_date_map[employee_key][date_key]["checkin"]:
                    employee_date_map[employee_key][date_key]["checkin"] = record.time
                    employee_date_map[employee_key][date_key]["checkin_doc"] = record.name
            elif record.log_type == "OUT":
                # Always take the last OUT time
                employee_date_map[employee_key][date_key]["checkout"] = record.time
                employee_date_map[employee_key][date_key]["checkout_doc"] = record.name

        # Generate all dates in the range
        from_date = getdate(doc.from_date)
        to_date = getdate(doc.to_date)
        current_date = from_date
        all_dates = []
        
        while current_date <= to_date:
            all_dates.append(current_date)
            current_date = current_date + timedelta(days=1)

        # Create attendance items for each employee for each day
        for employee in employees:
            employee_id = employee.name
            employee_name = employee.employee_name
            employee_code = employee.employee_number or ""
            
            for date in all_dates:
                date_str = date.strftime("%Y-%m-%d")
                
                # Check if there's attendance data for this employee on this date
                checkin = None
                checkout = None
                checkin_doc = None
                checkout_doc = None
                
                if employee_id in employee_date_map and date_str in employee_date_map[employee_id]:
                    record = employee_date_map[employee_id][date_str]
                    checkin = record["checkin"]
                    checkout = record["checkout"]
                    checkin_doc = record["checkin_doc"]
                    checkout_doc = record["checkout_doc"]

                # Extract date and time components
                check_in_date = None
                check_in_time = None
                check_out_date = None
                check_out_time = None
                
                if checkin:
                    # Ensure we have a datetime object
                    if isinstance(checkin, str):
                        checkin_dt = get_datetime(checkin)
                    else:
                        checkin_dt = checkin
                    
                    # Extract date and time as date/time objects
                    check_in_date = checkin_dt.date() if hasattr(checkin_dt, 'date') else getdate(checkin_dt)
                    check_in_time = checkin_dt.time() if hasattr(checkin_dt, 'time') else get_time(checkin_dt)
                
                if checkout:
                    # Ensure we have a datetime object
                    if isinstance(checkout, str):
                        checkout_dt = get_datetime(checkout)
                    else:
                        checkout_dt = checkout
                    
                    # Extract date and time as date/time objects
                    check_out_date = checkout_dt.date() if hasattr(checkout_dt, 'date') else getdate(checkout_dt)
                    check_out_time = checkout_dt.time() if hasattr(checkout_dt, 'time') else get_time(checkout_dt)
                
                doc.append("attendance_data", {
                    "employee": employee_id,
                    "employee_name": employee_name,
                    "employee_code": employee_code,
                    "day": date,
                    "check_in_date": check_in_date,
                    "check_in_time": check_in_time,
                    "check_out_date": check_out_date,
                    "check_out_time": check_out_time,
                    "checkin_docname": checkin_doc,
                    "checkout_docname": checkout_doc,
                    "original_checkin_time": checkin,
                    "original_checkout_time": checkout,
                    "status": doc.get_status(checkin, checkout, employee_id, date)
                })

        # Sort by employee and date
        doc.attendance_data.sort(key=lambda x: (x.employee, x.day))

        # Add serial numbers
        for i, item in enumerate(doc.attendance_data, 1):
            item.idx = i

        # Save the document to persist the data
        doc.save()

        return {"message": f"Successfully loaded {len(doc.attendance_data)} attendance records", "count": len(doc.attendance_data)}

    def get_status(self, checkin, checkout, employee=None, day=None):
        """Determine attendance status. With employee and day given, a day with no
        check-ins that is a named holiday is "Holiday" rather than "Absent"."""
        if checkin and checkout:
            return "Present"
        elif checkin or checkout:
            return "Error"
        elif employee and day and absent_blocked_by_holiday(employee, day)[0]:
            return "Holiday"
        else:
            return "Absent"

    def get_datetime_from_date(self, date):
        """Get datetime from date (start of day)"""
        return get_datetime(f"{date} 00:00:00")

    def get_datetime_to_date(self, date):
        """Get datetime from date (end of day)"""
        return get_datetime(f"{date} 23:59:59")

    def clear_attendance_data(self):
        """Clear existing attendance data"""
        self.attendance_data = []

    @frappe.whitelist()
    def bulk_update(self, docname=None):
        """Bulk update employee checkin records"""
        # Get the document if docname is provided, otherwise use self
        if docname:
            doc = frappe.get_doc("Bulk Attendance", docname)
        else:
            doc = self

        updated_count = 0

        for item in doc.attendance_data:
            if doc.has_changes(item):
                doc.update_checkin_records(item)
                updated_count += 1

        # Save the document to persist any status changes
        doc.save()

        if updated_count > 0:
            frappe.msgprint(f"Updated {updated_count} records successfully")
            return {"message": f"Successfully updated {updated_count} records"}
        else:
            frappe.msgprint("No changes detected to update")
            return {"message": "No changes to update"}

    def has_changes(self, item):
        """Check if item has changes"""
        # Check checkin changes
        original_checkin = get_datetime(item.original_checkin_time) if item.original_checkin_time else None
        new_checkin = None
        if item.check_in_date and item.check_in_time:
            new_checkin = get_datetime(f"{item.check_in_date} {item.check_in_time}")

        # Check if checkin changed
        if original_checkin != new_checkin:
            return True

        # Check checkout changes
        original_checkout = get_datetime(item.original_checkout_time) if item.original_checkout_time else None
        new_checkout = None
        if item.check_out_date and item.check_out_time:
            new_checkout = get_datetime(f"{item.check_out_date} {item.check_out_time}")

        # Check if checkout changed
        if original_checkout != new_checkout:
            return True

        return False

    def update_checkin_records(self, item):
        """Update checkin records for an employee day"""
        try:
            # Handle checkin record
            if item.check_in_date and item.check_in_time:
                new_checkin_time = get_datetime(f"{item.check_in_date} {item.check_in_time}")

                if item.checkin_docname:
                    # Update existing checkin record with both time and custom_attendance_date
                    frappe.db.set_value("Employee Checkin", item.checkin_docname, {
                        "time": new_checkin_time,
                        "custom_attendance_date": item.day
                    })
                else:
                    # Create new checkin record
                    checkin_doc = frappe.get_doc({
                        "doctype": "Employee Checkin",
                        "employee": item.employee,
                        "log_type": "IN",
                        "time": new_checkin_time,
                        "custom_attendance_date": item.day
                    })
                    checkin_doc.insert()
                    item.checkin_docname = checkin_doc.name
                    item.original_checkin_time = new_checkin_time
            elif item.checkin_docname and not (item.check_in_date and item.check_in_time):
                # User removed checkin data - delete the record
                frappe.delete_doc("Employee Checkin", item.checkin_docname)
                item.checkin_docname = None
                item.original_checkin_time = None

            # Handle checkout record
            if item.check_out_date and item.check_out_time:
                new_checkout_time = get_datetime(f"{item.check_out_date} {item.check_out_time}")

                if item.checkout_docname:
                    # Update existing checkout record with both time and custom_attendance_date
                    frappe.db.set_value("Employee Checkin", item.checkout_docname, {
                        "time": new_checkout_time,
                        "custom_attendance_date": item.day
                    })
                else:
                    # Create new checkout record
                    checkout_doc = frappe.get_doc({
                        "doctype": "Employee Checkin",
                        "employee": item.employee,
                        "log_type": "OUT",
                        "time": new_checkout_time,
                        "custom_attendance_date": item.day
                    })
                    checkout_doc.insert()
                    item.checkout_docname = checkout_doc.name
                    item.original_checkout_time = new_checkout_time
            elif item.checkout_docname and not (item.check_out_date and item.check_out_time):
                # User removed checkout data - delete the record
                frappe.delete_doc("Employee Checkin", item.checkout_docname)
                item.checkout_docname = None
                item.original_checkout_time = None

            # Update item status
            item.status = self.get_status(
                get_datetime(f"{item.check_in_date} {item.check_in_time}") if (item.check_in_date and item.check_in_time) else None,
                get_datetime(f"{item.check_out_date} {item.check_out_time}") if (item.check_out_date and item.check_out_time) else None,
                item.employee,
                item.day
            )

            # Update original times for reference
            if item.check_in_date and item.check_in_time:
                item.original_checkin_time = get_datetime(f"{item.check_in_date} {item.check_in_time}")
            if item.check_out_date and item.check_out_time:
                item.original_checkout_time = get_datetime(f"{item.check_out_date} {item.check_out_time}")

        except Exception as e:
            frappe.log_error(message=str(e), title=f"Error updating checkin for {item.employee} on {item.day}")
            frappe.throw(f"Error updating attendance for {item.employee_name} on {item.day}: {str(e)}")

    def get_employees_with_missing_data(self):
        """Get employees with missing checkin/checkout data"""
        missing_data = []

        for item in self.attendance_data:
            if item.status in ["Error", "Absent"]:
                missing_data.append({
                    "employee": item.employee,
                    "employee_name": item.employee_name,
                    "day": item.day,
                    "status": item.status,
                    "missing_checkin": not (item.check_in_date and item.check_in_time),
                    "missing_checkout": not (item.check_out_date and item.check_out_time)
                })

        return missing_data

    @frappe.whitelist()
    def bulk_create_attendance(self, docname=None, skip_duplicates=1, batch_size=50):
        """Create attendance records from bulk attendance data"""
        # Get the document if docname is provided, otherwise use self
        if docname:
            doc = frappe.get_doc("Bulk Attendance", docname)
        else:
            doc = self

        # Load the document to ensure we have the latest data
        doc.reload()

        if not doc.attendance_data:
            frappe.throw("No attendance data found. Please load data first.")

        # Initialize progress tracking
        total_records = len(doc.attendance_data)
        successful = 0
        failed = 0
        duplicates = 0
        skipped_holidays = 0
        failed_records = []
        duplicate_records = []

        # Send initial progress event
        initial_progress = [0, "Starting attendance creation...", f"0 of {total_records} - Success: 0, Failed: 0, Duplicates: 0"]
        print(f"DEBUG: Publishing initial progress: {initial_progress}")
        frappe.publish_realtime("attendance_progress", {
            "progress": initial_progress
        }, user=frappe.session.user)

        # Process each attendance item
        for i, item in enumerate(doc.attendance_data):
            try:
                # Holidays need no attendance record
                if item.status == "Holiday":
                    skipped_holidays += 1
                    continue

                # Check for existing attendance if skip_duplicates is enabled
                if skip_duplicates:
                    existing_attendance = frappe.db.exists("Attendance", {
                        "employee": item.employee,
                        "attendance_date": item.day,
                        "docstatus": 1
                    })

                    if existing_attendance:
                        duplicates += 1
                        duplicate_records.append({
                            "employee": item.employee,
                            "employee_name": item.employee_name,
                            "day": item.day,
                            "existing_attendance": existing_attendance
                        })
                        continue

                # Get employee details for required fields
                employee_doc = frappe.get_doc("Employee", item.employee)
                
                # Prepare attendance data with all required fields
                attendance_data = {
                    "doctype": "Attendance",
                    "employee": item.employee,
                    "employee_name": employee_doc.employee_name,
                    "attendance_date": item.day,
                    "status": item.status,  # Use the actual status (Present/Absent/Error)
                    "company": employee_doc.company,
                    "department": employee_doc.department
                }

                # Add check-in and check-out times if available
                if item.check_in_date and item.check_in_time:
                    check_in_datetime = get_datetime(f"{item.check_in_date} {item.check_in_time}")
                    attendance_data["in_time"] = check_in_datetime

                if item.check_out_date and item.check_out_time:
                    check_out_datetime = get_datetime(f"{item.check_out_date} {item.check_out_time}")
                    attendance_data["out_time"] = check_out_datetime

                # Create attendance record
                try:
                    attendance_doc = frappe.get_doc(attendance_data)
                    attendance_doc.insert()
                    attendance_doc.submit()
                    successful += 1
                except Exception as attendance_error:
                    # If attendance creation fails, add to failed records
                    failed += 1
                    failed_records.append({
                        "employee": item.employee,
                        "employee_name": item.employee_name,
                        "day": item.day,
                        "error": str(attendance_error)
                    })
                    frappe.log_error(message=str(attendance_error), title=f"Error creating attendance for {item.employee_name} on {item.day}")

                # Update progress via realtime after each record
                progress_percent = int((i + 1) / total_records * 100)
                progress_data = [progress_percent, f"Processing {item.employee_name}...", f"{i + 1} of {total_records} - Success: {successful}, Failed: {failed}, Duplicates: {duplicates}"]
                print(f"DEBUG: Publishing progress {i+1}/{total_records}: {progress_data}")
                frappe.publish_realtime("attendance_progress", {
                    "progress": progress_data
                }, user=frappe.session.user)

            except Exception as e:
                failed += 1
                failed_records.append({
                    "employee": item.employee,
                    "employee_name": item.employee_name,
                    "day": item.day,
                    "error": str(e)
                })
                frappe.log_error(message=str(e), title=f"Error processing attendance for {item.employee_name} on {item.day}")

        # Final progress update
        final_progress = [100, "Completed", f"Total: {total_records}, Success: {successful}, Failed: {failed}, Duplicates: {duplicates}"]
        print(f"DEBUG: Publishing final progress: {final_progress}")
        frappe.publish_realtime("attendance_progress", {
            "progress": final_progress
        }, user=frappe.session.user)

        # Return results
        result = {
            "success": True,
            "total_records": total_records,
            "successful": successful,
            "failed": failed,
            "duplicates": duplicates,
            "skipped_holidays": skipped_holidays,
            "failed_records": failed_records,
            "duplicate_records": duplicate_records
        }

        return result


# ---------------------------------------------------------------------------
# Per-employee day view (Peachtree "Bulk Attendance" window).
# Nothing is stored on a Bulk Attendance document: the window reads Employee Checkins,
# the Holiday List and Attendance live, writes check-in corrections straight to Employee
# Checkin, and creates Attendance for the days that have none.
# ---------------------------------------------------------------------------

MAX_DAYS = 62


def _check_range(from_date, to_date):
    from_date, to_date = getdate(from_date), getdate(to_date)
    if from_date > to_date:
        frappe.throw(_("From Date cannot be after To Date"))
    if (to_date - from_date).days + 1 > MAX_DAYS:
        frappe.throw(_("Choose at most {0} days at a time").format(MAX_DAYS))
    return from_date, to_date


def _absent_on_holiday_allowed(rule):
    return bool(rule and frappe.get_cached_value("Attendance Rule", rule, "allow_absent_on_holiday"))


def _employee_days(employee, from_date, to_date):
    """One entry per calendar day for `employee`: day type (Working / Weekly Off / Holiday),
    first IN and last OUT check-in, and the Attendance already marked for that day.
    Check-ins are grouped by their attendance date (custom_attendance_date) when set, so an
    overnight shift's OUT after midnight stays on the day the shift started."""
    from_date, to_date = _check_range(from_date, to_date)
    emp = frappe.db.get_value(
        "Employee", employee, ["name", "employee_name", "company", "custom_attendance_rule"], as_dict=True
    )
    if not emp:
        frappe.throw(_("Employee {0} not found").format(employee))

    holiday_list = get_holiday_list_for_employee(employee, raise_exception=False)
    off = {}
    if holiday_list:
        for h in frappe.get_all(
            "Holiday",
            filters={"parent": holiday_list, "holiday_date": ["between", [from_date, to_date]]},
            fields=["holiday_date", "weekly_off", "description"],
        ):
            d = off.setdefault(getdate(h.holiday_date), {"weekly_off": True, "names": []})
            if not h.weekly_off:
                d["weekly_off"] = False
                name = strip_html_tags(h.description or "").strip()
                if name:
                    d["names"].append(name)

    punches = {}
    for c in frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": employee,
            "time": ["between", [f"{add_days(from_date, -1)} 00:00:00", f"{add_days(to_date, 1)} 23:59:59"]],
        },
        fields=["name", "time", "log_type", "custom_attendance_date"],
        order_by="time asc",
    ):
        day = getdate(c.custom_attendance_date) if c.custom_attendance_date else getdate(c.time)
        if from_date <= day <= to_date:
            punches.setdefault(day, []).append(c)

    marked = {}
    for a in frappe.get_all(
        "Attendance",
        filters={"employee": employee, "attendance_date": ["between", [from_date, to_date]], "docstatus": ["<", 2]},
        fields=["name", "status", "docstatus", "attendance_date"],
        order_by="docstatus asc",
    ):
        marked[getdate(a.attendance_date)] = a  # a submitted record wins over a draft

    days = []
    day = from_date
    while day <= to_date:
        o = off.get(day)
        day_type = "Working" if not o else ("Weekly Off" if o["weekly_off"] else "Holiday")
        logs = punches.get(day, [])
        first_in = next((c for c in logs if c.log_type == "IN"), None)
        last_out = next((c for c in reversed(logs) if c.log_type == "OUT"), None)
        if first_in and last_out:
            status = "Present"
        elif first_in or last_out:
            status = "Incomplete"
        else:
            status = "Missing" if day_type == "Working" else day_type
        a = marked.get(day)
        days.append({
            "date": str(day),
            "day_type": day_type,
            "holiday": ", ".join(o["names"]) if o and not o["weekly_off"] else "",
            "in_name": first_in.name if first_in else None,
            "in_time": str(first_in.time) if first_in else None,
            "out_name": last_out.name if last_out else None,
            "out_time": str(last_out.time) if last_out else None,
            "punches": len(logs),
            "status": status,
            "attendance": a.name if a else None,
            "attendance_status": a.status if a else None,
            "attendance_docstatus": a.docstatus if a else None,
        })
        day = add_days(day, 1)

    return {
        "employee": emp.name,
        "employee_name": emp.employee_name,
        "company": emp.company,
        "attendance_rule": emp.custom_attendance_rule,
        "absent_on_holiday_allowed": _absent_on_holiday_allowed(emp.custom_attendance_rule),
        "holiday_list": holiday_list,
        "days": days,
    }


@frappe.whitelist()
def get_employee_days(employee, from_date, to_date):
    frappe.has_permission("Employee", "read", doc=employee, throw=True)
    frappe.has_permission("Employee Checkin", "read", throw=True)
    return _employee_days(employee, from_date, to_date)


def _apply_punch(employee, day, log_type, name, new_time):
    """Make the day's first IN / last OUT check-in match new_time: update it, create it, or
    delete it when the time was cleared. Returns "updated", "created", "deleted" or None."""
    if new_time:
        new_time = get_datetime(new_time)
        if name:
            doc = frappe.get_doc("Employee Checkin", name)
            if doc.employee != employee or doc.log_type != log_type:
                frappe.throw(_("Check-in {0} does not belong to this employee's {1}").format(name, log_type))
            if get_datetime(doc.time) == new_time:
                return None  # this side of the day wasn't changed
            doc.time = new_time
            doc.custom_attendance_date = day
            doc.save()
            return "updated"
        frappe.get_doc({
            "doctype": "Employee Checkin", "employee": employee, "log_type": log_type,
            "time": new_time, "custom_attendance_date": day,
        }).insert()
        return "created"
    if name:
        if frappe.db.get_value("Employee Checkin", name, "employee") != employee:
            frappe.throw(_("Check-in {0} does not belong to this employee").format(name))
        frappe.delete_doc("Employee Checkin", name)
        return "deleted"
    return None


@frappe.whitelist()
def save_employee_days(employee, changes):
    """changes: [{date, in_name, in_time, out_name, out_time}] with full datetimes ("" clears).
    All or nothing: an error rolls back the whole request."""
    frappe.has_permission("Employee", "read", doc=employee, throw=True)
    changes = json.loads(changes) if isinstance(changes, str) else changes
    counts = {"updated": 0, "created": 0, "deleted": 0}
    already_marked = []
    for ch in changes or []:
        day = str(getdate(ch["date"]))
        if ch.get("in_time") and ch.get("out_time") and get_datetime(ch["out_time"]) <= get_datetime(ch["in_time"]):
            frappe.throw(_("{0}: check-out must be after check-in").format(frappe.format(day, "Date")))
        touched = False
        for log_type, nk, tk in (("IN", "in_name", "in_time"), ("OUT", "out_name", "out_time")):
            r = _apply_punch(employee, day, log_type, ch.get(nk), ch.get(tk))
            if r:
                counts[r] += 1
                touched = True
        if touched and frappe.db.exists("Attendance", {"employee": employee, "attendance_date": day, "docstatus": 1}):
            already_marked.append(day)
    counts["already_marked"] = already_marked
    return counts


@frappe.whitelist()
def create_employee_attendance(employee, from_date, to_date, absent_off_days=None):
    """Create and submit Attendance for every day in the range that has none:
    Present when the day has an IN and an OUT, Absent for a working day with no check-ins.
    Weekly offs and holidays with no check-ins are left unmarked unless their date is in
    absent_off_days (the user chose to mark them Absent). Days with only an IN or only an
    OUT are skipped: they need fixing first."""
    frappe.has_permission("Attendance", "create", throw=True)
    absent_off_days = set(json.loads(absent_off_days) if isinstance(absent_off_days, str) else (absent_off_days or []))
    # never mark days that have not happened yet (a month still running would get every coming day marked Absent)
    to_date = min(getdate(to_date), getdate(frappe.utils.nowdate()))
    if getdate(from_date) > getdate(to_date):
        return {"present": 0, "absent": 0, "absent_off_days": 0, "already_marked": 0, "off_days_skipped": 0, "incomplete": [], "failed": []}
    data = _employee_days(employee, from_date, to_date)
    res = {"present": 0, "absent": 0, "absent_off_days": 0, "already_marked": 0, "off_days_skipped": 0,
           "incomplete": [], "failed": []}
    for d in data["days"]:
        if d["attendance"]:
            res["already_marked"] += 1
            continue
        if d["status"] == "Incomplete":
            res["incomplete"].append(d["date"])
            continue
        off_day = d["day_type"] != "Working"
        if d["status"] == "Present":
            status = "Present"
        elif d["status"] == "Missing" or (off_day and d["date"] in absent_off_days):
            status = "Absent"
        else:
            res["off_days_skipped"] += 1
            continue
        doc = {"doctype": "Attendance", "employee": employee, "attendance_date": d["date"],
               "status": status, "company": data["company"]}
        if status == "Present":
            doc["in_time"], doc["out_time"] = d["in_time"], d["out_time"]
        frappe.db.savepoint("bulk_attendance_day")
        try:
            att = frappe.get_doc(doc)
            att.insert()
            att.submit()
        except Exception as e:
            frappe.db.rollback(save_point="bulk_attendance_day")
            frappe.clear_messages()
            res["failed"].append({"date": d["date"], "error": strip_html_tags(str(e))[:300]})
            continue
        if status == "Present":
            res["present"] += 1
        elif off_day:
            res["absent_off_days"] += 1
        else:
            res["absent"] += 1
    return res
