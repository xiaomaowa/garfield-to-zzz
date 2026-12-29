"""v1.1 修订测试：假 SMTP，不发真实邮件，不用真实名单/授权码。"""
from helpers import cleanup_tmp

import email as email_lib
import json
import smtplib
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from resume_mail.db import (
    Account,
    Database,
    DatabaseCorruptError,
    Template,
    now_text,
)
from resume_mail.importer import RawRow, classify_rows, commit_import
from resume_mail.sender import (
    MIN_INTERVAL_SECONDS,
    SendEngine,
    clamp_quantity,
    classify_smtp_error,
    classify_smtp_error_detailed,
)
from test_sender import FakeSMTP


class V11Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = Database(self.dir / "data.sqlite3")
        self.account = Account("A", "sender@example.com", "smtp.example.com", 465, True)
        self.db.save_account(self.account)
        self.template = Template("A", subject="原主题 {name}", body_text="原正文 {name}")

    def tearDown(self):
        try:
            self.db.close()
        except Exception:
            pass
        cleanup_tmp(self.tmp)

    def add_pending(self, n, slot="A"):
        for i in range(n):
            self.db.insert_recipient(
                slot, f"候选人{i}", f"user{i}@example.com", "", "pending"
            )

    def make_engine(self, fake, template=None, account=None, **kwargs):
        kwargs.setdefault("interval_seconds", 0)
        kwargs.setdefault("min_interval_seconds", 0)  # 测试专用
        kwargs.setdefault("retry_wait_seconds", 0)
        kwargs.setdefault("sleep_fn", lambda s: time.sleep(min(s, 0.05)))
        return SendEngine(
            self.db, account or self.account, "fake-code",
            template or self.template,
            factory=lambda a, s: fake, **kwargs,
        )

    # ---------- 1. 数据库健壮性 ----------
    def test_wal_and_schema_version(self):
        self.assertEqual(self.db.query_one("PRAGMA journal_mode")[0], "wal")
        self.assertEqual(self.db.query_one("PRAGMA user_version")[0], 3)

    def test_auto_backup_rotation_keeps_seven(self):
        self.add_pending(1)
        for i in range(10):
            self.db.auto_backup(f"test-{i}")
        backups = list((self.dir / "Backup").glob("data-backup-*.sqlite3"))
        self.assertEqual(len(backups), 7)

    def test_auto_backup_before_import_send_and_restore(self):
        preview = classify_rows(
            self.db, "A", [RawRow(name="张三", email="zhangsan@example.com")]
        )
        commit_import(self.db, "A", preview)
        self.assertTrue(list((self.dir / "Backup").glob("*before-import*")))
        fake = FakeSMTP()
        self.make_engine(fake).run(1)
        self.assertTrue(list((self.dir / "Backup").glob("*before-send-batch*")))
        backup = self.dir / "manual.sqlite3"
        self.db.backup_to(backup)
        self.db.restore_from(backup)
        self.assertTrue(list((self.dir / "Backup").glob("*before-restore*")))

    def test_corrupt_db_isolated_not_replaced_by_empty(self):
        self.db.close()
        path = self.dir / "data.sqlite3"
        for suffix in ("-wal", "-shm"):
            side = Path(str(path) + suffix)
            if side.exists():
                side.unlink()
        path.write_bytes(b"this is not a sqlite database at all" * 20)
        with self.assertRaises(DatabaseCorruptError) as ctx:
            Database(path)
        self.assertIn("隔离", str(ctx.exception))
        self.assertIn("Backup", str(ctx.exception))
        isolated = list(self.dir.glob("data.corrupt-*.sqlite3"))
        self.assertEqual(len(isolated), 1)
        self.assertFalse(path.exists(), "绝不自动建空库冒充")

    def test_old_v1_database_migrates(self):
        self.db.close()
        path = self.dir / "old.sqlite3"
        conn = sqlite3.connect(str(path))
        conn.executescript(
            """
            CREATE TABLE accounts (slot TEXT PRIMARY KEY, email TEXT NOT NULL,
              smtp_host TEXT NOT NULL, smtp_port INTEGER NOT NULL,
              use_ssl INTEGER NOT NULL DEFAULT 1, configured_at TEXT NOT NULL);
            CREATE TABLE templates (slot TEXT PRIMARY KEY, subject TEXT NOT NULL DEFAULT '',
              body_text TEXT NOT NULL DEFAULT '', body_html TEXT NOT NULL DEFAULT '',
              attachment_path TEXT NOT NULL DEFAULT '',
              attachment_name TEXT NOT NULL DEFAULT '',
              version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL DEFAULT '');
            CREATE TABLE recipients (id INTEGER PRIMARY KEY AUTOINCREMENT,
              slot TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', email TEXT NOT NULL,
              email_norm TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'pending', source TEXT NOT NULL DEFAULT '',
              fail_kind TEXT NOT NULL DEFAULT '', fail_reason TEXT NOT NULL DEFAULT '',
              attempts INTEGER NOT NULL DEFAULT 0,
              last_attempt_at TEXT NOT NULL DEFAULT '',
              sent_at TEXT NOT NULL DEFAULT '', batch_id INTEGER,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              UNIQUE(slot, email_norm));
            CREATE TABLE send_batches (id INTEGER PRIMARY KEY AUTOINCREMENT,
              slot TEXT NOT NULL, started_at TEXT NOT NULL,
              finished_at TEXT NOT NULL DEFAULT '', planned INTEGER NOT NULL DEFAULT 0,
              attempted INTEGER NOT NULL DEFAULT 0,
              succeeded INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0,
              template_subject TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'running');
            INSERT INTO recipients(slot,name,email,email_norm,status,created_at,updated_at)
              VALUES('A','张三','zhangsan@example.com','zhangsan@example.com',
                     'pending','2026-12-19 10:00:00','2026-12-19 10:00:00');
            """
        )
        conn.commit()
        conn.close()
        self.db = Database(path)
        self.assertEqual(self.db.stats("A")["pending"], 1, "旧数据应保留")
        self.assertEqual(self.db.query_one("PRAGMA user_version")[0], 3)
        row = self.db.find_recipient("A", "zhangsan@example.com")
        self.assertEqual(row["message_id"], "")

    # ---------- 3. 批次快照与串行 ----------
    def test_batch_snapshot_unaffected_by_template_change(self):
        self.add_pending(2)
        fake = FakeSMTP()
        holder = {}

        def on_progress(info):
            if info.get("current") == 1:
                # 发送中改数据库模板 + 改引擎传入的原模板对象
                self.db.save_template(
                    Template("A", subject="新主题", body_text="新正文")
                )
                holder["template"].subject = "被改掉的主题"

        template = Template("A", subject="快照主题 {name}", body_text="快照正文")
        holder["template"] = template
        summary = self.make_engine(fake, template=template, on_progress=on_progress).run(2)
        self.assertEqual(summary.succeeded, 2)
        from email import policy
        for _sender, _email, message in fake.sent:
            parsed = email_lib.message_from_string(message, policy=policy.default)
            self.assertIn("快照主题", str(parsed["Subject"]))
        batch = self.db.get_batch(summary.batch_id)
        self.assertEqual(batch["template_subject"], "快照主题 {name}")
        self.assertEqual(batch["template_body_text"], "快照正文")
        self.assertEqual(len(json.loads(batch["recipient_ids"])), 2)

    def test_global_single_send_task(self):
        self.add_pending(2)
        fake = FakeSMTP()
        holder = {}

        def on_progress(info):
            if info.get("current") == 1:
                holder["engine"].pause()

        engine = self.make_engine(fake, on_progress=on_progress)
        holder["engine"] = engine
        thread = threading.Thread(target=lambda: engine.run(2), daemon=True)
        thread.start()
        time.sleep(0.4)
        # A 正在发送（暂停中）时 B 不能并行
        account_b = Account("B", "b@example.com", "smtp.example.com", 465, True)
        self.db.insert_recipient("B", "李四", "lisi@example.com", "", "pending")
        summary_b = self.make_engine(
            FakeSMTP(), template=Template("B", subject="B", body_text="B"),
            account=account_b,
        ).run(1)
        self.assertEqual(summary_b.status, "error")
        self.assertIn("不能并行", summary_b.error)
        engine.resume()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())

    def test_attachment_missing_blocks_before_start(self):
        self.add_pending(1)
        template = Template(
            "A", subject="主题", body_text="正文",
            attachment_path=str(self.dir / "不存在.pdf"), attachment_name="不存在.pdf",
        )
        fake = FakeSMTP()
        summary = self.make_engine(fake, template=template).run(1)
        self.assertEqual(summary.status, "error")
        self.assertIn("附件不存在", summary.error)
        self.assertEqual(len(fake.sent), 0)
        self.assertEqual(self.db.stats("A")["pending"], 1)

    def test_attachment_deleted_mid_batch_stops(self):
        self.add_pending(2)
        attachment = self.dir / "附件.txt"
        attachment.write_text("内容", encoding="utf-8")
        template = Template(
            "A", subject="主题", body_text="正文",
            attachment_path=str(attachment), attachment_name="附件.txt",
        )
        fake = FakeSMTP()

        def on_progress(info):
            if info.get("current") == 1:
                attachment.unlink()

        summary = self.make_engine(fake, template=template, on_progress=on_progress).run(2)
        self.assertEqual(summary.status, "error")
        self.assertIn("附件不存在", summary.error)
        self.assertEqual(summary.succeeded, 1)
        self.assertEqual(self.db.stats("A")["pending"], 1)

    # ---------- 4. 失败分类 ----------
    def test_classification_table(self):
        cases = [
            (smtplib.SMTPAuthenticationError(535, b"auth failed"), "send", "auth", True),
            (smtplib.SMTPRecipientsRefused({"a@b.com": (550, b"User not found")}),
             "send", "permanent", True),
            (smtplib.SMTPRecipientsRefused({"a@b.com": (450, b"mailbox busy")}),
             "send", "transient", True),
            (smtplib.SMTPResponseException(451, b"rate limit exceeded"),
             "send", "rate_limit", True),
            (smtplib.SMTPResponseException(421, b"too many connections, frequency limit"),
             "send", "rate_limit", True),
            (smtplib.SMTPRecipientsRefused({"a@b.com": (450, b"too many requests")}),
             "send", "rate_limit", True),
            (smtplib.SMTPResponseException(451, b"MI:DMC anti-spam"),
             "send", "rate_limit", True),
            (smtplib.SMTPResponseException(451, b"local error"),
             "send", "transient", True),
            (smtplib.SMTPServerDisconnected("gone"), "send", "uncertain", False),
            (TimeoutError("timed out"), "send", "uncertain", False),
            (OSError("connection reset"), "send", "uncertain", False),
            (OSError("connection refused"), "connect", "transient", True),
            (smtplib.SMTPServerDisconnected("gone"), "connect", "transient", True),
        ]
        for exc, phase, expected, not_accepted in cases:
            with self.subTest(exc=repr(exc), phase=phase):
                kind, _reason, accepted_flag = classify_smtp_error_detailed(exc, phase)
                self.assertEqual(kind, expected)
                self.assertEqual(accepted_flag, not_accepted)
        self.assertEqual(
            classify_smtp_error(
                smtplib.SMTPResponseException(450, b"frequency limit")
            )[0],
            "rate_limit",
        )

    def test_rate_limit_pauses_batch_and_restores_pending(self):
        self.add_pending(3)
        fake = FakeSMTP({
            "user0@example.com": [
                smtplib.SMTPResponseException(451, b"rate limit exceeded")
            ]
        })
        summary = self.make_engine(fake).run(3)
        self.assertEqual(summary.status, "rate_limited")
        self.assertIn("限流", summary.error)
        self.assertEqual(fake.calls, 1, "限流后不应继续尝试下一封")
        stats = self.db.stats("A")
        self.assertEqual(stats["pending"], 3, "当前封明确未被接受，应放回待发送")
        self.assertEqual(stats["sent"], 0)

    def test_uncertain_no_retry_and_stops_batch(self):
        self.add_pending(2)
        fake = FakeSMTP({"user0@example.com": [OSError("connection reset")]})
        summary = self.make_engine(fake).run(2)
        self.assertEqual(summary.status, "uncertain_stopped")
        self.assertEqual(summary.uncertain, 1)
        self.assertEqual(fake.calls, 1, "不确定不重试、不继续下一封")
        stats = self.db.stats("A")
        self.assertEqual(stats["uncertain"], 1)
        self.assertEqual(stats["pending"], 1)

    # ---------- 5. 每日上限与间隔下限 ----------
    def test_daily_limit_config_and_clamp(self):
        self.assertEqual(self.db.get_daily_limit("A"), 300)
        self.db.set_daily_limit("A", 500)
        self.assertEqual(self.db.get_daily_limit("A"), 500)
        with self.assertRaises(ValueError):
            self.db.set_daily_limit("A", 501)
        self.assertEqual(self.db.get_daily_limit("A"), 500, "超上限不接受")
        self.assertEqual(clamp_quantity(100, 80, remaining_today=30), 30)
        self.assertEqual(clamp_quantity(100, 80, remaining_today=0), 0)

    def test_daily_limit_constrains_engine(self):
        self.db.set_daily_limit("A", 2)
        # 今日已发 1 封 -> 只剩 1 封额度
        self.db.insert_recipient(
            "A", "已发", "sent@example.com", "", "sent", sent_at=now_text()
        )
        self.add_pending(3)
        fake = FakeSMTP()
        summary = self.make_engine(fake).run(10)
        self.assertEqual(summary.planned, 1)
        self.assertEqual(summary.succeeded, 1)
        # 额度用完后再跑：明确提示，不发送
        summary2 = self.make_engine(fake).run(10)
        self.assertEqual(summary2.status, "error")
        self.assertIn("额度已用完", summary2.error)
        self.assertEqual(len(fake.sent), 1)

    def test_interval_floor(self):
        self.assertEqual(MIN_INTERVAL_SECONDS, 15)
        with self.assertRaises(ValueError):
            SendEngine(
                self.db, self.account, "code", self.template,
                interval_seconds=5, factory=lambda a, s: FakeSMTP(),
            )
        engine = SendEngine(
            self.db, self.account, "code", self.template,
            interval_seconds=15, factory=lambda a, s: FakeSMTP(),
        )
        self.assertEqual(engine.interval_seconds, 15)

    # ---------- 6. 三级去重 ----------
    def test_three_level_dedupe_warnings(self):
        self.db.insert_recipient(
            "A", "张三", "zhangsan@example.com", "13800000000", "sent",
            sent_at=now_text(),
        )
        preview = classify_rows(self.db, "A", [
            # 同手机号不同邮箱 -> 警告；同姓名不同邮箱 -> 提示
            RawRow(name="张三", email="zhangsan2@example.com", phone="13800000000"),
            # 同姓名不同邮箱 -> 提示（手机号不同）
            RawRow(name="张三", email="zhangsan3@example.com", phone="13900000000"),
            # 全新 -> 无警告
            RawRow(name="李四", email="lisi@example.com", phone="13700000000"),
            # 同邮箱 -> 硬阻止
            RawRow(name="张三", email="zhangsan@example.com", phone="13800000000"),
        ])
        self.assertEqual(preview.counts.get("pending"), 3)
        self.assertEqual(preview.counts.get("duplicate"), 1)
        self.assertEqual(preview.phone_warnings, 1)
        self.assertEqual(preview.name_warnings, 2)
        text = preview.summary_text()
        self.assertIn("同手机号", text)
        self.assertIn("同姓名", text)
        # 警告不阻止导入
        inserted = commit_import(self.db, "A", preview)
        self.assertEqual(inserted.get("pending"), 3)

    # ---------- 7. 不确定人工处理留痕 ----------
    def test_resolve_uncertain_leaves_trace(self):
        rid = self.db.insert_recipient("A", "张三", "zhangsan@example.com", "", "uncertain")
        changed = self.db.resolve_uncertain("A", "pending")
        self.assertEqual(changed, 1)
        row = self.db.find_recipient("A", "zhangsan@example.com")
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["manual_prev_status"], "uncertain")
        self.assertEqual(row["manual_action"], "confirm_not_sent_return_pending")
        self.assertTrue(row["manual_action_at"])
        # 标记已发送同样留痕
        self.db.set_recipient_status(rid, "uncertain")
        self.db.resolve_uncertain("A", "sent")
        row = self.db.find_recipient("A", "zhangsan@example.com")
        self.assertEqual(row["status"], "sent")
        self.assertEqual(row["manual_action"], "confirm_sent_mark_sent")
        self.assertTrue(row["sent_at"])

    # ---------- 8. Message-ID ----------
    def test_message_id_stored_and_in_header(self):
        self.add_pending(1)
        fake = FakeSMTP()
        summary = self.make_engine(fake).run(1)
        self.assertEqual(summary.succeeded, 1)
        row = self.db.find_recipient("A", "user0@example.com")
        self.assertTrue(row["message_id"].startswith("<"))
        parsed = email_lib.message_from_string(fake.sent[0][2])
        self.assertEqual(str(parsed["Message-ID"]), row["message_id"])
        attempts = self.db.list_attempts(int(row["id"]))
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["message_id"], row["message_id"])
        self.assertEqual(attempts[0]["status"], "sent")

    # ---------- 9. 暂停语义 ----------
    def test_pause_requested_then_paused_events(self):
        self.add_pending(2)
        events = []
        holder = {}

        def on_progress(info):
            if info.get("event"):
                events.append(info["event"])
            if info.get("current") == 1 and not info.get("event"):
                holder["engine"].pause()

        engine = self.make_engine(FakeSMTP(), on_progress=on_progress)
        holder["engine"] = engine
        thread = threading.Thread(target=lambda: engine.run(2), daemon=True)
        thread.start()
        time.sleep(0.5)
        self.assertIn("pause_requested", events)
        self.assertIn("paused", events)
        self.assertLess(events.index("pause_requested"), events.index("paused"))
        self.assertTrue(engine.paused)
        engine.resume()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertIn("resumed", events)
        self.assertEqual(self.db.stats("A")["sent"], 2)


if __name__ == "__main__":
    unittest.main()
