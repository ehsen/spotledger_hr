frappe.ui.form.on("Pay Category", {
	setup(frm) {
		frm.set_query("salary_structure", () => ({
			query: "spotledger_hr.spotledger_hr.doctype.pay_category.pay_category.structure_query",
			filters: { attendance_required: frm.doc.attendance_required ? 1 : 0, shift_hours: frm.doc.shift_hours || "",
				income_tax: frm.doc.income_tax ? 1 : 0, recover_advances: frm.doc.recover_advances ? 1 : 0 },
		}));
	},
});
