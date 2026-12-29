"""模板库与预览=实发一致性（v1.4.1）。"""
import helpers  # noqa: F401
import re
import unittest

from resume_mail.db import Template
from resume_mail.templates import (
    BUILTIN_TEMPLATES, TemplateDesign, build_message, design_to_template,
    html_colors, qt_preview_html, render_design, render_preview,
)


class BuiltinTemplatesTest(unittest.TestCase):
    def test_at_least_five_structurally_distinct(self):
        layouts = [b.design.layout for b in BUILTIN_TEMPLATES]
        self.assertEqual(len(BUILTIN_TEMPLATES), 15)
        self.assertGreaterEqual(len(set(layouts)), 10, layouts)
        keys = [b.key for b in BUILTIN_TEMPLATES]
        self.assertEqual(len(keys), len(set(keys)))
        for builtin in BUILTIN_TEMPLATES:
            self.assertTrue(builtin.subject.strip(), builtin.key)
            self.assertIn("{name}", builtin.body_text, builtin.key)
            self.assertIn("{name}", builtin.body_html, builtin.key)
            self.assertIn("<table", builtin.body_html, builtin.key)

    def test_every_template_has_visual_design(self):
        # 1.4.5：每套必须有明确视觉设计，不许纯白裸文字
        for builtin in BUILTIN_TEMPLATES:
            backgrounds = re.findall(
                r"background:(#[0-9a-fA-F]{6})", builtin.body_html)
            self.assertGreaterEqual(
                len(backgrounds), 4,
                f"{builtin.key} 色块太少: {backgrounds}")
            self.assertGreaterEqual(
                len({c.lower() for c in backgrounds}), 3,
                f"{builtin.key} 配色太单调: {backgrounds}")

    def test_no_gradients_anywhere(self):
        for builtin in BUILTIN_TEMPLATES:
            self.assertNotIn("linear-gradient", builtin.body_html, builtin.key)
            self.assertNotIn("linear-gradient", builtin.accent, builtin.key)

    def test_preview_colors_equal_send_colors(self):
        for builtin in BUILTIN_TEMPLATES:
            tpl = design_to_template("A", builtin.design)
            _subject, body = render_preview(tpl)
            preview = qt_preview_html(body)
            self.assertEqual(html_colors(preview), html_colors(body),
                             builtin.key)
            self.assertNotIn("linear-gradient", preview, builtin.key)
            self.assertIn("张三", preview, builtin.key)

    def test_send_html_equals_preview_source(self):
        for builtin in BUILTIN_TEMPLATES:
            tpl = design_to_template("A", builtin.design)
            msg = build_message("sender@example.com", "张三",
                                "zhangsan@example.com", "", tpl)
            html_part = msg.get_body(("html",)).get_content()
            _subject, preview_body = render_preview(tpl)
            self.assertEqual(
                html_colors(html_part), html_colors(preview_body), builtin.key)
            self.assertIn("张三", html_part)

    def test_original_structure(self):
        original = next(b for b in BUILTIN_TEMPLATES if b.key == "original")
        for marker in ("#0b1a2f", "#c7a85b", "资料来源说明",
                       "预约沟通前，请依次完成 3 项了解",
                       "我已完整阅读本邮件"):
            self.assertIn(marker, original.body_html)
        self.assertIn("[公司名称]", original.body_html)
        self.assertIn("[职位名称]", original.body_html)

    def test_no_imported_original_template(self):
        # 用户具体内容的「导入原版」已移除，只保留占位版原版长函
        names = [b.name for b in BUILTIN_TEMPLATES]
        self.assertNotIn("导入原版", names)
        self.assertIn("原版长函", names)
        self.assertEqual(len(BUILTIN_TEMPLATES), 15)

    def test_design_round_trip(self):
        for builtin in BUILTIN_TEMPLATES:
            restored = TemplateDesign.from_json(builtin.design.to_json())
            self.assertEqual(restored, builtin.design, builtin.key)
            subject, text, body_html = render_design(restored)
            self.assertEqual(subject, builtin.subject)
            self.assertTrue(text.strip())
            self.assertTrue(body_html.strip())


if __name__ == "__main__":
    unittest.main()


class StructureFingerprintTest(unittest.TestCase):
    def test_each_layout_structure_marker(self):
        markers = {
            "original": "资料来源说明", "letter": "祝好",
            "cards": "岗位要点", "steps": "三步",
            "warm": "想和您聊聊", "minimal": "岗位邀约",
            "metrics": "数据亮点", "qa": "Q：",
            "invite": "INVITATION", "checklist": "✓",
            "twocol": "岗位要点", "signature": "电话：",
            "interview_formal": "面试信息",
            "interview_video": "会议链接",
            "interview_reschedule": "新的面试安排",
        }
        seen = {}
        for builtin in BUILTIN_TEMPLATES:
            marker = markers[builtin.design.layout]
            self.assertIn(marker, builtin.body_html, builtin.key)
            fingerprint = (
                builtin.design.layout,
                builtin.body_html.count("<table"),
                builtin.body_html.count("<p"),
            )
            seen.setdefault(fingerprint, []).append(builtin.key)
        # 版式骨架互不相同（layout 维度）
        self.assertGreaterEqual(len(seen), 10)


class InterviewTemplatesTest(unittest.TestCase):
    def test_three_interview_templates(self):
        interviews = [b for b in BUILTIN_TEMPLATES
                      if b.key.startswith("interview_")]
        self.assertEqual(len(interviews), 3)
        layouts = {b.design.layout for b in interviews}
        self.assertEqual(len(layouts), 3)
        for builtin in interviews:
            design = builtin.design
            self.assertTrue(design.info_enabled, builtin.key)
            for placeholder in ("[面试时间]", "[联系人]", "[联系电话]"):
                self.assertIn(placeholder, builtin.body_html, builtin.key)
                self.assertIn(placeholder, builtin.body_text, builtin.key)
            self.assertIn("{name}", builtin.body_html, builtin.key)
            self.assertNotIn("linear-gradient", builtin.body_html)
        formal = next(b for b in interviews if b.key == "interview_formal")
        self.assertIn("[面试地点]", formal.body_html)
        self.assertIn("携带材料", formal.body_html)
        video = next(b for b in interviews if b.key == "interview_video")
        self.assertIn("[会议链接]", video.body_html)
        reschedule = next(b for b in interviews
                          if b.key == "interview_reschedule")
        self.assertIn("新时间", reschedule.body_html)

    def test_interview_fields_editable_round_trip(self):
        builtin = next(b for b in BUILTIN_TEMPLATES
                       if b.key == "interview_formal")
        design = TemplateDesign.from_dict(builtin.design.to_dict())
        design.event_time = "12月22日 10:00"
        design.event_place = "公司会议室 A"
        _subject, text, body_html = render_design(design)
        self.assertIn("12月22日 10:00", body_html)
        self.assertIn("公司会议室 A", text)
