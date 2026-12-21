frappe.ui.form.on("Delivery Note", {
	refresh: function (frm) {
		if (frm.doc.docstatus !== 1) {
			return;
		}

		// Already sent across -- offer a link instead of the create button.
		if (frm.doc.custom_hkmh_material_request) {
			frm.add_custom_button(
				__("HKMH Material Request"),
				function () {
					frappe.call({
						method: "hkm.hkm_integration.hkmh_material_request.can_create",
						args: { delivery_note: frm.doc.name },
						callback: function (r) {
							const base = (r.message && r.message.base_url) || "";
							if (base) {
								window.open(
									base + "/app/material-request/" + frm.doc.custom_hkmh_material_request,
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
					});
				},
				__("View")
			);
			return;
		}

		// The server decides; this only keeps the button hidden for everyone else.
		frappe.call({
			method: "hkm.hkm_integration.hkmh_material_request.can_create",
			args: { delivery_note: frm.doc.name },
			callback: function (r) {
				if (!r.message || !r.message.allowed) {
					return;
				}
				frm.add_custom_button(__("Create HKMH MR"), function () {
					frm.events.create_hkmh_mr(frm);
				});
			},
		});
	},


	// Cancelling the Delivery Note must also unwind what it created on HKMH.
	// before_cancel is awaited, and frappe.validated = false aborts the cancel.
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

					// A draft Material Request cannot be cancelled -- ERPNext only
					// allows a draft to be deleted. Say so, so it is not left behind
					// on HKMH unnoticed. This never blocks the cancel.
					const draft_note = info.draft_material_request
						? __(
								"Material Request <b>{0}</b> on the HKM Hyderabad ERP is still in <b>Draft</b>.<br><br>A draft cannot be cancelled, so it has been left as it is. Open it on the HKMH ERP and delete it by hand if it is no longer needed.",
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
								"Some Payment Entries also settle other documents. These cannot be cancelled automatically."
							) +
							"</div>";
					}
					if (draft_note) {
						warning += '<div class="alert alert-warning">' + draft_note + "</div>";
					}

					let decided = false;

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
										"They are cancelled first. If any one fails, nothing further is cancelled and this Delivery Note stays as it is."
									) +
									"</p>",
							},
						],
						primary_action_label: __("Cancel All"),
						primary_action: function () {
							decided = true;
							d.hide();
							frappe.call({
								method:
									"hkm.hkm_integration.hkmh_material_request.cancel_hkmh_documents",
								args: { delivery_note: frm.doc.name },
								freeze: true,
								freeze_message: __("Cancelling on HKMH ERP..."),
								callback: function (res) {
									if (res.exc) {
										frappe.validated = false;
									} else {
										frappe.show_alert({
											message: __("Cancelled {0} document(s) on HKMH", [
												(res.message && res.message.count) || 0,
											]),
											indicator: "orange",
										});
									}
									resolve();
								},
								error: function () {
									frappe.validated = false;
									resolve();
								},
							});
						},
						secondary_action_label: __("Keep Them"),
						secondary_action: function () {
							decided = true;
							d.hide();
							frappe.validated = false;
							resolve();
						},
					});

					d.$wrapper.on("hidden.bs.modal", function () {
						// Closing by X or Esc must not silently cancel the note.
						// A button press has already decided the outcome.
						if (decided) {
							return;
						}
						frappe.validated = false;
						resolve();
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
