from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.tests import tagged

from .common import XPayCommon, build


@tagged("post_install", "-at_install")
class TestReturn(XPayCommon, PaymentHttpCommon):
    def _tx(self):
        tx = self._create_transaction("direct")
        tx.xpay_session_id = "cs_1"
        return tx

    def _pay_through_the_transaction_route(self, transport):
        transport.queue(200, self.make_session(session_id="cs_1"))
        return self._get_processing_values(
            **self._prepare_transaction_values(self.payment_method_id, None, "direct")
        )

    def _ask_outcome(self, reference):
        return self.make_jsonrpc_request(
            self._build_url("/payment/xpay/outcome"), {"reference": reference}
        )

    def test_return_route_reads_session_server_side_and_applies(self):
        transport = self._use_transport()
        tx = self._tx()
        transport.queue(
            200, self.make_session(session_id="cs_1", status="complete", payment_status="paid")
        )

        url = self._build_url(f"/payment/xpay/return?reference={tx.reference}&session_id=cs_1")
        response = self.url_open(url)

        self.assertEqual(response.status_code, 200)
        tx.invalidate_recordset()
        self.assertEqual(tx.state, "done")

    def test_mismatched_session_id_param_is_ignored_not_a_gate(self):
        transport = self._use_transport()
        tx = self._tx()
        transport.queue(
            200, self.make_session(session_id="cs_1", status="complete", payment_status="paid")
        )

        url = self._build_url(
            f"/payment/xpay/return?reference={tx.reference}&session_id=WRONG_ID_ENTIRELY"
        )
        response = self.url_open(url)

        self.assertEqual(response.status_code, 200)
        tx.invalidate_recordset()
        self.assertEqual(tx.state, "done")

    def test_api_failure_leaves_state_and_still_redirects(self):
        transport = self._use_transport()
        tx = self._tx()
        transport.queue(500, {"error": {"code": "internal_error", "message": "boom"}})

        url = self._build_url(f"/payment/xpay/return?reference={tx.reference}&session_id=cs_1")
        response = self.url_open(url)

        self.assertEqual(response.status_code, 200)
        tx.invalidate_recordset()
        self.assertEqual(tx.state, "draft")

    def test_unknown_reference_still_redirects(self):
        url = self._build_url("/payment/xpay/return?reference=does-not-exist&session_id=cs_1")
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200)

    def test_outcome_answers_paid_for_this_browsers_transaction_and_changes_nothing(self):
        transport = self._use_transport()
        values = self._pay_through_the_transaction_route(transport)
        transport.queue(
            200, self.make_session(session_id="cs_1", status="complete", payment_status="paid")
        )

        self.assertEqual(self._ask_outcome(values["reference"]), {"verdict": "paid"})

        tx = self.env["payment.transaction"].search([("reference", "=", values["reference"])])
        self.assertEqual(transport.last_call["method"], "GET")
        self.assertEqual(
            transport.last_call["url"],
            f"{tx.provider_id._xpay_api_base()}/checkout/sessions/cs_1?liveMode=false",
        )
        self.assertEqual(tx.state, "draft")

    def test_outcome_answers_unpaid_for_an_open_session_nobody_has_paid(self):
        transport = self._use_transport()
        values = self._pay_through_the_transaction_route(transport)
        transport.queue(200, self.make_session(session_id="cs_1"))

        self.assertEqual(self._ask_outcome(values["reference"]), {"verdict": "unpaid"})

    def test_outcome_answers_unknown_while_a_charge_is_still_pending(self):
        transport = self._use_transport()
        values = self._pay_through_the_transaction_route(transport)
        transport.queue(
            200,
            self.make_session(
                session_id="cs_1",
                payment_intent=build(
                    "NestedPaymentIntentResponse",
                    charges=[build("ChargeResponse", id="ch_1", status="PENDING")],
                ),
            ),
        )

        self.assertEqual(self._ask_outcome(values["reference"]), {"verdict": "unknown"})

    def test_outcome_answers_unknown_when_the_session_cannot_be_read(self):
        transport = self._use_transport()
        values = self._pay_through_the_transaction_route(transport)
        transport.queue(500, {"error": {"code": "internal_error", "message": "boom"}})

        self.assertEqual(self._ask_outcome(values["reference"]), {"verdict": "unknown"})

        tx = self.env["payment.transaction"].search([("reference", "=", values["reference"])])
        self.assertEqual(tx.state, "draft")

    def test_outcome_answers_unknown_without_calling_xpay_for_another_reference(self):
        transport = self._use_transport()
        self._pay_through_the_transaction_route(transport)
        calls = len(transport.calls)

        self.assertEqual(self._ask_outcome("not-this-reference"), {"verdict": "unknown"})
        self.assertEqual(len(transport.calls), calls)

    def test_outcome_answers_unknown_for_a_transaction_this_browser_did_not_create(self):
        transport = self._use_transport()
        tx = self._create_transaction("direct")
        tx.xpay_session_id = "cs_1"

        self.assertEqual(self._ask_outcome(tx.reference), {"verdict": "unknown"})
        self.assertEqual(transport.calls, [])

    def test_outcome_answers_unknown_without_calling_xpay_for_a_superseded_session(self):
        transport = self._use_transport()
        values = self._pay_through_the_transaction_route(transport)
        tx = self.env["payment.transaction"].search([("reference", "=", values["reference"])])
        tx.xpay_session_id = False
        calls = len(transport.calls)

        self.assertEqual(self._ask_outcome(values["reference"]), {"verdict": "unknown"})
        self.assertEqual(len(transport.calls), calls)
