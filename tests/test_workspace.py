"""单邮箱进入、添加、替换工作区隔离（假数据，不发邮件）。"""
import helpers  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from resume_mail.db import Account, Database, Template


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "data.sqlite3")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_single_account_configured(self):
        self.assertFalse(self.db.any_account_configured())
        self.db.save_account(Account("A", "a@163.com", "smtp.163.com", 465, True))
        self.assertTrue(self.db.any_account_configured())
        self.assertEqual(self.db.configured_slots(), ["A"])
        self.assertEqual(self.db.free_slot(), "B")
        self.db.save_account(Account("B", "b@qq.com", "smtp.qq.com", 465, True))
        self.assertIsNone(self.db.free_slot())

    def test_replace_isolates_old_workspace(self):
        self.db.save_account(Account("A", "old@163.com", "smtp.163.com", 465, True))
        self.db.insert_recipient("A", "张三", "z@example.com", "", "sent")
        tpl = self.db.get_template("A")
        self.db.save_template(Template("A", "旧主题", "旧正文"))
        self.db.set_daily_limit("A", 123)
        replaced = self.db.save_account(
            Account("A", "new@qq.com", "smtp.qq.com", 465, True)
        )
        self.assertTrue(replaced)
        self.assertEqual(self.db.stats("A")["total"], 0)
        self.assertNotEqual(self.db.get_template("A").subject, "旧主题")
        self.assertEqual(self.db.get_daily_limit("A"), 300)
        # 旧数据保留在库中（隔离，不显示）
        rows = self.db.query("SELECT COUNT(*) AS n FROM recipients WHERE slot='A'")
        self.assertEqual(rows[0]["n"], 1)
        # 同一邮箱再次保存不换工作区
        self.db.insert_recipient("A", "李四", "l@example.com", "", "pending")
        replaced = self.db.save_account(
            Account("A", "new@qq.com", "smtp.qq.com", 587, False)
        )
        self.assertFalse(replaced)
        self.assertEqual(self.db.stats("A")["pending"], 1)

    def test_replaced_email_can_be_reimported(self):
        self.db.save_account(Account("A", "old@163.com", "smtp.163.com", 465, True))
        self.db.insert_recipient("A", "张三", "z@example.com", "", "sent")
        self.db.save_account(Account("A", "new@qq.com", "smtp.qq.com", 465, True))
        self.assertIsNone(self.db.find_recipient("A", "z@example.com"))
        rid = self.db.insert_recipient("A", "张三", "z@example.com", "", "pending")
        self.assertIsNotNone(rid)


if __name__ == "__main__":
    unittest.main()
