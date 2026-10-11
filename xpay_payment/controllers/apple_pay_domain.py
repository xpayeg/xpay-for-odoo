"""Apple's domain verification file for Apple Pay, at Apple's fixed path."""

from odoo import http
from odoo.http import request

from ..services import apple_pay_domain


class XPayApplePayDomainController(http.Controller):
    # Not `website=True`: the file is answered the same way on every host and
    # in every language, with no website redirect in front of it. When
    # payment_stripe is installed, its route for the path without ".txt" is
    # added first and answers that path; the ".txt" path, which Apple's
    # portal verifies and the module checks, is answered here.
    @http.route(
        [apple_pay_domain.PATH, f"{apple_pay_domain.PATH}.txt"],
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
        sitemap=False,
    )
    def xpay_apple_pay_domain_file(self, **kwargs):
        content = apple_pay_domain.served_file(request.env)
        if not content:
            raise request.not_found()
        return request.make_response(
            content, headers=[("Content-Type", "text/plain; charset=utf-8")]
        )
