"""发送引擎测试：假 SMTP，覆盖状态机/暂停恢复/不确定/失败分类/数量上限。"""
from helpers import cleanup_tmp

import smtplib
import tempfile
import threading
import time
import unittest
from pathlib import Path

from resume_mail.db import Account, Database, Template
from resume_mail.sender import (
    SendEngine,
    clamp_quantity,
    classify_smtp_error,
    estimate_seconds,
    test_connection,
)


class FakeSMTP:
    """outcomes: email -> list，每项为 'ok' / 异常实例 / refused dict。"""

    def __init__(self, outcomes=None):
        self.outcomes = outcomes or {}
        self.sent = []
        self.calls = 0

    def noop(self):
        return 250, b"OK"

    def sendmail(self, sender, recipients, message):
        self.calls += 1
        email = recipients[0]
        queue = self.outcomes.get(email)
        outcome = queue.pop(0) if queue else "ok"
        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, dict):
            return outcome
        self.sent.append((sender, email, message))
        return {}

    def quit(self):
        pass

    def close(self):
        pass


class SenderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = Database(self.dir / "data.sqlite3")
        self.account = Account("A", "sender@example.com", "smtp.example.com", 465, True)
        self.db.save_account(self.account)
        self.template = Template("A", subject="{name}您好", body_text="{name}，正文")

    def tearDown(self):
        self.db.close()
        cleanup_tmp(self.tmp)

    def add_pending(self, n):
        for i in range(n):
            self.db.insert_recipient(
                "A", f"候选人{i}", f"user{i}@example.com", "", "pending"
            )

    def make_engine(self, fake, **kwargs):
        kwargs.setdefault("interval_seconds", 0)
        kwargs.setdefault("min_interval_seconds", 0)  # 测试专用，正式界面/引擎下限 15 秒
        kwargs.setdefault("retry_wait_seconds", 0)
        kwargs.setdefault("sleep_fn", lambda s: time.sleep(min(s, 0.05)))
        return SendEngine(
            self.db, self.account, "fake-code", self.template,
            factory=lambda account, secret: fake, **kwargs,
        )

    def test_quantity_clamp_and_estimate(self):
        self.assertEqual(clamp_quantity(100, 30), 30)
        self.assertEqual(clamp_quantity(10, 30), 10)
        self.assertEqual(clamp_quantity(-5, 30), 0)
        self.assertEqual(estimate_seconds(1, 15), 0)
        self.assertEqual(estimate_seconds(5, 15), 60)

    def test_failure_classification(self):
        cases = [
            (smtplib.SMTPAuthenticationError(535, b"auth failed"), "auth"),
            (smtplib.SMTPRecipientsRefused({"a@b.com": (550, b"User not found")}),
             "permanent"),
            (smtplib.SMTPRecipientsRefused({"a@b.com": (450, b"try later")}),
             "transient"),
            (smtplib.SMTPResponseException(554, b"rejected"), "permanent"),
            (smtplib.SMTPResponseException(451, b"busy"), "transient"),
            (smtplib.SMTPResponseException(552, b"mailbox full"), "transient"),
            # 发送阶段响应丢失：无法证明未被接受 -> uncertain，不重试
            (smtplib.SMTPServerDisconnected("gone"), "uncertain"),
            (OSError("network down"), "uncertain"),
            (smtplib.SMTPResponseException(451, b"rate limit exceeded"), "rate_limit"),
            (smtplib.SMTPRecipientsRefused({"a@b.com": (450, b"too many requests")}),
             "rate_limit"),
        ]
        for exc, expected in cases:
            with self.subTest(exc=type(exc).__name__):
                self.assertEqual(classify_smtp_error(exc)[0], expected)

    def test_test_connection_fake(self):
        ok, _ = test_connection(
            self.account, "code", factory=lambda a, s: FakeSMTP()
        )
        self.assertTrue(ok)

        def bad_factory(account, secret):
            raise smtplib.SMTPAuthenticationError(535, b"bad")

        ok, message = test_connection(self.account, "code", factory=bad_factory)
        self.assertFalse(ok)
        self.assertIn("授权码", message)

    def test_send_success_and_no_resend(self):
        self.add_pending(3)
        fake = FakeSMTP()
        summary = self.make_engine(fake).run(10)  # 数量超过待发送，自动封顶
        self.assertEqual((summary.planned, summary.succeeded, summary.failed), (3, 3, 0))
        self.assertEqual(self.db.stats("A")["sent"], 3)
        import email as email_lib
        parsed = email_lib.message_from_string(fake.sent[0][2])
        body = parsed.get_payload(decode=True).decode("utf-8")
        self.assertIn("候选人0", body)
        # 再跑一次：已成功的绝不重复发
        summary2 = self.make_engine(fake).run(10)
        self.assertEqual(summary2.planned, 0)
        self.assertEqual(len(fake.sent), 3)
        batches = self.db.list_batches("A")
        self.assertEqual(batches[0]["status"], "finished")

    def test_permanent_failure_no_retry(self):
        self.add_pending(1)
        fake = FakeSMTP({
            "user0@example.com": [
                smtplib.SMTPRecipientsRefused(
                    {"user0@example.com": (550, b"User not found")}
                )
            ]
        })
        summary = self.make_engine(fake).run(1)
        self.assertEqual(summary.failed, 1)
        self.assertEqual(fake.calls, 1)
        self.assertEqual(self.db.stats("A")["failed_permanent"], 1)

    def test_transient_retry_then_success(self):
        # 明确未被接受的临时拒绝（450）才重试
        self.add_pending(1)
        fake = FakeSMTP({
            "user0@example.com": [
                smtplib.SMTPRecipientsRefused(
                    {"user0@example.com": (450, b"mailbox busy")}
                ),
                "ok",
            ]
        })
        summary = self.make_engine(fake).run(1)
        self.assertEqual(summary.succeeded, 1)
        self.assertEqual(self.db.stats("A")["sent"], 1)

    def test_transient_exhausted(self):
        self.add_pending(1)
        busy = lambda: smtplib.SMTPRecipientsRefused(
            {"user0@example.com": (450, b"mailbox busy")}
        )
        fake = FakeSMTP({
            "user0@example.com": [busy(), busy(), busy()]
        })
        summary = self.make_engine(fake, max_transient_retries=2).run(1)
        self.assertEqual(summary.failed, 1)
        self.assertEqual(self.db.stats("A")["failed_transient"], 1)
        # 人工放回待发送后可补发
        self.db.bulk_set_status("A", "failed_transient", "pending")
        self.assertEqual(self.db.stats("A")["pending"], 1)

    def test_auth_error_aborts_and_restores_pending(self):
        self.add_pending(2)
        fake = FakeSMTP({
            "user0@example.com": [
                smtplib.SMTPAuthenticationError(535, b"auth failed")
            ]
        })
        summary = self.make_engine(fake).run(2)
        self.assertEqual(summary.status, "error")
        self.assertEqual(self.db.stats("A")["pending"], 2)
        self.assertEqual(self.db.stats("A")["sent"], 0)

    def test_pause_and_resume(self):
        self.add_pending(3)
        fake = FakeSMTP()
        engine_holder = {}

        def on_progress(info):
            if info["current"] == 1:
                engine_holder["engine"].pause()

        engine = self.make_engine(fake, on_progress=on_progress)
        engine_holder["engine"] = engine
        thread = threading.Thread(target=lambda: engine.run(3), daemon=True)
        thread.start()
        time.sleep(0.4)
        self.assertEqual(self.db.stats("A")["sent"], 1)  # 暂停中，不再推进
        engine.resume()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.db.stats("A")["sent"], 3)

    def test_stop(self):
        self.add_pending(3)
        fake = FakeSMTP()
        engine_holder = {}

        def on_progress(info):
            if info["current"] == 1:
                engine_holder["engine"].pause()

        engine = self.make_engine(fake, on_progress=on_progress)
        engine_holder["engine"] = engine
        result = {}
        thread = threading.Thread(
            target=lambda: result.update(summary=engine.run(3)), daemon=True
        )
        thread.start()
        time.sleep(0.3)
        engine.stop()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result["summary"].status, "stopped")
        self.assertEqual(self.db.stats("A")["sent"], 1)
        self.assertEqual(self.db.stats("A")["pending"], 2)

    def test_sending_becomes_uncertain_on_restart(self):
        rid = self.db.insert_recipient("A", "张三", "zhangsan@example.com", "", "pending")
        self.db.set_recipient_status(rid, "sending")
        self.db.close()
        self.db = Database(self.dir / "data.sqlite3")
        self.assertEqual(self.db.recovered_uncertain, 1)
        self.assertEqual(self.db.stats("A")["uncertain"], 1)
        # 不自动重发：引擎只发 pending
        fake = FakeSMTP()
        summary = self.make_engine(fake).run(10)
        self.assertEqual(summary.planned, 0)
        self.assertEqual(len(fake.sent), 0)


if __name__ == "__main__":
    unittest.main()
