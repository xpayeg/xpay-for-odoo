from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _get_translation_frontend_modules_name(cls):
        # A shop page loads the JavaScript translations of the listed modules
        # only, and the payment form's messages are this module's.
        mods = super()._get_translation_frontend_modules_name()
        return mods + ["xpay_payment"]
