# Fixtures

`openapi.json` is XPay's public merchant OpenAPI contract: the documented
request/response schemas for checkout sessions, charges, refunds, accounts,
and webhook endpoints that merchants integrate against.

- Source: https://docs.xpay.app/openapi.json
- Contract version (`info.version`): 1.0

Refresh with `../../bin/refresh-openapi.sh`, which re-downloads the file and
prints the new version; commit the result.

`addons/19.0/xpay_payment/tests/common.py`'s `schema()`/`build()` load this
file and build every session, charge, refund, account, and webhook-endpoint
fixture from it, so a fixture can never carry a field, or omit a required
one, that the real contract disagrees with. `test_fixture_conformance.py`
checks that promise for every fixture the module's tests use.

`inline_form_values.json` holds the inline form values the server renders for
the card row and the Apple Pay row (750.00 EGP, `en_US`, Apple Pay switched on
and ready). The payment form's JavaScript tests mount the payment form with it,
and `test_inline_form_values_match_the_payment_form_test_fixture` keeps it
equal to the server's output, so it is regenerated from that test's failure,
never edited by hand.

`payment_form_amounts.json` lists amounts the payment form can send to Odoo's
transaction route (the amount the page rendered, an invoice installment, a
donation, one with more decimals than its currency has), each with its
currency's decimals and the minor amount XPay must be asked for. The payment
form's JavaScript tests check that the payment fields display that minor amount
before they are submitted, and
`test_payment_form_amount_fixture_matches_the_session_amount` checks that the
server creates the session for exactly that amount.
