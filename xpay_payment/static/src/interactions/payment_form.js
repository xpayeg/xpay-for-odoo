/* global XPay */

import { browser } from '@web/core/browser/browser';
import { _t } from '@web/core/l10n/translation';
import { rpc } from '@web/core/network/rpc';
import { patch } from '@web/core/utils/patch';

import { PaymentForm } from '@payment/interactions/payment_form';

/**
 * The colorMode the Payment Element should render in, taken from the page
 * itself rather than the shopper's OS: a light Odoo theme must not turn its
 * card fields dark because the shopper's laptop is. Walks up from the mount
 * point to the first opaque background and reads its brightness; anything
 * unreadable (fully transparent all the way up) answers light.
 *
 * Takes the same approach Stripe's own plugin does.
 *
 * @param {Element} node - The mount point, where the walk starts.
 * @return {string} "light" or "dark".
 */
function xpayResolveColorMode(node) {
    try {
        let el = node;
        while (el) {
            const rgb = xpayOpaqueColor(window.getComputedStyle(el).backgroundColor);
            if (rgb) {
                return xpayIsDark(rgb) ? 'dark' : 'light';
            }
            el = el.parentElement;
        }
    } catch {
        return 'light';
    }
    return 'light';
}

/**
 * An [r, g, b] triple when the CSS color is opaque enough to judge, null when
 * it is transparent (keep walking) or unparseable.
 *
 * @param {string} css - A computed `background-color`.
 * @return {?number[]} [r, g, b] or null.
 */
function xpayOpaqueColor(css) {
    const match = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)$/.exec(
        String(css || '')
    );
    if (!match) {
        return null;
    }
    if (match[4] !== undefined && parseFloat(match[4]) < 0.5) {
        return null; // Mostly see-through; whatever is behind it decides.
    }
    return [parseInt(match[1], 10), parseInt(match[2], 10), parseInt(match[3], 10)];
}

/**
 * Perceived-brightness test: below 128 of 255 reads as dark.
 *
 * @param {number[]} rgb - [r, g, b].
 * @return {boolean} Whether the color reads as dark.
 */
function xpayIsDark(rgb) {
    return (rgb[0] * 299 + rgb[1] * 587 + rgb[2] * 114) / 1000 < 128;
}

/**
 * How long a confirmation may run before the shopper is told something: a minute longer
 * than the longest 3-D Secure challenge (15 minutes). It only ends the wait in the
 * browser; it never decides that the payment failed.
 */
const XPAY_CONFIRM_DEADLINE_MS = 15 * 60 * 1000 + 60000;

/**
 * How long to wait before asking the server a second time when it could not say whether
 * a payment went through: long enough to outlast a dropped request, short enough not to
 * read as a hang.
 */
const XPAY_RECHECK_DELAY_MS = 2000;

/**
 * The confirmation's result, never a rejection: a rejected confirmation, and one still
 * running at the deadline, both come back as an error result, so the caller asks the
 * server what happened instead of guessing. The deadline's message never says the
 * shopper was not charged, because that is not known.
 *
 * @param {Promise<object>} confirmation - The SDK's confirmPayment() promise.
 * @param {string} message - What to report when the deadline passes first.
 * @return {Promise<object>} The SDK's result, or { type: 'error', error }.
 */
function xpayConfirmWithDeadline(confirmation, message) {
    return new Promise((resolve) => {
        const timer = browser.setTimeout(
            () => resolve({ type: 'error', error: { message } }),
            XPAY_CONFIRM_DEADLINE_MS
        );
        confirmation.then(
            (result) => {
                browser.clearTimeout(timer);
                resolve(result);
            },
            (error) => {
                browser.clearTimeout(timer);
                resolve({ type: 'error', error });
            }
        );
    });
}

/**
 * The amount Odoo's transaction route will create the transaction for, in the currency's minor
 * units. The route posts parseFloat() of the payment context's amount, and the server rounds it
 * half up to the currency's decimals before it asks XPay for a session; this rounds the decimal
 * form of the same number the same way.
 *
 * @param {number|string} amount - The payment context's amount, in major units.
 * @param {number} decimals - The currency's decimals, as the server converts them.
 * @return {?number} The minor amount, or null when the amount is not a plain positive number.
 */
