import unittest

from plugin.mostro.guidance_i18n import LANGUAGES, MESSAGES, translate


class TranslationTests(unittest.TestCase):
    def test_complete(self):
        for key, values in MESSAGES.items():
            self.assertEqual(len(values), len(LANGUAGES), key)
            self.assertTrue(all(values), key)

    def test_locale(self):
        self.assertEqual(
            translate("completed", "it_IT"),
            "Scambio completato",
        )

    def test_fallback(self):
        self.assertEqual(
            translate("completed", "xx"),
            translate("completed", "en"),
        )

    def test_literal_ui_keys(self):
        import ast
        from pathlib import Path

        folder = Path(__file__).resolve().parents[1] / "plugin" / "mostro"
        for name in ("desk.py", "qt.py", "trades.py"):
            tree = ast.parse((folder / name).read_text())
            for call in ast.walk(tree):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in ("tr", "tr_order")
                    and call.args
                    and isinstance(call.args[0], ast.Constant)
                ):
                    self.assertIn(call.args[0].value, MESSAGES, (name, call.lineno))
