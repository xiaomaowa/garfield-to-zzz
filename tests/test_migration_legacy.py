"""旧库升级回归：v1.1.3 schema（无 workspace_id）打开、保存、重开不崩。

覆盖 v1.2.0 实机崩溃：additions 字典 send_batches 键重复导致旧库
send_batches 缺 workspace_id，且 user_version 已写成 3。迁移必须每次
打开逐列检查补齐（幂等自愈），不能用 user_version 门控跳过。
"""
import helpers  # noqa: F401

import sqlite3
import tempfile
import unittest
from pathlib import Path

from resume_mail.db import Account, Database

LEGACY_SCHEMA = """
CREATE TABLE accounts (
    slot TEXT PRIMARY KEY, email TEXT NOT NULL, smtp_host TEXT NOT NULL,
    smtp_port INTEGER NOT NULL, use_ssl INTEGER NOT NULL DEFAULT 1,
    configured_at TEXT NOT NULL
);
CREATE TABLE templates (
    slot TEXT PRIMARY KEY, subject TEXT NOT NULL DEFAULT '',
    body_text TEXT NOT NULL DEFAULT '', body_html TEXT NOT NULL DEFAULT '',
    attachment_path TEXT NOT NULL DEFAULT '',
    attachment_name TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE template_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT NOT NULL,
    subject TEXT NOT NULL, body_text TEXT NOT NULL, body_html TEXT NOT NULL,
    attachment_path TEXT NOT NULL, attachment_name TEXT NOT NULL,
    version INTEGER NOT NULL, saved_at TEXT NOT NULL
);
CREATE TABLE recipients (
    id INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '', email TEXT NOT NULL,
    email_norm TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending', source TEXT NOT NULL DEFAULT '',
    fail_kind TEXT NOT NULL DEFAULT '', fail_reason TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TEXT NOT NULL DEFAULT '', sent_at TEXT NOT NULL DEFAULT '',
    batch_id INTEGER, message_id TEXT NOT NULL DEFAULT '',
    manual_action TEXT NOT NULL DEFAULT '',
    manual_action_at TEXT NOT NULL DEFAULT '',
    manual_prev_status TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    UNIQUE(slot, email_norm)
);
CREATE TABLE send_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT NOT NULL,
    started_at TEXT NOT NULL, finished_at TEXT NOT NULL DEFAULT '',
    planned INTEGER NOT NULL DEFAULT 0, attempted INTEGER NOT NULL DEFAULT 0,
    succeeded INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0,
    template_subject TEXT NOT NULL DEFAULT '',
    template_body_text TEXT NOT NULL DEFAULT '',
    template_body_html TEXT NOT NULL DEFAULT '',
    attachment_path TEXT NOT NULL DEFAULT '',
    attachment_name TEXT NOT NULL DEFAULT '',
    template_version INTEGER NOT NULL DEFAULT 0,
    recipient_ids TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'running'
);
CREATE TABLE send_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER,
    recipient_id INTEGER NOT NULL, slot TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '', message_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'sending', detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL, finished_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE extract_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT NOT NULL,
    zip_name TEXT NOT NULL DEFAULT '', started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '', total INTEGER NOT NULL DEFAULT 0,
    included INTEGER NOT NULL DEFAULT 0, duplicate INTEGER NOT NULL DEFAULT 0,
    review INTEGER NOT NULL DEFAULT 0, excluded INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE do_not_contact (
    email_norm TEXT PRIMARY KEY, added_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

WORKSPACE_TABLES = (
    "accounts", "templates", "template_history", "send_batches",
    "send_attempts", "extract_batches", "recipients",
)


def build_legacy_db(path: Path, user_version: int) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(LEGACY_SCHEMA)
        conn.execute(
            "INSERT INTO accounts VALUES('A','old@163.com','smtp.163.com',465,1,"
            "'2026-12-19 21:00:00')"
        )
        conn.execute(
            "INSERT INTO templates VALUES('A','旧主题','旧正文','','','',3,"
            "'2026-12-19 21:00:00')"
        )
        conn.execute(
            "INSERT INTO template_history(slot,subject,body_text,body_html,"
            "attachment_path,attachment_name,version,saved_at) "
            "VALUES('A','更旧主题','更旧正文','','','',2,'2026-12-18 21:00:00')"
        )
        conn.execute(
            "INSERT INTO recipients(slot,name,email,email_norm,phone,status,"
            "created_at,updated_at) VALUES('A','张三','z@example.com',"
            "'z@example.com','13800000000','sent','2026-12-18 21:00:00',"
            "'2026-12-18 21:05:00')"
        )
        conn.execute(
            "INSERT INTO send_batches(slot,started_at,planned,attempted,"
            "succeeded,template_subject,status) VALUES('A',"
            "'2026-12-18 21:00:00',1,1,1,'旧主题','finished')"
        )
        conn.execute(
            "INSERT INTO send_attempts(batch_id,recipient_id,slot,email,"
            "message_id,status,created_at) VALUES(1,1,'A','z@example.com',"
            "'<legacy@example.com>','sent','2026-12-18 21:01:00')"
        )
        conn.execute(
            "INSERT INTO extract_batches(slot,zip_name,started_at,finished_at,"
            "total,included) VALUES('A','resumes.zip','2026-12-18 20:00:00',"
            "'2026-12-18 20:01:00',1,1)"
        )
        conn.execute(f"PRAGMA user_version={int(user_version)}")
        conn.commit()
    finally:
        conn.close()


class LegacyMigrationTest(unittest.TestCase):
    def assert_home_refresh_paths(self, db: Database) -> None:
        account = db.get_account("A")
        self.assertIsNotNone(account)
        self.assertEqual(account.email, "old@163.com")
        self.assertEqual(db.get_template("A").subject, "旧主题")
        counts = db.stats("A")
        self.assertEqual(counts["total"], 1)
        self.assertEqual(counts["sent"], 1)
        batches = db.list_batches("A")
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]["template_subject"], "旧主题")
        self.assertEqual(batches[0]["workspace_id"], "")
        extract = db.last_extract_batch("A")
        self.assertIsNotNone(extract)
        self.assertEqual(extract["zip_name"], "resumes.zip")
        self.assertEqual(len(db.list_attempts(1)), 1)
        history = db.query(
            "SELECT COUNT(*) AS n FROM template_history "
            "WHERE slot='A' AND workspace_id=''"
        )
        self.assertEqual(history[0]["n"], 1)
        for table in WORKSPACE_TABLES:
            cols = {row[1] for row in db.query(f"PRAGMA table_info({table})")}
            self.assertIn("workspace_id", cols, table)

    def test_legacy_db_open_save_reopen(self):
        # user_version=2：正常旧库；=3：v1.2.0 已损坏状态（缺列但版本已升）。
        for user_version in (2, 3):
            with self.subTest(user_version=user_version):
                tmp = tempfile.TemporaryDirectory()
                db = None
                try:
                    path = Path(tmp.name) / "data.sqlite3"
                    build_legacy_db(path, user_version)
                    db = Database(path)
                    self.assert_home_refresh_paths(db)
                    # 用户在新版保存同一邮箱后关软件、再从快捷方式打开。
                    replaced = db.save_account(
                        Account("A", "old@163.com", "smtp.163.com", 465, True)
                    )
                    self.assertFalse(replaced)
                    self.assert_home_refresh_paths(db)
                    db.close()
                    db = Database(path)
                    self.assert_home_refresh_paths(db)
                finally:
                    if db is not None:
                        db.close()
                    helpers.cleanup_tmp(tmp)


if __name__ == "__main__":
    unittest.main()
