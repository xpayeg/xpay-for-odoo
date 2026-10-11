import json
from datetime import timedelta
from pathlib import Path

from lxml import etree
from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Datetime
from odoo.tests import JsonRpcException, tagged
from odoo.tools import mute_logger

from ..services import connect_errors
from .common import XPayCommon, account_fixture, build

# The host of the base URL every XPay test runs under.
BASE_HOST = "xpay-test.example"


class ApplePayCommon(XPayCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.apple_pay = cls.env.ref("xpay_payment.payment_method_apple_pay")
        cls.provider.payment_method_ids = [(4, cls.apple_pay.id)]
        cls.eg_partner = cls.env["res.partner"].create(
            {"name": "Cairo Shopper", "country_id": cls.env.ref("base.eg").id}
        )

    def _set_apple_pay_account(self, *, website_ready):
        # Fresh, so no test spends a scripted response on a passive refresh.
        self.provider._xpay_snapshot_update(
            {
                "account": account_fixture(
                    supportedCurrencies=[
                        build(
                            "AccountSupportedCurrency",
                            code="EGP",
                            decimals=2,
                            paymentMethodTypes=["card", "fawry", "apple_pay"],
                        )
                    ],
                    wallets=[build("AccountWallet", type="apple_pay", websiteReady=website_ready)],
                ),
                "fetched_at": Datetime.to_string(Datetime.now()),
            }
        )

    def _record_domain_check(self, host, *, found=True):
        self.provider._xpay_snapshot_update(
            {
                "apple_pay_domain_check": {
                    "host": host,
                    "found": found,
                    "at": Datetime.to_string(Datetime.now()),
                }
            }
        )

    def _switch_apple_pay_on(self):
        self._set_apple_pay_account(website_ready=True)
        self._record_domain_check(BASE_HOST)
        self.apple_pay.active = True

    def _age_the_cache(self, hours=3):
        stale = Datetime.to_string(Datetime.now() - timedelta(hours=hours))
        self.provider._xpay_snapshot_update({"fetched_at": stale})

    def _compatible_methods(self, report=None):
        payment_methods = self.env["payment.method"].sudo()
        return payment_methods._get_compatible_payment_methods(
            [self.provider.id], self.eg_partner.id, currency_id=self.currency_egp.id, report=report
        )


@tagged("post_install", "-at_install")
class TestApplePayReadiness(ApplePayCommon):
    # -- Dashboard step -----------------------------------------------------

    def test_wallet_dashboard_ready_when_the_account_reports_website_ready(self):
        self._set_apple_pay_account(website_ready=True)

        self.assertTrue(self.provider._xpay_wallet_dashboard_ready("apple_pay"))

    def test_wallet_dashboard_not_ready_when_website_ready_is_false(self):
        self._set_apple_pay_account(website_ready=False)

        self.assertFalse(self.provider._xpay_wallet_dashboard_ready("apple_pay"))

    def test_wallet_dashboard_not_ready_when_the_account_lists_no_wallets(self):
        self.provider._xpay_snapshot_update({"account": account_fixture(wallets=[])})

        self.assertFalse(self.provider._xpay_wallet_dashboard_ready("apple_pay"))

    def test_wallet_dashboard_not_ready_while_a_reconnect_setup_is_incomplete(self):
        self._set_apple_pay_account(website_ready=True)
        self._record_domain_check(BASE_HOST)

        connect_errors.flag_setup_incomplete(self.provider, connect_errors.STEP_ACCOUNT)

        self.assertFalse(self.provider._xpay_wallet_dashboard_ready("apple_pay"))
        self.assertFalse(self.provider._xpay_wallet_dashboard_ready("apple_pay", refresh=False))
        self.assertFalse(self.provider._xpay_wallet_ready("apple_pay"))

    def test_wallet_dashboard_cached_read_never_calls_xpay(self):
        transport = self._use_transport()
        self._set_apple_pay_account(website_ready=True)
        self._age_the_cache()

        self.assertTrue(self.provider._xpay_wallet_dashboard_ready("apple_pay", refresh=False))
        self.assertEqual(transport.calls, [])

    # -- Domain step and the store's host -----------------------------------

    def test_apple_pay_ready_only_for_a_domain_check_made_at_the_base_host(self):
        self._set_apple_pay_account(website_ready=True)
        self._record_domain_check(BASE_HOST)

        self.assertTrue(self.provider._xpay_wallet_ready("apple_pay"))

        self._record_domain_check("other.example")

        self.assertFalse(self.provider._xpay_wallet_ready("apple_pay"))

    def test_apple_pay_not_ready_when_the_domain_check_did_not_find_the_file(self):
        self._set_apple_pay_account(website_ready=True)
        self._record_domain_check(BASE_HOST, found=False)

        self.assertFalse(self.provider._xpay_wallet_ready("apple_pay"))

    def test_apple_pay_not_ready_before_any_domain_check(self):
        self._set_apple_pay_account(website_ready=True)

        self.assertFalse(self.provider._xpay_apple_pay_domain_found(BASE_HOST))
        self.assertFalse(self.provider._xpay_wallet_ready("apple_pay"))

    def test_apple_pay_not_ready_when_the_dashboard_setup_is_incomplete_even_with_the_file_found(
        self,
    ):
        self._set_apple_pay_account(website_ready=False)
        self._record_domain_check(BASE_HOST)

        self.assertFalse(self.provider._xpay_wallet_ready("apple_pay"))

    def test_apple_pay_not_ready_once_the_base_url_moves_to_another_host(self):
        self._set_apple_pay_account(website_ready=True)
        self._record_domain_check(BASE_HOST)

        self.env["ir.config_parameter"].sudo().set_param("web.base.url", "https://shop.example.com")

        self.assertFalse(self.provider._xpay_wallet_ready("apple_pay"))

    def test_apple_pay_not_ready_while_the_base_url_is_not_https(self):
        self._set_apple_pay_account(website_ready=True)
        self._record_domain_check(BASE_HOST)

        self.env["ir.config_parameter"].sudo().set_param("web.base.url", "http://xpay-test.example")

        self.assertFalse(self.provider._xpay_wallet_ready("apple_pay"))
        with self.assertRaises(UserError):
            self.provider._xpay_base_host()

    def test_offerable_wire_types_drop_only_a_wallet_that_is_not_ready(self):
        self._set_apple_pay_account(website_ready=False)

        self.assertEqual(
            self.provider._xpay_offerable_wire_types(["card", "apple_pay", "fawry"]),
            ["card", "fawry"],
        )

        self._set_apple_pay_account(website_ready=True)
        self._record_domain_check(BASE_HOST)

        self.assertEqual(
            self.provider._xpay_offerable_wire_types(["card", "apple_pay", "fawry"]),
            ["card", "apple_pay", "fawry"],
        )

    def test_base_host_is_the_lowercased_host_name_of_the_base_url(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "web.base.url", "https://Shop.Example.com:8443"
        )

        self.assertEqual(self.provider._xpay_base_host(), "shop.example.com")

    # -- Checkout -----------------------------------------------------------

    def test_compatible_methods_show_apple_pay_when_ready(self):
        self._switch_apple_pay_on()

        self.assertIn(self.apple_pay, self._compatible_methods())

    def test_compatible_methods_hide_apple_pay_when_the_domain_check_was_for_another_host(self):
        self._switch_apple_pay_on()
        self._record_domain_check("other.example")

        methods = self._compatible_methods()

        self.assertNotIn(self.apple_pay, methods)
        self.assertIn(self.payment_method_card, methods)

    def test_compatible_methods_hide_apple_pay_in_a_currency_the_account_does_not_offer_it_in(
        self,
    ):
        self._switch_apple_pay_on()
        # Set up and offered, but in USD only.
        self.provider._xpay_snapshot_update(
            {
                "account": account_fixture(
                    supportedCurrencies=[
                        build(
                            "AccountSupportedCurrency",
                            code="EGP",
                            decimals=2,
                            paymentMethodTypes=["card", "fawry"],
                        ),
                        build(
                            "AccountSupportedCurrency",
                            code="USD",
                            decimals=2,
                            paymentMethodTypes=["card", "apple_pay"],
                        ),
                    ],
                    wallets=[build("AccountWallet", type="apple_pay", websiteReady=True)],
                )
            }
        )

        methods = self._compatible_methods()

        self.assertNotIn(self.apple_pay, methods)
        self.assertIn(self.payment_method_card, methods)

    def test_compatible_methods_hide_apple_pay_when_setup_breaks_after_it_was_switched_on(self):
        self._switch_apple_pay_on()
        self._set_apple_pay_account(website_ready=False)

        self.assertNotIn(self.apple_pay, self._compatible_methods())
        self.assertTrue(self.apple_pay.active)

    def test_hidden_apple_pay_is_reported_unavailable(self):
        self._switch_apple_pay_on()
        self._record_domain_check("other.example")
        report = {}

        self._compatible_methods(report)

        entry = report["payment_methods"][self.apple_pay]
        self.assertFalse(entry["available"])
        self.assertTrue(entry["reason"])

    def test_inline_form_values_drop_apple_pay_unless_ready(self):
        self._switch_apple_pay_on()

        values = json.loads(
            self.provider._xpay_inline_form_values(750.0, self.currency_egp, "apple_pay", "en_US")
        )
        self.assertEqual(values["payment_method_types"], ["apple_pay"])

        self._set_apple_pay_account(website_ready=False)

        values = json.loads(
            self.provider._xpay_inline_form_values(750.0, self.currency_egp, "apple_pay", "en_US")
        )
        self.assertEqual(values["payment_method_types"], [])

    def test_inline_form_values_match_the_payment_form_test_fixture(self):
        # The payment form's JavaScript tests mount the fields with this file; this keeps it
        # equal to what the server renders, so a renamed or added key cannot pass those tests.
        path = Path(__file__).resolve().parent / "fixtures" / "inline_form_values.json"
        fixture = json.loads(path.read_text(encoding="utf-8"))
        self._switch_apple_pay_on()
        card = self.provider._xpay_inline_form_values(750.0, self.currency_egp, "card", "en_US")
        self.assertEqual(json.loads(card), fixture["card"])
        apple = self.provider._xpay_inline_form_values(
            750.0, self.currency_egp, "apple_pay", "en_US"
        )
        self.assertEqual(json.loads(apple), fixture["apple_pay"])

    def test_session_refuses_apple_pay_when_not_ready_without_calling_xpay(self):
        transport = self._use_transport()
        self._switch_apple_pay_on()
        self._set_apple_pay_account(website_ready=False)
        tx = self._create_transaction("direct", payment_method_id=self.apple_pay.id)

        with self.assertRaises(ValidationError):
            tx._get_processing_values()

        self.assertEqual(transport.calls, [])

    def test_session_sends_apple_pay_when_ready(self):
        transport = self._use_transport()
        transport.queue(200, self.make_session(session_id="cs_1"))
        self._switch_apple_pay_on()
        tx = self._create_transaction("direct", payment_method_id=self.apple_pay.id)

        tx._get_processing_values()

        self.assertEqual(transport.last_call["json_body"]["paymentMethodTypes"], ["apple_pay"])

    # -- Every method -------------------------------------------------------

    def test_session_refuses_a_payment_method_that_is_switched_off(self):
        transport = self._use_transport()
        self.payment_method_fawry.active = False
        tx = self._create_transaction("direct", payment_method_id=self.payment_method_fawry.id)

        # Fawry is enabled for EGP, so it is the switch that refuses.
        with self.assertRaises(ValidationError) as caught:
            tx._get_processing_values()

        self.assertIn("not available", str(caught.exception))
        self.assertEqual(transport.calls, [])

    def test_session_refuses_apple_pay_once_switched_off_even_when_ready(self):
        transport = self._use_transport()
        self._switch_apple_pay_on()
        self.apple_pay.active = False
        tx = self._create_transaction("direct", payment_method_id=self.apple_pay.id)

        with self.assertRaises(ValidationError):
            tx._get_processing_values()

        self.assertEqual(transport.calls, [])

    def test_rejected_method_list_refuses_with_the_accounts_message_and_no_retry(self):
        transport = self._use_transport()
        self._switch_apple_pay_on()
        transport.queue(
            400,
            build(
                "ApiErrorResponse",
                error=build(
                    "ApiErrorBody",
                    type="invalid_request_error",
                    code="parameter_invalid",
                    param="paymentMethodTypes",
                    message="apple_pay is not enabled",
                ),
            ),
        )
        tx = self._create_transaction("direct", payment_method_id=self.apple_pay.id)

        with self.assertRaises(ValidationError) as caught:
            tx._get_processing_values()

        self.assertEqual(
            caught.exception.args[0],
            "XPay's connected account does not accept Apple Pay for EGP.",
        )
        self.assertEqual(len(transport.calls), 1)
        # The account is read again only once the request rolls back, which
        # a test transaction never does; the payment form test below covers
        # that read.

    # -- The switch ---------------------------------------------------------

    def test_switching_apple_pay_on_is_refused_until_the_dashboard_setup_is_complete(self):
        self._set_apple_pay_account(website_ready=False)
        self._record_domain_check(BASE_HOST)

        with self.assertRaises(UserError):
            self.apple_pay.write({"active": True})

        self.assertFalse(self.apple_pay.active)

    def test_switching_apple_pay_on_is_refused_until_the_domain_file_is_found(self):
        self._set_apple_pay_account(website_ready=True)

        with self.assertRaises(UserError):
            self.apple_pay.write({"active": True})

        self._record_domain_check("other.example")

        with self.assertRaises(UserError):
            self.apple_pay.write({"active": True})

        self.assertFalse(self.apple_pay.active)

    def test_switching_apple_pay_on_succeeds_once_setup_is_complete(self):
        self._switch_apple_pay_on()

        self.assertTrue(self.apple_pay.active)

    def test_switching_apple_pay_on_reads_only_the_cached_account(self):
        transport = self._use_transport()
        self._set_apple_pay_account(website_ready=True)
        self._record_domain_check(BASE_HOST)
        self._age_the_cache()

        self.apple_pay.active = True

        self.assertTrue(self.apple_pay.active)
        self.assertEqual(transport.calls, [])

    def test_switching_apple_pay_off_is_always_allowed(self):
        self._switch_apple_pay_on()
        self._set_apple_pay_account(website_ready=False)

        self.apple_pay.write({"active": False})

        self.assertFalse(self.apple_pay.active)

    def test_apple_pay_can_be_switched_on_in_the_list_only_once_setup_is_complete(self):
        self._set_apple_pay_account(website_ready=False)

        self.assertFalse(self.apple_pay.xpay_activation_allowed)
        self.assertTrue(self.payment_method_card.xpay_activation_allowed)

        self._set_apple_pay_account(website_ready=True)
        self._record_domain_check(BASE_HOST)
        self.apple_pay.invalidate_recordset()

        self.assertTrue(self.apple_pay.xpay_activation_allowed)

    def test_payment_method_list_greys_out_a_wallet_toggle_until_setup_is_complete(self):
        arch = etree.fromstring(self.env["payment.method"].get_view(view_type="list")["arch"])

        self.assertEqual(
            arch.xpath("//field[@name='active']")[0].get("readonly"),
            "not active and not xpay_activation_allowed",
        )
        # Odoo adds the field the expression names.
        self.assertTrue(arch.xpath("//field[@name='xpay_activation_allowed']"))


@tagged("post_install", "-at_install")
class TestApplePayPaymentForm(ApplePayCommon, PaymentHttpCommon):
    """The real request path. The test server answers at 127.0.0.1, not at
    the base host, so these pages also show that the shopper's host plays
    no part."""

    def test_payment_page_shows_apple_pay_when_the_check_passed_for_the_base_host(self):
        self.provider.is_published = True
        self._switch_apple_pay_on()

        response = self._portal_pay(**self._prepare_pay_values(partner=self.eg_partner))

        self.assertEqual(response.status_code, 200)
        self.assertIn('data-payment-method-code="apple_pay"', response.text)

    def test_payment_page_hides_apple_pay_when_the_check_passed_for_another_host(self):
        self.provider.is_published = True
        self._switch_apple_pay_on()
        self._record_domain_check("other.example")

        response = self._portal_pay(**self._prepare_pay_values(partner=self.eg_partner))

        self.assertEqual(response.status_code, 200)
        # The form rendered its methods, Apple Pay not among them.
        self.assertIn('data-payment-method-code="card"', response.text)
        self.assertNotIn('data-payment-method-code="apple_pay"', response.text)

    def test_rejected_method_list_refuses_and_rereads_the_account_after_the_rollback(self):
        transport = self._use_transport()
        self._switch_apple_pay_on()
        transport.queue(
            400,
            build(
                "ApiErrorResponse",
                error=build(
                    "ApiErrorBody",
                    type="invalid_request_error",
                    code="parameter_invalid",
                    param="paymentMethodTypes",
                    message="apple_pay is not enabled",
                ),
            ),
        )
        transport.queue(
            200,
            account_fixture(
                supportedCurrencies=[
                    build(
                        "AccountSupportedCurrency",
                        code="EGP",
                        decimals=2,
                        paymentMethodTypes=["card", "fawry"],
                    )
                ],
                wallets=[build("AccountWallet", type="apple_pay", websiteReady=True)],
            ),
        )

        with mute_logger("odoo.http"):
            # A plain try/except, not self.assertRaises: its savepoint would also
            # erase the account the hook read again after the request rolled back.
            try:
                self._get_processing_values(
                    **self._prepare_transaction_values(self.apple_pay.id, None, "direct")
                )
                self.fail("expected the payment to be refused")
            except JsonRpcException:
                pass

        self.assertEqual([call["method"] for call in transport.calls], ["POST", "GET"])
        self.assertIn("/account", transport.calls[1]["url"])
        # The request rolled back, and the account read after it was kept.
        self.assertEqual(
            self._snapshot()["account"]["supportedCurrencies"][0]["paymentMethodTypes"],
            ["card", "fawry"],
        )
