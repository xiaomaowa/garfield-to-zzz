"""核心逻辑测试：隔离、导入分类/旧格式迁移、跨账号去重、模板、勿扰、备份。"""
from helpers import cleanup_tmp

import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from resume_mail.db import Account, Database, Template
from resume_mail.importer import RawRow, classify_rows, commit_import, parse_excel
from resume_mail.secrets_store import MemorySecretStore
from resume_mail.smtp_presets import detect_smtp
from resume_mail.templates import render


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = Database(self.dir / "data.sqlite3")

    def tearDown(self):
        self.db.close()
        cleanup_tmp(self.tmp)

    def test_smtp_presets(self):
        self.assertEqual(detect_smtp("a@163.com").host, "smtp.163.com")
        self.assertEqual(detect_smtp("a@qq.com").port, 465)
        self.assertFalse(detect_smtp("a@outlook.com").use_ssl)
        self.assertIsNone(detect_smtp("a@unknown-company.example"))
        self.assertIsNone(detect_smtp("not-an-email"))

    def test_memory_secret_store(self):
        store = MemorySecretStore()
        store.set("A", "A@Example.com", "code-a")
        self.assertEqual(store.get("A", "a@example.com"), "code-a")
        self.assertIsNone(store.get("B", "a@example.com"))
        store.delete("A", "a@example.com")
        self.assertIsNone(store.get("A", "a@example.com"))

    def test_account_and_template_isolation(self):
        self.db.save_account(Account("A", "a@example.com", "smtp.163.com", 465, True))
        self.db.save_account(Account("B", "b@example.com", "smtp.qq.com", 465, True))
        self.assertTrue(self.db.both_accounts_configured())
        self.db.save_template(Template("A", subject="A主题 {name}", body_text="A正文"))
        self.db.save_template(Template("B", subject="B主题 {name}", body_text="B正文"))
        self.assertEqual(self.db.get_template("A").subject, "A主题 {name}")
        self.assertEqual(self.db.get_template("B").subject, "B主题 {name}")
        self.db.insert_recipient("A", "张三", "zhangsan@example.com", "", "pending")
        self.assertEqual(self.db.stats("A")["pending"], 1)
        self.assertEqual(self.db.stats("B")["total"], 0)

    def test_template_render_and_rollback(self):
        self.assertEqual(
            render("{name} {email} {phone} {unknown}", "张三", "a@b.com", "138"),
            "张三 a@b.com 138 {unknown}",
        )
        self.db.save_template(Template("A", subject="第一版", body_text="一"))
        self.db.save_template(Template("A", subject="第二版", body_text="二"))
        self.assertEqual(self.db.get_template("A").subject, "第二版")
        rolled = self.db.rollback_template("A")
        self.assertEqual(rolled.subject, "第一版")

    def _make_excel(self, rows, header=("姓名", "邮箱", "手机号")):
        path = self.dir / "list.xlsx"
        wb = Workbook()
        sheet = wb.active
        sheet.title = "收件人"
        sheet.append(list(header))
        for row in rows:
            sheet.append(list(row))
        wb.save(path)
        return path

    def test_import_classification(self):
        path = self._make_excel([
            ("张三", "zhangsan@example.com", "13800000000"),
            ("张三", "zhangsan@example.com", ""),          # 文件内重复
            ("李四", "not-an-email", ""),                    # 无效
            ("", "noname@example.com", ""),                  # 无效：无姓名
            ("王五", "wangwu@example.com", ""),
        ])
        preview = classify_rows(self.db, "A", parse_excel(path))
        self.assertEqual(
            preview.counts, {"pending": 2, "duplicate": 1, "invalid": 2}
        )
        inserted = commit_import(self.db, "A", preview)
        self.assertEqual(inserted["pending"], 2)
        self.assertEqual(self.db.stats("A")["pending"], 2)
        # 再次导入同一文件：全部已存在，不新增待发送
        preview2 = classify_rows(self.db, "A", parse_excel(path))
        self.assertEqual(preview2.counts.get("pending", 0), 0)

    def test_legacy_recipients_migration(self):
        header = ("姓名", "邮箱", "手机号", "是否已发送", "发送日期",
                  "发送结果", "失败原因", "最后尝试时间", "是否重复数据", "重复首次出现行")
        path = self._make_excel([
            ("已发", "sent@example.com", "", "是", "2026-12-18 16:08:46",
             "SMTP服务器已接受", "", "", "", ""),
            ("旧标记已发", "sent2@example.com", "", "是", "", "", "", "", "", ""),
            ("地址不存在", "gone@example.com", "", "", "",
             "失败，可重新运行补发", "{'gone@example.com': (550, b'User not found')}",
             "", "", ""),
            ("临时失败", "temp@example.com", "", "", "",
             "失败，可重新运行补发", "连接超时", "", "", ""),
            ("重复行", "dup@example.com", "", "", "", "", "", "", "是", "2"),
            ("新人", "new@example.com", "", "", "", "", "", "", "", ""),
        ], header=header)
        preview = classify_rows(self.db, "A", parse_excel(path))
        self.assertEqual(preview.counts, {
            "sent": 2, "failed_permanent": 1, "failed_transient": 1,
            "duplicate": 1, "pending": 1,
        })
        commit_import(self.db, "A", preview)
        stats = self.db.stats("A")
        self.assertEqual(stats["sent"], 2)
        self.assertEqual(stats["pending"], 1)
        row = self.db.find_recipient("A", "sent@example.com")
        self.assertEqual(row["sent_at"], "2026-12-18 16:08:46")

    def test_cross_account_dedupe(self):
        self.db.insert_recipient("A", "张三", "zhangsan@example.com", "", "sent",
                                 sent_at="2026-12-18 10:00:00")
        preview = classify_rows(
            self.db, "B", [RawRow(name="张三", email="ZhangSan@example.com")]
        )
        self.assertEqual(preview.counts, {"conflict": 1})
        commit_import(self.db, "B", preview)
        self.assertEqual(self.db.stats("B")["pending"], 0)
        self.assertEqual(self.db.stats("B")["conflict"], 1)
        # A 的待发送同样阻止 B 导入
        self.db.insert_recipient("A", "李四", "lisi@example.com", "", "pending")
        preview2 = classify_rows(
            self.db, "B", [RawRow(name="李四", email="lisi@example.com")]
        )
        self.assertEqual(preview2.counts, {"conflict": 1})

    def test_do_not_contact(self):
        self.db.insert_recipient("A", "张三", "zhangsan@example.com", "", "pending")
        added = self.db.add_do_not_contact(["zhangsan@example.com", "bad"])
        self.assertEqual(added, 1)
        self.assertEqual(self.db.stats("A")["blocked"], 1)
        self.assertEqual(self.db.stats("A")["pending"], 0)
        preview = classify_rows(
            self.db, "B", [RawRow(name="张三", email="zhangsan@example.com")]
        )
        self.assertEqual(preview.counts, {"blocked": 1})

    def test_reimport_overwrite_and_delete_any_status(self):
        self.db.insert_recipient(
            "A", "张三", "zhangsan@example.com", "111", "sent",
            sent_at="2026-12-18 10:00:00")
        rows = [RawRow(name="张三新", email="zhangsan@example.com",
                       phone="222")]
        # 默认跳过重复：原记录不变
        preview = classify_rows(self.db, "A", rows)
        self.assertEqual(preview.existing_count, 1)
        self.assertEqual(preview.counts, {"duplicate": 1})
        # 选覆盖：按新文件更新并重置为待发送
        preview = classify_rows(self.db, "A", rows, overwrite_existing=True)
        self.assertEqual(preview.overwrite_count, 1)
        inserted = commit_import(self.db, "A", preview)
        self.assertEqual(inserted.get("overwritten"), 1)
        row = self.db.find_recipient("A", "zhangsan@example.com")
        self.assertEqual(
            (row["name"], row["phone"], row["status"], row["sent_at"]),
            ("张三新", "222", "pending", ""))
        self.assertEqual(self.db.stats("A")["total"], 1)
        # 删除选中可删任意状态（含已发送）
        self.db.set_recipient_status(int(row["id"]), "sent")
        deleted = self.db.delete_recipients("A", [int(row["id"])])
        self.assertEqual(deleted, 1)
        self.assertEqual(self.db.stats("A")["total"], 0)

    def test_backup_and_restore(self):
        self.db.insert_recipient("A", "张三", "zhangsan@example.com", "", "pending")
        backup = self.dir / "backup.sqlite3"
        self.db.backup_to(backup)
        self.db.delete_recipients_by_status("A", ("pending",))
        self.assertEqual(self.db.stats("A")["total"], 0)
        self.db.restore_from(backup)
        self.assertEqual(self.db.stats("A")["pending"], 1)
        with self.assertRaises(ValueError):
            bad = self.dir / "bad.sqlite3"
            bad.write_text("not a database", encoding="utf-8")
            self.db.restore_from(bad)


if __name__ == "__main__":
    unittest.main()
