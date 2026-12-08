import unittest
from pyrogram import enums, types
from button_theme import style_for, inline_button, markup_rows, native_content

class ButtonThemeTests(unittest.TestCase):
    def test_semantics(self):
        self.assertEqual(style_for("m_stop"), "danger")
        self.assertEqual(style_for("pick:a:1"), "success")
        self.assertEqual(style_for("m_queue"), "primary")
    def test_enum_and_callback(self):
        button = inline_button("Stop", callback_data="m_stop")
        self.assertEqual(button.callback_data, "m_stop")
        self.assertEqual(button.style, enums.ButtonStyle.DANGER)
        rows = markup_rows(types.InlineKeyboardMarkup([[button]]))
        self.assertEqual(rows[0][0]["style"], "danger")
        self.assertEqual(rows[0][0]["callback_data"], "m_stop")
    def test_native_blocks_when_supported(self):
        if not hasattr(types, "InputRichBlockButtons") or not hasattr(types, "RichMessageButton"):
            self.skipTest("Installed library layer lacks native rich buttons")
        result = native_content("Test", ["Track"], [[{"text":"Play","callback_data":"pick:a:1","style":"success"}]])
        self.assertEqual(len(result.blocks), 4)
        self.assertEqual(result.blocks[-1].buttons[0].callback_data, "pick:a:1")
