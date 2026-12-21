"""Create a Material Request on the HKM Hyderabad ERP from a Tridas Delivery Note.

The two ERPs use different item codes.  The link between them lives on the HKMH
side: each HKMH Item carries its Tridas code in the "Supplier Items" table
(Item Supplier) as `supplier_part_no`, against the supplier configured in
HKMH Integration Settings (default "Tridas").

Nothing has to be installed on the HKMH site -- this talks to the stock REST API
with the API key/secret of the HKMH user the request should be created by, so the
Material Request ends up owned by that user.
"""

import json
from urllib.parse import quote

import frappe
import requests
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, today

SETTINGS_DOCTYPE = "HKMH Integration Settings"
LINK_FIELD = "custom_hkmh_material_request"
REQUEST_TIMEOUT = 30
CHUNK_SIZE = 50


# ---------------------------------------------------------------- settings --


def _get_settings():
	settings = frappe.get_cached_doc(SETTINGS_DOCTYPE)

	if not settings.enabled:
		frappe.throw(
			_("The HKMH integration is turned off. Enable it in {0}.").format(
				frappe.bold(SETTINGS_DOCTYPE)
			)
		)

	if not (settings.base_url and settings.api_key):
		frappe.throw(_("Set the Base URL and API Key in {0}.").format(SETTINGS_DOCTYPE))

	if not settings.get_password("api_secret", raise_exception=False):
		frappe.throw(_("Set the API Secret in {0}.").format(SETTINGS_DOCTYPE))

	return settings


def _headers(settings):
	return {
		"Authorization": "token {0}:{1}".format(
			settings.api_key, settings.get_password("api_secret")
		),
		"Content-Type": "application/json",
		"Accept": "application/json",
	}


# ------------------------------------------------------------- remote call --


def _error_message(response):
	"""Pull something human-readable out of a Frappe error response."""
	try:
		payload = response.json()
	except ValueError:
		return (response.text or "").strip()[:500]

	messages = payload.get("_server_messages")
	if messages:
		try:
			parsed = json.loads(messages)
			out = []
			for message in parsed:
				try:
					out.append(json.loads(message).get("message") or str(message))
				except (ValueError, AttributeError):
					out.append(str(message))
			if out:
				return " | ".join(out)[:500]
		except ValueError:
			pass

	return str(payload.get("exception") or payload.get("message") or payload)[:500]


def _request_raw(settings, method, path, **kwargs):
	"""Make a request. Returns (ok, payload) or (False, message) instead of throwing."""
	url = settings.base_url.rstrip("/") + path
	try:
		response = requests.request(
			method, url, headers=_headers(settings), timeout=REQUEST_TIMEOUT, **kwargs
		)
	except requests.RequestException as exc:
		frappe.log_error(
			title="HKMH integration: connection failed",
			message="{0} {1}\n{2}".format(method, url, frappe.get_traceback()),
		)
		return False, _("Could not reach the HKMH ERP at {0}. {1}").format(
			settings.base_url, exc
		)

	if response.status_code >= 400:
		frappe.log_error(
			title="HKMH integration: request rejected",
			message="{0} {1}\nHTTP {2}\n{3}".format(
				method, url, response.status_code, (response.text or "")[:4000]
			),
		)
		return False, _("HTTP {0}: {1}").format(
			response.status_code, _error_message(response)
		)

	try:
		return True, response.json()
	except ValueError:
		return False, _("The HKMH ERP returned a response that could not be read.")


def _call(settings, method, path, **kwargs):
	ok, payload = _request_raw(settings, method, path, **kwargs)
	if not ok:
		frappe.throw(payload)
	return payload


def _query_child(settings, child_doctype, parent_doctype, filters, fields):
	"""Read rows of a child table on the HKMH site."""
	params = {
		"parent": parent_doctype,
		"limit_page_length": 0,
		"fields": json.dumps(fields),
		"filters": json.dumps(filters),
	}
	path = "/api/resource/{0}".format(quote(child_doctype))
	return _call(settings, "GET", path, params=params).get("data") or []


def _remote_docstatus(settings, doctype, name):
	ok, payload = _request_raw(
		settings,
		"GET",
		"/api/resource/{0}/{1}".format(quote(doctype), quote(name)),
		params={"fields": json.dumps(["name", "docstatus"])},
	)
	if not ok:
		return None
	return (payload.get("data") or {}).get("docstatus")


