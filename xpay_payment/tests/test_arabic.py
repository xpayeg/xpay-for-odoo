import io

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open
from odoo.tools.translate import (
    PoFileReader,
    TranslationFileWriter,
    TranslationModuleReader,
    code_translations,
)

ARABIC = "ar_001"


def _terms(po_text):
    # Odoo writes the header first, then one entry per term sorted by its
    # source text; only the header carries the time of the export.
    return po_text.split("\n\n", 1)[1]


def _loaded(record, field_name):
    # A term whose translation is its own source text comes back with an
    # empty value.
    translations, _context = record.get_field_translations(field_name, langs=[ARABIC])
    return {(t["source"], (t["value"] or t["source"]).strip()) for t in translations}


@tagged("post_install", "-at_install")
class TestArabic(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang(ARABIC)
        module = cls.env["ir.module.module"].search([("name", "=", "xpay_payment")])
        module._update_translations(ARABIC)
        with file_open("xpay_payment/i18n/ar.po", "rb") as handle:
            cls.rows = list(PoFileReader(handle))

    def test_committed_pot_matches_odoos_own_export(self):
        exported = io.BytesIO()
        writer = TranslationFileWriter(exported, fileformat="po", lang=None)
        writer.write_rows(TranslationModuleReader(self.env.cr, modules=["xpay_payment"]))
        with file_open("xpay_payment/i18n/xpay_payment.pot", "rb") as handle:
            committed = handle.read().decode()
        self.assertEqual(_terms(committed), _terms(exported.getvalue().decode()))

    def test_arabic_loads_into_the_module_views(self):
        rows = [
            row
            for row in self.rows
            if row["type"] == "model_terms" and row["imd_model"] == "ir.ui.view"
        ]
        self.assertTrue(rows)
        for row in rows:
            view = self.env.ref(f"{row['module']}.{row['imd_name']}")
            self.assertIn((row["src"], row["value"].strip()), _loaded(view, "arch_db"), row["src"])

    def test_arabic_loads_into_the_xpay_provider_and_method_records(self):
        rows = [
            row
            for row in self.rows
            if row["type"] in ("model", "model_terms")
            and row["imd_model"] in ("payment.provider", "payment.method")
        ]
        self.assertTrue(rows)
        for row in rows:
            record = self.env.ref(f"{row['module']}.{row['imd_name']}")
            field_name = row["name"].split(",")[1]
            self.assertIn(
                (row["src"], row["value"].strip()), _loaded(record, field_name), row["src"]
            )

    def test_python_messages_come_in_the_users_language(self):
        arabic = code_translations.get_python_translations("xpay_payment", ARABIC)
        expected = {
            row["src"]: row["value"] for row in self.rows if "odoo-python" in row["comments"]
        }
        self.assertTrue(expected)
        self.assertLessEqual(expected.items(), arabic.items())
        self.assertNotEqual(arabic["Not connected"], "Not connected")
        provider = self.env.ref("xpay_payment.payment_provider_xpay").with_context(lang=ARABIC)
        self.assertEqual(provider.xpay_connection_status, arabic["Not connected"])

    def test_payment_form_messages_reach_the_shop_in_arabic(self):
        self.assertIn("xpay_payment", self.env["ir.http"]._get_translation_frontend_modules_name())
        messages = code_translations.get_web_translations("xpay_payment", ARABIC)["messages"]
        loaded = {(message["id"], message["string"]) for message in messages}
        expected = {
            (row["src"], row["value"]) for row in self.rows if "odoo-javascript" in row["comments"]
        }
        self.assertTrue(expected)
        self.assertLessEqual(expected, loaded)

    def test_arabic_for_odoos_own_payment_strings_is_odoos_own(self):
        odoo_own = dict(code_translations.get_python_translations("payment", ARABIC))
        messages = code_translations.get_web_translations("payment", ARABIC)["messages"]
        odoo_own.update({message["id"]: message["string"] for message in messages})
        shared = [row for row in self.rows if row["src"] in odoo_own]
        self.assertTrue(shared)
        for row in shared:
            self.assertEqual(row["value"].strip(), odoo_own[row["src"]].strip(), row["src"])
