from odoo import SUPERUSER_ID, Command, api


def migrate(cr, version):
    """Link the Apple Pay method to each XPay provider whose stored
    account already lists it, the link Refresh account would make. The
    provider record is created once and never rewritten by an upgrade,
    so its method list reaches new installs only. Reads the stored
    account and never calls the XPay API. Linking does not switch the
    method on."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    apple_pay = env.ref("xpay_payment.payment_method_apple_pay")
    for provider in env["payment.provider"].search([("code", "=", "xpay")]):
        account = provider._xpay_snapshot().get("account") or {}
        if apple_pay.code in provider._xpay_method_codes_from_account(account):
            provider.write({"payment_method_ids": [Command.link(apple_pay.id)]})
