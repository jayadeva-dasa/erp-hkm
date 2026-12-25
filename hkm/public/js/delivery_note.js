frappe.ui.form.on("Delivery Note", {
	refresh: function (frm) {
		if (frm.doc.docstatus !== 1) {
			return;
		}

		// The server decides; this only keeps the button hidden for everyone else.
		frappe.call({
			method: "hkm.hkm_integration.hkmh_material_request.can_create",
			args: { delivery_note: frm.doc.name },
			callback: function (r) {
				const info = r.message || {};

				// Already sent across -- offer a link instead of the create button.
				if (frm.doc.custom_hkmh_material_request) {
					frm.add_custom_button(
						__("HKMH Material Request"),
						function () {
							if (info.base_url) {
								window.open(
									info.base_url +
										"/app/material-request/" +
										frm.doc.custom_hkmh_material_request,
									"_blank"
								);
							} else {
								frappe.msgprint(
									__("HKMH Material Request: {0}", [
										frm.doc.custom_hkmh_material_request,
									])
								);
							}
						},
						__("View")
					);
					return;
				}

				if (!info.allowed) {
					return;
				}
				frm.add_custom_button(__("Create HKMH MR"), function () {
					frm.events.create_hkmh_mr(frm);
				});
			},
		});
	},

	// Cancelling the Delivery Note also unwinds what it created on HKMH.
	//
	// The cancelling itself is done on the SERVER, by the on_cancel doc event,
	// so that it happens however the note is cancelled -- list view, REST API
	// or script, not only this form. What follows is a preview and a
	// confirmation, nothing more: it shows what the server is about to do and
	// lets the user back out. Backing out aborts the whole cancellation; there
	// is no way to cancel the note while keeping the HKMH documents, because
	// that is exactly the mismatch this is meant to prevent.
	before_cancel: function (frm) {
		if (!frm.doc.custom_hkmh_material_request) {
			return;
		}

		return new Promise(function (resolve) {
			frappe.call({
				method: "hkm.hkm_integration.hkmh_material_request.preview_hkmh_cancellation",
				args: { delivery_note: frm.doc.name },
				freeze: true,
				freeze_message: __("Checking HKMH documents..."),
				callback: function (r) {
					const info = r.message || {};

					const draft_note = info.draft_material_request
						? __(
								"Material Request <b>{0}</b> on the HKM Hyderabad ERP is still in <b>Draft</b>. A draft cannot be cancelled, so it will be left as it is -- delete it by hand on the HKMH ERP if it is no longer needed.",
								[info.material_request]
						  )
						: "";

					if (!info.material_request || info.skipped || !info.total) {
						if (draft_note) {
							frappe.msgprint({
								title: __("HKMH Material Request still in Draft"),
								message: draft_note,
								indicator: "orange",
							});
						}
						resolve();
						return;
					}

					const lines = [];
					const add = function (label, names) {
						(names || []).forEach(function (n) {
							lines.push(
								"<tr><td>" + label + "</td><td><b>" + n + "</b></td></tr>"
							);
						});
					};
					add(__("Payment Entry"), info.payment_entries);
					add(__("Purchase Invoice"), info.purchase_invoices);
					add(__("Purchase Receipt"), info.purchase_receipts);
					add(__("Purchase Order"), info.purchase_orders);
					if (info.cancel_material_request) {
						add(__("Material Request"), [info.material_request]);
					}

					let warning = "";
					if ((info.shared_payments || []).length) {
						warning =
							'<div class="alert alert-danger">' +
							__(
								"Some Payment Entries also settle other documents. Cancellation will be refused -- cancel those by hand on the HKMH ERP first."
							) +
							"</div>";
					}
					if (draft_note) {
						warning += '<div class="alert alert-warning">' + draft_note + "</div>";
					}

					let proceed = false;

					const d = new frappe.ui.Dialog({
						title: __("Cancel HKMH documents?"),
						size: "large",
						fields: [
							{
								fieldtype: "HTML",
								fieldname: "body",
								options:
									warning +
									"<p>" +
									__(
										"Cancelling this Delivery Note will also cancel these {0} document(s) on the HKM Hyderabad ERP:",
										[info.total]
									) +
									"</p><table class='table table-bordered'><thead><tr><th>" +
									__("Type") +
									"</th><th>" +
									__("Document") +
									"</th></tr></thead><tbody>" +
									lines.join("") +
									"</tbody></table><p class='text-muted'>" +
									__(
										"If anything cannot be cancelled, nothing is cancelled and this Delivery Note stays as it is."
									) +
									"</p>",
							},
						],
						primary_action_label: __("Cancel Everything"),
						primary_action: function () {
							proceed = true;
							d.hide();
							// The server's on_cancel hook does the work from here.
							resolve();
						},
						secondary_action_label: __("Go Back"),
						secondary_action: function () {
							d.hide();
						},
					});

					d.$wrapper.on("hidden.bs.modal", function () {
						// Closing by X, Esc or "Go Back" must not cancel the note.
						if (!proceed) {
							frappe.validated = false;
							resolve();
						}
					});

					d.show();
				},
				error: function () {
					frappe.validated = false;
					resolve();
				},
			});
		});
	},

	create_hkmh_mr: function (frm) {
		frappe.confirm(
			__(
				"Create a Material Request on the HKM Hyderabad ERP from this Delivery Note?"
			),
			function () {
				frappe.call({
					method:
						"hkm.hkm_integration.hkmh_material_request.create_hkmh_material_request",
					args: { delivery_note: frm.doc.name },
					freeze: true,
					freeze_message: __("Creating Material Request on HKMH ERP..."),
					callback: function (r) {
						if (!r.exc) {
							frm.reload_doc();
						}
					},
				});
			}
		);
	},
});
