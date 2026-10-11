import base64
from unittest.mock import patch

import requests
from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.exceptions import ValidationError
from odoo.fields import Datetime
from odoo.tests import tagged

from ..models.payment_provider import PaymentProvider
from ..services import apple_pay_domain, connect_service
from .common import XPayCommon, account_fixture, build

# The shape of Apple's file: wrapped base64, with a trailing newline.
FILE = (
    "MIAGCSqGSIb3DQEHAqCAMIACAQExDzANBglghkgBZQMEAgEFADCABgkqhkiG9w0BBwGggCSABIIB\n"
    "QnsidGVhbUlkIjoiQUJDREVGIiwiZG9tYWluIjoic2hvcC5leGFtcGxlIn0AAAAAAAAAAAAAAAA=\n"
)

# A valid file issued for another Merchant ID.
OTHER_FILE = (
    "MIAGCSqGSIb3DQEHAqCAMIACAQExDzANBglghkgBZQMEAgEFADCABgkqhkiG9w0BBwGggCSABIIB\n"
    "QnsidGVhbUlkIjoiWllYV1ZVIiwiZG9tYWluIjoib3RoZXIuZXhhbXBsZSJ9AAAAAAAAAAAAAAA=\n"
)

# Older files are hex.
HEX_FILE = "7B22" * 32

# Apple issues the file in URL-safe base64.
URL_SAFE_FILE = (
    "MIAGCSqGSIb3DQEHAqCAMIACAQEx-_zANBglghkgBZQMEAgEFADCABgkqhkiG9w0BBwGggCSA\n"
    "BIIBQnsidGVhbUlkIjoiQUJDREVGIn0_-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\n"
)

# The host of the base URL every XPay test runs under.
BASE_HOST = "xpay-test.example"

# Apple's two paths and the address the check fetches, written out instead
# of taken from the module under test, so a wrong path, scheme or suffix
# fails these tests.
TXT_PATH = "/.well-known/apple-developer-merchantid-domain-association.txt"
EXTENSIONLESS_PATH = "/.well-known/apple-developer-merchantid-domain-association"
CHECK_URL = (
    "https://xpay-test.example/.well-known/apple-developer-merchantid-domain-association.txt"
)

PASSING_CHECK = {"host": BASE_HOST, "found": True, "at": "2026-01-01 00:00:00"}

# Captured when this module is imported, before `XPayCommon` patches the
# seam for every test, so the two seam tests can call the real method.
_REAL_FETCH = PaymentProvider._xpay_apple_pay_domain_fetch


class ApplePayDomainCommon(XPayCommon):
    def _apple_pay_account(self):
        return account_fixture(
            supportedCurrencies=[
                build(
                    "AccountSupportedCurrency",
                    code="EGP",
                    decimals=2,
                    paymentMethodTypes=["card", "apple_pay"],
                )
            ]
        )

    def _offer_apple_pay(self):
        account = self._apple_pay_account()
        self.provider._xpay_snapshot_update({"account": account})
        return account

    def _upload(self, content):
        self.provider.write(
            {
                "xpay_apple_pay_domain_file": base64.b64encode(content).decode(),
                "xpay_apple_pay_domain_filename": (
                    "apple-developer-merchantid-domain-association.txt"
                ),
            }
        )

    def _record_passing_check(self):
        self.provider._xpay_snapshot_update({apple_pay_domain.SNAPSHOT_KEY: PASSING_CHECK})

    def _check(self):
        return self._snapshot().get(apple_pay_domain.SNAPSHOT_KEY)


