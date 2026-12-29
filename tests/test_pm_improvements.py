"""产品审计改进（v1.3.1）：测试邮件收件人、批次明细、脱敏。"""
import helpers  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from resume_mail.db import Account, Database, Template
from resume_mail.sender import send_test_mail
from test_sender import FakeSMTP


class PmImprovementsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "data.sqlite3")
        self.account = Account("A", "sender@example.com",
                               "smtp.example.com", 465, True)
        self.db.save_account(self.account)
        self.template = Template("A", subject="{name}您好",
                                 body_text="{name}，正文")

    def tearDown(self):
        self.db.close()
        helpers.cleanup_tmp(self.tmp)

    def test_test_mail_custom_recipient(self):
        fake = FakeSMTP()
        ok, message = send_test_mail(
            self.account, "code", self.template,
            factory=lambda a, s: fake, to_email="boss@example.com",
        )
        self.assertTrue(ok)
        self.assertEqual(fake.sent[0][1], "boss@example.com")
        self.assertIn("boss@example.com", message)

    def test_test_mail_default_recipient_is_self(self):
        fake = FakeSMTP()
        ok, _ = send_test_mail(
            self.account, "code", self.template,
            factory=lambda a, s: fake,
        )
        self.assertTrue(ok)
        self.assertEqual(fake.sent[0][1], "sender@example.com")

    def test_list_batch_attempts(self):
        self.db.insert_recipient("A", "张三", "a@example.com", "", "pending")
        batch_id = self.db.create_batch("A", 1, self.template.subject, self.template, [1])
        attempt_id = self.db.record_attempt(batch_id, 1, "A",
                                            "a@example.com", "<m1@x>")
        self.db.finish_attempt(attempt_id, "failed", "地址不存在")
        attempts = self.db.list_batch_attempts(batch_id)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["email"], "a@example.com")
        self.assertEqual(attempts[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