# ------------------------------------------------------------ item mapping --


def _chunks(values, size):
	for start in range(0, len(values), size):
		yield values[start : start + size]


def resolve_item_codes(settings, tridas_codes):
	"""Map Tridas item code -> HKMH item code using Item Supplier rows on HKMH."""
	supplier = (settings.mapping_supplier or "").strip()
	if not supplier:
		frappe.throw(
			_("Set the Mapping Supplier in {0} before sending items to HKMH.").format(
				SETTINGS_DOCTYPE
			)
		)

	mapping = {}

	for chunk in _chunks(sorted(tridas_codes), CHUNK_SIZE):
		params = {
			"parent": "Item",
			"limit_page_length": 0,
			"fields": json.dumps(["parent", "supplier_part_no"]),
			"filters": json.dumps(
				[
					["supplier", "=", supplier],
					["supplier_part_no", "in", list(chunk)],
				]
			),
		}
		rows = _call(settings, "GET", "/api/resource/Item%20Supplier", params=params)
		for row in rows.get("data") or []:
			part_no = (row.get("supplier_part_no") or "").strip()
			hkmh_item = row.get("parent")
			if not (part_no and hkmh_item):
				continue
			if part_no in mapping and mapping[part_no] != hkmh_item:
				frappe.throw(
					_(
						"Tridas item code {0} is mapped to more than one HKMH item "
						"({1} and {2}). Fix the Supplier Items table on the HKMH site."
					).format(part_no, mapping[part_no], hkmh_item)
				)
			mapping[part_no] = hkmh_item

	return mapping


# ------------------------------------------------------------------ amend --


def clear_link_on_amend(doc, method=None):
	"""Blank the HKMH link on an amended Delivery Note.

	`custom_hkmh_material_request` is no_copy, which Frappe honours when a
	document is duplicated but not when it is amended -- the amended note
	inherits the original's Material Request.  Left alone, that note shows a
	"View" button pointing at someone else's document and can never create a
	Material Request of its own.

	Runs on every Delivery Note insert, so it does nothing but two lookups
	unless the note is an amendment that actually carries a link.
	"""
	if doc.get("amended_from") and doc.get(LINK_FIELD):
		doc.set(LINK_FIELD, None)


# -------------------------------------------------------------- permission --


DEFAULT_STATUSES = "Completed"


def _allowed_statuses(settings):
	raw = (settings.allowed_dn_statuses or DEFAULT_STATUSES).strip()
	return {part.strip() for part in raw.split(",") if part.strip()}


def _check_allowed(doc, settings):
	if frappe.session.user != settings.allowed_user:
		frappe.throw(
			_("Only {0} can create an HKMH Material Request.").format(settings.allowed_user),
			frappe.PermissionError,
		)

	if doc.company != settings.allowed_company:
		frappe.throw(
			_("This is only available for Delivery Notes of {0}.").format(
				settings.allowed_company
			),
			frappe.PermissionError,
		)

	if doc.docstatus != 1:
		frappe.throw(_("Submit the Delivery Note before creating an HKMH Material Request."))

	allowed_statuses = _allowed_statuses(settings)
	if doc.status not in allowed_statuses:
		frappe.throw(
			_("The Delivery Note must be {0}. It is currently {1}.").format(
				" or ".join(sorted(allowed_statuses)), frappe.bold(doc.status)
			)
		)

	existing = doc.get(LINK_FIELD)
	if existing:
		frappe.throw(
			_("HKMH Material Request {0} was already created from this Delivery Note.").format(
				existing
			)
		)


@frappe.whitelist()
def can_create(delivery_note):
	"""Cheap check used by the form to decide whether to show the button."""
	settings = frappe.get_cached_doc(SETTINGS_DOCTYPE)
	if not settings.enabled:
		return {"allowed": False}

	doc = frappe.get_doc("Delivery Note", delivery_note)
	doc.check_permission("read")

	allowed = (
		frappe.session.user == settings.allowed_user
		and doc.company == settings.allowed_company
		and doc.docstatus == 1
		and doc.status in _allowed_statuses(settings)
		and not doc.get(LINK_FIELD)
	)
	return {"allowed": bool(allowed), "base_url": settings.base_url if allowed else None}


