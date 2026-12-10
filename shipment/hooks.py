# -*- coding: utf-8 -*-
from __future__ import unicode_literals

app_name = "shipment"
app_title = "Shipment"
app_publisher = "Newmatik"
app_description = "Shipment"
app_icon = "octicon octicon-package"
app_color = "green"
app_email = "service@newmatik.com"
app_license = "MIT"

# Shipment depends on newmatik at module load: it imports
# newmatik.overrides.accounts_controller.update_child_qty_rate (whose Delivery
# Note support is a newmatik-only extension -- erpnext core does not handle DN)
# and newmatik's parcel-service alias matcher. Declaring it enforces install
# order and keeps the dependency one-way: eso-newmatik's
# newmatik/api/test_no_app_import_cycle.py fails if newmatik imports shipment at
# module level or an app imports another without declaring it here.
required_apps = ["newmatik"]

# Shipment owns this document series; newmatik.api.search consumes this hook
# without importing Shipment modules.
awesome_bar_search_rules = [
	{"doctype": "Shipment", "prefixes": ["SHIPMENT-"]},
]

# ERPNext ships its own Shipment and Shipment Parcel DocTypes; keep its sync
# from replacing this app's for the length of a migrate (#236).
before_migrate = ["shipment.migrate.keep_app_doctypes"]

# Scheduled Tasks
# ---------------

scheduler_events = {
	"cron": {
		"*/5 * * * *": ["shipment.shipment.doctype.shipment.shipment.update_pending_letmeship_bookings"],
	},
	"daily": [
		"shipment.shipment.doctype.shipment.shipment.update_tracking_info"
	],
}

# Overriding Methods
# ------------------

override_whitelisted_methods = {
	"erpnext.stock.doctype.delivery_note.delivery_note.make_shipment": (
		"shipment.shipment.doctype.shipment.shipment.make_shipment_from_delivery_note"
	)
}
