"""Add the Delivery Note field that records the HKMH Material Request.

Date: December 18, 2026

Stores the name of the Material Request created on the HKM Hyderabad ERP so the
same Delivery Note cannot be sent across twice.  It is a Data field, not a Link,
because the record lives on another site.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	custom_fields = {
		"Delivery Note": [
			{
				"dt": "Delivery Note",
				"fieldname": "custom_hkmh_material_request",
				"fieldtype": "Data",
				"label": "HKMH Material Request",
				"insert_after": "status",
				"read_only": 1,
				"no_copy": 1,
				"allow_on_submit": 1,
				"print_hide": 1,
				"description": "Material Request created from this Delivery Note on the HKM Hyderabad ERP.",
			}
		]
	}

	try:
		create_custom_fields(custom_fields, update=True)
		print("✓ Delivery Note HKMH Material Request field created")
	except Exception:
		frappe.log_error(
			title="HKMH MR link field patch failed",
			message=frappe.get_traceback(),
		)