# ------------------------------------------------------------------- main ---


def _resolve_schedule_date(doc, settings):
	"""Work out the Material Request's Required By date.

	Tries the configured source, falls back down the list, and never returns a
	date in the past -- ERPNext refuses a Required By before the transaction
	date, and a Delivery Note is usually dated earlier than today.
	"""
	source = settings.schedule_date_source or "Sales Invoice Date"
	candidate = None

	if source == "Sales Invoice Date":
		# Lines may name the invoice directly; otherwise reach it through the
		# Sales Order, which is how these Delivery Notes are actually linked.
		invoices = {
			row.get("against_sales_invoice")
			for row in doc.items
			if row.get("against_sales_invoice")
		}
		if not invoices:
			orders = {
				row.get("against_sales_order")
				for row in doc.items
				if row.get("against_sales_order")
			}
			if orders:
				invoices = set(
					frappe.get_all(
						"Sales Invoice Item",
						filters={"sales_order": ["in", list(orders)], "docstatus": 1},
						pluck="parent",
						distinct=True,
					)
					or []
				)

		if invoices:
			rows = frappe.get_all(
				"Sales Invoice",
				filters={"name": ["in", list(invoices)], "docstatus": 1},
				fields=["due_date", "posting_date"],
			)
			dates = [r.due_date or r.posting_date for r in rows if (r.due_date or r.posting_date)]
			if dates:
				candidate = max(dates)

		if not candidate:
			candidate = doc.posting_date

	elif source == "Sales Order Delivery Date":
		orders = {
			row.get("against_sales_order")
			for row in doc.items
			if row.get("against_sales_order")
		}
		if orders:
			dates = [
				d
				for d in frappe.get_all(
					"Sales Order",
					filters={"name": ["in", list(orders)]},
					pluck="delivery_date",
				)
				if d
			]
			if dates:
				# Latest, so every line on the note is covered.
				candidate = max(dates)
		if not candidate:
			candidate = doc.posting_date

	elif source == "Delivery Note Posting Date":
		candidate = doc.posting_date

	if not candidate:
		candidate = add_days(today(), cint(settings.mr_schedule_days) or 7)

	# Never earlier than today, or the Material Request is refused.
	if getdate(candidate) < getdate(today()):
		candidate = getdate(today())

	return getdate(candidate)


@frappe.whitelist()
def create_hkmh_material_request(delivery_note):
	doc = frappe.get_doc("Delivery Note", delivery_note)
	doc.check_permission("read")

	settings = _get_settings()
	_check_allowed(doc, settings)

	# Roll up the Delivery Note lines by item code, in stock UOM.
	quantities = {}
	for row in doc.items:
		qty = flt(row.stock_qty) or flt(row.qty)
		if qty <= 0:
			continue
		quantities[row.item_code] = quantities.get(row.item_code, 0) + qty

	if not quantities:
		frappe.throw(_("This Delivery Note has no items with a quantity."))

	mapping = resolve_item_codes(settings, list(quantities))

	unmapped = sorted(code for code in quantities if code not in mapping)
	if unmapped:
		supplier = (settings.mapping_supplier or "").strip()
		frappe.throw(
			_(
				"These Tridas item codes have no matching HKMH item: {0}.<br><br>"
				"On the HKMH site, open each item and add a row in Supplier Items with "
				"Supplier = {1} and Supplier Part No = the Tridas item code."
			).format(frappe.bold(", ".join(unmapped)), frappe.bold(supplier))
		)

	schedule_date = _resolve_schedule_date(doc, settings)

	items = []
	for tridas_code, qty in sorted(quantities.items()):
		items.append(
			{
				"item_code": mapping[tridas_code],
				"qty": qty,
				"schedule_date": schedule_date,
				"warehouse": settings.mr_warehouse,
			}
		)

	payload = {
		"doctype": "Material Request",
		"material_request_type": "Purchase",
		"transaction_date": today(),
		"schedule_date": schedule_date,
		"company": settings.mr_company,
		"set_warehouse": settings.mr_warehouse,
		"buying_price_list": settings.mr_price_list,
		"title": settings.mr_title,
		# HKMH labels these "Purpose Subject" and "Purpose Description"; both are
		# separate from material_request_type, which it labels "Purpose".
		"purpose": settings.mr_title,
		"description": settings.mr_description,
		# HKMH's Cost Head is its own doctype and is mandatory there; Cost Center
		# is a different, optional field.
		"cost_head": settings.mr_cost_head,
		"cost_center": settings.mr_cost_center,
		# The HKMH site may name the department field either way; Frappe ignores
		# keys that are not fields on its own Material Request.
		"department": settings.mr_department,
		"execution_department": settings.mr_department,
		"items": items,
	}
	payload = {key: value for key, value in payload.items() if value not in (None, "")}

	result = _call(
		settings,
		"POST",
		"/api/resource/Material Request",
		data=json.dumps(payload, default=str),
	)

	material_request = (result.get("data") or {}).get("name")
	if not material_request:
		frappe.throw(_("The HKMH ERP did not return a Material Request name."))

	if doc.meta.has_field(LINK_FIELD):
		doc.db_set(LINK_FIELD, material_request, update_modified=False)

	url = "{0}/app/material-request/{1}".format(
		settings.base_url.rstrip("/"), material_request
	)
	frappe.msgprint(
		_("Created Material Request {0} on the HKMH ERP.").format(
			'<a href="{0}" target="_blank">{1}</a>'.format(url, material_request)
		),
		title=_("Sent to HKMH"),
		indicator="green",
	)

	return {"material_request": material_request, "url": url, "items": len(items)}


