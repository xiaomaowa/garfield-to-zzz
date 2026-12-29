"""模板变量渲染、结构化可视化模板与邮件组装。

设计原则（1.4.1）：
- 员工只编辑结构化字段与富文本正文，HTML 由本模块按版式生成；
- 全部使用邮件安全纯色，不使用 linear-gradient；
- 软件预览与实际发送共用同一份生成 HTML，预览转换只修 Qt 排版
  （去掉 unitless line-height、固定宽度改 100%），绝不改颜色。
"""
from __future__ import annotations

import html
import json
import mimetypes
import re
import sys
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from .db import Template

# 变量名：{} 里填 Excel 列名即可，如 {职位}；不含空格与标点，避免误伤 CSS。
_VAR = re.compile(r"\{([^{} \t<>;:'\"=]{1,30})\}")
BASE_VARIABLES = ("name", "email", "phone")
_TAG = re.compile(r"<[^>]+>")
_COLOR = re.compile(r"#[0-9a-fA-F]{3,8}\b")


def extract_variables(*texts: str) -> list[str]:
    """按出现顺序提取模板中的变量名（去重）。"""
    seen: list[str] = []
    for text in texts:
        for match in _VAR.finditer(text or ""):
            var = match.group(1).strip()
            if var and var not in seen:
                seen.append(var)
    return seen


def unknown_variables(texts, known) -> list[str]:
    """模板里出现、但名单列中不存在的变量（基础变量恒已知）。"""
    known_set = set(BASE_VARIABLES) | {str(k).strip() for k in known}
    return [v for v in extract_variables(*texts) if v not in known_set]


def render(text: str, name: str = "", email: str = "", phone: str = "",
           extra: dict | None = None) -> str:
    """替换 {变量}：基础变量 name/email/phone + 收件人自定义列。

    未知变量原样保留，方便预览与校验时发现，避免静默发空。
    """
    values = {"name": name or "", "email": email or "", "phone": phone or ""}
    if extra:
        for key, value in extra.items():
            values.setdefault(str(key).strip(), "" if value is None else str(value))
    return _VAR.sub(
        lambda m: values.get(m.group(1).strip(), m.group(0)), text or "")


def render_preview(tpl: Template) -> tuple[str, str]:
    subject = render(tpl.subject, name="张三", email="zhangsan@example.com",
                     phone="13800000000")
    body = tpl.body_html or tpl.body_text
    return subject, render(body, name="张三", email="zhangsan@example.com",
                           phone="13800000000")


def new_message_id(sender_email: str) -> str:
    domain = sender_email.rsplit("@", 1)[-1].strip() if "@" in sender_email else ""
    return make_msgid(domain=domain or "resume-mail.local")


def build_message(sender_email, to_name, to_email, to_phone, tpl,
                  message_id="", extra=None):
    msg = EmailMessage()
    msg["From"] = sender_email
    msg["To"] = to_email
    msg["Message-ID"] = message_id or new_message_id(sender_email)
    msg["Date"] = formatdate(localtime=True)
    msg["Subject"] = render(tpl.subject, to_name, to_email, to_phone, extra)
    msg.set_content(render(tpl.body_text, to_name, to_email, to_phone, extra)
                    or "（无正文）")
    if tpl.body_html.strip():
        msg.add_alternative(
            render(tpl.body_html, to_name, to_email, to_phone, extra), subtype="html")
    if tpl.attachment_path:
        path = Path(tpl.attachment_path)
        if not (path.exists() and path.is_file()):
            raise FileNotFoundError(
                f"模板附件不存在：{tpl.attachment_name or path.name}（{path}）。"
                "请在「邮件模板」页重新选择附件后再发送。")
        ctype, _ = mimetypes.guess_type(path.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(path.read_bytes(), maintype=maintype,
                           subtype=subtype,
                           filename=tpl.attachment_name or path.name)
    return msg


def qt_preview_html(body: str) -> str:
    """Qt 预览排版修正：只去 line-height、固定宽改 100%，不改任何颜色。"""
    preview = re.sub(r"line-height\s*:[^;\"']+;?", "", body or "", flags=re.I)
    preview = re.sub(r'width="(?:600|640)"', 'width="100%"', preview)
    preview = re.sub(r"max-width\s*:\s*(?:600|640)px", "max-width:100%",
                     preview, flags=re.I)
    return preview


def html_colors(body: str) -> set[str]:
    return {c.lower() for c in _COLOR.findall(body or "")}


def html_from_text(text: str) -> str:
    escaped = html.escape(text or "")
    paragraphs = [p.replace("\n", "<br>") for p in escaped.split("\n\n")]
    return "".join(f"<p>{p}</p>" for p in paragraphs if p.strip())


def text_from_html(body: str) -> str:
    text = re.sub(r"(?i)<br\s*/?>", "\n", body or "")
    text = re.sub(r"(?i)</(p|div|tr|h[1-6]|li|table)>", "\n", text)
    text = _TAG.sub("", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    out, blank = [], False
    for line in lines:
        if line:
            out.append(line); blank = False
        elif out and not blank:
            out.append(""); blank = True
    return "\n".join(out).strip()


# ---------------- 结构化模板设计 ----------------

@dataclass
class TemplateDesign:
    layout: str = "letter"
    name: str = ""  # 当前模板名称（左上角显示，1.4.5）
    subject: str = "{name}您好"
    eyebrow: str = ""
    header_title: str = ""
    header_subtitle: str = ""
    greeting: str = "{name}您好："
    notice_enabled: bool = False
    notice_title: str = ""
    notice_body: str = ""
    body_html: str = "<p>正文</p>"
    button_enabled: bool = False
    button_text: str = "回复邮件"
    button_url: str = "[链接地址]"
    footer: str = ""
    # 面试邀请结构化信息（1.4.1）：员工在可视化表单里逐项填写，
    # 不必去正文里找占位符。旧 design_json 无这些字段时取默认值。
    info_enabled: bool = False
    info_title: str = "面试信息"
    event_time: str = ""
    event_place: str = ""
    event_contact: str = ""
    event_phone: str = ""
    meeting_link: str = ""
    event_materials: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: dict | None) -> "TemplateDesign":
        data = data or {}
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, raw: str) -> "TemplateDesign | None":
        if not (raw or "").strip():
            return None
        try:
            return cls.from_dict(json.loads(raw))
        except (ValueError, TypeError):
            return None


def _esc(text: str) -> str:
    # 字段是纯文本：转义 HTML，但保留 {name} 等变量与 [占位] 原样
    return html.escape(text or "").replace("\n", "<br>")


def _button_html(design: TemplateDesign, bg: str, fg: str = "#ffffff") -> str:
    if not design.button_enabled or not design.button_text.strip():
        return ""
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'style="margin:22px 0 6px;border-collapse:separate;"><tr>'
        f'<td align="center" bgcolor="{bg}" style="background:{bg};'
        'border-radius:8px;padding:13px 34px;">'
        f'<a href="{html.escape(design.button_url or "#", quote=True)}" '
        f'style="font-size:15px;font-weight:700;color:{fg};'
        f'text-decoration:none;">{_esc(design.button_text)}</a>'
        '</td></tr></table>'
    )


def _notice_html(design: TemplateDesign, border: str, bg: str,
                 title_color: str, body_color: str) -> str:
    if not design.notice_enabled or not (
            design.notice_title.strip() or design.notice_body.strip()):
        return ""
    title = (f'<p style="margin:0 0 8px;font-size:15px;font-weight:700;'
             f'color:{title_color};">{_esc(design.notice_title)}</p>'
             if design.notice_title.strip() else "")
    return (
        '<table role="presentation" width="100%" cellpadding="0" '
        f'cellspacing="0" style="margin:0 0 22px;border:2px solid {border};'
        'border-collapse:separate;"><tr>'
        f'<td style="padding:18px 20px;background:{bg};">{title}'
        f'<p style="margin:0;font-size:14px;color:{body_color};">'
        f'{_esc(design.notice_body)}</p></td></tr></table>'
    )


_FONT = "'Microsoft YaHei','PingFang SC',Arial,sans-serif"


def _outer(bg: str, inner: str, width: int = 640) -> str:
    return (
        f'<table role="presentation" width="100%" cellpadding="0" '
        f'cellspacing="0" style="width:100%;background:{bg};padding:28px 12px;'
        f'font-family:{_FONT};">'
        f'<tr><td align="center">{inner}</td></tr></table>'
    )


