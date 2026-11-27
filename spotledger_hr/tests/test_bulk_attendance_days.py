"""Bulk Attendance day view (Peachtree window): day types, check-in grouping, saving check-ins
and creating attendance. Synthetic fixtures only; every test rolls back. Run on the bfi dev site."""
import unittest
import frappe
from frappe.utils import get_datetime
from spotledger_hr.spotledger_hr.doctype.bulk_attendance import bulk_attendance as ba

HOLIDAY = '2026-08-14'    # Friday, named holiday (Independence Day)
MISSING = '2026-08-15'    # Saturday, working day with no check-ins
SUNDAY = '2026-08-16'     # Sunday, weekly off
PRESENT = '2026-08-17'    # Monday, IN and OUT
NIGHT = '2026-08-18'      # Tuesday, overnight shift: OUT at 05:00 on the 19th
HALF = '2026-08-19'       # Wednesday, only an IN
FROM, TO = HOLIDAY, HALF


class TestBulkAttendanceDays(unittest.TestCase):
	def setUp(self):
		assert frappe.local.site == 'bfi.local', 'Run on the bfi dev site'
		frappe.flags.in_test = True
		frappe.in_test = True
		if not frappe.db.exists('Warehouse Type', 'Transit'):
			frappe.get_doc(dict(doctype='Warehouse Type', name='Transit')).insert()
		if not frappe.db.exists('Gender', 'Male'):
			frappe.get_doc(dict(doctype='Gender', gender='Male')).insert()
		self.company = '_Bulk Days Test'
		if not frappe.db.exists('Company', self.company):
			frappe.get_doc(dict(doctype='Company', company_name=self.company, abbr='BDT', default_currency='PKR', country='Pakistan')).insert()
		# Employee insert commits (an app hook), so fixtures are reused rather than inserted each run
		if not frappe.db.exists('Holiday List', '_BDT Holidays'):
			hl = frappe.get_doc(dict(doctype='Holiday List', holiday_list_name='_BDT Holidays', from_date='2026-01-01', to_date='2026-12-31'))
			hl.append('holidays', dict(holiday_date=HOLIDAY, description='<p>Independence Day</p>', weekly_off=0))
			hl.append('holidays', dict(holiday_date=SUNDAY, description='Sunday', weekly_off=1))
			hl.insert()
		if not frappe.db.exists('Attendance Rule', '_BDT Rule'):
			frappe.get_doc(dict(doctype='Attendance Rule', name='_BDT Rule', company=self.company, factory_start_time='08:00:00', factory_end_time='17:00:00', wage_rate_hours=8.5, required_factory_hours=8.5, break_duration_minutes=30, overtime_multiplier=1.5)).insert()
		frappe.db.set_value('Attendance Rule', '_BDT Rule', 'allow_absent_on_holiday', 0)
		self.rule = frappe._dict(name='_BDT Rule')
		self.employee = self.make_employee('Synthetic Bulk Worker', holiday_list='_BDT Holidays', custom_attendance_rule=self.rule.name)
		# a clean slate for the synthetic employee (rolled back after each test)
		for dt, f in (('Employee Checkin', 'time'), ('Attendance', 'attendance_date')):
			for n in frappe.get_all(dt, filters={'employee': self.employee}, pluck='name'):
				if dt == 'Attendance' and frappe.db.get_value(dt, n, 'docstatus') == 1:
					frappe.get_doc(dt, n).cancel()
				frappe.delete_doc(dt, n, force=1)
		self.punch('IN', f'{PRESENT} 08:00:00')
		self.punch('OUT', f'{PRESENT} 17:00:00')
		self.punch('IN', f'{NIGHT} 20:00:00', NIGHT)
		self.punch('OUT', '2026-08-19 05:00:00', NIGHT)
		self.half_in = self.punch('IN', f'{HALF} 08:00:00')

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_cache()

	def make_employee(self, first_name, **extra):
		name = frappe.db.get_value('Employee', {'first_name': first_name, 'company': self.company})
		if name:
			if extra:
				frappe.db.set_value('Employee', name, extra)
			return name
		return frappe.get_doc(dict(doctype='Employee', first_name=first_name, custom_father_name='Synthetic Parent', gender='Male', date_of_birth='1990-01-01', date_of_joining='2026-01-01', company=self.company, **extra)).insert().name

	def punch(self, log_type, time, attendance_date=None):
		return frappe.get_doc(dict(doctype='Employee Checkin', employee=self.employee, log_type=log_type, time=time, custom_attendance_date=attendance_date or time[:10])).insert().name

	def days(self):
		return {d['date']: d for d in ba.get_employee_days(self.employee, FROM, TO)['days']}

	def test_day_types_and_statuses(self):
		d = self.days()
		self.assertEqual(len(d), 6)
		self.assertEqual((d[HOLIDAY]['day_type'], d[HOLIDAY]['holiday'], d[HOLIDAY]['status']), ('Holiday', 'Independence Day', 'Holiday'))
		self.assertEqual((d[SUNDAY]['day_type'], d[SUNDAY]['status']), ('Weekly Off', 'Weekly Off'))
		self.assertEqual(d[MISSING]['status'], 'Missing')
		self.assertEqual(d[PRESENT]['status'], 'Present')
		self.assertEqual(d[HALF]['status'], 'Incomplete')

	def test_overnight_out_stays_on_shift_day(self):
		d = self.days()
		self.assertEqual(d[NIGHT]['status'], 'Present')
		self.assertEqual(d[NIGHT]['out_time'], '2026-08-19 05:00:00')
		self.assertEqual(d[HALF]['punches'], 1)

	def test_range_limits(self):
		with self.assertRaises(frappe.ValidationError):
			ba.get_employee_days(self.employee, TO, FROM)
		with self.assertRaises(frappe.ValidationError):
			ba.get_employee_days(self.employee, '2026-01-01', '2026-12-31')

	def test_save_updates_creates_and_deletes(self):
		d = self.days()
		r = ba.save_employee_days(self.employee, [
			dict(date=PRESENT, in_name=d[PRESENT]['in_name'], in_time=f'{PRESENT} 08:30:00', out_name=d[PRESENT]['out_name'], out_time=''),
			dict(date=HALF, in_name=self.half_in, in_time=f'{HALF} 08:00:00', out_name=None, out_time=f'{HALF} 16:00:00'),
		])
		self.assertEqual((r['updated'], r['created'], r['deleted']), (1, 1, 1))
		d = self.days()
		self.assertEqual(d[PRESENT]['in_time'], f'{PRESENT} 08:30:00')
		self.assertEqual(d[PRESENT]['status'], 'Incomplete')
		self.assertEqual(d[HALF]['status'], 'Present')

	def test_save_rejects_out_before_in(self):
		with self.assertRaises(frappe.ValidationError):
			ba.save_employee_days(self.employee, [dict(date=HALF, in_name=self.half_in, in_time=f'{HALF} 08:00:00', out_name=None, out_time=f'{HALF} 07:00:00')])

	def test_save_rejects_another_employees_checkin(self):
		other = self.make_employee('Synthetic Other')
		with self.assertRaises(frappe.ValidationError):
			ba.save_employee_days(other, [dict(date=HALF, in_name=self.half_in, in_time='', out_name=None, out_time='')])

	def test_create_leaves_off_days_unmarked_by_default(self):
		r = ba.create_employee_attendance(self.employee, FROM, TO)
		self.assertEqual((r['present'], r['absent'], r['absent_off_days'], r['off_days_skipped']), (2, 1, 0, 2))
		self.assertEqual(r['incomplete'], [HALF])
		self.assertEqual(r['failed'], [])
		d = self.days()
		self.assertEqual(d[MISSING]['attendance_status'], 'Absent')
		self.assertEqual(d[PRESENT]['attendance_status'], 'Present')
		self.assertIsNone(d[SUNDAY]['attendance'])
		self.assertIsNone(d[HOLIDAY]['attendance'])

	def test_create_marks_chosen_off_days_absent(self):
		r = ba.create_employee_attendance(self.employee, FROM, TO, absent_off_days=[SUNDAY, HOLIDAY])
		self.assertEqual(r['absent_off_days'], 1)  # the Sunday
		# the holiday is refused: the Attendance Rule doesn't allow Absent on holidays
		self.assertEqual([f['date'] for f in r['failed']], [HOLIDAY])
		self.assertEqual(self.days()[SUNDAY]['attendance_status'], 'Absent')

	def test_create_absent_on_holiday_when_rule_allows(self):
		frappe.db.set_value('Attendance Rule', self.rule.name, 'allow_absent_on_holiday', 1)
		frappe.clear_cache()
		r = ba.create_employee_attendance(self.employee, FROM, TO, absent_off_days=[HOLIDAY])
		self.assertEqual((r['absent_off_days'], r['failed']), (1, []))

	def test_create_skips_days_already_marked(self):
		ba.create_employee_attendance(self.employee, FROM, TO)
		r = ba.create_employee_attendance(self.employee, FROM, TO)
		self.assertEqual((r['present'], r['absent'], r['already_marked']), (0, 0, 3))
