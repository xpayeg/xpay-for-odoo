import base64

from odoo import _, api, fields, models
from odoo.addons.payment import utils as payment_utils
from odoo.exceptions import UserError
from odoo.tools import file_open

from ..xpay import methods

# Brand artwork applied by a non-noupdate function call rather than left to
# the noupdate <record> that creates the method, so an upgrade of this
# module always re-applies it (see data/payment_method_images.xml).
_BRAND_IMAGES = {
    "xpay_payment.payment_method_valu": "xpay_payment/static/src/img/valu.png",
    "xpay_payment.payment_method_fawry": "xpay_payment/static/src/img/fawry.png",
    "xpay_payment.payment_method_apple_pay": "xpay_payment/static/src/img/apple_pay.png",
}


class PaymentMethod(models.Model):
    _inherit = "payment.method"

    # False only for a wallet whose XPay setup is not complete: the payment
    # method list greys its toggle out while it is off.
    xpay_activation_allowed = fields.Boolean(compute="_compute_xpay_activation_allowed")

    def _compute_xpay_activation_allowed(self):
        for method in self:
            method.xpay_activation_allowed = not method._xpay_wallet_setup_pending()

    @api.model
    def _xpay_apply_brand_images(self):
        """Called from data/payment_method_images.xml on install and on
        every upgrade of this module. Not folded into the <record> that
        creates the method: a noupdate record's fields are only ever
        written once, at creation, so a later change to the shipped
        image file would never reach an already-installed database
        without this being called again."""
        for xmlid, path in _BRAND_IMAGES.items():
            method = self.env.ref(xmlid, raise_if_not_found=False)
            if not method:
                continue
            with file_open(path, "rb") as handle:
                method.write({"image": base64.b64encode(handle.read())})

    def write(self, vals):
        # Odoo refuses to switch on a method no enabled provider supports; a
        # wallet is refused the same way until its XPay setup is complete.
        if vals.get("active"):
            pending = self.filtered(lambda m: not m.active and m._xpay_wallet_setup_pending())
            if pending:
                raise UserError(
                    _(
                        "%(method)s cannot be switched on until its setup is complete. Finish the"
                        " setup in your XPay dashboard and upload Apple's domain verification file"
                        " on the XPay payment provider, then use Refresh account to check again.",
                        method=pending[0].name,
                    )
                )
        return super().write(vals)

    def _xpay_wallet_wire_types(self):
        """The XPay wallet wire types this method stands for, if any."""
        self.ensure_one()
        return [t for t in methods.wire_types_for(self.code) if t in methods.WALLETS]

    def _xpay_wallet_setup_pending(self):
        """Whether this is a wallet whose enabled providers are all XPay
        providers that have not finished its setup, judged from what they
        have cached, so the answer never waits on XPay. Once on, a wallet
        stays on when its setup later breaks; checkout hides it instead.
        Read as superuser: accounting managers open the payment method
        list, and the providers' XPay data is restricted to administrators;
        only a yes or no leaves this method."""
        self.ensure_one()
        wallet_types = self._xpay_wallet_wire_types()
        if not wallet_types:
            return False
        serving = self.sudo().provider_ids.filtered(lambda p: p.state != "disabled")
        return bool(serving) and all(
            p.code == "xpay"
            and not any(p._xpay_wallet_ready(t, refresh=False) for t in wallet_types)
            for p in serving
        )

    def _get_compatible_payment_methods(
        self,
        provider_ids,
        partner_id,
        currency_id=None,
        force_tokenization=False,
        is_express_checkout=False,
        report=None,
        **kwargs,
    ):
        payment_methods = super()._get_compatible_payment_methods(
            provider_ids,
            partner_id,
            currency_id=currency_id,
            force_tokenization=force_tokenization,
            is_express_checkout=is_express_checkout,
            report=report,
            **kwargs,
        )
        currency = self.env["res.currency"].browse(currency_id)
        hidden = payment_methods.filtered(
            lambda pm: pm._xpay_wallet_not_offerable(provider_ids, currency)
        )
        payment_utils.add_to_report(
            report,
            hidden,
            available=False,
            reason=_("wallet setup not complete or currency not enabled"),
        )
        return payment_methods - hidden

    def _xpay_wallet_not_offerable(self, provider_ids, currency):
        """Whether this is a wallet whose payment form row would be served by
        an XPay provider that cannot offer it here: the account does not
        enable it for `currency`, or its setup is not complete. The row uses
        the first linked provider among the compatible ones, the same pick
        the payment form template makes."""
        self.ensure_one()
        wallet_types = self._xpay_wallet_wire_types()
        if not wallet_types:
            return False
        provider = self.provider_ids.filtered(lambda p: p.id in provider_ids)[:1]
        if provider.code != "xpay":
            return False
        enabled_types = provider._xpay_enabled_wire_types(currency)
        return not provider._xpay_offerable_wire_types(
            [t for t in wallet_types if t in enabled_types]
        )