# ----------------------------------------------------------- cancellation ---

# Cancelled in this order, so a document is never cancelled before the ones
# that point at it.
CANCEL_ORDER = (
	("payment_entries", "Payment Entry"),
	("purchase_invoices", "Purchase Invoice"),
	("purchase_receipts", "Purchase Receipt"),
	("purchase_orders", "Purchase Order"),
)


def trace_hkmh_documents(settings, material_request):
	"""Find everything raised against this Material Request on the HKMH site."""
	rows = _query_child(
		settings,
		"Purchase Order Item",
		"Purchase Order",
		[["material_request", "=", material_request], ["docstatus", "=", 1]],
		["parent"],
	)
	purchase_orders = sorted({r["parent"] for r in rows if r.get("parent")})

	purchase_receipts = []
	purchase_invoices = set()

	if purchase_orders:
		rows = _query_child(
			settings,
			"Purchase Receipt Item",
			"Purchase Receipt",
			[["purchase_order", "in", purchase_orders], ["docstatus", "=", 1]],
			["parent"],
		)
		purchase_receipts = sorted({r["parent"] for r in rows if r.get("parent")})

		rows = _query_child(
			settings,
			"Purchase Invoice Item",
			"Purchase Invoice",
			[["purchase_order", "in", purchase_orders], ["docstatus", "=", 1]],
			["parent"],
		)
		purchase_invoices |= {r["parent"] for r in rows if r.get("parent")}

	# Invoices booked straight against the Material Request.
	rows = _query_child(
		settings,
		"Purchase Invoice Item",
		"Purchase Invoice",
		[["material_request", "=", material_request], ["docstatus", "=", 1]],
		["parent"],
	)
	purchase_invoices |= {r["parent"] for r in rows if r.get("parent")}
	purchase_invoices = sorted(purchase_invoices)

	payment_entries = []
	shared_payments = []
	if purchase_invoices:
		rows = _query_child(
			settings,
			"Payment Entry Reference",
			"Payment Entry",
			[
				["reference_doctype", "=", "Purchase Invoice"],
				["reference_name", "in", purchase_invoices],
				["docstatus", "=", 1],
			],
			["parent"],
		)
		payment_entries = sorted({r["parent"] for r in rows if r.get("parent")})

		if payment_entries:
			# A Payment Entry that also settles other invoices must not be
			# cancelled here -- that would hit documents nobody asked about.
			rows = _query_child(
				settings,
				"Payment Entry Reference",
				"Payment Entry",
				[["parent", "in", payment_entries], ["docstatus", "=", 1]],
				["parent", "reference_doctype", "reference_name"],
			)
			ours = set(purchase_invoices)
			for row in rows:
				is_ours = (
					row.get("reference_doctype") == "Purchase Invoice"
					and row.get("reference_name") in ours
				)
				if not is_ours:
					shared_payments.append(
						{
							"payment_entry": row.get("parent"),
							"other_document": "{0} {1}".format(
								row.get("reference_doctype"), row.get("reference_name")
							),
						}
					)

	return {
		"material_request": material_request,
		"purchase_orders": purchase_orders,
		"purchase_receipts": purchase_receipts,
		"purchase_invoices": purchase_invoices,
		"payment_entries": payment_entries,
		"shared_payments": shared_payments,
	}


