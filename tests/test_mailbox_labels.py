"""界面邮箱标签回归：显示 @ 前短名，不显示槽位字母（v1.4.4）。"""
import helpers  # noqa: F401
import re
import unittest
from pathlib import Path

from resume_mail.db import display_name
from resume_mail.help_knowledge import HELP_ENTRIES

ROOT = Path(__file__).resolve().parents[1]
BANNED = ("邮箱 A", "邮箱 B", "邮箱A", "邮箱B", "A、B", "A/B")


class DisplayNameTest(unittest.TestCase):
    def test_local_part_before_at(self):
        self.assertEqual(display_name("123@gmail.com"), "123")
        self.assertEqual(display_name("zhang.wei@company-mail.com"), "zhang.wei")
        self.assertEqual(display_name("  hr@qq.com  "), "hr")

    def test_without_at_returned_as_is(self):
        self.assertEqual(display_name("当前邮箱"), "当前邮箱")
        self.assertEqual(display_name("  plain  "), "plain")
        self.assertEqual(display_name(""), "")
        self.assertEqual(display_name("@gmail.com"), "@gmail.com")


class MailboxLabelTest(unittest.TestCase):
    def test_help_titles_and_answers_have_no_ab_labels(self):
        for entry in HELP_ENTRIES:
            for word in BANNED:
                self.assertNotIn(word, entry.title, entry.key)
                self.assertNotIn(word, entry.answer, entry.key)

    def test_visible_gui_and_sender_strings_have_no_slot_labels(self):
        for relative in ("src/resume_mail/gui.py", "src/resume_mail/sender.py"):
            source = (ROOT / relative).read_text(encoding="utf-8")
            for word in BANNED:
                self.assertNotIn(word, source, relative)
            # 槽位变量只能做内部数据键，不能拼进“邮箱 …”用户文案。
            self.assertIsNone(
                re.search(r"邮箱\s*\{[^}]*\}", source),
                f"{relative} 不应把槽位拼进邮箱文案",
            )
            self.assertIsNone(
                re.search(r"当前邮箱\s*\{[^}]*\}", source),
                f"{relative} 不应把槽位拼进当前邮箱文案",
            )

    def test_import_template_button_name(self):
        for relative in ("src/resume_mail/gui.py",
                         "src/resume_mail/help_knowledge.py"):
            source = (ROOT / relative).read_text(encoding="utf-8")
            self.assertNotIn("导入旧模板", source, relative)
        for entry in HELP_ENTRIES:
            self.assertNotIn("导入旧模板", entry.title, entry.key)
            self.assertNotIn("导入旧模板", entry.answer, entry.key)
        gui_source = (ROOT / "src/resume_mail/gui.py").read_text(
            encoding="utf-8")
        self.assertIn('("导入模板", self._import_old_template)', gui_source)

    def test_top_bar_uses_display_name_not_full_address(self):
        source = (ROOT / "src/resume_mail/gui.py").read_text(encoding="utf-8")
        # 顶栏按钮与当前邮箱状态走 _short_email（@ 前短名），tooltip 完整地址。
        self.assertIn("button.setText(_short_email(account.email, 30)", source)
        self.assertIn("button.setToolTip(account.email", source)
        self.assertIn("_short_email(email, 30)", source)
        # _short_email 本身必须先取 @ 前部分，不能直接截完整地址。
        self.assertIn("name = display_name(email)", source)


if __name__ == "__main__":
    unittest.main()
