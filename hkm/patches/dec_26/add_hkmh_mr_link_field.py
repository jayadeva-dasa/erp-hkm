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

	# Deliberately not wrapped in try/except.  Frappe marks a patch as done
	# unless it raises, so swallowing the error here would record a failure as
	# a success and never run again -- leaving the Delivery Note without the
	# field that stops the same note being sent to HKMH twice.
	create_custom_fields(custom_fields, update=True)

	if not frappe.get_meta("Delivery Note", cached=False).has_field(
		"custom_hkmh_material_request"
	):
		frappe.throw("Delivery Note custom_hkmh_material_request was not created")

	print("✓ Delivery Note HKMH Material Request field created")