@frappe.whitelist()
def preview_hkmh_cancellation(delivery_note):
	"""What would be cancelled on HKMH if this Delivery Note were cancelled."""
	doc = frappe.get_doc("Delivery Note", delivery_note)
	doc.check_permission("read")

	material_request = doc.get(LINK_FIELD)
	if not material_request:
		return {"material_request": None, "total": 0}

	settings = frappe.get_cached_doc(SETTINGS_DOCTYPE)
	if not (settings.enabled and settings.cascade_cancel):
		return {"material_request": material_request, "total": 0, "skipped": True}

	settings = _get_settings()
	chain = trace_hkmh_documents(settings, material_request)

	mr_docstatus = _remote_docstatus(settings, "Material Request", material_request)
	chain["material_request_docstatus"] = mr_docstatus
	chain["cancel_material_request"] = mr_docstatus == 1
	# A draft cannot be cancelled -- only deleted -- so it would otherwise be
	# left on HKMH without anyone being told.  The form warns about this.
	chain["draft_material_request"] = mr_docstatus == 0
	chain["total"] = (
		len(chain["payment_entries"])
		+ len(chain["purchase_invoices"])
		+ len(chain["purchase_receipts"])
		+ len(chain["purchase_orders"])
		+ (1 if chain["cancel_material_request"] else 0)
	)
	chain["base_url"] = settings.base_url
	return chain


@frappe.whitelist()
def cancel_hkmh_documents(delivery_note):
	"""Cancel the HKMH Material Request and everything raised against it."""
	doc = frappe.get_doc("Delivery Note", delivery_note)
	doc.check_permission("read")

	settings = _get_settings()
	if frappe.session.user != settings.allowed_user:
		frappe.throw(
			_("Only {0} can cancel the HKMH documents.").format(settings.allowed_user),
			frappe.PermissionError,
		)

	material_request = doc.get(LINK_FIELD)
	if not material_request:
		frappe.throw(_("This Delivery Note has no HKMH Material Request."))

	chain = trace_hkmh_documents(settings, material_request)

	if chain["shared_payments"]:
		detail = "<br>".join(
			"{0} also settles {1}".format(row["payment_entry"], row["other_document"])
			for row in chain["shared_payments"][:10]
		)
		frappe.throw(
			_(
				"Cannot cancel automatically. These Payment Entries also settle other "
				"documents, so cancelling them would affect records outside this "
				"Delivery Note:<br><br>{0}<br><br>Cancel them by hand on the HKMH ERP."
			).format(detail)
		)

	targets = []
	for key, doctype in CANCEL_ORDER:
		for name in chain[key]:
			targets.append((doctype, name))

	if _remote_docstatus(settings, "Material Request", material_request) == 1:
		targets.append(("Material Request", material_request))

	cancelled = []
	failure = None
	for doctype, name in targets:
		ok, payload = _request_raw(
			settings,
			"POST",
			"/api/method/frappe.client.cancel",
			data=json.dumps({"doctype": doctype, "name": name}),
		)
		if ok:
			cancelled.append("{0} {1}".format(doctype, name))
		else:
			failure = {"document": "{0} {1}".format(doctype, name), "error": payload}
			break

	if failure:
		done = "<br>".join(cancelled) or _("none")
		frappe.throw(
			_(
				"Stopped while cancelling on the HKMH ERP.<br><br>"
				"<b>Cancelled:</b><br>{0}<br><br>"
				"<b>Failed on {1}:</b><br>{2}<br><br>"
				"The Delivery Note has NOT been cancelled. Finish on the HKMH ERP by "
				"hand, then cancel this Delivery Note again."
			).format(done, failure["document"], failure["error"])
		)

	return {"cancelled": cancelled, "count": len(cancelled)}
