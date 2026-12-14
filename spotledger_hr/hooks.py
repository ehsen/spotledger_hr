app_name = "spotledger_hr"
app_title = "Spotledger Hr"
app_publisher = "SpotLedger"
app_description = "Frappe app to customize and override default frappe HRMS"
app_email = "ehsensiraj@spotledger.net"
app_license = "mit"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "spotledger_hr",
# 		"logo": "/assets/spotledger_hr/logo.png",
# 		"title": "Spotledger Hr",
# 		"route": "/spotledger_hr",
# 		"has_permission": "spotledger_hr.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
app_include_css = [
	"/assets/spotledger_hr/css/spotledger_hr.css",
	"/assets/spotledger_hr/css/bulk_attendance.css"
]
# Register custom JavaScript for Employee Advance bulk payment feature
app_include_js = [
	"/assets/spotledger_hr/js/employee_advance_bulk_payment.js"
]
# app_include_js = "/assets/spotledger_hr/js/spotledger_hr.js"

# include js, css files in header of web template
# web_include_css = "/assets/spotledger_hr/css/spotledger_hr.css"
# web_include_js = "/assets/spotledger_hr/js/spotledger_hr.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "spotledger_hr/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
doctype_js = {
    "Employee": "spotledger_hr/public/js/employee_qr_code.js",
    "Salary Slip": "spotledger_hr/public/js/salary_slip.js"
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "spotledger_hr/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
jinja = {
	"methods": [
		"spotledger_hr.utilities.qr_code_generator.get_employee_qr_code_with_legacy_code",
		"spotledger_hr.api.advance_entry.get_advance_slip_data",
	],
# 	"filters": "spotledger_hr.utils.jinja_filters"
}

# Installation
# ------------

# before_install = "spotledger_hr.install.before_install"
# after_install = "spotledger_hr.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "spotledger_hr.uninstall.before_uninstall"
# after_uninstall = "spotledger_hr.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "spotledger_hr.utils.before_app_install"
# after_app_install = "spotledger_hr.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "spotledger_hr.utils.before_app_uninstall"
# after_app_uninstall = "spotledger_hr.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "spotledger_hr.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

override_doctype_class = {
	"Attendance": "spotledger_hr.controllers.attendance_controller.AttendanceController",
	"Salary Slip": "spotledger_hr.controllers.salary_slip_controller.CustomSalarySlip",
	"Payroll Entry": "spotledger_hr.controllers.payroll_entry_controller.CustomPayrollEntry",
	"Salary Structure Assignment": "spotledger_hr.controllers.salary_structure_assignment_controller.CustomSalaryStructureAssignment",
}

# Document Events
# ---------------
# Hook on document methods and events

# Attendance validation is handled by AttendanceController.validate() via
# override_doctype_class above - no separate doc_events hook needed (having
# both caused the attendance rule engine to run twice per save).

doc_events = {
	"Employee": {
		"after_insert": "spotledger_hr.api.hr_desk.employee_default_holiday_list",
	},
    "Attendance Rule": {
        "validate": [
            "spotledger_hr.spotledger_hr.doctype.attendance_rule.attendance_rule.validate_friday_absence_policy",
            "spotledger_hr.spotledger_hr.doctype.attendance_rule.attendance_rule.validate_final_duration_rounding",
            "spotledger_hr.spotledger_hr.doctype.attendance_rule.attendance_rule.validate_overnight_tail_credit",
        ],
    },
	"Journal Entry": {
		"before_validate": "spotledger_hr.payroll_overrides.split_party_required_lines",
	},
	"Salary Slip": {
		"on_submit": ["spotledger_hr.payroll_advance_link.link_deductions",
			"spotledger_hr.api.hr_desk.slip_submitted_mark_leaver"],
		"on_cancel": ["spotledger_hr.payroll_advance_link.unlink_deductions",
			"spotledger_hr.api.hr_desk.slip_cancelled_unmark_leaver"],
	},
	"Employee Advance Deduction": {
		"before_cancel": "spotledger_hr.payroll_advance_link.block_cancel_if_processed",
	}
}


# Scheduled Tasks
# ---------------

scheduler_events = {
	"daily": ["spotledger_hr.api.hr_desk.apply_due_transfers", "spotledger_hr.utilities.pay_category.sync_all"],
}

# scheduler_events = {
# 	"all": [
# 		"spotledger_hr.tasks.all"
# 	],
# 	"daily": [
# 		"spotledger_hr.tasks.daily"
# 	],
# 	"hourly": [
# 		"spotledger_hr.tasks.hourly"
# 	],
# 	"weekly": [
# 		"spotledger_hr.tasks.weekly"
# 	],
# 	"monthly": [
# 		"spotledger_hr.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "spotledger_hr.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "spotledger_hr.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "spotledger_hr.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["spotledger_hr.utils.before_request"]
# after_request = ["spotledger_hr.utils.after_request"]

# Job Events
# ----------
# before_job = ["spotledger_hr.utils.before_job"]
# after_job = ["spotledger_hr.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"spotledger_hr.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

fixtures = [
    {
        "dt": "Custom Field",  # DocType for the fixture
        "filters": [
            ["module", "=", "Spotledger Hr"]  # Only include fields from this module
        ]
    },
    {
        "dt": "Property Setter",  # DocType for the fixture
        "filters": [
            ["module", "=", "Spotledger Hr"]  # Only include fields from this module
        ]
    },
    # Salary Component account mappings (Gross Salary, Overtime, Overtime GZT,
    # Advances, Deficiency) are intentionally NOT tracked as a fixture. Their
    # `accounts` child table is company/Chart-of-Accounts-specific live config,
    # not versioned app state — a stale fixture previously wiped it on
    # `bench migrate`. Edit these directly in the ERPNext UI/API per site.
]

# Frappe Assistant Core (MCP) tool integration
# ---------------------------------------------
assistant_tools = [
	"spotledger_hr.tools.attendance_checker_tool.AttendanceCheckerTool",
	"spotledger_hr.tools.submit_salary_slips_tool.SubmitSalarySlipsTool",
	"spotledger_hr.tools.create_salary_slips_tool.CreateSalarySlipsTool"
]