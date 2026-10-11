"""Apple's domain verification file for Apple Pay.

Apple verifies a website for Apple Pay by fetching a file, issued for the
merchant's Apple Merchant ID, from a fixed path at the domain root. The
merchant uploads that file on the XPay provider and the module serves it,
so no access to the web server's files is needed.

Readiness is judged by fetching the live address, not by whether a file was
uploaded: a proxy may never route the path to Odoo, and a merchant may host
the file another way.
"""

import base64
import re

from odoo import fields

from .logging import get_logger, log

_logger = get_logger(__name__)

# Apple's path. Domains registered in the Apple Developer portal are
# verified at PATH + ".txt"; the extensionless form is served too, for
# registrations made through Apple's API.
PATH = "/.well-known/apple-developer-merchantid-domain-association"

# Upper bound on an accepted upload; Apple's file is a few kilobytes.
MAX_BYTES = 65536

# Lower bound on the encoded payload; Apple's file is far longer.
MIN_PAYLOAD = 64

# Seconds the self-check waits for the store's own address.
FETCH_TIMEOUT = 10

# The snapshot key holding the last check: {"host", "found", "at"}.
SNAPSHOT_KEY = "apple_pay_domain_check"

# Base64 in either alphabet (Apple issues the URL-safe one, with "-" and "_"),
# or hex in older files, wrapped over lines.
_ENCODED_TEXT = re.compile(r"[A-Za-z0-9+/=_\-\r\n]+")


def url(host):
    """The address Apple verifies for `host`: shown to the merchant and checked."""
    return f"https://{host}{PATH}.txt"


def is_association_text(text):
    """Whether text has the shape of a domain association file: an encoded
    payload and nothing else, so a 404 page or an error message served with
    status 200 cannot pass."""
    text = text.strip()
    return (
        len(text) <= MAX_BYTES
        and _ENCODED_TEXT.fullmatch(text) is not None
        and len(text.replace("\r", "").replace("\n", "")) >= MIN_PAYLOAD
    )


def is_valid_upload(content):
    """Whether uploaded bytes are a domain association file: at most
    MAX_BYTES, ASCII, and association-shaped."""
    if len(content) > MAX_BYTES:
        return False
    try:
        text = content.decode("ascii")
    except UnicodeDecodeError:
        return False
    return is_association_text(text)


def uploaded_text(provider):
    """The provider's uploaded file as text, "" when none. The upload was
    validated as ASCII when it was stored."""
    value = provider.xpay_apple_pay_domain_file
    return base64.b64decode(value).decode("ascii") if value else ""


def is_file_body(body, uploaded):
    """Whether a fetched body is the domain association file. When a file
    was uploaded, the body must be exactly that file."""
    if not is_association_text(body):
        return False
    uploaded = uploaded.strip()
    return not uploaded or body.strip() == uploaded


def served_file(env):
    """The bytes to serve at Apple's path, b"" when nothing is uploaded.
    Served unchanged: Apple compares the file with its own copy byte for
    byte. One file per database: the XPay provider with the lowest id that
    holds an upload."""
    providers = env["payment.provider"].sudo().search([("code", "=", "xpay")], order="id")
    for provider in providers:
        if provider.xpay_apple_pay_domain_file:
            return base64.b64decode(provider.xpay_apple_pay_domain_file)
    return b""


def check(provider, host, uploaded):
    """Fetch the file from the address Apple verifies for `host` and store
    the result with that host; return whether it was found. Found means
    status 200 and an association-shaped body, exactly `uploaded` when a
    file was uploaded."""
    answer = provider._xpay_apple_pay_domain_fetch(url(host))
    found = answer is not None and answer[0] == 200 and is_file_body(answer[1], uploaded)
    provider._xpay_snapshot_update(
        {
            SNAPSHOT_KEY: {
                "host": host,
                "found": found,
                "at": fields.Datetime.to_string(fields.Datetime.now()),
            }
        }
    )
    log(_logger, "info", "apple_pay.domain_checked", host=host, found=found)
    return found
