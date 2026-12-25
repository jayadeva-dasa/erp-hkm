# Copyright (c) 2026, Narahari Dasa and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class HKMHIntegrationSettings(Document):
	def validate(self):
		if self.base_url:
			self.base_url = self.base_url.strip().rstrip("/")
			# The API key and secret travel in a header on every request.  Over
			# http:// they would cross the network in clear text, so https is
			# required -- except against a machine that never leaves this host.
			local = self.base_url.startswith(
				("http://localhost", "http://127.0.0.1", "http://[::1]")
			)
			if not self.base_url.startswith("https://") and not local:
				frappe.throw(
					_(
						"Base URL must start with <b>https://</b>. The API key and secret "
						"are sent on every request and must not travel unencrypted. "
						"(http:// is accepted only for localhost, for testing.)"
					)
				)

		if self.enabled:
			missing = [
				label
				for value, label in (
					(self.base_url, _("Base URL")),
					(self.api_key, _("API Key")),
					(self.get_password("api_secret", raise_exception=False), _("API Secret")),
					(self.allowed_company, _("Allowed Company")),
					(self.allowed_user, _("Allowed User")),
					(self.mr_company, _("Company")),
				)
				if not value
			]
			if missing:
				frappe.throw(
					_("Cannot enable the integration until these are set: {0}").format(
						", ".join(missing)
					)
				)