def _render_original(d: TemplateDesign) -> str:
    header = ""
    if d.header_title.strip() or d.eyebrow.strip():
        header = (
            '<tr><td style="height:4px;background:#c7a85b;font-size:0;">'
            '&nbsp;</td></tr>'
            '<tr><td style="padding:28px 36px;background:#0b1a2f;">'
            + (f'<p style="margin:0 0 6px;font-size:12px;letter-spacing:3px;'
               f'color:#d6bd7a;">{_esc(d.eyebrow)}</p>' if d.eyebrow.strip() else "")
            + f'<h1 style="margin:0;font-size:20px;font-weight:600;'
              f'color:#ffffff;letter-spacing:1px;">{_esc(d.header_title)}</h1>'
            + (f'<p style="margin:7px 0 0;font-size:13px;color:#aeb9c7;">'
               f'{_esc(d.header_subtitle)}</p>' if d.header_subtitle.strip() else "")
            + '</td></tr>'
        )
    footer = (
        '<tr><td style="padding:20px 36px;background:#f7f8fa;'
        'border-top:1px solid #e0e5eb;">'
        f'<p style="margin:0;font-size:13px;color:#405269;">{_esc(d.footer)}</p>'
        '</td></tr>'
        '<tr><td style="height:3px;background:#c7a85b;font-size:0;">&nbsp;</td></tr>'
    ) if d.footer.strip() else ""
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #dfe4ea;border-collapse:separate;">'
        + header
        + '<tr><td style="padding:34px 36px 30px;font-size:14px;color:#405269;">'
        + (f'<p style="margin:0 0 22px;font-size:15px;color:#0b1a2f;">'
           f'<strong>{_esc(d.greeting)}</strong></p>' if d.greeting.strip() else "")
        + _notice_html(d, "#c7a85b", "#fffaf0", "#0b1a2f", "#405269")
        + d.body_html
        + _button_html(d, "#0b1a2f", "#d6bd7a")
        + '</td></tr>' + footer + '</table>'
    )
    return _outer("#f2f4f7", inner)



def _signature_card(footer: str, accent: str, bg: str, name_color: str) -> str:
    """签名卡片：页脚多行文字 -> 左竖线色块 + 分行排版。"""
    if not footer.strip():
        return ""
    lines = [ln.strip() for ln in footer.strip().splitlines() if ln.strip()]
    first, rest = lines[0], lines[1:]
    rest_html = "".join(
        f'<p style="margin:2px 0 0;font-size:13px;color:#6e7686;">{_esc(ln)}</p>'
        for ln in rest)
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="margin:28px 0 0;border-collapse:separate;"><tr>'
        f'<td width="4" style="background:{accent};font-size:0;">&nbsp;</td>'
        f'<td style="padding:14px 18px;background:{bg};">'
        f'<p style="margin:0;font-size:15px;font-weight:700;color:{name_color};">'
        f'{_esc(first)}</p>{rest_html}</td></tr></table>'
    )


def _render_letter(d: TemplateDesign) -> str:
    """简洁信件：细色线 + 公司小字 + 大字称呼 + 信息条 + 签名卡片。"""
    accent = "#3348c5"
    header = (
        '<tr><td style="padding:34px 48px 0;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="border-collapse:separate;"><tr>'
        f'<td style="font-size:12px;font-weight:700;letter-spacing:3px;'
        f'color:{accent};">{_esc(d.eyebrow)}</td>'
        '<td align="right" style="font-size:11px;letter-spacing:2px;'
        'color:#a3aab8;">INVITATION</td></tr></table>'
        '<table role="presentation" width="100%" cellpadding="0" '
        'cellspacing="0" style="margin:14px 0 0;border-collapse:collapse;">'
        f'<tr><td height="3" style="height:3px;line-height:3px;'
        f'background:{accent};font-size:1px;">&nbsp;</td></tr></table>'
        + (f'<p style="margin:22px 0 0;font-size:24px;font-weight:700;'
           f'color:#1c2333;">{_esc(d.header_title)}</p>'
           if d.header_title.strip() else "")
        + (f'<p style="margin:8px 0 0;font-size:13px;color:#8a919f;">'
           f'{_esc(d.header_subtitle)}</p>' if d.header_subtitle.strip() else "")
        + '</td></tr>'
    )
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #e2e5eb;border-collapse:separate;">'
        + header
        + '<tr><td style="padding:24px 48px 38px;font-size:15px;color:#333a49;">'
        + (f'<p style="margin:0 0 20px;font-size:20px;font-weight:700;'
           f'color:#1c2333;">{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + _notice_html(d, "#c9d2f2", "#f2f4fc", "#24358f", "#333a49")
        + d.body_html
        + _button_html(d, accent)
        + _signature_card(d.footer, accent, "#f6f7fb", "#1c2333")
        + '</td></tr>'
        + f'<tr><td style="height:4px;background:{accent};font-size:0;">'
          '&nbsp;</td></tr></table>'
    )
    return _outer("#eceef2", inner)



