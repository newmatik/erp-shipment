"""Test the summary, booking and recovery that Moth reaches from outside the ERP."""

import json
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe import _dict

from shipment.api import moth_shipping
from shipment.api.moth_shipping import _summary

CONTROLLER = "shipment.shipment.doctype.shipment.shipment"


def _shipment(name):
	return _dict(
		name=name,
		docstatus=1,
		status="Booked",
		shipment_id="LMS-1",
		awb_number="1Z999",
		service_provider="LetMeShip",
		carrier="UPS",
		carrier_service="Standard",
		pickup_date="2026-11-10",
		shipment_delivery_notes=[],
		carrier_booking_data=None,
	)


class TestSummaryErpUrl(unittest.TestCase):
	"""The ERP link must work where Moth shows it, outside the ERP."""

	def test_erp_url_is_an_absolute_desk_link(self):
		"""Return the site's absolute v16 desk URL, not a relative /app/ path."""
		with patch("frappe.utils.data.get_url", side_effect=lambda uri: "https://erp.example.com" + uri):
			url = _summary(_shipment("SHIP-00042"))["erp_url"]
		self.assertEqual(url, "https://erp.example.com/desk/shipment/SHIP-00042")

	def test_erp_url_quotes_the_document_name(self):
		"""Percent-encode characters the URL cannot carry, such as spaces."""
		with patch("frappe.utils.data.get_url", side_effect=lambda uri: "https://erp.example.com" + uri):
			url = _summary(_shipment("SHIP 1"))["erp_url"]
		self.assertEqual(url, "https://erp.example.com/desk/shipment/SHIP%201")


class TestSummaryPayer(unittest.TestCase):
	"""Say who pays only when the saved booking proves it."""

	def _bill_to(self, booking_data):
		doc = _shipment("SHIP-1")
		doc.carrier_booking_data = booking_data
		with patch.object(moth_shipping, "get_url_to_form", return_value=""):
			summary = _summary(doc)
		return summary["bill_to"], summary["customer_account"]

	def test_recipient_billing_comes_from_the_saved_booking(self):
		"""Report the account LetMeShip was told to bill."""
		saved = {"letmeship": {"recipient_billing": {"type": "RECEIVER_PAYS", "accountNumber": "ABC123"}}}
		self.assertEqual(self._bill_to(json.dumps(saved)), ("recipient", "ABC123"))

	def test_unproven_payer_is_unknown(self):
		"""Stay readable, and claim nothing, for sender-paid or unreadable booking data."""
		for saved in (None, "{broken", "[]", '{"letmeship": {"recipient_billing": null}}'):
			with self.subTest(saved=saved):
				self.assertEqual(self._bill_to(saved), ("unknown", None))


class TestBook(unittest.TestCase):
	"""Verify that an approved preview buys exactly one parcel."""

	def setUp(self):
		"""Serve one submitted, unbooked Shipment and a fresh quote."""
		parcel = _dict(length=32, width=22, height=17, weight=1, count=1)
		self.doc = _shipment("SHIP-1")
		self.doc.update(shipment_id=None, service_provider="", shipment_parcel=[parcel], check_permission=Mock())
		self.rate = _dict(id=62, carrier="UPS")
		for patcher in (
			patch.object(moth_shipping.frappe, "get_doc", return_value=self.doc),
			patch.object(moth_shipping, "_plan", return_value=({"preview_token": "fresh"}, self.rate)),
			patch.object(moth_shipping, "refresh", return_value={"shipment_id": "123"}),
		):
			patcher.start()
			self.addCleanup(patcher.stop)

	def test_books_the_quoted_service_once_without_mailing_anyone(self):
		"""Hand the server's own quote to the booking, then return the refreshed result."""
		def confirm(**kwargs):
			# The row lock keeps two concurrent calls from both seeing an unbooked Shipment.
			moth_shipping.frappe.get_doc.assert_called_once_with("Shipment", "SHIP-1", for_update=True)
			self.doc.check_permission.assert_called_once_with("write")
			self.doc.update(shipment_id="123", service_provider="LetMeShip")

		with patch(f"{CONTROLLER}.create_shipment", side_effect=confirm) as create:
			self.assertEqual(moth_shipping.book("SHIP-1", "fresh"), {"shipment_id": "123"})
		create.assert_called_once()
		moth_shipping._plan.assert_called_once_with(self.doc)
		moth_shipping.refresh.assert_called_once_with("SHIP-1")
		sent = create.call_args.kwargs
		self.assertEqual(sent["shipment"], "SHIP-1")
		self.assertEqual(json.loads(sent["service_data"]), {"id": 62, "carrier": "UPS"})
		self.assertEqual(json.loads(sent["shipment_parcel"])[0]["weight"], 1)
		self.assertEqual((sent["shipment_notific_email"], sent["tracking_notific_email"]), ("[]", "[]"))
		self.assertIs(sent["label_email"], False)

	def test_missing_or_stale_approval_buys_nothing(self):
		"""Refuse before the booking call when the reviewed quote is not the current one."""
		with patch(f"{CONTROLLER}.create_shipment") as create:
			for token in (None, "", "stale"):
				with self.subTest(token=token), self.assertRaisesRegex(frappe.ValidationError, "fresh preview"):
					moth_shipping.book("SHIP-1", token)
		create.assert_not_called()

	def test_booking_without_an_id_is_not_reported_as_booked(self):
		"""Tell the agent to reconcile, not to rebook, when LetMeShip confirmed no ID."""
		with patch(f"{CONTROLLER}.create_shipment") as create:
			with self.assertRaisesRegex(frappe.ValidationError, "do not rebook"):
				moth_shipping.book("SHIP-1", "fresh")
		create.assert_called_once()
		moth_shipping.refresh.assert_not_called()


