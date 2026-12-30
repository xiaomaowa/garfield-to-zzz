"""简历提取适配测试：TXT-only ZIP 走无 OCR 路径；图片 ZIP 缺依赖时中文报错。"""
from helpers import cleanup_tmp

import importlib.util
import threading
import tempfile
import unittest
import zipfile
from pathlib import Path

from resume_mail.db import Database
from resume_mail.extractor import (
    DependencyError,
    export_records_excel,
    extract_zip,
    transfer_to_recipients,
)

RESUME_TXT = """个人简历
张三
邮箱：zhangsan@example.com
手机：13800138000
教育背景：本科
工作经历：三年开发经验
"""

RESUME_TXT_2 = """个人简历
李四
邮箱：lisi@example.com
教育背景：专科
工作经历：两年运营经验
"""


class ExtractorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = Database(self.dir / "data.sqlite3")

    def tearDown(self):
        self.db.close()
        cleanup_tmp(self.tmp)

    def make_zip(self, files: dict[str, str]) -> Path:
        path = self.dir / "resumes.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for name, content in files.items():
                archive.writestr(name, content)
        return path

    def test_txt_only_extraction_and_transfer(self):
        zip_path = self.make_zip({
            "张三.txt": RESUME_TXT,
            "李四.txt": RESUME_TXT_2,
            "张三副本.txt": RESUME_TXT,  # 内容完全重复
            "说明.txt": "这是一份普通说明文件，没有联系方式。",
        })
        result = extract_zip(zip_path, self.dir / "work")
        counts = result.counts
        self.assertEqual(counts["total"], 4)
        self.assertEqual(counts["included"], 2)
        self.assertEqual(counts["duplicate"], 1)
        names = {r.name for r in result.included}
        self.assertEqual(names, {"张三", "李四"})

        inserted = transfer_to_recipients(self.db, "A", result.records)
        self.assertEqual(inserted.get("pending"), 2)
        # 转入 B：与 A 历史冲突，不进入待发送
        inserted_b = transfer_to_recipients(self.db, "B", result.records)
        self.assertEqual(inserted_b.get("pending", 0), 0)
        self.assertEqual(inserted_b.get("conflict"), 2)

        excel = export_records_excel(result.records, self.dir / "out.xlsx")
        self.assertTrue(excel.exists())

    @unittest.skipIf(
        importlib.util.find_spec("rapidocr") is not None,
        "已安装 rapidocr，跳过缺依赖提示测试",
    )
    def test_image_zip_missing_dependency_message(self):
        zip_path = self.make_zip({"resume.jpg": "not a real image"})
        with self.assertRaises(DependencyError) as ctx:
            extract_zip(zip_path, self.dir / "work")
        self.assertIn("rapidocr", str(ctx.exception))

    def test_cancel_shows_partial_results(self):
        zip_path = self.make_zip({
            "张三.txt": RESUME_TXT,
            "李四.txt": RESUME_TXT_2,
            "王五.txt": RESUME_TXT.replace("张三", "王五").replace(
                "zhangsan@example.com", "wangwu@example.com"),
        })
        cancel = threading.Event()

        def progress(current, total, message):
            if current >= 1:  # 第一份识别完后请求中断
                cancel.set()

        result = extract_zip(
            zip_path, self.dir / "work", progress=progress,
            cancel_event=cancel)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.total_files, 3)
        self.assertGreaterEqual(len(result.records), 1)
        self.assertLess(len(result.records), 3)

    def test_invalid_zip(self):
        with self.assertRaises(ValueError):
            extract_zip(self.dir / "nope.zip", self.dir / "work")


if __name__ == "__main__":
    unittest.main()
