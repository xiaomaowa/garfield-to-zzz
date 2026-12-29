"""帮助知识库 + 闲聊层（v1.4.4）。"""
import helpers  # noqa: F401
import unittest
from datetime import datetime

from resume_mail.help_knowledge import (
    HELP_CATEGORIES, HELP_ENTRIES, answer_question, entries_for_category,
    recommendations_for, search_entries,
)

NOW = datetime(2026, 12, 20, 7, 30)  # 星期日


class HelpKnowledgeTest(unittest.TestCase):
    def test_entry_count_at_least_300(self):
        self.assertGreaterEqual(len(HELP_ENTRIES), 300)

    def test_covers_main_buttons(self):
        keys = {e.key for e in HELP_ENTRIES}
        for key in ("setup_account", "auth_code", "add_account",
                    "replace_account", "template_library",
                    "interview_template", "visual_edit", "insert_variable",
                    "template_attachment", "test_mail", "extract_zip",
                    "import_excel", "withdraw_import", "clear_pending",
                    "batch_send", "pause_stop", "uncertain", "records",
                    "backup_restore", "daily_limit"):
            self.assertIn(key, keys)
        self.assertGreaterEqual(len(HELP_ENTRIES), 50)

    def test_software_questions_match(self):
        cases = {
            "模板库怎么用": "template_library",
            "导错名单怎么撤回": "withdraw_import",
            "授权码在哪生成": "auth_code",
            "状态不确定怎么办": "uncertain",
            "约面试模板在哪": "interview_template",
            "怎么导入Excel名单": "import_excel",
            "替换邮箱会丢数据吗": "replace_account",
        }
        for question, key in cases.items():
            reply = answer_question(question, page="template", now=NOW)
            self.assertEqual(reply.matched_key, key, question)
            self.assertTrue(reply.text.strip())

    def test_unknown_gives_suggestions(self):
        reply = answer_question("量子纠缠是什么", page="home", now=NOW)
        self.assertIsNone(reply.matched_key)
        self.assertEqual(len(reply.suggestions), 3)
        self.assertIn("没太理解", reply.text)

    def test_recommendations_by_page(self):
        self.assertIn("模板库怎么用", recommendations_for("template"))
        self.assertIn("撤回本次导入", recommendations_for("batch"))

    def test_chitchat(self):
        self.assertIn("早上好", answer_question("你好", now=NOW).text)
        self.assertIn("帮助助手", answer_question("你是谁", now=NOW).text)
        self.assertIn("模板库", answer_question("你能干什么", now=NOW).text)
        joke = answer_question("讲个笑话", now=NOW).text
        self.assertTrue(len(joke) > 10)
        self.assertIn("休息", answer_question("好累想休息", now=NOW).text)
        self.assertIn("不客气", answer_question("谢谢", now=NOW).text)
        self.assertIn("再见", answer_question("再见", now=NOW).text)

    def test_date_and_arithmetic(self):
        date_reply = answer_question("今天星期几", now=NOW).text
        self.assertIn("2026 年 12 月 20 日", date_reply)
        self.assertIn("星期日", date_reply)
        calc = answer_question("15*39预计耗时", now=NOW).text
        self.assertIn("585", calc)
        self.assertIn("9 分钟", calc)
        duration = answer_question("39封间隔15秒要多久", now=NOW).text
        self.assertIn("585 秒", duration)

    def test_weather_honest_offline(self):
        reply = answer_question("今天天气怎么样", now=NOW).text
        self.assertIn("查不了", reply)
        self.assertIn("实时天气我查不了", reply)


    def test_no_manual_or_offline_wording(self):
        banned = ("手册", "使用说明", "小册子", "离线", "不联网")
        for entry in HELP_ENTRIES:
            for word in banned:
                self.assertNotIn(word, entry.answer, entry.key)
        for question in ("量子纠缠是什么", "你是谁", "今天天气怎么样",
                         "你吃了吗", "新手教程在哪", "隐私会泄露吗"):
            reply = answer_question(question, page="home", now=NOW).text
            for word in banned:
                self.assertNotIn(word, reply, question)

    def test_no_mailbox_ab_labels(self):
        banned = ("邮箱 A", "邮箱 B", "邮箱A", "邮箱B", "A、B", "A/B")
        for entry in HELP_ENTRIES:
            for word in banned:
                self.assertNotIn(word, entry.title, entry.key)
                self.assertNotIn(word, entry.answer, entry.key)
        reply = answer_question("两个邮箱怎么切换", page="home", now=NOW)
        self.assertIn("邮箱名", reply.text)
        self.assertIn("@ 前面", reply.text)
        for word in banned:
            self.assertNotIn(word, reply.text)

    def test_chitchat_eaten(self):
        reply = answer_question("你吃了吗", now=NOW).text
        self.assertIn("不用吃饭", reply)
        self.assertNotIn("问题库", reply)

if __name__ == "__main__":
    unittest.main()


class HelpBrowseTest(unittest.TestCase):
    def test_categories_cover_menus(self):
        keys = [key for key, _label in HELP_CATEGORIES]
        for key in ("setup", "home", "template", "extract", "batch",
                    "records", "settings"):
            self.assertIn(key, keys)
            self.assertTrue(entries_for_category(key), key)

    def test_search_entries(self):
        self.assertEqual(search_entries("撤回")[0].key, "withdraw_import")
        self.assertTrue(search_entries("授权码", "setup"))
        self.assertTrue(search_entries("面试", "template"))
        self.assertEqual(search_entries("不存在的词xyz"), ())
