# Troubleshooting XPay for Odoo

## Where to look first

1. Open **XPay** under **Website > Configuration > eCommerce > Payment Providers** (or
   **Invoicing > Configuration > Online Payments > Payment Providers**). The **Connection** line
   says which XPay account is connected and whether it is a test or a live account. The
   **Webhook** line says whether XPay can reach your store: *Healthy*, *Waiting for the first
   event*, *Failing since …*, or *Not set up*.
2. Open the order or invoice. The module posts a note in its chatter every time XPay confirms,
   refunds, or declines a payment.
3. Open the payment under **Payment Transactions** in the same menu. Its status (*Draft*,
   *Pending*, *Confirmed*, *Canceled*, *Error*) is what XPay last reported. The **Provider
   Reference** is the XPay payment id you can search for in your XPay dashboard.
4. Odoo's server log. Every line the module writes starts with an event name, for example
   `webhook.signature_rejected`, followed by details such as the transaction reference. Keys and
   secrets are removed and card data and personal data are masked before the line is written;
   only the last four characters of a masked value remain, so support can match it to a record.
   On Odoo.sh use the **Logs** tab; on your own server read the log file Odoo writes to.

## XPay does not appear at checkout

Check that:

- The provider is **Enabled** or in **Test Mode**, not **Disabled**.
- In **Test Mode** the provider is shown to administrators only. Set it to **Published** at the
  top of the provider form to show it to everyone, or place the test order while logged in as
  an administrator.
- The order currency is in the provider's **Currencies** list on the **Configuration** tab. The
  list is filled from your XPay account when you connect. Fawry and ValU take EGP only.
- The payment method is active on the provider. Methods are also filled from your account; use
  **Refresh account** after XPay enables a new one for you.

## Apple Pay does not appear or cannot start

Apple Pay must be available on your XPay account. When it is, the XPay provider form shows an
**Apple Pay** block with two setup steps, and the **Apple Pay** switch under **Enable Payment
Methods** stays greyed out until both show as done:

- **XPay dashboard setup:** add your Apple Merchant ID and both certificates in your XPay
  dashboard. Keep certificates in XPay, not Odoo.
- **Domain verification file:** register your store's exact HTTPS domain with Apple, then
  upload the file Apple gives you in the Apple Pay block. The module serves it at
  `/.well-known/apple-developer-merchantid-domain-association.txt`.

Click **Refresh account** to check the setup again. To upload the file, choose it and click
**Refresh account**: Odoo saves the form first, then checks the file. When both steps show as
done, click **Enable Payment Methods** on the provider's **Configuration** tab and switch
**Apple Pay** on. Connecting and **Refresh account** never switch it on for you, and setting
the provider to **Disabled** or disconnecting switches it off. If a step stops being done
later, Apple Pay stays on but is hidden at checkout, and the Apple Pay block says so.

If the file shows as not found after uploading it, a proxy, firewall, or web server in front
of Odoo may be blocking the `.well-known` path, or the address may redirect. Apple needs the
file at the root of your domain, without redirects. If Odoo runs with a single worker
(`workers = 1`), it cannot answer its own check while it is busy with your click, so the
check waits ten seconds and shows the file as not found: run Odoo with two or more workers,
or with `workers = 0`, then click **Refresh account**.

