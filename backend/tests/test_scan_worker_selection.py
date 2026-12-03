from html.parser import HTMLParser
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from flask import g, render_template
from werkzeug.exceptions import BadRequest

from backend.app import Payment, app, normalize, scan_confirm, scan_worker_selection


class PersonInputsParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inputs = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "input" and attributes.get("name") in ("e_worker_new", "p_worker_new"):
            self.inputs.append(attributes)


class ScanWorkerSelectionTests(unittest.TestCase):
    def test_existing_person_is_resolved_by_worker_id(self):
        worker = object()
        with patch("backend.app.my_worker", return_value=worker) as lookup:
            self.assertIs(scan_worker_selection("17", ""), worker)
        lookup.assert_called_once_with(17)

    def test_new_person_is_created_from_trimmed_name(self):
        worker = object()
        with patch("backend.app.find_or_create_worker", return_value=worker) as create:
            self.assertIs(scan_worker_selection("new", "  Asha  "), worker)
        create.assert_called_once_with("Asha")

    def test_new_person_requires_a_name(self):
        with self.assertRaises(BadRequest):
            scan_worker_selection("new", "  ")

    def test_invalid_person_choice_is_rejected(self):
        with self.assertRaises(BadRequest):
            scan_worker_selection("unknown", "")

    def test_receipt_total_becomes_a_person_selectable_payment(self):
        data = {
            "document_type": "uncertain",
            "header": {"business": "Farm Supply", "date": "2026-12-03"},
            "receipt": {"grand_total": 125.5},
            "entries": [],
            "payments": [],
        }

        normalize(data, None)

        self.assertEqual(len(data["payments"]), 1)
        self.assertEqual(data["payments"][0]["amount"], 125.5)
        self.assertEqual(data["payments"][0]["date"], "2026-12-03")
        self.assertEqual(data["payments"][0]["shop"], "Farm Supply")
        self.assertEqual(data["payments"][0]["worker"], "")
        self.assertTrue(data["receipt_payment_added"])

    def test_receipt_without_a_positive_total_is_not_saved_as_payment(self):
        data = {
            "document_type": "receipt",
            "header": {},
            "receipt": {"grand_total": 0},
            "entries": [],
            "payments": [],
        }

        normalize(data, None)

        self.assertEqual(data["payments"], [])

    def test_receipt_items_create_an_expense_row_when_total_was_not_read(self):
        data = {
            "document_type": "uncertain",
            "header": {},
            "receipt": {
                "grand_total": None,
                "items": [{"item": "Fertilizer", "amount": None}],
                "raw_text": "Fertilizer receipt",
            },
            "entries": [],
            "payments": [],
        }

        normalize(data, None)

        self.assertEqual(len(data["payments"]), 1)
        self.assertEqual(data["payments"][0]["amount"], 0)
        self.assertEqual(data["payments"][0]["item"], "Fertilizer")
        self.assertTrue(data["receipt_payment_needs_amount"])

    def test_receipt_item_amounts_are_summed_when_grand_total_is_missing(self):
        data = {
            "document_type": "receipt",
            "header": {},
            "receipt": {
                "grand_total": None,
                "items": [
                    {"item": "Food", "amount": 420},
                    {"item": "Drinks", "amount": 80.5},
                ],
                "raw_text": "Receipt details",
            },
            "entries": [],
            "payments": [],
        }

        normalize(data, None)

        self.assertEqual(data["payments"][0]["amount"], 500.5)
        self.assertTrue(data["receipt_payment_total_calculated"])

    def test_scan_confirm_commits_payment_for_existing_person(self):
        worker = SimpleNamespace(id=17)
        form_data = {
            "p_worker": ["17"],
            "p_worker_new": [""],
            "p_date": ["2026-12-03"],
            "p_amount": ["125.50"],
            "p_kind": ["goods"],
            "p_item": ["Receipt expense"],
            "p_shop": ["Farm Supply"],
        }

        with app.test_request_context("/scan/confirm", method="POST", data=form_data):
            with patch("backend.app.my_crop", return_value=None), \
                    patch("backend.app.scan_worker_selection", return_value=worker), \
                    patch("backend.app.db.session.add") as add, \
                    patch("backend.app.db.session.commit") as commit, \
                    patch("backend.app.finish_touched"):
                response = scan_confirm()

        payment = next(item for item in (call.args[0] for call in add.call_args_list)
                       if isinstance(item, Payment))
        self.assertEqual(payment.worker_id, 17)
        self.assertEqual(payment.amount, 125.5)
        self.assertEqual(payment.shop, "Farm Supply")
        commit.assert_called_once()
        self.assertEqual(response.status_code, 302)

    def test_new_person_fields_are_submitted_for_existing_and_new_choices(self):
        data = SimpleNamespace(
            header={},
            receipt={"items": [], "uncertain_fields": [], "raw_text": ""},
            entries=[SimpleNamespace(worker="Asha", date="2026-12-04", quantity=2, rate=10)],
            payments=[SimpleNamespace(worker="New Person", date="2026-12-04", amount=25,
                                      kind="goods", item="Rice", shop="Store")],
        )
        known = [SimpleNamespace(id=17, name="Asha")]

        with app.test_request_context("/scan"):
            g.user = None
            rendered = render_template(
                "scan_review.html", data=data, image=None, crop=None, back_url="/scan",
                transcript=None, known=known, known_name_ids={"asha": 17})

        parser = PersonInputsParser()
        parser.feed(rendered)
        self.assertEqual(len(parser.inputs), 2)
        self.assertTrue(all("disabled" not in field for field in parser.inputs))


if __name__ == "__main__":
    unittest.main()
