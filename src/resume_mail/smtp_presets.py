"""按邮箱域名自动识别 SMTP 服务器。识别不了时界面允许手填。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SmtpPreset:
    host: str
    port: int
    use_ssl: bool  # True=SSL 直连(465)，False=STARTTLS(587)


PRESETS: dict[str, SmtpPreset] = {
    "163.com": SmtpPreset("smtp.163.com", 465, True),
    "126.com": SmtpPreset("smtp.126.com", 465, True),
    "yeah.net": SmtpPreset("smtp.yeah.net", 465, True),
    "qq.com": SmtpPreset("smtp.qq.com", 465, True),
    "foxmail.com": SmtpPreset("smtp.qq.com", 465, True),
    "exmail.qq.com": SmtpPreset("smtp.exmail.qq.com", 465, True),
    "gmail.com": SmtpPreset("smtp.gmail.com", 465, True),
    "googlemail.com": SmtpPreset("smtp.gmail.com", 465, True),
    "outlook.com": SmtpPreset("smtp.office365.com", 587, False),
    "hotmail.com": SmtpPreset("smtp.office365.com", 587, False),
    "live.com": SmtpPreset("smtp.office365.com", 587, False),
    "office365.com": SmtpPreset("smtp.office365.com", 587, False),
    "sina.com": SmtpPreset("smtp.sina.com", 465, True),
    "sina.cn": SmtpPreset("smtp.sina.com", 465, True),
    "icloud.com": SmtpPreset("smtp.mail.me.com", 587, False),
    "me.com": SmtpPreset("smtp.mail.me.com", 587, False),
    "139.com": SmtpPreset("smtp.139.com", 465, True),
    "aliyun.com": SmtpPreset("smtp.aliyun.com", 465, True),
    "189.cn": SmtpPreset("smtp.189.cn", 465, True),
    "sohu.com": SmtpPreset("smtp.sohu.com", 465, True),
    "21cn.com": SmtpPreset("smtp.21cn.com", 465, True),
}


def detect_smtp(email: str) -> SmtpPreset | None:
    """根据邮箱域名返回预设；未知域名返回 None（界面手填）。"""
    email = (email or "").strip().lower()
    if "@" not in email:
        return None
    domain = email.rsplit("@", 1)[1]
    if domain in PRESETS:
        return PRESETS[domain]
    # 企业邮箱常见形态：mail.公司域名 / smtp.公司域名 无法可靠猜测，交用户手填。
    return None