function xpayMinorAmount(amount, decimals) {
    const match = /^(\d+)(?:\.(\d+))?$/.exec(String(parseFloat(amount)));
    if (!match) {
        return null;
    }
    const fraction = (match[2] || '').padEnd(decimals + 1, '0');
    const minor = Number(match[1] + fraction.slice(0, decimals))
        + (fraction[decimals] >= '5' ? 1 : 0);
    return minor > 0 ? minor : null;
}

patch(PaymentForm.prototype, {

    setup() {
        super.setup();
        // { xpay, elements, element, isWallet, ready, prepared, confirming, amount, decimals }
        // of the mounted payment option, if any (see _xpayMountElement).
        this.xpayElements = {};
        // The entry whose submission started the XPay payment now running: from its submit()
        // until the payment ends or, once its confirmation has started, until that
        // confirmation's outcome is known (the browser is sent on, or XPay says nothing
        // moved); null when none is. One XPay payment runs at a time, and it is confirmed on
        // this entry only.
        this.xpayPayingEntry = null;
        this.xpayInstances = {}; // XPay(publishableKey) instances, cached per key.
        this.xpayActiveOptionId = null; // The one payment option currently allowed a live iframe.
    },

    // #=== DOM MANIPULATION ===#

    /**
     * Prepare the inline form of XPay for direct payment.
     *
     * @override method from @payment/js/payment_form
     * @private
     * @param {number} providerId - The id of the selected payment option's provider.
     * @param {string} providerCode - The code of the selected payment option's provider.
     * @param {number} paymentOptionId - The id of the selected payment option.
     * @param {string} paymentMethodCode - The code of the selected payment method, if any.
     * @param {string} flow - The online payment flow of the selected payment option.
     * @return {void}
     */
    async _prepareInlineForm(providerId, providerCode, paymentOptionId, paymentMethodCode, flow) {
        if (providerCode !== 'xpay') {
            this._xpayTeardownActive(); // Switching away from XPay; no listener should linger.
            await super._prepareInlineForm(...arguments);
            return;
        }

        if (flow === 'token') {
            this._xpayTeardownActive(); // Saved tokens are charged server-side; no element to mount.
            return;
        }

        // Overwrite the flow of the selected payment option, even if no re-instantiation
        // happens below.
        this._setPaymentFlow('direct');

        if (this.xpayActiveOptionId !== paymentOptionId) {
            // Only one XPay iframe and bridge may be alive at a time: leaving the old one
            // running would leave a second bridge listening for messages meant for the new
            // element.
            this._xpayTeardownActive();
        }
        this.xpayActiveOptionId = paymentOptionId;

        if (this.xpayElements[paymentOptionId]) {
            return; // Don't re-instantiate if already done for this payment option.
        }

        this._xpayMountElement(paymentOptionId);
    },

    /**
     * Mount the XPay Payment Element for a payment option and record it.
     *
     * Beside the SDK objects, the record says whether the element's methods include a
     * wallet (`isWallet`), whether the element has announced itself (`ready`), whether it
     * holds a wallet approval no confirmation has started on (`prepared`), whether a
     * confirmation has started on it (`confirming`), and the amount it displays (`amount`,
     * in minor units of a currency with `decimals` decimals).
     *
     * @private
     * @param {number} paymentOptionId - The id of the payment option to mount the element for.
     * @param {number} [displayedAmount] - The amount the fields it replaces displayed, in
     *                                     minor units; the amount the page rendered when
     *                                     omitted.
     * @return {void}
     */
    _xpayMountElement(paymentOptionId, displayedAmount) {
        // Extract and deserialize the inline form values.
        const radio = document.querySelector('input[name="o_payment_radio"]:checked');
        const inlineForm = this._getInlineForm(radio);
        const xpayContainer = inlineForm.querySelector('[name="o_xpay_element_container"]');
        const values = JSON.parse(xpayContainer.dataset['xpayInlineFormValues']);

        if (!window.XPay) {
            // The SDK script tag is injected by the inline-form template; its absence here
            // means it failed to load (network, ad blocker, CSP), not a form input problem.
            // No _disableButton() here: the host re-enables the button right after this
            // method returns, whatever it did, so the call would read as a guarantee it
            // is not.
            this._displayErrorDialog(_t("Cannot display the payment form"), "");
            return;
        }

        // One XPay(publishableKey) instance per key. The global factory is synchronous and
        // safe to call again.
        this.xpayInstances[values['publishable_key']] ??= window.XPay(values['publishable_key']);
        const xpay = this.xpayInstances[values['publishable_key']];

        // Session-less ("deferred") Elements: an amount and a currency, no session yet.
        // paymentMethodTypes narrows the fields to the one method this radio row
        // represents; layout: 'tabs' with a single entry collapses XPay's own chooser
        // chrome since the radio row already drew the method's logo and label.
        // Fields that replace others display what those displayed: the page may have moved
        // the amount since it rendered.
        const amount = displayedAmount ?? values['minor_amount'];
        const elements = xpay.elements({
            mode: values['mode'],
            amount,
            currency: String(values['currency'] || '').toUpperCase(),
            paymentMethodTypes: values['payment_method_types'],
            locale: values['locale'],
            appearance: { colorMode: xpayResolveColorMode(xpayContainer) },
        });
        const element = elements.create('payment', { layout: 'tabs' });
        // An element whose methods include a wallet holds the shopper's approval once it is
        // submitted, before any transaction exists.
        const isWallet = values['payment_method_types'].some(
            (type) => values['wallet_types'].includes(type)
        );
        const entry = {
            xpay,
            elements,
            element,
            isWallet,
            ready: false,
            prepared: false,
            confirming: false,
            amount,
            decimals: values['currency_decimals'],
        };
        // Submitting fields that have not announced themselves would wait on a frame that may
        // never answer, so payment waits for this event.
        element.on('ready', () => {
            entry.ready = true;
        });
        element.on('loaderror', (event) => {
            this._displayErrorDialog(_t("Cannot display the payment form"), event?.message);
            this._disableButton(); // Keep the shopper from paying against a form that never rendered.
        });
        element.mount(xpayContainer);

        this.xpayElements[paymentOptionId] = entry;
    },

    /**
     * Tear down the currently active XPay element, if any.
     *
     * destroy(), not unmount(): the whole Elements instance goes, iframe and bridge
     * included, so a stale listener never answers a message meant for the next element.
     *
     * @private
     * @return {void}
     */
    _xpayTeardownActive() {
        const optionId = this.xpayActiveOptionId;
        this.xpayActiveOptionId = null;
        const entry = optionId !== null ? this.xpayElements[optionId] : undefined;
        if (!entry) {
            return;
        }
        delete this.xpayElements[optionId];
        try {
            entry.elements.destroy();
        } catch {
            // Already gone.
        }
    },

    /**
     * Destroy the submitted fields of a payment option and mount fresh ones for it,
     * displaying the amount the destroyed ones displayed. This releases a wallet approval no
     * payment will use, and gives a shopper whose payment XPay declined fields the SDK holds
     * nothing against.
     *
     * @private
     * @param {number} paymentOptionId - The id of the payment option whose fields are replaced.
     * @return {void}
     */
    _xpayReleasePreparation(paymentOptionId) {
        const amount = this.xpayElements[paymentOptionId].amount;
        this._xpayTeardownActive();
        this.xpayActiveOptionId = paymentOptionId;
        this._xpayMountElement(paymentOptionId, amount);
    },

    /**
     * Make the fields display the amount the transaction will be created for. The page can
     * move it after the fields were mounted (an invoice installment, an edited donation
     * amount), and XPay refuses to charge a session whose total differs from the amount the
     * fields display. Moving the amount of Apple Pay fields cancels the approval they had
     * prepared, so the SDK refuses that submission and the next one opens the sheet with the
     * new amount.
     *
     * @private
     * @param {object} entry - The mounted fields about to be submitted.
     * @return {void}
     */
    _xpayDisplayTransactionAmount(entry) {
        const amount = xpayMinorAmount(this.paymentContext.amount, entry.decimals);
        if (amount === null || amount === entry.amount) {
            return;
        }
        entry.elements.update({ amount });
        entry.amount = amount;
    },

    // #=== PAYMENT FLOW ===#

    /**
     * Trigger client-side validation before creating the transaction.
     *
     * @override method from @payment/js/payment_form
     * @private
     * @param {string} providerCode - The code of the selected payment option's provider.
     * @param {number} paymentOptionId - The id of the selected payment option.
     * @param {string} paymentMethodCode - The code of the selected payment method, if any.
     * @param {string} flow - The payment flow of the selected payment option.
     * @return {void}
     */
    async _initiatePaymentFlow(providerCode, paymentOptionId, paymentMethodCode, flow) {
        if (providerCode !== 'xpay' || flow !== 'direct') {
            await super._initiatePaymentFlow(...arguments);
            return;
        }

        if (this.xpayPayingEntry) {
            // One XPay payment runs at a time. Picking another method, or ticking the shop's
            // terms checkbox, enables Pay again while one is still running; this press starts
            // nothing, and Pay is left as it was before it.
            this._enableButton();
            return;
        }

        const entry = this.xpayElements[paymentOptionId];
        if (!entry) {
            // No element was ever mounted for this option (it failed to load, or the
            // shopper never opened the inline form): delegating to the host here would
            // create a transaction, and through it an XPay session, for a form the
            // shopper cannot fill.
            this._displayErrorDialog(_t("Cannot display the payment form"), "");
            this._enableButton();
            return;
        }

        // Validated here even though a prior 'change' event may already have looked
        // complete: the element does not fire 'change' for a method it auto-selects on
        // its own when only one method exists.
        this.xpayPayingEntry = entry;
        try {
            this._xpayDisplayTransactionAmount(entry);
            let outcome = null;
            if (entry.ready) {
                try {
                    outcome = await this.waitFor(entry.elements.submit());
                } catch {
                    // A submission that failed is no verdict, and is refused below as one.
                }
            }
            if (this.xpayElements[paymentOptionId] !== entry) {
                // The shopper picked another method while these fields were answering.
                // Tearing them down released whatever they approved, and their answer belongs
                // to nothing on screen any more.
                this._enableButton();
                return;
            }
            if (!outcome || typeof outcome !== 'object') {
                // Fields still loading, a failed submission and no answer at all are not
                // permission to continue: a wallet may not have been approved, and nothing may
                // be created for a payment nobody approved.
                this._displayErrorDialog(
                    _t("Payment processing failed"),
                    _t("The payment fields are still loading. Please try again in a moment.")
                );
                this._enableButton();
                return;
            }
            if (outcome.error) {
                this._displayErrorDialog(
                    _t("Incorrect payment details"),
                    outcome.error.message
                        || _t("Please finish filling in the payment details before placing your order.")
                );
                this._enableButton();
                return;
            }

            // A wallet's submission holds the shopper's approval before any transaction
            // exists. If this payment ends before confirmation starts on these fields, the
            // approval is released by remounting them. Card fields are not remounted then, so
            // the card details the shopper typed survive a failure before confirmation.
            entry.prepared = entry.isWallet;
            await super._initiatePaymentFlow(...arguments);
        } finally {
            // The payment has ended, or its confirmation has started on these fields: then it
            // runs until its outcome is known, and _processDirectFlow lets the next press
            // start another.
            if (!entry.confirming) {
                this.xpayPayingEntry = null;
            }
            if (entry.prepared) {
                entry.prepared = false;
                // Picking another method meanwhile already destroyed the submitted element,
                // which released its approval; remounting it would replace the element now
                // on screen.
                if (this.xpayElements[paymentOptionId] === entry) {
                    this._xpayReleasePreparation(paymentOptionId);
                }
            }
        }
    },

    /**
     * Process XPay's implementation of the direct payment flow.
     *
     * @override method from @payment/js/payment_form
     * @private
     * @param {string} providerCode - The code of the selected payment option's provider.
     * @param {number} paymentOptionId - The id of the selected payment option.
     * @param {string} paymentMethodCode - The code of the selected payment method, if any.
     * @param {object} processingValues - The processing values of the transaction.
     * @return {void}
     */
    async _processDirectFlow(providerCode, paymentOptionId, paymentMethodCode, processingValues) {
        if (providerCode !== 'xpay') {
            await super._processDirectFlow(...arguments);
            return;
        }

        const entry = this.xpayPayingEntry;
        if (this.xpayElements[paymentOptionId] !== entry) {
            // The fields that approved this payment were torn down while the transaction was
            // being created: the shopper picked another method. Fields mounted since hold no
            // approval, so nothing is confirmed, and the shopper pays with the method now on
            // screen.
            this._enableButton();
            return;
        }
        // Confirmation starts here. From now on the approval belongs to this payment, and the
        // return route and the webhook settle it, so it is never released; no other payment
        // starts on this page until its outcome is known.
        entry.prepared = false;
        entry.confirming = true;

        // Money may move from here on, and the Pay button's own page block does not show on
        // this version. Picking another payment method now would destroy the fields being
        // confirmed and give the shopper the Pay button back while this payment may still be
        // settling, so the page stays blocked until the browser leaves. The SDK draws its
        // own challenge above the block.
        this.services.ui.block();

        // redirect: 'always' lets the SDK itself carry the shopper to the session's own
        // return URL after any 3-DS overlay; the promise below only resolves in the case
        // the SDK does not navigate on its own (no redirectUrl on the session).
        const result = await this.waitFor(xpayConfirmWithDeadline(
            entry.xpay.confirmPayment({
                elements: entry.elements,
                clientSecret: processingValues['client_secret'],
                redirect: 'always',
            }),
            _t("This payment is taking longer than expected. Do not pay again. Check your order status or your XPay app before retrying, and contact us if you are unsure.")
        ));

        // Never trust this result as payment truth either way: the server's return route and
        // the webhook decide. Anything but an error only moves the browser on.
        if (result?.type !== 'error') {
            // The server-issued return_url is the only URL this code is allowed to send the
            // browser to.
            browser.location.assign(processingValues['return_url']);
            return;
        }

        const error = result.error;
        if (error?.code === 'amount_reconfirmation_required') {
            // The cart changed since the element was mounted. Retrying would charge a
            // total nobody approved, so reload instead of resubmitting the same intent.
            this._displayErrorDialog(
                _t("Your order changed"),
                _t("Your order total has changed. Reloading the page.")
            );
            browser.location.reload();
            return;
        }

        // A decline and a payment XPay could not decide on arrive in the same shape, and a lost
        // answer can hide money that is already moving, so the server reads the session and
        // says which. Only its certainty that nothing moved gives the shopper the Pay button
        // back.
        const verdict = await this._xpayOutcomeVerdict(processingValues['reference']);
        if (verdict !== 'unpaid') {
            // Paid, or undecided: the return route reads the session on the server, and Odoo's
            // status page follows the transaction until the webhook settles it. A retry offered
            // here could charge the shopper twice.
            browser.location.assign(processingValues['return_url']);
            return;
        }
        // XPay is certain nothing moved: the shopper stays on this page and may pay again, on
        // fresh fields. The SDK can still count the confirmed fields as confirming (a
        // confirmation that never answered, an Apple Pay approval it could not settle) and
        // would refuse every retry on them.
        this.services.ui.unblock();
        this.xpayPayingEntry = null;
        if (this.xpayElements[paymentOptionId] === entry) {
            this._xpayReleasePreparation(paymentOptionId);
        }
        this._displayErrorDialog(
            _t("Payment processing failed"),
            error?.message || _t("Payment was not completed. You can try again.")
        );
        this._enableButton();
    },

    /**
     * Ask the server whether a payment whose confirmation did not come back as a success
     * was paid. A first answer of "cannot say" is asked once more after a short pause, and
     * a request that fails counts as "cannot say".
     *
     * @private
     * @param {string} reference - The reference of the transaction being confirmed.
     * @return {Promise<string>} 'paid', 'unpaid' (XPay is certain no money moved and the
     *                           session can still be paid) or 'unknown'.
     */
    async _xpayOutcomeVerdict(reference) {
        const ask = async () => {
            try {
                const answer = await this.waitFor(rpc('/payment/xpay/outcome', { reference }));
                return answer.verdict;
            } catch {
                return 'unknown';
            }
        };
        const first = await ask();
        if (first !== 'unknown') {
            return first;
        }
        await this.waitFor(new Promise((resolve) => {
            browser.setTimeout(resolve, XPAY_RECHECK_DELAY_MS);
        }));
        return ask();
    },

});
