from datetime import timedelta

from lxml import etree
from odoo.exceptions import AccessError
from odoo.fields import Datetime
from odoo.tests import new_test_user, tagged

from ..services import apple_pay_domain, connect_errors
from .common import XPayCommon, account_fixture, build

# The host of the base URL every XPay test runs under.
BASE_HOST = "xpay-test.example"

SETUP_FIELDS = (
    "xpay_apple_pay_offered",
    "xpay_apple_pay_setup_complete",
    "xpay_apple_pay_active",
    "xpay_apple_pay_dashboard_status",
    "xpay_apple_pay_domain_status",
    "xpay_apple_pay_domain_url",
    "xpay_apple_pay_guide_url",
)


def _text(node):
    """The node's text with its whitespace normalized."""
    return " ".join("".join(node.itertext()).split())


@tagged("post_install", "-at_install")
class TestApplePaySettings(XPayCommon):
    """The provider form's Apple Pay block, and Apple Pay's switch in the
    payment method list as an accounting manager reads it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.apple_pay = cls.env.ref("xpay_payment.payment_method_apple_pay")
        cls.provider.payment_method_ids = [(4, cls.apple_pay.id)]

    def _offer_apple_pay(self, *, website_ready=False):
        self.provider._xpay_snapshot_update(
            {
                "account": account_fixture(
                    supportedCurrencies=[
                        build(
                            "AccountSupportedCurrency",
                            code="EGP",
                            decimals=2,
                            paymentMethodTypes=["card", "apple_pay"],
                        )
                    ],
                    wallets=[build("AccountWallet", type="apple_pay", websiteReady=website_ready)],
                )
            }
        )

    def _record_check(self, host, *, found=True):
        self.provider._xpay_snapshot_update(
            {
                apple_pay_domain.SNAPSHOT_KEY: {
                    "host": host,
                    "found": found,
                    "at": Datetime.to_string(Datetime.now()),
                }
            }
        )

    # -- What the block shows -----------------------------------------------

    def test_apple_pay_setup_is_hidden_when_the_account_does_not_offer_it(self):
        self.assertFalse(self.provider.xpay_apple_pay_offered)

    def test_apple_pay_setup_shows_the_served_address_and_the_guide(self):
        self._offer_apple_pay()

        self.assertTrue(self.provider.xpay_apple_pay_offered)
        self.assertEqual(self.provider.xpay_apple_pay_dashboard_status, "Not complete")
        self.assertEqual(self.provider.xpay_apple_pay_domain_status, "Not found")
        self.assertEqual(
            self.provider.xpay_apple_pay_domain_url,
            "https://xpay-test.example/.well-known/apple-developer-merchantid-domain-association.txt",
        )
        self.assertEqual(
            self.provider.xpay_apple_pay_guide_url,
            "https://docs.xpay.app/en/plugins/odoo#apple-pay",
        )

    def test_apple_pay_guide_link_follows_the_user_language(self):
        self._offer_apple_pay()
        self.env["res.lang"]._activate_lang("ar_001")

        self.assertEqual(
            self.provider.with_context(lang="ar_001").xpay_apple_pay_guide_url,
            "https://docs.xpay.app/ar/plugins/odoo#apple-pay",
        )
        self.assertEqual(
            self.provider.with_context(lang="en_US").xpay_apple_pay_guide_url,
            "https://docs.xpay.app/en/plugins/odoo#apple-pay",
        )

    def test_provider_form_carries_the_apple_pay_setup_block(self):
        own = etree.fromstring(self.env.ref("xpay_payment.payment_provider_form").arch)
        own_groups = own.xpath("//group[@name='xpay_apple_pay']")
        self.assertEqual(len(own_groups), 1)
        self.assertEqual(own_groups[0].get("groups"), "base.group_system")

        arch = etree.fromstring(
            self.env["payment.provider"]
            .with_user(self.admin_user)
            .get_view(self.env.ref("payment.payment_provider_form").id, "form")["arch"]
        )
        groups = arch.xpath("//group[@name='xpay_apple_pay']")
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertIn("xpay_apple_pay_offered", group.get("invisible"))

        (intro,) = group.xpath(".//div[@name='xpay_apple_pay_intro']")
        self.assertEqual(intro.get("invisible"), "xpay_apple_pay_setup_complete")
        self.assertIn("Apple Pay needs a one-time setup before you can turn it on.", _text(intro))
        (guide,) = intro.xpath(".//field[@name='xpay_apple_pay_guide_url'][@widget='url']")
        self.assertEqual(guide.get("text"), "Read the setup guide")

        (hidden,) = group.xpath(".//div[@name='xpay_apple_pay_hidden']")
        self.assertEqual(
            hidden.get("invisible"), "not xpay_apple_pay_active or xpay_apple_pay_setup_complete"
        )

        self.assertTrue(group.xpath(".//field[@name='xpay_apple_pay_dashboard_status']"))
        self.assertTrue(group.xpath(".//field[@name='xpay_apple_pay_domain_status']"))

        (served_at,) = group.xpath(".//div[@name='xpay_apple_pay_served_at']")
        self.assertIsNone(served_at.get("invisible"))
        self.assertIn(
            "Upload the domain verification file from your Apple Developer account. The module"
            " serves it at:",
            _text(served_at),
        )
        self.assertEqual(
            len(
                served_at.xpath(
                    "field[@name='xpay_apple_pay_domain_url']"
                    "[@invisible='not xpay_apple_pay_domain_url']"
                )
            ),
            1,
        )

        labels = {
            (label.get("string"), label.get("invisible"))
            for label in group.xpath(".//label[@for='xpay_apple_pay_domain_file']")
        }
        self.assertEqual(
            labels,
            {
                ("Upload the file", "xpay_apple_pay_domain_file"),
                ("Replace the uploaded file", "not xpay_apple_pay_domain_file"),
            },
        )

        (upload,) = group.xpath(
            ".//field[@name='xpay_apple_pay_domain_file']"
            "[@filename='xpay_apple_pay_domain_filename']"
        )
        self.assertEqual(upload.get("nolabel"), "1")

        (recheck,) = group.xpath(".//div[@name='xpay_apple_pay_recheck']")
        self.assertIn("Click Refresh account", _text(recheck))

    def test_apple_pay_setup_complete_only_when_both_steps_are_done(self):
        self._offer_apple_pay()
        self._record_check(BASE_HOST)
        self.assertFalse(self.provider.xpay_apple_pay_setup_complete)

        self._offer_apple_pay(website_ready=True)
        self._record_check("other.example")
        self.assertFalse(self.provider.xpay_apple_pay_setup_complete)

        self._record_check(BASE_HOST)
        self.assertTrue(self.provider.xpay_apple_pay_setup_complete)

    def test_apple_pay_on_but_hidden_follows_the_method_switch(self):
        self._offer_apple_pay()
        self.assertFalse(self.provider.xpay_apple_pay_active)

        self._offer_apple_pay(website_ready=True)
        self._record_check(BASE_HOST)
        self.apple_pay.active = True
        # The method's flag is not a dependency of the provider's fields.
        self.provider.invalidate_recordset()
        self.assertTrue(self.provider.xpay_apple_pay_active)
        self.assertTrue(self.provider.xpay_apple_pay_setup_complete)

        self._offer_apple_pay(website_ready=False)
        self.assertTrue(self.provider.xpay_apple_pay_active)
        self.assertFalse(self.provider.xpay_apple_pay_setup_complete)

    # -- How the statuses are judged ----------------------------------------

    def test_apple_pay_dashboard_status_follows_website_ready(self):
        self._offer_apple_pay()
        self.assertEqual(self.provider.xpay_apple_pay_dashboard_status, "Not complete")

        self._offer_apple_pay(website_ready=True)
        self.assertEqual(self.provider.xpay_apple_pay_dashboard_status, "Complete")

    def test_apple_pay_dashboard_status_is_not_complete_while_setup_is_incomplete(self):
        self._offer_apple_pay(website_ready=True)
        self.assertEqual(self.provider.xpay_apple_pay_dashboard_status, "Complete")

        connect_errors.flag_setup_incomplete(self.provider, connect_errors.STEP_ACCOUNT)
        self.assertEqual(self.provider.xpay_apple_pay_dashboard_status, "Not complete")

        self._record_check(BASE_HOST)
        self.assertEqual(self.provider.xpay_apple_pay_dashboard_status, "Not complete")
        self.assertFalse(self.provider.xpay_apple_pay_setup_complete)

    def test_apple_pay_domain_status_counts_only_a_passing_check_for_the_base_host(self):
        self._offer_apple_pay()

        self._record_check(BASE_HOST)
        self.assertEqual(self.provider.xpay_apple_pay_domain_status, "Found")

        self._record_check("other.example")
        self.assertEqual(self.provider.xpay_apple_pay_domain_status, "Not found")

        self._record_check(BASE_HOST, found=False)
        self.assertEqual(self.provider.xpay_apple_pay_domain_status, "Not found")

    def test_apple_pay_setup_never_calls_xpay(self):
        # Nothing is queued, so any request fails the test.
        transport = self._use_transport()
        self._offer_apple_pay()
        # Old enough that the account accessor would refresh it.
        self.provider._xpay_snapshot_update(
            {"fetched_at": Datetime.to_string(Datetime.now() - timedelta(hours=3))}
        )

        for name in SETUP_FIELDS:
            self.provider[name]

        self.assertEqual(transport.calls, [])

    def test_apple_pay_setup_survives_a_base_url_that_is_not_https(self):
        self._offer_apple_pay()
        self._record_check(BASE_HOST)
        self.env["ir.config_parameter"].sudo().set_param("web.base.url", "http://xpay-test.example")
        # The parameter is not a dependency of the provider's fields.
        self.provider.invalidate_recordset()

        for name in SETUP_FIELDS:
            self.provider[name]

        self.assertTrue(self.provider.xpay_apple_pay_offered)
        self.assertEqual(self.provider.xpay_apple_pay_domain_status, "Not found")
        self.assertFalse(self.provider.xpay_apple_pay_domain_url)

    # -- The payment method list --------------------------------------------

    def test_method_list_lock_reads_for_an_accounting_manager(self):
        manager = new_test_user(
            self.env,
            login="xpay_accountant",
            groups="base.group_user,account.group_account_manager",
        )
        # This user opens the payment method list but cannot read providers.
        with self.assertRaises(AccessError):
            self.env["payment.provider"].with_user(manager).check_access("read")
        self._offer_apple_pay()
        self.apple_pay.invalidate_recordset()

        # Read as the manager first: the field is cached for every user, so
        # an earlier read as the administrator would hide an access error.
        self.assertFalse(self.apple_pay.with_user(manager).xpay_activation_allowed)