class TestRefresh(unittest.TestCase):
	"""Verify that recovery keeps a paid booking visible whatever the carrier answers."""

	def setUp(self):
		"""Serve one booked Shipment with a stored label."""
		self.doc = _shipment("SHIP-1")
		self.doc.check_permission = Mock()
		for patcher in (
			patch.object(moth_shipping.frappe, "get_doc", return_value=self.doc),
			patch.object(moth_shipping, "get_url_to_form", return_value=""),
			patch.object(moth_shipping, "_label_file", return_value="/private/files/label.pdf"),
		):
			patcher.start()
			self.addCleanup(patcher.stop)

	def test_returns_the_booking_with_its_label(self):
		"""Update tracking for the saved booking ID and return the label."""
		with patch(f"{CONTROLLER}.update_tracking") as track:
			result = moth_shipping.refresh("SHIP-1")
		track.assert_called_once_with("LetMeShip", "LMS-1", "SHIP-1")
		self.assertEqual((result["shipment_id"], result["label_file_url"]), ("LMS-1", "/private/files/label.pdf"))
		self.assertNotIn("warning", result)
		self.assertNotIn("label_pending", result)

	def test_carrier_failures_do_not_hide_the_booking(self):
		"""Return the booking ID with a warning and a pending label instead of an error."""
		moth_shipping._label_file.side_effect = TimeoutError
		with patch(f"{CONTROLLER}.update_tracking", side_effect=TimeoutError):
			result = moth_shipping.refresh("SHIP-1")
		self.assertEqual(result["shipment_id"], "LMS-1")
		self.assertIn("retained", result["warning"])
		self.assertTrue(result["label_pending"])
		self.assertIn("Never book another parcel", result["next_step"])
		self.assertNotIn("label_file_url", result)

	def test_a_tracking_failure_alone_still_returns_the_label(self):
		"""Warn about the status, but do not call the label pending."""
		with patch(f"{CONTROLLER}.update_tracking", side_effect=TimeoutError):
			result = moth_shipping.refresh("SHIP-1")
		self.assertIn("retained", result["warning"])
		self.assertEqual(result["label_file_url"], "/private/files/label.pdf")
		self.assertNotIn("label_pending", result)

	def test_a_label_failure_alone_is_pending_without_a_status_warning(self):
		"""Point to this same Shipment for the label when only the label failed."""
		moth_shipping._label_file.side_effect = TimeoutError
		with patch(f"{CONTROLLER}.update_tracking"):
			result = moth_shipping.refresh("SHIP-1")
		self.assertEqual(result["shipment_id"], "LMS-1")
		self.assertTrue(result["label_pending"])
		self.assertIn("Never book another parcel", result["next_step"])
		self.assertNotIn("warning", result)

	def test_an_unbooked_shipment_has_nothing_to_refresh(self):
		"""Refuse without a carrier call when there is no booking ID."""
		self.doc.shipment_id = None
		with patch(f"{CONTROLLER}.update_tracking") as track:
			with self.assertRaisesRegex(frappe.ValidationError, "no carrier booking"):
				moth_shipping.refresh("SHIP-1")
		track.assert_not_called()


class TestLabelFile(unittest.TestCase):
	"""Verify that only a real PDF label is stored, once and privately."""

	def _label(self, values, existing=None):
		self.lookup = Mock(return_value=existing)
		with (
			patch.object(moth_shipping.frappe, "db", Mock(get_value=self.lookup)),
			patch.object(moth_shipping, "get_letmeship_label", return_value=json.dumps(values)) as self.fetch,
			patch("frappe.utils.file_manager.save_file", return_value=_dict(file_url="/private/files/new.pdf")) as self.save,
		):
			return moth_shipping._label_file(_shipment("SHIP-1"))

	def test_stores_java_signed_bytes_as_a_private_pdf(self):
		"""Turn LetMeShip's signed byte array back into the original file."""
		pdf = b"%PDF-1.4\xe2\xff\x00"
		self.assertEqual(self._label([b - 256 if b > 127 else b for b in pdf]), "/private/files/new.pdf")
		self.fetch.assert_called_once_with("LMS-1")
		self.save.assert_called_once_with("LetMeShip-label-LMS-1.pdf", pdf, "Shipment", "SHIP-1", is_private=1)

	def test_reuses_the_stored_label(self):
		"""Neither fetch nor attach the label again on the next refresh."""
		self.assertEqual(self._label([], existing="/private/files/old.pdf"), "/private/files/old.pdf")
		self.lookup.assert_called_once_with(
			"File",
			{
				"attached_to_doctype": "Shipment",
				"attached_to_name": "SHIP-1",
				"file_name": "LetMeShip-label-LMS-1.pdf",
				"is_private": 1,
			},
			"file_url",
		)
		self.fetch.assert_not_called()
		self.save.assert_not_called()

	def test_rejects_anything_that_is_not_a_pdf_byte_array(self):
		"""Store nothing when the carrier's answer is not a label."""
		not_bytes, not_a_pdf = "invalid label byte array", "invalid or oversized PDF label"
		for values, reason in (
			({"message": "not ready"}, not_bytes),
			([], not_bytes),
			([37, "80"], not_bytes),
			([True], not_bytes),
			([256], not_bytes),
			([-129], not_bytes),
			(list(b"<html>"), not_a_pdf),
			(list(b"%PDF-") + [0] * 10_000_000, not_a_pdf),
		):
			with self.subTest(values=str(values)[:40]), self.assertRaisesRegex(frappe.ValidationError, reason):
				self._label(values)
			self.save.assert_not_called()