The module checks the address after "The module serves it at:" in the Apple Pay block. That
address comes from the `web.base.url` system parameter, or, when the XPay provider is
assigned to a website, from that website's **Domain** setting. Odoo changes `web.base.url` to
the address an administrator logs in from unless the `web.base.url.freeze` system parameter
is set; when it changes, Apple Pay is hidden at checkout until it changes back or the new
address passes a check. If the address shown is missing or is not your store's HTTPS
address, open **Settings > Technical > Parameters > System Parameters** (developer mode), set
`web.base.url` to your store's HTTPS address and add `web.base.url.freeze` with the value
`True` (for a provider assigned to a website, set that website's **Domain** instead), then
click **Refresh account**.

Follow the full guide at https://docs.xpay.app/en/plugins/odoo#apple-pay

Availability also depends on the shopper's browser, device, and wallet setup. Contact XPay
support if setup is complete but Apple Pay still fails.

## The payment fields do not load

The card form is XPay's own, loaded from `https://checkout.xpay.app`.

- Your site must be served over HTTPS.
- Allow scripts and frames from `https://checkout.xpay.app` in any Content Security Policy,
  script optimizer, or consent tool on the site.
- Test once in a private browser window with extensions disabled.

## The shopper paid but the order is not confirmed

XPay confirms payments by webhook. On the provider form:

- **Webhook: Not set up** or **Failing since …**: click **Reconfigure webhook**. It can run once
  a minute.
- The webhook address is built from your site's public address: the website's **Domain**
  setting, or the `web.base.url` system parameter. It must be the HTTPS address XPay can reach
  from the internet, not `localhost` or an internal name.
- A firewall or proxy must let XPay POST to `/payment/xpay/webhook/<id>` on your site.
- In XPay's dashboard, a delivery answered with `401` means the signing secret XPay holds no
  longer matches the one stored in Odoo. **Reconfigure webhook** fixes it.
- A `404` can be a short race while Odoo creates the transaction. XPay retries it on its own.

When the shopper reaches the confirmation page, the module also asks XPay for the payment's
status directly, so most orders confirm even while the webhook is down.

Once a shopper has confirmed a payment, the module lets them pay again only when XPay says no
money moved. If XPay cannot say at once whether the payment went through, or the shopper's
connection fails, the shopper is taken to Odoo's payment status page ("Please wait... Your
payment has not been processed yet."), which follows the payment until the webhook settles
it. Check the payment in your XPay dashboard, and do not ask the shopper to pay again. When
the module asked XPay and got no clear answer, the log shows `outcome.undecided` or
`outcome.unreadable` with that transaction reference; when the shopper's browser could not
reach your store, or the payment went straight to the status page, nothing is logged at
that point. A declined payment shows XPay's message, and the shopper can try again on the
same page.

## The payment shows In Process in Invoicing

This is normal. Odoo creates the accounting payment in the *In Process* state and moves it to
*Paid* when you reconcile it with your bank statement. Whether XPay was paid is on the Payment
Transaction, not on the accounting payment.

## A Fawry order stays pending

A Fawry payment gives the shopper a reference to pay at a Fawry outlet. The transaction stays
*Pending* and the order stays unconfirmed until XPay reports the reference paid. Nothing to do
on your side.

## A customer paid twice for the same order or invoice

A sales order or invoice page that was opened before the first payment can still offer to
pay, and Odoo takes that payment as it would with any payment provider. Refund the extra
payment from Odoo (open the payment and click **Refund**), and tell XPay support, so the
module can be changed to refuse such a payment.

## Connect or Go live is refused

The error names the cause. The common ones:

- *XPay requires the site's base URL to be https*: set the website **Domain** or `web.base.url`
  to your HTTPS address.
- *Your XPay API key is missing the following permission(s)*: grant them in your XPay dashboard
  and connect again. The module needs to create checkout sessions, refunds, and webhook
  endpoints.
- *Your XPay account is not activated for live payments yet*: complete activation in your XPay
  dashboard, then click **Go live** again. Nothing changes until then.
- The button does nothing or shows a permission error: only Odoo administrators (Settings
  access) can connect.

## A refund fails

Check the note on the order and the transaction's state.

- ValU payments cannot be refunded through XPay. The **Refund** button is not offered on them.
- The connected XPay account must still hold the refunds permission.
- *XPay is still processing a previous refund on this payment*: wait a moment and retry.

If needed, refund in the XPay dashboard. Dashboard refunds are copied back to Odoo by webhook
as refund transactions on the same order.

## Arabic shows English text

The module's Arabic loads with Odoo's own Arabic language. Check that Arabic is added
(**Settings > Languages > Add Languages**) and that the user's language, or the website's
for shoppers, is Arabic. If some of the module's text is still in English after an update,
open **Settings > Languages > Add Languages** again, choose Arabic (you can choose it even
when it is already added) and click **Add**: Odoo loads every installed module's Arabic
again, replacing any translation you edited by hand. The XPay payment fields follow the
page's language.

## What to send to support

Send:

- The order or invoice number and the transaction reference.
- What the shopper did and what they saw.
- The approximate time and timezone.
- The lines from Odoo's log for that transaction reference.
- A screenshot of the provider form's Connection and Webhook lines, and of failed webhook
  deliveries in the XPay dashboard when an order is stuck.
- For Apple Pay, a screenshot of the provider form's Apple Pay block.

Never send API keys, webhook secrets, or card details.
