"""任意变量：Excel 自定义列 -> {列名} 渲染（v1.4.4）。"""
import helpers  # noqa: F401
import sqlite3
import tempfile
import unittest
from pathlib import Path

from resume_mail.db import Database, Template
from resume_mail.importer import classify_rows, commit_import, parse_excel
from resume_mail.templates import build_message, extract_variables, render, unknown_variables


class CustomVariableTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = Database(self.dir / "data.sqlite3")

    def tearDown(self):
        self.db.close()
        helpers.cleanup_tmp(self.tmp)

    def _make_excel(self):
        from openpyxl import Workbook
        wb = Workbook()
        sheet = wb.active
        sheet.append(["姓名", "邮箱", "手机号", "职位", "城市", "面试时间"])
        sheet.append(["李四", "lisi@example.com", "13900000000",
                      "数据分析师", "深圳", "周五 10:00"])
        sheet.append(["王五", "wangwu@example.com", "",
                      "运营专员", "广州", "周六 14:00"])
        path = self.dir / "名单.xlsx"
        wb.save(path)
        return path

    def test_import_keeps_custom_columns_and_renders(self):
        preview = classify_rows(self.db, "A", parse_excel(self._make_excel()))
        self.assertIn("自定义变量列", preview.summary_text())
        self.assertIn("职位", preview.summary_text())
        inserted = commit_import(self.db, "A", preview)
        self.assertEqual(inserted.get("pending"), 2)
        self.assertEqual(
            self.db.known_variable_columns("A"),
            ["姓名", "邮箱", "手机号", "职位", "城市", "面试时间"])
        row = self.db.pending_recipients("A", 10)[0]
        extra = Database.recipient_extra(row)
        self.assertEqual(extra["职位"], "数据分析师")
        text = render("{name}您好，{职位}岗位在{城市}，面试{面试时间}",
                      row["name"], row["email"], row["phone"], extra)
        self.assertEqual(text, "李四您好，数据分析师岗位在深圳，面试周五 10:00")
        # 中文列名变量与基础变量兼容
        self.assertEqual(render("{姓名}/{邮箱}", extra=extra),
                         "李四/lisi@example.com")

    def test_build_message_uses_extra(self):
        tpl = Template(slot="A", subject="{name}，{职位}面试邀请",
                       body_text="地点：{城市}", body_html="<p>{城市}</p>")
        msg = build_message("hr@example.com", "李四", "lisi@example.com", "",
                            tpl, extra={"职位": "数据分析师", "城市": "深圳"})
        self.assertEqual(str(msg["Subject"]), "李四，数据分析师面试邀请")
        self.assertIn("地点：深圳", msg.get_body(("plain",)).get_content())

    def test_unknown_variables_detected_and_kept(self):
        texts = ["{name} {职位} {不存在的列}"]
        self.assertEqual(extract_variables(*texts), ["name", "职位", "不存在的列"])
        self.assertEqual(
            unknown_variables(texts, ["职位", "城市"]), ["不存在的列"])
        self.assertEqual(render("{不存在的列}", name="张三"), "{不存在的列}")
        # CSS 花括号不误判为变量
        self.assertEqual(extract_variables("body { margin: 0; }"), [])

    def test_old_database_without_extra_json_migrates(self):
        path = self.dir / "old.sqlite3"
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE recipients (id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " slot TEXT NOT NULL, workspace_id TEXT NOT NULL DEFAULT '',"
            " name TEXT NOT NULL DEFAULT '', email TEXT NOT NULL,"
            " email_norm TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '',"
            " status TEXT NOT NULL DEFAULT 'pending',"
            " source TEXT NOT NULL DEFAULT '', fail_kind TEXT NOT NULL DEFAULT '',"
            " fail_reason TEXT NOT NULL DEFAULT '',"
            " attempts INTEGER NOT NULL DEFAULT 0,"
            " last_attempt_at TEXT NOT NULL DEFAULT '',"
            " sent_at TEXT NOT NULL DEFAULT '', batch_id INTEGER,"
            " message_id TEXT NOT NULL DEFAULT '',"
            " manual_action TEXT NOT NULL DEFAULT '',"
            " manual_action_at TEXT NOT NULL DEFAULT '',"
            " manual_prev_status TEXT NOT NULL DEFAULT '',"
            " import_batch TEXT NOT NULL DEFAULT '',"
            " created_at TEXT NOT NULL, updated_at TEXT NOT NULL,"
            " UNIQUE(slot, workspace_id, email_norm))")
        conn.execute(
            "INSERT INTO recipients(slot,name,email,email_norm,status,"
            "created_at,updated_at) VALUES('A','旧人','old@example.com',"
            "'old@example.com','pending','2026-01-01','2026-01-01')")
        conn.commit(); conn.close()
        db = Database(path)
        try:
            cols = {r[1] for r in db.query("PRAGMA table_info(recipients)")}
            self.assertIn("extra_json", cols)
            row = db.pending_recipients("A", 10)[0]
            self.assertEqual(Database.recipient_extra(row), {})
            self.assertEqual(db.known_variable_columns("A"), [])
            # 旧名单仍可正常发送渲染基础变量
            self.assertEqual(render("{name}您好", row["name"]), "旧人您好")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()


class MyTemplatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "data.sqlite3")

    def tearDown(self):
        self.db.close()
        helpers.cleanup_tmp(self.tmp)

    def test_save_list_apply_data_rename_delete(self):
        from resume_mail.templates import TemplateDesign
        design = TemplateDesign(subject="{name}，{职位}邀请", greeting="{name}您好：")
        tpl = Template(slot="A", subject=design.subject, body_text="正文",
                       body_html="<p>正文</p>", design_json=design.to_json(),
                       attachment_path="/tmp/a.pdf", attachment_name="a.pdf")
        tid = self.db.save_my_template("面试邀请-我的", tpl)
        rows = self.db.list_my_templates()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "面试邀请-我的")
        got = self.db.get_my_template(tid)
        self.assertEqual(TemplateDesign.from_json(got["design_json"]).subject,
                         "{name}，{职位}邀请")
        self.assertEqual(got["attachment_name"], "a.pdf")
        self.db.rename_my_template(tid, "改名后")
        self.assertEqual(self.db.get_my_template(tid)["name"], "改名后")
        self.db.delete_my_template(tid)
        self.assertEqual(self.db.list_my_templates(), [])
