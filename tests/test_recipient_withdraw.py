"""名单撤回/清空/编辑（v1.4.0）：只删待发送，重启不回弹。"""
import helpers  # noqa: F401
import tempfile
import unittest
from pathlib import Path

from resume_mail.db import Database
from resume_mail.importer import RawRow, classify_rows, commit_import


class RecipientWithdrawTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "data.sqlite3"
        self.db = Database(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def _import(self, rows):
        preview = classify_rows(self.db, "A", rows)
        return commit_import(self.db, "A", preview, source="Excel导入:test.xlsx")

    def test_import_withdraw_restart_zero_sent_kept(self):
        self.db.insert_recipient("A", "已发", "sent@example.com", "",
                                 "sent", sent_at="2026-12-20 09:00:00")
        inserted = self._import([
            RawRow(name=f"候选人{i}", email=f"c{i}@example.com", phone="")
            for i in range(39)])
        self.assertEqual(inserted.get("pending"), 39)
        batch = self.db.last_import_batch("A")
        self.assertTrue(batch)
        self.assertEqual(self.db.count_pending_import_batch("A", batch), 39)
        deleted = self.db.delete_pending_recipients("A", import_batch=batch)
        self.assertEqual(deleted, 39)
        self.assertEqual(self.db.stats("A")["pending"], 0)
        self.assertEqual(self.db.stats("A")["sent"], 1)
        self.db.close()
        self.db = Database(self.path)
        self.assertEqual(self.db.stats("A")["pending"], 0, "重启后不应回弹")
        self.assertEqual(self.db.stats("A")["sent"], 1)

    def test_clear_pending_keeps_failed_and_uncertain(self):
        self.db.insert_recipient("A", "待发", "p@example.com", "", "pending")
        self.db.insert_recipient("A", "失败", "f@example.com", "",
                                 "failed_permanent")
        self.db.insert_recipient("A", "不确定", "u@example.com", "",
                                 "uncertain")
        deleted = self.db.delete_pending_recipients("A")
        self.assertEqual(deleted, 1)
        stats = self.db.stats("A")
        self.assertEqual(stats["pending"], 0)
        self.assertEqual(stats["failed_permanent"], 1)
        self.assertEqual(stats["uncertain"], 1)

    def test_delete_selected_only_pending(self):
        keep = self.db.insert_recipient("A", "已发", "s@example.com", "",
                                        "sent")
        drop = self.db.insert_recipient("A", "待发", "d@example.com", "",
                                        "pending")
        deleted = self.db.delete_pending_recipients("A", ids=[keep, drop])
        self.assertEqual(deleted, 1)
        self.assertEqual(self.db.stats("A")["sent"], 1)

    def test_list_search_filter_pagination_and_edit(self):
        for i in range(120):
            self.db.insert_recipient(
                "A", f"候选人{i}", f"c{i}@example.com", f"138{i:08d}",
                "pending" if i < 100 else "sent", source="Excel导入:x.xlsx")
        rows, total = self.db.list_recipients("A", limit=100, offset=0)
        self.assertEqual((len(rows), total), (100, 120))
        rows, total = self.db.list_recipients(
            "A", status="sent", keyword="候选人11", limit=100, offset=0)
        self.assertGreaterEqual(total, 1)
        rid = rows[0]["id"]
        self.db.update_recipient("A", rid, "改名", "new@example.com",
                                 "13900000000")
        rows, _ = self.db.list_recipients("A", keyword="new@example.com")
        self.assertEqual(rows[0]["name"], "改名")
        with self.assertRaises(ValueError):
            self.db.update_recipient("A", rid, "改名", "c0@example.com", "")
        with self.assertRaises(ValueError):
            self.db.update_recipient("A", rid, "改名", "not-an-email", "")

    def test_design_json_persist_and_history(self):
        from resume_mail.db import Template
        self.db.save_template(Template(
            "A", subject="一", body_text="一", body_html="<p>一</p>",
            design_json='{"layout":"cards"}'))
        self.assertEqual(self.db.get_template("A").design_json,
                         '{"layout":"cards"}')
        self.db.save_template(Template(
            "A", subject="二", body_text="二", body_html="<p>二</p>",
            design_json='{"layout":"warm"}'))
        rolled = self.db.rollback_template("A")
        self.assertEqual(rolled.design_json, '{"layout":"cards"}')


if __name__ == "__main__":
    unittest.main()