@tagged("post_install", "-at_install")
class TestApplePayDomain(ApplePayDomainCommon):
    # -- Upload -------------------------------------------------------------

    def test_uploading_a_valid_domain_file_stores_it_byte_for_byte(self):
        self._upload(FILE.encode())

        self.provider.invalidate_recordset()
        self.assertEqual(base64.b64decode(self.provider.xpay_apple_pay_domain_file), FILE.encode())

    def test_url_safe_base64_and_hex_domain_files_are_accepted(self):
        self._upload(URL_SAFE_FILE.encode())
        self._upload(HEX_FILE.encode())

    def test_a_domain_file_that_is_not_encoded_text_is_refused(self):
        for content in (
            b"<html><body>Page not found</body></html>",
            f"<html>{FILE}</html>".encode(),
            b"\xff\xfe" + FILE.encode(),
            b"Not Found",
        ):
            with self.assertRaises(ValidationError):
                self._upload(content)

    def test_a_domain_file_written_with_bin_size_in_the_context_is_validated(self):
        # Odoo's web client reads binary fields with `bin_size` in its context; a writer
        # that copies that context must still have the file itself checked.
        writer = self.provider.with_context(bin_size=True)
        writer.write({"xpay_apple_pay_domain_file": base64.b64encode(FILE.encode()).decode()})

        self.provider.invalidate_recordset()
        self.assertEqual(base64.b64decode(self.provider.xpay_apple_pay_domain_file), FILE.encode())
        with self.assertRaises(ValidationError):
            writer.write(
                {"xpay_apple_pay_domain_file": base64.b64encode(b"<html>Not Found</html>").decode()}
            )

    def test_a_domain_file_over_64_kb_is_refused(self):
        with self.assertRaises(ValidationError):
            self._upload(b"A" * (apple_pay_domain.MAX_BYTES + 1))

    def test_a_domain_file_with_a_short_payload_is_refused(self):
        with self.assertRaises(ValidationError):
            self._upload(b"A" * 63)

    def test_clearing_the_domain_file_is_allowed(self):
        self._upload(FILE.encode())

        self.provider.write({"xpay_apple_pay_domain_file": False})

        self.provider.invalidate_recordset()
        self.assertFalse(self.provider.xpay_apple_pay_domain_file)

    def test_domain_file_fields_are_administrator_only_never_copied_and_stored_in_the_row(self):
        for name in ("xpay_apple_pay_domain_file", "xpay_apple_pay_domain_filename"):
            field = self.provider._fields[name]
            self.assertEqual(field.groups, "base.group_system")
            self.assertIs(field.copy, False)
        self.assertIs(self.provider._fields["xpay_apple_pay_domain_file"].attachment, False)

    def test_removal_values_clear_the_domain_file(self):
        values = self.provider._get_removal_values()

        self.assertIs(values["xpay_apple_pay_domain_file"], False)
        self.assertIs(values["xpay_apple_pay_domain_filename"], False)
        # The stored check lives in the snapshot, which goes with it.
        self.assertIs(values["xpay_account_json"], False)

    def test_disconnect_keeps_the_domain_file_and_the_check_result(self):
        self._upload(FILE.encode())
        self._record_passing_check()

        # The fixture snapshot holds no webhook endpoint, so no API call.
        connect_service.disconnect(self.provider)

        self.provider.invalidate_recordset()
        self.assertEqual(base64.b64decode(self.provider.xpay_apple_pay_domain_file), FILE.encode())
        self.assertEqual(self._check(), PASSING_CHECK)
        self.assertIsNone(self._snapshot().get("account"))
        self.assertFalse(self.provider.xpay_is_connected)

    # -- Serving ------------------------------------------------------------

    def test_domain_file_served_is_the_lowest_id_xpay_providers_upload(self):
        # Both disabled by default, so the connection constraint does not
        # apply. Their sequences reverse their id order.
        older = self.env["payment.provider"].create(
            {"name": "XPay, second provider", "code": "xpay", "sequence": 20}
        )
        newer = self.env["payment.provider"].create(
            {"name": "XPay, third provider", "code": "xpay", "sequence": 10}
        )
        self.assertLess(older.id, newer.id)
        # The model's default order lists the lower sequence first, so only
        # an order by id serves the older provider's upload.
        self.assertEqual(
            self.env["payment.provider"].search([("id", "in", (older | newer).ids)]).ids,
            [newer.id, older.id],
        )
        newer.write({"xpay_apple_pay_domain_file": base64.b64encode(OTHER_FILE.encode()).decode()})

        # The lower ids hold no upload.
        self.assertEqual(apple_pay_domain.served_file(self.env), OTHER_FILE.encode())

        older.write({"xpay_apple_pay_domain_file": base64.b64encode(FILE.encode()).decode()})

        self.assertEqual(apple_pay_domain.served_file(self.env), FILE.encode())

    # -- The check ----------------------------------------------------------

    def test_domain_check_records_found_for_the_base_host_when_the_served_file_matches_the_upload(
        self,
    ):
        self._offer_apple_pay()
        self._upload(FILE.encode())
        requested = self._fake_apple_pay_domain_fetch((200, FILE + "\n"))

        self.provider._xpay_maybe_check_apple_pay_domain()

        self.assertEqual(requested, [CHECK_URL])
        check = self._check()
        self.assertEqual(check["host"], BASE_HOST)
        self.assertIs(check["found"], True)
        self.assertIsNotNone(Datetime.to_datetime(check["at"]))

    def test_domain_check_records_not_found_when_the_served_file_differs_from_the_upload(self):
        self._offer_apple_pay()
        self._upload(FILE.encode())
        self._fake_apple_pay_domain_fetch((200, OTHER_FILE))

        self.provider._xpay_maybe_check_apple_pay_domain()

        self.assertIs(self._check()["found"], False)

    def test_domain_check_passes_a_file_hosted_elsewhere_when_nothing_is_uploaded(self):
        self._offer_apple_pay()
        self._fake_apple_pay_domain_fetch((200, FILE))

        self.provider._xpay_maybe_check_apple_pay_domain()

        self.assertIs(self._check()["found"], True)

    def test_domain_check_records_not_found_on_a_non_200_answer(self):
        self._offer_apple_pay()
        self._upload(FILE.encode())
        for status in (301, 404):
            requested = self._fake_apple_pay_domain_fetch((status, FILE))

            self.provider._xpay_maybe_check_apple_pay_domain()

            self.assertEqual(requested, [CHECK_URL])
            self.assertIs(self._check()["found"], False)

    def test_domain_check_records_not_found_on_a_transport_failure(self):
        self._offer_apple_pay()
        self._fake_apple_pay_domain_fetch(None)

        self.provider._xpay_maybe_check_apple_pay_domain()

        check = self._check()
        self.assertEqual(check["host"], BASE_HOST)
        self.assertIs(check["found"], False)

    def test_domain_check_records_not_found_for_a_body_that_is_not_association_text(self):
        self._offer_apple_pay()
        for body in ("<html><body>Page not found</body></html>", "Not Found", "OK", "A" * 63):
            requested = self._fake_apple_pay_domain_fetch((200, body))

            self.provider._xpay_maybe_check_apple_pay_domain()

            self.assertEqual(requested, [CHECK_URL])
            self.assertIs(self._check()["found"], False)

    def test_domain_check_fetches_the_base_host_name_without_its_port(self):
        self._offer_apple_pay()
        self.env["ir.config_parameter"].sudo().set_param(
            "web.base.url", "https://Shop.Example:8443"
        )
        requested = self._fake_apple_pay_domain_fetch((200, FILE))

        self.provider._xpay_maybe_check_apple_pay_domain()

        self.assertEqual(
            requested,
            ["https://shop.example/.well-known/apple-developer-merchantid-domain-association.txt"],
        )
        self.assertEqual(self._check()["host"], "shop.example")

    def test_domain_check_result_counts_only_for_the_checked_host(self):
        self._offer_apple_pay()
        self._fake_apple_pay_domain_fetch((200, FILE))

        self.provider._xpay_maybe_check_apple_pay_domain()

        self.assertTrue(self.provider._xpay_apple_pay_domain_found(BASE_HOST))
        self.assertFalse(self.provider._xpay_apple_pay_domain_found("shop.example"))

    def test_domain_check_keeps_the_earlier_result_without_an_https_base_url(self):
        self._offer_apple_pay()
        self._record_passing_check()
        self.env["ir.config_parameter"].sudo().set_param("web.base.url", "http://xpay-test.example")
        requested = self._fake_apple_pay_domain_fetch((200, FILE))

        self.provider._xpay_maybe_check_apple_pay_domain()

        self.assertEqual(requested, [])
        self.assertEqual(self._check(), PASSING_CHECK)

    def test_domain_fetch_follows_no_redirects_and_times_out_after_10_seconds(self):
        with patch("odoo.addons.xpay_payment.models.payment_provider.requests.get") as get:
            get.return_value.status_code = 200
            get.return_value.text = FILE

            self.assertEqual(_REAL_FETCH(self.provider, CHECK_URL), (200, FILE))

        get.assert_called_once_with(CHECK_URL, timeout=10, allow_redirects=False)

    def test_domain_fetch_returns_none_on_a_transport_failure(self):
        with patch("odoo.addons.xpay_payment.models.payment_provider.requests.get") as get:
            get.side_effect = requests.ConnectionError("unreachable")

            self.assertIsNone(_REAL_FETCH(self.provider, CHECK_URL))

    # -- When the check runs ------------------------------------------------

    def test_refresh_account_runs_the_domain_check(self):
        transport = self._use_transport()
        transport.queue(200, self._apple_pay_account())
        requested = self._fake_apple_pay_domain_fetch((200, FILE))

        self.provider.action_xpay_refresh_account()

        # The fixture account does not list Apple Pay: the check ran on the
        # account Refresh account had just read and stored.
        self.assertEqual(requested, [CHECK_URL])
        check = self._check()
        self.assertEqual(check["host"], BASE_HOST)
        self.assertIs(check["found"], True)

    def test_provisioning_runs_no_domain_check_and_keeps_the_last_result(self):
        self._record_passing_check()
        requested = self._fake_apple_pay_domain_fetch((200, FILE))

        # The account is passed in, so no XPay call is made.
        connect_service._finish_provisioning(self.provider, "test", self._apple_pay_account())

        self.assertEqual(requested, [])
        self.assertEqual(self._check(), PASSING_CHECK)

    def test_domain_check_is_skipped_when_the_account_does_not_offer_apple_pay(self):
        requested = self._fake_apple_pay_domain_fetch((200, FILE))

        self.provider._xpay_maybe_check_apple_pay_domain()

        self.assertEqual(requested, [])
        self.assertIsNone(self._check())

    def test_passive_account_refresh_never_runs_the_domain_check(self):
        transport = self._use_transport()
        transport.queue(200, self._apple_pay_account())
        requested = self._fake_apple_pay_domain_fetch((200, FILE))

        self.provider._xpay_refresh_account()

        self.assertEqual(requested, [])


@tagged("post_install", "-at_install")
class TestApplePayDomainHttp(ApplePayDomainCommon, PaymentHttpCommon):
    def test_domain_file_is_served_at_the_txt_path_as_plain_text(self):
        self._upload(FILE.encode())
        self.env.flush_all()

        response = self.url_open(TXT_PATH)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, FILE.encode())
        self.assertEqual(response.headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_domain_file_is_served_at_the_extensionless_path(self):
        # payment_stripe, which would answer this path first, is not
        # installed in the test database.
        self._upload(FILE.encode())
        self.env.flush_all()

        response = self.url_open(EXTENSIONLESS_PATH)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, FILE.encode())

    def test_domain_file_route_is_404_without_an_upload(self):
        for path in (EXTENSIONLESS_PATH, TXT_PATH):
            self.assertEqual(self.url_open(path).status_code, 404)

    def test_saving_a_new_domain_file_runs_no_check(self):
        self._offer_apple_pay()
        requested = self._fake_apple_pay_domain_fetch((200, FILE))
        self._upload(FILE.encode())
        self.env.flush_all()

        # What the saving request's commit runs.
        self.env.cr.postcommit.run()

        self.assertEqual(requested, [])
        self.assertIsNone(self._check())