def _render_cards(d: TemplateDesign) -> str:
    """卡片分段：靛蓝头图带 + 白卡正文 + 要点框 + 按钮。"""
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #dfe3ee;border-collapse:separate;">'
        '<tr><td style="padding:30px 36px;background:#24358f;">'
        + (f'<p style="margin:0 0 8px;font-size:12px;font-weight:700;'
           f'letter-spacing:2px;color:#aebcf5;">{_esc(d.eyebrow)}</p>'
           if d.eyebrow.strip() else "")
        + f'<p style="margin:0;font-size:26px;font-weight:700;color:#ffffff;">'
          f'{_esc(d.header_title)}</p>'
        + (f'<p style="margin:10px 0 0;font-size:14px;color:#c9d2f2;">'
           f'{_esc(d.header_subtitle)}</p>' if d.header_subtitle.strip() else "")
        + '</td></tr>'
        '<tr><td style="height:5px;background:#7dd3c8;font-size:0;">&nbsp;</td></tr>'
        '<tr><td style="padding:26px 36px 34px;font-size:15px;color:#333a49;">'
        + (f'<p style="margin:0 0 16px;font-size:16px;font-weight:700;'
           f'color:#1c2333;">{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + _notice_html(d, "#3348c5", "#f2f4fc", "#24358f", "#333a49")
        + d.body_html
        + _button_html(d, "#3348c5")
        + (f'<p style="margin:26px 0 0;padding-top:16px;'
           f'border-top:1px solid #e2e5eb;font-size:12px;color:#8a919f;">'
           f'{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>'
    )
    return _outer("#e6e9f2", inner)


def _render_steps(d: TemplateDesign) -> str:
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #dfe4ea;border-collapse:separate;">'
        '<tr><td style="padding:26px 36px;background:#173a3a;">'
        + (f'<p style="margin:0 0 6px;font-size:12px;letter-spacing:2px;'
           f'color:#9fd8cb;">{_esc(d.eyebrow)}</p>' if d.eyebrow.strip() else "")
        + f'<p style="margin:0;font-size:20px;font-weight:700;color:#ffffff;">'
          f'{_esc(d.header_title)}</p>'
        + (f'<p style="margin:7px 0 0;font-size:13px;color:#c4d8d2;">'
           f'{_esc(d.header_subtitle)}</p>' if d.header_subtitle.strip() else "")
        + '<p style="margin:16px 0 0;font-size:13px;font-weight:700;'
          'color:#7dd3c8;">1&nbsp;&nbsp;—&nbsp;&nbsp;2&nbsp;&nbsp;—'
          '&nbsp;&nbsp;3</p>'
        + '</td></tr>'
        '<tr><td style="padding:28px 36px 32px;font-size:15px;color:#33475b;">'
        + (f'<p style="margin:0 0 16px;color:#173a3a;">{_esc(d.greeting)}</p>'
           if d.greeting.strip() else "")
        + _notice_html(d, "#9fd8cb", "#f2f8f6", "#173a3a", "#33475b")
        + d.body_html
        + _button_html(d, "#17705f")
        + (f'<p style="margin:24px 0 0;font-size:12px;color:#7a8796;">'
           f'{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>'
    )
    return _outer("#eef3f1", inner)


def _render_warm(d: TemplateDesign) -> str:
    inner = (
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:600px;background:#fffdf8;'
        'border:1px solid #f0e2cf;border-radius:20px;border-collapse:separate;">'
        '<tr><td align="center" style="padding:38px 40px 4px;">'
        + (f'<p style="margin:0 0 10px;font-size:12px;letter-spacing:3px;'
           f'color:#c08a4e;">{_esc(d.eyebrow)}</p>' if d.eyebrow.strip() else "")
        + f'<p style="margin:0;font-size:26px;font-weight:700;color:#4a3520;">'
          f'{_esc(d.header_title)}</p>'
        + (f'<p style="margin:10px 0 0;font-size:14px;color:#97795a;">'
           f'{_esc(d.header_subtitle)}</p>' if d.header_subtitle.strip() else "")
        + '</td></tr>'
        '<tr><td style="padding:24px 44px 36px;font-size:15px;color:#5b4a38;">'
        + (f'<p style="margin:0 0 16px;font-size:16px;color:#4a3520;">'
           f'{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + _notice_html(d, "#ecc9a3", "#fdf3e3", "#7a4d21", "#5b4a38")
        + d.body_html
        + _button_html(d, "#c26d3d")
        + (f'<p style="margin:26px 0 0;text-align:center;font-size:13px;'
           f'color:#97795a;">{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>'
    )
    return _outer("#f7efe3", inner)


_RENDERERS = {
    "original": _render_original,
    "letter": _render_letter,
    "cards": _render_cards,
    "steps": _render_steps,
    "warm": _render_warm,
}


def render_design(design: TemplateDesign) -> tuple[str, str, str]:
    """返回 (主题, 纯文本, HTML)。预览与发送共用这份 HTML。"""
    renderer = _RENDERERS.get(design.layout, _render_letter)
    body_html = renderer(design)
    parts = []
    if design.header_title.strip():
        parts.append(design.header_title.strip())
    if design.greeting.strip():
        parts.append(design.greeting.strip())
    if design.notice_enabled and (design.notice_title.strip()
                                  or design.notice_body.strip()):
        parts.append("\n".join(x for x in (design.notice_title.strip(),
                                           design.notice_body.strip()) if x))
    if design.info_enabled:
        info_lines = [design.info_title.strip() or "面试信息"]
        for label, value in (
            ("面试时间", design.event_time),
            ("面试地点/方式", design.event_place),
            ("联系人", design.event_contact),
            ("联系电话", design.event_phone),
            ("会议链接", design.meeting_link),
            ("携带材料/准备事项", design.event_materials),
        ):
            if value.strip():
                info_lines.append(f"{label}：{value.strip()}")
        if len(info_lines) > 1:
            parts.append("\n".join(info_lines))
    body_text = text_from_html(design.body_html)
    if body_text:
        parts.append(body_text)
    if design.button_enabled and design.button_text.strip():
        parts.append(f"{design.button_text.strip()}：{design.button_url.strip()}")
    if design.footer.strip():
        parts.append(design.footer.strip())
    return design.subject, "\n\n".join(parts), body_html


def design_to_template(slot: str, design: TemplateDesign,
                       attachment_path: str = "",
                       attachment_name: str = "") -> Template:
    subject, body_text, body_html = render_design(design)
    return Template(slot=slot, subject=subject, body_text=body_text,
                    body_html=body_html, attachment_path=attachment_path,
                    attachment_name=attachment_name,
                    design_json=design.to_json())


# ---------------- 内置模板库（结构真正不同） ----------------

@dataclass(frozen=True)
class BuiltinTemplate:
    key: str
    name: str
    description: str
    accent: str
    design: TemplateDesign = field(default_factory=TemplateDesign)

    @property
    def subject(self) -> str:
        return self.design.subject

    @property
    def body_text(self) -> str:
        return render_design(self.design)[1]

    @property
    def body_html(self) -> str:
        return render_design(self.design)[2]


_P = 'style="margin:0 0 16px;font-size:14px;color:#405269;"'
_H = 'style="margin:24px 0 10px;font-size:15px;font-weight:700;color:#0b1a2f;"'

_ORIGINAL_BODY = (
    f'<p {_P}>我是 <strong>[公司名称]</strong> 的 <strong>[联系人]</strong>，'
    '负责[职位名称]方向的评估与候选人沟通。收到这封邮件时，您可能先想知道：'
    '<strong>为什么会联系我？</strong></p>'
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
    'style="margin:0 0 22px;border:1px solid #e1e6ec;border-collapse:separate;">'
    '<tr><td style="padding:18px 20px;background:#fafbfc;">'
    '<p style="margin:0 0 8px;font-size:11px;font-weight:600;color:#b18d3f;'
    'letter-spacing:1px;">WHY WE CONTACTED YOU · 资料来源说明</p>'
    '<p style="margin:0;font-size:14px;color:#33475b;">我们结合公开人才资料中'
    '呈现的经历进行初步判断，认为您与[职位名称]方向具有一定契合度，'
    '所以主动与您联系。</p></td></tr></table>'
    f'<p {_H}>这个方向适合什么样的人？</p>'
    f'<p {_P}>我们看重的不只是现成经验，而是<strong>学习能力、逻辑思维、'
    '规则意识、稳定执行与长期成长潜力</strong>。这些能力决定了一个人能在这个'
    '方向走多远。</p>'
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
    'style="margin:22px 0;border-collapse:separate;"><tr>'
    '<td style="padding:18px 20px;background:#f8f6ef;'
    'border-left:3px solid #c7a85b;">'
    '<p style="margin:0;font-size:15px;color:#26384d;">过去，安全感更多来自'
    '一家公司和一个岗位；未来，安全感可能更多来自一个人的学习能力、'
    '规则意识，以及持续创造价值的能力。</p></td></tr></table>'
    f'<p {_H}>[公司名称] 正在做什么？</p>'
    f'<p {_P}>我们正在建立一套围绕<strong>[业务方向]</strong>的系统化路径：'
    '先了解，再体验，之后是训练、反馈与筛选。您不需要在不了解的情况下'
    '作出任何承诺。</p>'
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
    'style="margin:0 0 22px;border:1px solid #e1e6ec;border-collapse:collapse;">'
    '<tr><td style="padding:16px 18px;background:#fafbfc;">'
    '<p style="margin:0 0 8px;font-size:14px;color:#33475b;">'
    '• 工作地点：[城市]，[工作方式]；</p>'
    '<p style="margin:0 0 8px;font-size:14px;color:#33475b;">'
    '• 薪资范围：[薪资范围]；</p>'
    '<p style="margin:0;font-size:14px;color:#33475b;">'
    '• 核心要求：[核心要求]。</p></td></tr></table>'
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
    'style="margin:0 0 22px;border:1px solid #d8dee7;border-collapse:separate;">'
    '<tr><td style="padding:22px;background:#0b1a2f;">'
    '<p style="margin:0 0 6px;font-size:17px;font-weight:700;color:#ffffff;">'
    '预约沟通前，请依次完成 3 项了解</p>'
    '<p style="margin:0 0 16px;font-size:13px;color:#d8e0ea;">'
    '这样可以避免在沟通中重复介绍基础信息，也能让您先判断是否值得继续。</p>'
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
    'style="margin:0 0 10px;border-collapse:separate;"><tr>'
    '<td width="34" valign="top" style="padding:14px 0 14px 14px;'
    'background:#ffffff;font-size:16px;font-weight:700;color:#b18d3f;">1</td>'
    '<td style="padding:14px 14px 14px 6px;background:#ffffff;">'
    '<p style="margin:0 0 3px;font-size:14px;font-weight:700;color:#0b1a2f;">'
    '完整阅读本邮件</p>'
    '<p style="margin:0;font-size:12px;color:#5d6b7a;">'
    '了解工作内容、培养路径与筛选方式。</p></td></tr></table>'
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
    'style="margin:0 0 10px;border-collapse:separate;"><tr>'
    '<td width="34" valign="top" style="padding:14px 0 14px 14px;'
    'background:#ffffff;font-size:16px;font-weight:700;color:#b18d3f;">2</td>'
    '<td style="padding:14px 14px 14px 6px;background:#ffffff;">'
    '<p style="margin:0 0 3px;font-size:14px;font-weight:700;color:#0b1a2f;">'
    '观看说明材料</p>'
    '<p style="margin:0;font-size:12px;color:#5d6b7a;">'
    '材料链接：[链接地址]，访问密码：[访问密码]。</p></td></tr></table>'
    '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
    'style="margin:0 0 18px;border-collapse:separate;"><tr>'
    '<td width="34" valign="top" style="padding:14px 0 14px 14px;'
    'background:#ffffff;font-size:16px;font-weight:700;color:#b18d3f;">3</td>'
    '<td style="padding:14px 14px 14px 6px;background:#ffffff;">'
    '<p style="margin:0 0 3px;font-size:14px;font-weight:700;color:#0b1a2f;">'
    '打开并完整阅读邮件附件</p>'
    '<p style="margin:0;font-size:12px;color:#5d6b7a;">'
    '附件包含项目形态与筛选方式的进一步说明。</p></td></tr></table>'
    '<p style="margin:0 0 9px;font-size:15px;font-weight:700;color:#ffffff;">'
    '三项都完成后，如仍感兴趣，请复制并完整填写：</p>'
    '<div style="margin:0;padding:14px 16px;background:#ffffff;'
    'border-left:4px solid #d6b75f;font-size:14px;color:#0b1a2f;">'
    '我已完整阅读本邮件：是<br>我已看完说明材料：是<br>'
    '我已完整阅读邮件附件：是<br>我仍感兴趣并愿意沟通：是<br>'
    '首选时间：____月____日（周____）____:____<br>'
    '备选时间：____月____日（周____）____:____</div>'
    '</td></tr></table>'
    f'<p {_P}>完成上述了解并预约沟通，只代表您愿意进一步交流，'
    '<strong>不代表承诺加入或参加后续环节</strong>。</p>'
    '<p style="margin:0;font-size:12px;color:#7a8796;'
    'border-top:1px solid #e3e7ec;padding-top:16px;">'
    '如果该方向与您目前的计划不符，回复“暂不考虑”即可，我们将不再打扰。'
    '感谢您阅读到这里。</p>'
)


def _original_design() -> TemplateDesign:
    return TemplateDesign(
        layout="original",
        subject="[公司名称]｜请先完整了解，再决定是否预约沟通",
        eyebrow="[公司名称]",
        header_title="[职位名称] · 方向沟通",
        header_subtitle="先了解，先体验，再决定是否适合",
        greeting="{name} 您好：",
        notice_enabled=True,
        notice_title="请先完整了解，再决定是否预约沟通",
        notice_body="为保证沟通建立在相同的信息基础上，请您先完整阅读本邮件、"
                    "看完说明材料，并阅读邮件附件。三项都完成后，如果仍然"
                    "感兴趣，再按邮件末尾的固定格式回复两个具体时间。",
        body_html=_ORIGINAL_BODY,
        button_enabled=False,
        footer="祝好\n[联系人]｜项目评估负责人\n[公司名称]\n微信：[微信号]",
    )


def _letter_design() -> TemplateDesign:
    return TemplateDesign(
        layout="letter",
        subject="{name}您好，[公司名称]诚邀您了解[职位名称]",
        eyebrow="[公司名称]",
        header_title="诚邀您了解[职位名称]",
        header_subtitle="[城市] · [工作方式] · [薪资范围]",
        greeting="{name}您好：",
        notice_enabled=False,
        body_html=(
            '<p style="margin:0 0 16px;">我是[公司名称]的[联系人]。'
            '我们正在寻找<strong>[职位名称]</strong>，看到您的经历与这个岗位'
            '比较匹配，特此写信与您联系。</p>'
            '<table role="presentation" width="100%" cellpadding="0" '
            'cellspacing="0" style="margin:0 0 18px;background:#f6f7fb;'
            'border:1px solid #e2e5eb;border-collapse:separate;"><tr>'
            '<td align="center" width="33%" style="padding:14px 6px;">'
            '<p style="margin:0;font-size:15px;font-weight:700;'
            'color:#24358f;">[城市]</p>'
            '<p style="margin:4px 0 0;font-size:11px;color:#8a919f;">'
            '工作地点</p></td>'
            '<td align="center" width="34%" style="padding:14px 6px;'
            'border-left:1px solid #e2e5eb;border-right:1px solid #e2e5eb;">'
            '<p style="margin:0;font-size:15px;font-weight:700;'
            'color:#24358f;">[薪资范围]</p>'
            '<p style="margin:4px 0 0;font-size:11px;color:#8a919f;">'
            '薪资范围</p></td>'
            '<td align="center" width="33%" style="padding:14px 6px;">'
            '<p style="margin:0;font-size:15px;font-weight:700;'
            'color:#24358f;">[工作方式]</p>'
            '<p style="margin:4px 0 0;font-size:11px;color:#8a919f;">'
            '工作方式</p></td></tr></table>'
            '<p style="margin:0 0 16px;">我们更看重[核心要求]，'
            '也愿意为合适的人提供清晰的成长路径。</p>'
            '<p style="margin:0;">如果您愿意进一步了解，'
            '回复本邮件即可；也可以添加微信 [微信号]，我们约一个'
            '您方便的时间简单聊聊。</p>'
        ),
        button_enabled=True, button_text="回复邮件", button_url="[链接地址]",
        footer="祝好！\n[联系人]\n[公司名称]\n[联系电话]",
    )


def _cards_design() -> TemplateDesign:
    return TemplateDesign(
        layout="cards",
        subject="{name}，[公司名称]有一个[职位名称]机会想和您聊聊",
        eyebrow="[公司名称] · 岗位邀约",
        header_title="[职位名称]",
        header_subtitle="[城市] · [工作方式] · [薪资范围]",
        greeting="{name}您好：",
        notice_enabled=True,
        notice_title="为什么联系您",
        notice_body="您的经历与[职位名称]的核心要求比较匹配，"
                    "我们想先和您简单沟通，再由您决定是否继续。",
        body_html=(
            '<p style="margin:0 0 10px;font-size:13px;font-weight:700;'
            'color:#3348c5;letter-spacing:1px;">岗位要点</p>'
            '<table role="presentation" width="100%" cellpadding="0" '
            'cellspacing="0" style="margin:0 0 18px;background:#f8f9fb;'
            'border:1px solid #e2e5eb;border-radius:10px;'
            'border-collapse:separate;"><tr>'
            '<td style="padding:16px 20px;font-size:14px;color:#333a49;">'
            '工作地点：[城市]<br>薪资范围：[薪资范围]<br>'
            '核心要求：[核心要求]<br>到岗时间：[到岗时间]'
            '</td></tr></table>'
            '<p style="margin:0 0 10px;font-size:13px;font-weight:700;'
            'color:#3348c5;letter-spacing:1px;">您将获得</p>'
            '<p style="margin:0 0 6px;">· [亮点一]</p>'
            '<p style="margin:0 0 6px;">· [亮点二]</p>'
            '<p style="margin:0;">· [亮点三]</p>'
        ),
        button_enabled=True,
        button_text="回复邮件了解详情",
        button_url="[链接地址]",
        footer="[联系人] · [公司名称] · 微信 [微信号]\n"
               "如不希望再收到此类邮件，回复「退订」即可。",
    )


def _steps_design() -> TemplateDesign:
    def step(num: str, title: str, desc: str) -> str:
        return (
            '<table role="presentation" width="100%" cellpadding="0" '
            'cellspacing="0" style="margin:0 0 12px;border:1px solid #dfe9e5;'
            'border-collapse:separate;"><tr>'
            '<td width="46" valign="top" style="padding:16px 0 16px 18px;'
            'font-size:20px;font-weight:700;color:#17705f;">' + num + '</td>'
            '<td style="padding:16px 18px 16px 4px;">'
            '<p style="margin:0 0 4px;font-size:15px;font-weight:700;'
            'color:#173a3a;">' + title + '</p>'
            '<p style="margin:0;font-size:13px;color:#5d6b7a;">' + desc
            + '</p></td></tr></table>'
        )
    return TemplateDesign(
        layout="steps",
        subject="{name}您好，三步了解[公司名称][职位名称]",
        eyebrow="三步了解",
        header_title="[职位名称] · 先了解再决定",
        header_subtitle="不用急着答复，按顺序看完再决定",
        greeting="{name}您好：",
        notice_enabled=False,
        body_html=(
            '<p style="margin:0 0 18px;">我是[公司名称]的[联系人]。'
            '为了不占用您太多时间，我们把了解这个机会的过程拆成三步：</p>'
            + step("1", "看岗位说明", "工作内容、薪资范围与核心要求都在附件里，"
                   "请先完整阅读。")
            + step("2", "看说明材料", "材料链接：[链接地址]，"
                   "访问密码：[访问密码]。")
            + step("3", "回复两个时间", "仍感兴趣的话，回复两个您方便的"
                   "具体时间，我们约 15 分钟简单沟通。")
            + '<p style="margin:6px 0 0;">如果暂时不考虑，回复“暂不考虑”'
              '即可，我们不再打扰。</p>'
        ),
        button_enabled=True,
        button_text="查看说明材料",
        button_url="[链接地址]",
        footer="[联系人] · [公司名称] · 微信 [微信号]",
    )


def _warm_design() -> TemplateDesign:
    return TemplateDesign(
        layout="warm",
        subject="{name}您好，想和您聊聊[职位名称]这个机会",
        eyebrow="[公司名称]",
        header_title="想和您聊聊",
        header_subtitle="几分钟就好，不占用您太多时间",
        greeting="{name}您好：",
        notice_enabled=False,
        body_html=(
            '<p style="margin:0 0 16px;">冒昧打扰。我是[公司名称]的[联系人]，'
            '最近在为<strong>[职位名称]</strong>寻找合适的人选，'
            '看到您的背景后觉得很契合，想和您简单聊聊。</p>'
            '<p style="margin:0 0 16px;">岗位在[城市]，[薪资范围]。'
            '方便的话回复本邮件，或加微信 [微信号] 都可以。</p>'
            '<table role="presentation" width="100%" cellpadding="0" '
            'cellspacing="0" style="margin:4px 0 18px;background:#fdf3e3;'
            'border:1px solid #ecc9a3;border-collapse:separate;"><tr>'
            '<td align="center" style="padding:16px 18px;">'
            '<p style="margin:0;font-size:14px;color:#7a4d21;">'
            '[城市] · [工作方式] · [薪资范围]</p>'
            '<p style="margin:6px 0 0;font-size:12px;color:#97795a;">'
            '核心要求：[核心要求]</p></td></tr></table>'
            '<p style="margin:0;">感谢您的时间，祝工作顺利！</p>'
        ),
        button_enabled=True,
        button_text="回复邮件",
        button_url="[链接地址]",
        footer="[联系人]\n[公司名称]",
    )



def _wrap(layout: str, bg: str, inner: str) -> str:
    return (f'<div data-layout="{layout}">'
            + _outer(bg, inner) + '</div>')



def _render_minimal(d: TemplateDesign) -> str:
    """极简通知：黑白强对比头带 + 大标题 + 信息行 + 实心按钮。"""
    inner = (
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:600px;background:#ffffff;'
        'border:1px solid #d8dbe2;border-collapse:separate;">'
        '<tr><td style="padding:22px 36px;background:#20242e;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="border-collapse:separate;"><tr>'
        f'<td style="font-size:13px;font-weight:700;letter-spacing:2px;'
        f'color:#ffffff;">{_esc(d.eyebrow)}</td>'
        '<td align="right" style="font-size:11px;letter-spacing:2px;'
        'color:#9aa3b2;">NOTICE</td></tr></table></td></tr>'
        '<tr><td style="padding:30px 36px 34px;font-size:15px;color:#333a49;">'
        f'<p style="margin:0 0 6px;font-size:26px;font-weight:700;'
        f'color:#20242e;">{_esc(d.header_title)}</p>'
        + (f'<p style="margin:0 0 20px;font-size:13px;color:#8a919f;">'
           f'{_esc(d.header_subtitle)}</p>' if d.header_subtitle.strip() else
           '<p style="margin:0 0 20px;font-size:0;">&nbsp;</p>')
        + (f'<p style="margin:0 0 14px;font-size:16px;font-weight:700;'
           f'color:#20242e;">{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + _notice_html(d, "#20242e", "#f4f5f7", "#20242e", "#4a5265")
        + d.body_html + _button_html(d, "#20242e")
        + (f'<p style="margin:24px 0 0;padding-top:14px;'
           f'border-top:1px solid #e2e5eb;font-size:12px;color:#8a919f;">'
           f'{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>')
    return _wrap("minimal", "#e8eaee", inner)



def _render_metrics(d: TemplateDesign) -> str:
    """数据亮点：深蓝头图 + 三色指标卡 + 正文。"""
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #dfe3ee;border-collapse:separate;">'
        '<tr><td style="padding:30px 36px;background:#1c2a6e;">'
        f'<p style="margin:0 0 8px;font-size:12px;font-weight:700;'
        f'letter-spacing:2px;color:#93a7f5;">{_esc(d.eyebrow)}</p>'
        f'<p style="margin:0;font-size:25px;font-weight:700;color:#ffffff;">'
        f'{_esc(d.header_title)}</p>'
        f'<p style="margin:9px 0 0;font-size:14px;color:#c9d2f2;">'
        f'{_esc(d.header_subtitle)}</p></td></tr>'
        '<tr><td style="padding:26px 36px 34px;font-size:15px;color:#333a49;">'
        + (f'<p style="margin:0 0 16px;font-size:16px;font-weight:700;'
           f'color:#1c2333;">{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + _notice_html(d, "#3348c5", "#f2f4fc", "#24358f", "#333a49")
        + d.body_html + _button_html(d, "#3348c5")
        + (f'<p style="margin:24px 0 0;padding-top:14px;'
           f'border-top:1px solid #e2e5eb;font-size:12px;color:#8a919f;">'
           f'{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>')
    return _wrap("metrics", "#e6e9f2", inner)



def _render_qa(d: TemplateDesign) -> str:
    """问答式：紫蓝头带 + Q 卡片逐条解答。"""
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #ddd6f0;border-collapse:separate;">'
        '<tr><td style="padding:28px 36px;background:#3d2f7a;">'
        f'<p style="margin:0 0 8px;font-size:12px;font-weight:700;'
        f'letter-spacing:2px;color:#c4b5f0;">{_esc(d.eyebrow)}</p>'
        f'<p style="margin:0;font-size:23px;font-weight:700;color:#ffffff;">'
        f'{_esc(d.header_title)}</p>'
        f'<p style="margin:9px 0 0;font-size:14px;color:#d8cff5;">'
        f'{_esc(d.header_subtitle)}</p></td></tr>'
        '<tr><td style="padding:26px 36px 34px;font-size:15px;color:#333a49;">'
        + (f'<p style="margin:0 0 18px;font-size:16px;font-weight:700;'
           f'color:#2c2160;">{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + d.body_html + _button_html(d, "#4b3a9e")
        + (f'<p style="margin:24px 0 0;padding-top:14px;'
           f'border-top:1px solid #e6e1f2;font-size:12px;color:#8a84a3;">'
           f'{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>')
    return _wrap("qa", "#eceaf4", inner)


def _render_invite(d: TemplateDesign) -> str:
    inner = (
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:600px;background:#ffffff;border:1px solid #e6ddcb;'
        'border-collapse:separate;">'
        '<tr><td align="center" style="padding:40px 40px 6px;">'
        f'<p style="margin:0 0 14px;font-size:12px;letter-spacing:4px;color:#b18d3f;">{_esc(d.eyebrow)}</p>'
        f'<p style="margin:0;font-size:28px;font-weight:700;color:#26314d;">{_esc(d.header_title)}</p>'
        f'<p style="margin:12px 0 0;font-size:14px;color:#7a8796;">{_esc(d.header_subtitle)}</p>'
        '<p style="margin:22px auto 0;width:56px;border-top:2px solid #c7a85b;font-size:0;">&nbsp;</p>'
        '</td></tr>'
        '<tr><td style="padding:22px 44px 36px;font-size:15px;color:#405269;">'
        + (f'<p style="margin:0 0 16px;text-align:center;">{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + _notice_html(d, "#e6ddcb", "#fbf8f1", "#26314d", "#405269")
        + d.body_html
        + ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center">'
           + _button_html(d, "#26314d", "#d6bd7a") + '</td></tr></table>')
        + (f'<p style="margin:24px 0 0;text-align:center;font-size:13px;color:#7a8796;">{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>')
    return _wrap("invite", "#f5f1e8", inner)



def _render_checklist(d: TemplateDesign) -> str:
    """清单式：墨绿头带 + 勾选行卡片。"""
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #cfe3de;border-collapse:separate;">'
        '<tr><td style="padding:28px 36px;background:#123c36;">'
        f'<p style="margin:0 0 8px;font-size:12px;font-weight:700;'
        f'letter-spacing:2px;color:#7dd3c8;">{_esc(d.eyebrow)}</p>'
        f'<p style="margin:0;font-size:23px;font-weight:700;color:#ffffff;">'
        f'{_esc(d.header_title)}</p>'
        f'<p style="margin:9px 0 0;font-size:14px;color:#bfe0d8;">'
        f'{_esc(d.header_subtitle)}</p></td></tr>'
        '<tr><td style="padding:26px 36px 34px;font-size:15px;color:#33475b;">'
        + (f'<p style="margin:0 0 16px;font-size:16px;font-weight:700;'
           f'color:#123c36;">{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + d.body_html + _button_html(d, "#17705f")
        + (f'<p style="margin:24px 0 0;padding-top:14px;'
           f'border-top:1px solid #dfe9e5;font-size:12px;color:#7a8796;">'
           f'{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>')
    return _wrap("checklist", "#e4efec", inner)



def _render_twocol(d: TemplateDesign) -> str:
    """左右图文栏：深蓝头带 + 左正文右深色要点卡。"""
    left, _, right = d.body_html.partition("<!--col-->")
    if not right.strip():
        right = _button_html(d, "#3348c5") + (
            f'<p style="margin:16px 0 0;font-size:13px;color:#c9d2f2;">'
            f'{_esc(d.footer)}</p>' if d.footer.strip() else "")
        button = ""
    else:
        button = _button_html(d, "#3348c5")
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #dfe3ee;border-collapse:separate;">'
        '<tr><td colspan="2" style="padding:28px 36px;background:#24358f;">'
        f'<p style="margin:0 0 8px;font-size:12px;font-weight:700;'
        f'letter-spacing:2px;color:#aebcf5;">{_esc(d.eyebrow)}</p>'
        f'<p style="margin:0;font-size:24px;font-weight:700;color:#ffffff;">'
        f'{_esc(d.header_title)}</p>'
        f'<p style="margin:9px 0 0;font-size:14px;color:#c9d2f2;">'
        f'{_esc(d.header_subtitle)}</p></td></tr>'
        '<tr>'
        '<td valign="top" width="56%" style="padding:26px 10px 34px 36px;'
        'font-size:15px;color:#333a49;">'
        + (f'<p style="margin:0 0 14px;font-size:16px;font-weight:700;'
           f'color:#1c2333;">{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + left + button + '</td>'
        '<td valign="top" width="44%" style="padding:26px 36px 34px 14px;'
        'font-size:14px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="background:#1c2a6e;border-collapse:separate;">'
        f'<tr><td style="padding:20px;color:#eef1fc;">{right}</td></tr></table>'
        '</td></tr></table>')
    return _wrap("twocol", "#e6e9f2", inner)



def _render_signature(d: TemplateDesign) -> str:
    """商务签名函：藏青头带 + 正文 + 签名卡片（头像色块+联系方式）。"""
    lines = [ln.strip() for ln in d.footer.strip().splitlines() if ln.strip()]
    sig_name = lines[1] if len(lines) > 1 else (lines[0] if lines else "")
    sig_rest = lines[2:] if len(lines) > 1 else []
    sig_html = ""
    if lines:
        rest = "".join(
            f'<p style="margin:3px 0 0;font-size:13px;color:#5d6b7a;">'
            f'{_esc(ln)}</p>' for ln in sig_rest)
        sig_html = (
            '<table role="presentation" width="100%" cellpadding="0" '
            'cellspacing="0" style="margin:6px 0 0;background:#f4f6fa;'
            'border:1px solid #dfe4ea;border-collapse:separate;"><tr>'
            '<td width="58" valign="top" style="padding:18px 0 18px 18px;">'
            '<table role="presentation" cellpadding="0" cellspacing="0" '
            'style="border-collapse:separate;"><tr>'
            '<td align="center" width="44" height="44" '
            'style="background:#1c2f4a;border-radius:22px;font-size:17px;'
            f'font-weight:700;color:#d6bd7a;">'
            f'{_esc(next((c for c in sig_name if c.isalnum()), "函"))}</td>'
            '</tr></table></td>'
            '<td valign="top" style="padding:16px 18px 16px 6px;">'
            f'<p style="margin:0;font-size:13px;color:#8a919f;">{_esc(lines[0])}</p>'
            f'<p style="margin:3px 0 0;font-size:16px;font-weight:700;'
            f'color:#1c2f4a;">{_esc(sig_name)}</p>{rest}</td>'
            f'<td align="right" valign="top" style="padding:18px 18px 0 0;'
            f'font-size:11px;letter-spacing:2px;color:#a3aab8;">'
            f'{_esc(d.eyebrow)}</td>'
            '</tr></table>'
        )
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #dfe4ea;border-collapse:separate;">'
        '<tr><td style="height:4px;background:#c7a85b;font-size:0;">&nbsp;</td></tr>'
        '<tr><td style="padding:26px 40px;background:#1c2f4a;">'
        f'<p style="margin:0;font-size:20px;font-weight:700;color:#ffffff;">'
        f'{_esc(d.header_title)}</p>'
        f'<p style="margin:8px 0 0;font-size:13px;color:#aeb9c7;">'
        f'{_esc(d.header_subtitle)}</p></td></tr>'
        '<tr><td style="padding:28px 40px 10px;font-size:15px;color:#333a49;">'
        + (f'<p style="margin:0 0 16px;font-size:16px;font-weight:700;'
           f'color:#1c2f4a;">{_esc(d.greeting)}</p>' if d.greeting.strip() else "")
        + _notice_html(d, "#c7a85b", "#fffaf0", "#1c2f4a", "#405269")
        + d.body_html + _button_html(d, "#1c2f4a", "#d6bd7a")
        + '</td></tr>'
        f'<tr><td style="padding:8px 40px 34px;">{sig_html}</td></tr>'
        '</table>')
    return _wrap("signature", "#eceff3", inner)


def _info_rows(d: TemplateDesign) -> list[tuple[str, str]]:
    rows = []
    for label, value in (
        ("面试时间", d.event_time),
        ("面试地点/方式", d.event_place),
        ("联系人", d.event_contact),
        ("联系电话", d.event_phone),
        ("会议链接", d.meeting_link),
        ("携带材料/准备事项", d.event_materials),
    ):
        if value.strip():
            rows.append((label, value.strip()))
    return rows


def _info_table(d: TemplateDesign, *, border: str, bg: str,
                label_color: str, value_color: str,
                title_color: str) -> str:
    """面试信息块：标签/值两列表格，字段来自可视化表单。"""
    if not d.info_enabled:
        return ""
    rows = _info_rows(d)
    if not rows:
        return ""
    body = ""
    for label, value in rows:
        shown = _esc(value)
        if label == "会议链接" and value.startswith(("http://", "https://")):
            shown = (f'<a href="{html.escape(value, quote=True)}" '
                     f'style="color:{label_color};font-weight:700;">{shown}</a>')
        body += (
            '<tr>'
            f'<td width="132" valign="top" style="padding:9px 14px;'
            f'font-size:13px;font-weight:700;color:{label_color};'
            f'border-top:1px solid {border};">{_esc(label)}</td>'
            f'<td valign="top" style="padding:9px 14px;font-size:14px;'
            f'color:{value_color};border-top:1px solid {border};">{shown}</td>'
            '</tr>'
        )
    title = _esc(d.info_title.strip() or "面试信息")
    return (
        '<table role="presentation" width="100%" cellpadding="0" '
        f'cellspacing="0" style="margin:0 0 22px;background:{bg};'
        f'border:1px solid {border};border-radius:10px;'
        'border-collapse:separate;">'
        f'<tr><td colspan="2" style="padding:14px 14px 4px;font-size:13px;'
        f'font-weight:700;letter-spacing:1px;color:{title_color};">{title}</td></tr>'
        + body + '</table>'
    )


def _render_interview_formal(d: TemplateDesign) -> str:
    """正式面试邀请：深蓝头图 + 金线 + 信息表 + 确认按钮。"""
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #dfe4ea;border-collapse:separate;">'
        '<tr><td style="height:4px;background:#c7a85b;font-size:0;">&nbsp;</td></tr>'
        '<tr><td style="padding:28px 36px;background:#0b1a2f;">'
        + (f'<p style="margin:0 0 6px;font-size:12px;letter-spacing:3px;'
           f'color:#d6bd7a;">{_esc(d.eyebrow)}</p>' if d.eyebrow.strip() else "")
        + f'<p style="margin:0;font-size:22px;font-weight:700;color:#ffffff;'
          f'letter-spacing:1px;">{_esc(d.header_title)}</p>'
        + (f'<p style="margin:8px 0 0;font-size:13px;color:#aeb9c7;">'
           f'{_esc(d.header_subtitle)}</p>' if d.header_subtitle.strip() else "")
        + '</td></tr>'
        '<tr><td style="padding:30px 36px 32px;font-size:15px;color:#405269;">'
        + (f'<p style="margin:0 0 18px;font-size:15px;color:#0b1a2f;">'
           f'<strong>{_esc(d.greeting)}</strong></p>' if d.greeting.strip() else "")
        + _notice_html(d, "#c7a85b", "#fffaf0", "#0b1a2f", "#405269")
        + _info_table(d, border="#e3d5b8", bg="#fffdf6",
                      label_color="#8a6d2f", value_color="#26384d",
                      title_color="#0b1a2f")
        + d.body_html
        + _button_html(d, "#0b1a2f", "#d6bd7a")
        + (f'<p style="margin:26px 0 0;padding-top:16px;'
           f'border-top:1px solid #e3e7ec;font-size:13px;color:#5d6b7a;">'
           f'{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr>'
        '<tr><td style="height:3px;background:#c7a85b;font-size:0;">&nbsp;</td></tr>'
        '</table>'
    )
    return _wrap("interview_formal", "#f2f4f7", inner)


def _render_interview_video(d: TemplateDesign) -> str:
    """电话/视频初面：清爽蓝绿 + 会议链接突出 + 准备事项。"""
    inner = (
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:640px;background:#ffffff;'
        'border:1px solid #cfe3de;border-radius:16px;border-collapse:separate;">'
        '<tr><td style="padding:28px 36px;background:#e8f4f1;'
        'border-top-left-radius:16px;border-top-right-radius:16px;">'
        + (f'<p style="margin:0 0 8px;font-size:12px;font-weight:700;'
           f'letter-spacing:2px;color:#17705f;">{_esc(d.eyebrow)}</p>'
           if d.eyebrow.strip() else "")
        + f'<p style="margin:0;font-size:23px;font-weight:700;color:#123c36;">'
          f'{_esc(d.header_title)}</p>'
        + (f'<p style="margin:8px 0 0;font-size:14px;color:#4d6b64;">'
           f'{_esc(d.header_subtitle)}</p>' if d.header_subtitle.strip() else "")
        + '</td></tr>'
        '<tr><td style="padding:26px 36px 32px;font-size:15px;color:#33475b;">'
        + (f'<p style="margin:0 0 16px;color:#123c36;">{_esc(d.greeting)}</p>'
           if d.greeting.strip() else "")
        + _notice_html(d, "#9fd8cb", "#f2f8f6", "#123c36", "#33475b")
        + _info_table(d, border="#cfe3de", bg="#f7fbfa",
                      label_color="#17705f", value_color="#26384d",
                      title_color="#123c36")
        + d.body_html
        + _button_html(d, "#17705f")
        + (f'<p style="margin:24px 0 0;font-size:13px;color:#6e7f7a;">'
           f'{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>'
    )
    return _wrap("interview_video", "#eef6f3", inner)


def _render_interview_reschedule(d: TemplateDesign) -> str:
    """改期/二次面试：暖色 + 新时间确认块 + 歉意说明。"""
    inner = (
        '<table role="presentation" width="620" cellpadding="0" cellspacing="0" '
        'style="width:100%;max-width:620px;background:#fffdf8;'
        'border:1px solid #f0dfc8;border-radius:18px;border-collapse:separate;">'
        '<tr><td align="center" style="padding:34px 40px 4px;">'
        + (f'<p style="margin:0 0 10px;font-size:12px;letter-spacing:3px;'
           f'color:#c08a4e;">{_esc(d.eyebrow)}</p>' if d.eyebrow.strip() else "")
        + f'<p style="margin:0;font-size:25px;font-weight:700;color:#5a3a1e;">'
          f'{_esc(d.header_title)}</p>'
        + (f'<p style="margin:10px 0 0;font-size:14px;color:#97795a;">'
           f'{_esc(d.header_subtitle)}</p>' if d.header_subtitle.strip() else "")
        + '<p style="margin:20px auto 0;width:56px;'
          'border-top:2px solid #d9a05b;font-size:0;">&nbsp;</p>'
        '</td></tr>'
        '<tr><td style="padding:22px 40px 34px;font-size:15px;color:#5b4a38;">'
        + (f'<p style="margin:0 0 16px;color:#5a3a1e;">{_esc(d.greeting)}</p>'
           if d.greeting.strip() else "")
        + _notice_html(d, "#ecc9a3", "#fdf3e3", "#7a4d21", "#5b4a38")
        + _info_table(d, border="#ecd9bd", bg="#fffaf1",
                      label_color="#a96f35", value_color="#5b4a38",
                      title_color="#7a4d21")
        + d.body_html
        + ('<table role="presentation" width="100%" cellpadding="0" '
           'cellspacing="0"><tr><td align="center">'
           + _button_html(d, "#c26d3d") + '</td></tr></table>')
        + (f'<p style="margin:24px 0 0;text-align:center;font-size:13px;'
           f'color:#97795a;">{_esc(d.footer)}</p>' if d.footer.strip() else "")
        + '</td></tr></table>'
    )
    return _wrap("interview_reschedule", "#f7efe3", inner)




def _metric(value: str, label: str, bg: str = "#eef1fc",
            fg: str = "#24358f") -> str:
    return ('<td align="center" width="33%" style="padding:20px 8px;'
            f'background:{bg};border-top:3px solid {fg};">'
            f'<p style="margin:0;font-size:21px;font-weight:700;color:{fg};">'
            f'{value}</p>'
            f'<p style="margin:7px 0 0;font-size:12px;color:#6e7686;">'
            f'{label}</p></td>')



def _qa(q: str, a: str) -> str:
    return (
        '<table role="presentation" width="100%" cellpadding="0" '
        'cellspacing="0" style="margin:0 0 14px;border:1px solid #e6e1f2;'
        'border-collapse:separate;"><tr>'
        '<td width="4" style="background:#4b3a9e;font-size:0;">&nbsp;</td>'
        '<td style="padding:16px 18px;background:#faf9fd;">'
        '<p style="margin:0 0 7px;font-size:15px;font-weight:700;'
        f'color:#2c2160;">Q：{q}</p>'
        f'<p style="margin:0;font-size:14px;color:#4a5265;">A：{a}</p>'
        '</td></tr></table>'
    )



def _check(text: str) -> str:
    return (
        '<table role="presentation" width="100%" cellpadding="0" '
        'cellspacing="0" style="margin:0 0 10px;background:#f2f8f6;'
        'border:1px solid #dfe9e5;border-collapse:separate;"><tr>'
        '<td width="42" align="center" valign="top" '
        'style="padding:14px 0;font-size:16px;font-weight:700;'
        'color:#17705f;">✓</td>'
        f'<td valign="top" style="padding:14px 16px 14px 0;'
        f'font-size:15px;color:#26384d;">{text}</td>'
        '</tr></table>'
    )


def _extra_designs() -> tuple[BuiltinTemplate, ...]:
    return (
        BuiltinTemplate("minimal", "极简通知", "短句直达 · 适合快速邀约",
                        "#20242e", TemplateDesign(
            layout="minimal",
            subject="[公司名称] · [职位名称]岗位邀约",
            eyebrow="[公司名称]", header_title="[职位名称]岗位邀约",
            header_subtitle="[城市] · [工作方式] · [薪资范围]",
            greeting="{name}您好，",
            notice_enabled=True, notice_title="一句话说明",
            notice_body="您的经历与[职位名称]要求匹配，我们想和您简单沟通，"
                        "再由您决定是否继续。",
            body_html=(
                '<table role="presentation" width="100%" cellpadding="0" '
                'cellspacing="0" style="margin:0 0 18px;'
                'border:1px solid #d8dbe2;border-collapse:collapse;">'
                '<tr><td width="110" style="padding:11px 14px;'
                'background:#f4f5f7;font-size:13px;font-weight:700;'
                'color:#20242e;">工作地点</td>'
                '<td style="padding:11px 14px;font-size:14px;">'
                '[城市]，[工作方式]</td></tr>'
                '<tr><td style="padding:11px 14px;background:#f4f5f7;'
                'font-size:13px;font-weight:700;color:#20242e;'
                'border-top:1px solid #e2e5eb;">薪资范围</td>'
                '<td style="padding:11px 14px;font-size:14px;'
                'border-top:1px solid #e2e5eb;">[薪资范围]</td></tr>'
                '<tr><td style="padding:11px 14px;background:#f4f5f7;'
                'font-size:13px;font-weight:700;color:#20242e;'
                'border-top:1px solid #e2e5eb;">核心要求</td>'
                '<td style="padding:11px 14px;font-size:14px;'
                'border-top:1px solid #e2e5eb;">[核心要求]</td></tr></table>'
                '<p style="margin:0;">回复本邮件或添加微信 [微信号] 即可，'
                '约 15 分钟简单聊聊。</p>'),
            button_enabled=True, button_text="回复邮件",
            button_url="[链接地址]",
            footer="[联系人] · [公司名称] · 微信 [微信号]")),
        BuiltinTemplate("metrics", "数据亮点", "数字指标块 · 适合讲清价值",
                        "#3348c5", TemplateDesign(
            layout="metrics",
            subject="{name}您好，用三个数字了解[公司名称][职位名称]",
            eyebrow="[公司名称] · 数据亮点",
            header_title="为什么值得聊聊",
            header_subtitle="先看数字，再决定是否继续了解",
            greeting="{name}您好：",
            notice_enabled=True, notice_title="一句话说明",
            notice_body="我们正在寻找[职位名称]，您的背景与岗位比较匹配。",
            body_html=(
                '<table role="presentation" width="100%" cellpadding="0" '
                'cellspacing="8" style="margin:0 0 18px;border-collapse:separate;"><tr>'
                + _metric("[薪资范围]", "薪资范围", "#eef1fc", "#24358f")
                + _metric("[城市]", "工作地点", "#e8f4f1", "#17705f")
                + _metric("[团队规模]", "团队规模", "#fdf3e3", "#a96f35")
                + '</tr></table>'
                '<p style="margin:0 0 14px;">岗位核心要求：[核心要求]。'
                '我们提供[亮点一]、[亮点二]，以及清晰的成长路径。</p>'
                '<p style="margin:0;">感兴趣的话回复本邮件，或加微信 [微信号]。</p>'),
            button_enabled=True, button_text="回复邮件了解详情",
            button_url="[链接地址]",
            footer="[联系人] · [公司名称]")),
        BuiltinTemplate("qa", "问答式", "Q&A 段落 · 适合消除顾虑",
                        "#3348c5", TemplateDesign(
            layout="qa",
            subject="{name}您好，关于[职位名称]您可能想问的都在这里",
            eyebrow="常见问题", header_title="先回答您最关心的几个问题",
            header_subtitle="[公司名称] · [职位名称]",
            greeting="{name}您好：",
            body_html=(
                '<p style="margin:0 0 18px;">我是[公司名称]的[联系人]。'
                '为了节省您的时间，先把最常被问到的几个问题写在前面：</p>'
                + _qa("这个岗位具体做什么？", "[工作内容简述]，地点在[城市]，[工作方式]。")
                + _qa("薪资和要求是什么？", "薪资范围[薪资范围]，核心要求是[核心要求]。")
                + _qa("下一步怎么沟通？", "回复本邮件或加微信 [微信号]，约 15 分钟简单聊聊即可，不合适也没有关系。")),
            button_enabled=True, button_text="回复邮件聊聊",
            button_url="[链接地址]",
            footer="[联系人] · [公司名称]")),
        BuiltinTemplate("invite", "邀请函", "居中大标题 · 时间地点块",
                        "#b18d3f", TemplateDesign(
            layout="invite",
            subject="诚邀{name}参加[公司名称][活动名称]",
            eyebrow="INVITATION · 诚邀参加",
            header_title="[活动名称]",
            header_subtitle="[公司名称] · [职位名称]方向专场",
            greeting="{name}您好：",
            notice_enabled=True, notice_title="时间与地点",
            notice_body="时间：[日期时间]\n地点：[地点/线上链接]\n时长：约 [时长]",
            body_html=(
                '<p style="margin:0 0 14px;text-align:center;">我们诚邀您参加'
                '本次[活动名称]，现场将介绍[业务方向]、岗位路径与筛选方式，'
                '并留出答疑时间。</p>'
                '<table role="presentation" width="100%" cellpadding="0" '
            'cellspacing="0" style="margin:0 0 18px;'
            'border:1px solid #e6ddcb;border-collapse:collapse;">'
            '<tr><td align="center" width="33%" style="padding:14px 6px;'
            'background:#fbf8f1;"><p style="margin:0;font-size:14px;'
            'font-weight:700;color:#26314d;">[日期时间]</p>'
            '<p style="margin:4px 0 0;font-size:11px;color:#97795a;">'
            '时间</p></td>'
            '<td align="center" width="34%" style="padding:14px 6px;'
            'background:#fbf8f1;border-left:1px solid #e6ddcb;'
            'border-right:1px solid #e6ddcb;">'
            '<p style="margin:0;font-size:14px;font-weight:700;'
            'color:#26314d;">[地点/线上链接]</p>'
            '<p style="margin:4px 0 0;font-size:11px;color:#97795a;">'
            '地点</p></td>'
            '<td align="center" width="33%" style="padding:14px 6px;'
            'background:#fbf8f1;"><p style="margin:0;font-size:14px;'
            'font-weight:700;color:#26314d;">约 [时长]</p>'
            '<p style="margin:4px 0 0;font-size:11px;color:#97795a;">'
            '时长</p></td></tr></table>'
            '<p style="margin:0;text-align:center;">名额有限，'
                '请回复本邮件确认是否参加，或添加微信 [微信号]。</p>'),
            button_enabled=True, button_text="确认参加",
            button_url="[链接地址]",
            footer="[联系人] · [公司名称]")),
        BuiltinTemplate("checklist", "清单式", "勾选要点 · 一眼看清",
                        "#17705f", TemplateDesign(
            layout="checklist",
            subject="{name}您好，[职位名称]要点清单请查收",
            eyebrow="要点清单", header_title="[职位名称] · 要点一览",
            header_subtitle="[公司名称]",
            greeting="{name}您好：",
            body_html=(
                '<p style="margin:0 0 16px;">我是[公司名称]的[联系人]。'
                '这个机会的要点都列在下面，符合的话欢迎继续聊：</p>'
                + _check("工作地点：[城市]，[工作方式]")
                + _check("薪资范围：[薪资范围]")
                + _check("核心要求：[核心要求]")
                + _check("成长支持：[亮点一]、[亮点二]")
                + _check("沟通方式：回复邮件或微信 [微信号]")),
            button_enabled=True, button_text="回复邮件",
            button_url="[链接地址]",
            footer="[联系人] · [公司名称]")),
        BuiltinTemplate("twocol", "左右图文栏", "双栏信息 · 左正文右要点",
                        "#3348c5", TemplateDesign(
            layout="twocol",
            subject="{name}您好，[公司名称][职位名称]机会介绍",
            eyebrow="[公司名称]", header_title="[职位名称]",
            header_subtitle="左侧是介绍，右侧是要点",
            greeting="{name}您好：",
            body_html=(
                '<p style="margin:0 0 14px;">我是[公司名称]的[联系人]，'
                '正在寻找<strong>[职位名称]</strong>。您的经历与岗位比较匹配，'
                '想和您简单沟通。</p>'
                '<p style="margin:0;">我们更看重[核心要求]，也愿意提供'
                '清晰的成长路径与反馈机制。</p>'
                '<!--col-->'
                '<p style="margin:0 0 10px;font-size:13px;font-weight:700;'
                'color:#aebcf5;">岗位要点</p>'
                '<p style="margin:0 0 8px;">地点：[城市]</p>'
                '<p style="margin:0 0 8px;">薪资：[薪资范围]</p>'
                '<p style="margin:0 0 8px;">方式：[工作方式]</p>'
                '<p style="margin:0;">微信：[微信号]</p>'),
            button_enabled=True, button_text="回复邮件",
            button_url="[链接地址]",
            footer="[联系人] · [公司名称]")),
        BuiltinTemplate("signature", "商务签名函", "正式落款 · 签名区突出",
                        "#1c2333", TemplateDesign(
            layout="signature",
            subject="{name}您好，[公司名称]关于[职位名称]的沟通邀请",
            eyebrow="[公司名称]",
            header_title="关于[职位名称]的沟通邀请",
            header_subtitle="[公司名称] · 人才沟通",
            greeting="{name}您好：",
            body_html=(
                '<p style="margin:0 0 16px;">我是[公司名称]的[联系人]。'
                '结合您的经历，我们认为您与[职位名称]方向具有一定契合度，'
                '特此致函邀请沟通。</p>'
                '<p style="margin:0 0 16px;">岗位位于[城市]，薪资范围'
                '[薪资范围]，核心要求为[核心要求]。附件中附有进一步说明，'
                '供您参考。</p>'
                '<p style="margin:0;">如您愿意进一步了解，欢迎回复本邮件，'
                '或通过微信 [微信号] 与我联系。</p>'),
            footer="祝好！\n[联系人]\n[职位/部门] · [公司名称]\n"
                   "电话：[联系电话] · 微信：[微信号]")),
    )



def _interview_designs() -> tuple[BuiltinTemplate, ...]:
    """约面试邀请三套：正式面谈 / 电话视频初面 / 改期二次面试。"""
    return (
        BuiltinTemplate(
            "interview_formal", "正式面试邀请",
            "深蓝金 · 时间地点信息表 · 确认按钮", "#0b1a2f",
            TemplateDesign(
                layout="interview_formal",
                subject="【面试邀请】{name}，诚邀您参加[公司名称][职位名称]面试",
                eyebrow="[公司名称] · 面试邀请",
                header_title="[职位名称]面试邀请",
                header_subtitle="请提前确认时间，如需调整请尽快联系我们",
                greeting="{name} 您好：",
                notice_enabled=True,
                notice_title="请确认是否参加",
                notice_body="我们已认真阅读您的简历，认为您与[职位名称]比较匹配，"
                            "诚邀您参加面试。请查看下方时间与地点，并回复确认。",
                info_enabled=True, info_title="面试信息",
                event_time="[面试时间]",
                event_place="[面试地点]",
                event_contact="[联系人]",
                event_phone="[联系电话]",
                meeting_link="",
                event_materials="身份证、学历证书原件及复印件、个人简历 2 份",
                body_html=(
                    '<p style="margin:0 0 14px;">面试预计时长约 [面试时长]，'
                    '请提前 10 分钟到达。如时间不合适，请提前联系[联系人]'
                    '（[联系电话]）改期，不要直接缺席。</p>'
                    '<p style="margin:0;">期待与您见面，进一步了解您的经历与想法。</p>'
                ),
                button_enabled=True, button_text="确认参加面试",
                button_url="[链接地址]",
                footer="祝好！\n[联系人] · [公司名称]\n电话：[联系电话] · 微信：[微信号]",
            )),
        BuiltinTemplate(
            "interview_video", "电话/视频初面邀请",
            "清爽蓝绿 · 会议链接 · 准备事项", "#17705f",
            TemplateDesign(
                layout="interview_video",
                subject="【初面邀请】{name}，[公司名称][职位名称]电话/视频沟通",
                eyebrow="电话 / 视频初面",
                header_title="约个时间简单聊聊",
                header_subtitle="不用出门，在线沟通约 [面试时长]",
                greeting="{name} 您好：",
                notice_enabled=True,
                notice_title="先简单聊聊",
                notice_body="您的经历与[职位名称]比较匹配，我们想先通过电话/视频"
                            "做一次初步沟通，再决定是否进入下一轮。",
                info_enabled=True, info_title="初面信息",
                event_time="[面试时间]",
                event_place="电话 / 视频会议",
                event_contact="[联系人]",
                event_phone="[联系电话]",
                meeting_link="[会议链接]",
                event_materials="安静环境、耳机、个人简历电子版；提前测试摄像头与麦克风",
                body_html=(
                    '<p style="margin:0 0 14px;">请在约定时间点击上方会议链接加入，'
                    '或接听[联系人]的来电。沟通约 [面试时长]，主要聊您的经历、'
                    '岗位内容和双方期望。</p>'
                    '<p style="margin:0;">如时间不合适，回复本邮件告诉我们'
                    '两个方便的时间即可。</p>'
                ),
                button_enabled=True, button_text="加入视频会议",
                button_url="[会议链接]",
                footer="[联系人] · [公司名称] · 微信 [微信号]",
            )),
        BuiltinTemplate(
            "interview_reschedule", "改期/二次面试邀请",
            "暖色 · 新时间确认 · 二次沟通", "#c26d3d",
            TemplateDesign(
                layout="interview_reschedule",
                subject="【面试时间确认】{name}，[公司名称][职位名称]新时间请确认",
                eyebrow="时间调整 · 请确认",
                header_title="面试改到这个时间，可以吗？",
                header_subtitle="给您添麻烦了，新时间请您确认",
                greeting="{name} 您好：",
                notice_enabled=True,
                notice_title="新时间待确认",
                notice_body="因[改期原因]，原定面试需要调整。下方是新的安排，"
                            "请您确认是否方便；不方便请回复两个备选时间。",
                info_enabled=True, info_title="新的面试安排",
                event_time="[面试时间]",
                event_place="[面试地点]",
                event_contact="[联系人]",
                event_phone="[联系电话]",
                meeting_link="[会议链接]",
                event_materials="身份证、个人简历；二次面试请带上[补充材料]",
                body_html=(
                    '<p style="margin:0 0 14px;">非常感谢您上一轮的沟通，'
                    '我们希望继续深入了解。这一轮预计 [面试时长]，'
                    '会聊到岗位细节和后续安排。</p>'
                    '<p style="margin:0;">请回复确认新时间，或添加微信 [微信号] '
                    '直接和[联系人]协调。</p>'
                ),
                button_enabled=True, button_text="确认新时间",
                button_url="[链接地址]",
                footer="再次感谢您的理解！\n[联系人] · [公司名称]\n电话：[联系电话]",
            )),
    )


_RENDERERS.update({
    "minimal": _render_minimal, "metrics": _render_metrics,
    "qa": _render_qa, "invite": _render_invite,
    "checklist": _render_checklist, "twocol": _render_twocol,
    "signature": _render_signature,
    "interview_formal": _render_interview_formal,
    "interview_video": _render_interview_video,
    "interview_reschedule": _render_interview_reschedule,
})

BUILTIN_TEMPLATES: tuple[BuiltinTemplate, ...] = (
    BuiltinTemplate("original", "原版长函", "深蓝头图 · 金线 · 分段长函",
                    "#b18d3f", _original_design()),
    BuiltinTemplate("letter", "简洁信件", "无头图 · 书信体 · 签名区",
                    "#8a919f", _letter_design()),
    BuiltinTemplate("cards", "卡片分段", "白卡 · 要点列表 · 按钮",
                    "#3348c5", _cards_design()),
    BuiltinTemplate("steps", "步骤引导", "编号步骤 · 先了解再决定",
                    "#17705f", _steps_design()),
    BuiltinTemplate("warm", "温馨问候", "暖色圆角 · 大字问候",
                    "#c26d3d", _warm_design()),
    *_extra_designs(),
    *_interview_designs(),
)
