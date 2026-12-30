"""简历识别核心（复用自用户原 auto_ocr/resume_core.py，版本 2.0.1 逻辑）。

与原版的唯一改动：numpy / Pillow 改为可选导入，缺失时模块仍可导入，
由上层 extractor.check_dependencies() 给出中文提示；其余识别、分类、
去重、Excel 生成逻辑保持原样。rapidocr / PyMuPDF / python-docx 在原版中
本来就是函数内延迟导入。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import unicodedata
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Sequence

try:
    import numpy as np
except ImportError:  # 缺失时由上层提示安装
    np = None  # type: ignore[assignment]
try:
    from PIL import Image, ImageEnhance, ImageOps
except ImportError:
    Image = ImageEnhance = ImageOps = None  # type: ignore[assignment]
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo


ProgressCallback = Callable[[int, int, str], None]

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
TEXT_SUFFIXES = {".txt"}
DOCUMENT_SUFFIXES = {".pdf", ".docx"}
SUPPORTED_SUFFIXES = IMAGE_SUFFIXES | TEXT_SUFFIXES | DOCUMENT_SUFFIXES
MAX_FILES_PER_RUN = 3000
MAX_PDF_PAGES = 5

EMAIL_PATTERN = re.compile(
    r"(?i)(?<![A-Za-z0-9._%+\-])"
    r"([A-Za-z0-9][A-Za-z0-9._%+\-]{0,63}"
    r"@[A-Za-z0-9][A-Za-z0-9.\-]{0,190}\.[A-Za-z]{2,20})"
)
PHONE_PATTERN = re.compile(
    r"(?<!\d)"
    r"(?:(?:\+86|0086|86)[\s.\-]*)?"
    r"(1[3-9](?:[\s.\-]?\d){9})"
    r"(?!\d)"
)
GLUED_PHONE_EMAIL_PATTERN = re.compile(r"(?<!\d)(1[3-9]\d{9})(?=\d{3,}@)")
KNOWN_DOMAINS = (
    "qq.com",
    "163.com",
    "126.com",
    "foxmail.com",
    "gmail.com",
    "outlook.com",
    "hotmail.com",
    "sina.com",
    "yeah.net",
    "icloud.com",
)

KNOWN_DOMAIN_PATTERNS = (
    (re.compile(r"(?i)qq[.\-_,;:]?c[o0]m"), "qq.com"),
    (re.compile(r"(?i)163[.\-_,;:]?c[o0]m"), "163.com"),
    (re.compile(r"(?i)126[.\-_,;:]?c[o0]m"), "126.com"),
    (re.compile(r"(?i)foxmail[.\-_,;:]?c[o0]m"), "foxmail.com"),
    (re.compile(r"(?i)gmail[.\-_,;:]?c[o0]m"), "gmail.com"),
    (re.compile(r"(?i)outlook[.\-_,;:]?c[o0]m"), "outlook.com"),
    (re.compile(r"(?i)hotmail[.\-_,;:]?c[o0]m"), "hotmail.com"),
    (re.compile(r"(?i)sina[.\-_,;:]?c[o0]m"), "sina.com"),
    (re.compile(r"(?i)yeah[.\-_,;:]?net"), "yeah.net"),
    (re.compile(r"(?i)icloud[.\-_,;:]?c[o0]m"), "icloud.com"),
)

COMMON_SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
    "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史"
    "唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟"
    "平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项"
    "祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田"
    "樊胡凌霍虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左"
    "石崔吉钮龚程嵇邢滑裴陆荣翁荀羊甄麴家封芮羿储靳汲邴糜松井段富巫"
    "乌焦巴弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘钭厉戎祖武符"
    "刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲台从鄂索咸籍赖卓蔺屠蒙池乔"
    "阴胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍郤璩桑桂濮牛寿通边扈"
    "燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨"
    "居衡步都耿满弘匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融"
    "冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓"
    "公晋楚闫覃冼门"
    "付占涂肖丛轩曲官"
)
COMPOUND_SURNAMES = {
    "欧阳", "太史", "端木", "上官", "司马", "东方", "独孤", "南宫", "万俟",
    "闻人", "夏侯", "诸葛", "尉迟", "公羊", "赫连", "澹台", "皇甫", "宗政",
    "濮阳", "公冶", "太叔", "申屠", "公孙", "慕容", "仲孙", "钟离", "长孙",
    "宇文", "司徒", "鲜于", "司空", "闾丘", "子车", "亓官", "司寇", "巫马",
}

NAME_BLACKLIST = {
    "个人简历", "求职简历", "应聘简历", "简历", "个人", "姓名", "性别", "年龄",
    "学历", "籍贯", "现居", "电话", "手机", "邮箱", "基本信息", "基本资料",
    "个人信息", "个人资料", "联系方式", "求职意向", "应聘职位", "教育背景",
    "教育经历", "专业技能", "技能特长", "核心技能", "工作经历", "项目经历",
    "实习经历", "个人优势", "个人能力", "自我评价", "自我介绍", "工作经验",
    "前端开发", "后端开发", "全栈开发", "软件开发", "开发工程师", "前端工程师",
    "后端工程师", "全栈工程师", "程师", "个人简介", "专业能力", "项目经验",
    "全部", "公名", "计算机应用", "软件工程", "项目管理", "人工智能", "联系方式",
    "基本情况", "基本信息", "个人信息", "个人资料", "求职者", "候选人", "开发方向",
}
NAME_BAD_PARTS = {
    "简历", "个人", "信息", "资料", "经历", "背景", "技能", "项目", "求职", "应聘",
    "开发", "工程", "公司", "科技", "大学", "学院", "学校", "教育", "电话", "手机",
    "邮箱", "性别", "年龄", "学历", "本科", "专科", "工作", "职位", "优势", "评价",
    "联系", "专业", "意向", "现居", "籍贯", "前端", "后端", "全栈",
    "应用", "软件", "管理", "情况", "简况", "方向", "候选", "求职者",
}

RESUME_STRONG_TERMS = (
    "个人简历", "求职简历", "教育背景", "教育经历", "工作经历", "项目经历",
    "实习经历", "专业技能", "个人优势", "求职意向", "自我评价", "技能特长",
    "基本信息", "基本资料", "个人信息", "联系方式", "毕业院校", "应聘职位",
)
NON_RESUME_STRONG_TERMS = (
    "待处理新招呼", "推荐顺序", "时间顺序", "仅沟通", "批量处理", "新招呼",
    "位牛人正在等您回复", "可以聊聊吗", "加载中",
)
LOCATION_PARTS = {
    "北京", "上海", "天津", "重庆", "广东", "广西", "海南", "福建", "浙江", "江苏",
    "安徽", "江西", "山东", "河南", "河北", "湖南", "湖北", "四川", "贵州", "云南",
    "陕西", "山西", "甘肃", "青海", "辽宁", "吉林", "黑龙江", "内蒙古", "宁夏",
    "新疆", "西藏", "香港", "澳门", "台湾", "深圳", "广州", "杭州", "南京", "苏州",
    "武汉", "长沙", "成都", "西安", "郑州", "青岛", "厦门", "合肥", "南昌", "济南",
    "汕尾", "佛山", "东莞", "珠海",
}


@dataclass
class OCRLine:
    text: str
    score: float = 0.0
    y: float = 0.5
    x: float = 0.0
    source: str = "ocr"
    width: float = 0.0
    height: float = 0.0


@dataclass
class ResumeRecord:
    archive: str
    source_file: str
    name: str = ""
    email: str = ""
    phone: str = ""
    name_score: int = 0
    email_score: int = 0
    phone_score: int = 0
    name_confidence: str = "低"
    email_confidence: str = "低"
    phone_confidence: str = ""
    status: str = "需人工复核"
    reason: str = ""
    review_required: bool = False
    review_reason: str = ""
    ocr_excerpt: str = ""
    file_hash: str = ""
    material_type: str = ""
    resume_score: int = 0
    non_resume_score: int = 0

    @property
    def total_score(self) -> int:
        return self.name_score + self.email_score + (15 if self.phone else 0)


def _default_progress(current: int, total: int, message: str) -> None:
    return None


def _confidence(score: int, high: int, medium: int) -> str:
    if score >= high:
        return "高"
    if score >= medium:
        return "中"
    return "低"


def _strip_excel_illegal_characters(text: str) -> str:
    """Remove characters forbidden by XML 1.0 / Excel worksheets."""
    cleaned: list[str] = []
    for char in text or "":
        codepoint = ord(char)
        if (
            codepoint in {0x09, 0x0A, 0x0D}
            or 0x20 <= codepoint <= 0xD7FF
            or 0xE000 <= codepoint <= 0xFFFD
            or 0x10000 <= codepoint <= 0x10FFFF
        ):
            cleaned.append(char)
    return "".join(cleaned)


def _clean_text(text: str) -> str:
    # PDF隐藏文本层偶尔包含 NUL、\x11 等不可见控制字符。它们不影响
    # PDF显示，却会让 openpyxl 在生成“识别明细”时直接中止整批任务。
    text = _strip_excel_illegal_characters(text or "")
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"\s+", " ", text).strip()
    return _strip_excel_illegal_characters(text)


def _compact(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    replacements = {
        "＠": "@", "﹫": "@", "。": ".", "．": ".", "，": ".", "、": ".",
        "﹒": ".", "·": ".", "：": ":", "；": ";", "（": "(", "）": ")",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return re.sub(r"\s+", "", text)


def normalize_email(raw: str) -> str:
    value = _compact(raw).strip(".,;:()[]{}<>\"'")
    value = re.sub(r"(?i)^mailto:", "", value)
    value = re.sub(r"(?i)c0m\b", "com", value)

    # 常见邮箱在简历里经常用信封图标代替“@”。OCR 会得到
    # 2802007247qq.com、17855348500163.com 等文本，因此必须根据已知域名
    # 恢复分隔符；这里只修复域名和顶级域，不擅自改动用户名。
    for pattern, domain in KNOWN_DOMAIN_PATTERNS:
        match = pattern.search(value)
        if not match:
            continue
        prefix = value[:match.start()].rstrip("@")
        local_match = re.search(r"[A-Za-z0-9][A-Za-z0-9._%+\-]{0,63}$", prefix)
        if not local_match:
            continue
        local = _repair_email_local(local_match.group(0))
        if local and ".." not in local and not local.startswith(".") and not local.endswith("."):
            return f"{local}@{domain}"

    match = EMAIL_PATTERN.search(value)
    if not match:
        return ""
    email = match.group(1).rstrip(".")
    local, domain = email.rsplit("@", 1)
    local = _repair_email_local(local)
    if ".." in local or local.startswith(".") or local.endswith("."):
        return ""
    if domain.startswith(".") or domain.endswith(".") or ".." in domain:
        return ""
    return f"{local}@{domain.lower()}"


def _repair_email_local(local: str) -> str:
    local = local.strip("._+-")
    phone_prefix = re.match(r"^(1[3-9](?:-?\d){9})(.+)$", local)
    if phone_prefix:
        phone_digits = re.sub(r"\D", "", phone_prefix.group(1))
        remainder = phone_prefix.group(2).lstrip("-_.")
        if len(phone_digits) == 11 and len(remainder) >= 3:
            local = remainder
    local = re.sub(r"^I(?=[a-z]{2}\d)", "l", local)
    local = re.sub(r"(?<=_)I(?=[a-z])", "l", local)
    return local


def normalize_phone(raw: str) -> str:
    value = unicodedata.normalize("NFKC", raw or "")
    value = (
        value.replace("—", "-")
        .replace("–", "-")
        .replace("－", "-")
        .replace("（", "(")
        .replace("）", ")")
    )
    value = re.sub(r"\(\s*(\+86|0086|86)\s*\)", r"\1", value)
    match = PHONE_PATTERN.search(value)
    if not match:
        return ""
    phone = re.sub(r"\D", "", match.group(1))
    if len(phone) != 11 or phone[0] != "1" or phone[1] not in "3456789":
        return ""
    return phone


def _phone_candidates(lines: Sequence[OCRLine]) -> list[tuple[str, int]]:
    found: dict[str, int] = {}
    strong_labels = (
        "手机", "手机号", "电话", "联系电话", "话:", "话：", "机:", "机：",
        "tel", "mobile", "phone",
    )
    generic_labels = ("联系方式", "联系")
    for index, line in enumerate(lines):
        windows = [line.text]
        if index + 1 < len(lines):
            windows.append(line.text + " " + lines[index + 1].text)
        for raw in windows:
            context = _clean_text(raw).lower()
            labelled = any(label in context for label in strong_labels + generic_labels)
            prepared = unicodedata.normalize("NFKC", raw)
            if labelled:
                prepared = prepared.translate(str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1"}))
            for match in PHONE_PATTERN.finditer(prepared):
                phone = re.sub(r"\D", "", match.group(1))
                local_start = max(0, match.start() - 20)
                local_end = min(len(prepared), match.end() + 10)
                local_context = prepared[local_start:local_end].lower()
                prefix_context = prepared[max(0, match.start() - 12):match.start()].lower()
                strongly_labelled = any(label in local_context for label in strong_labels)
                generically_labelled = any(label in local_context for label in generic_labels)
                phone_label_before = any(label in prefix_context for label in strong_labels)
                followed_by_at = bool(re.match(r"\s*@", prepared[match.end(1):]))
                if followed_by_at and not phone_label_before:
                    continue
                score = 60
                if strongly_labelled:
                    score += 25
                elif generically_labelled:
                    score += 12
                if "备用" in local_context:
                    score -= 8
                if line.y <= 0.45:
                    score += 8
                score += min(5, round(line.score * 5))
                found[phone] = max(score, found.get(phone, 0))
            for match in GLUED_PHONE_EMAIL_PATTERN.finditer(prepared):
                phone = match.group(1)
                local_start = max(0, match.start() - 20)
                local_context = prepared[local_start:min(len(prepared), match.end() + 10)].lower()
                score = 58
                if any(label in local_context for label in strong_labels):
                    score += 25
                elif any(label in local_context for label in generic_labels):
                    score += 12
                if line.y <= 0.45:
                    score += 8
                score += min(5, round(line.score * 5))
                found[phone] = max(score, found.get(phone, 0))
    return sorted(((phone, score) for phone, score in found.items()), key=lambda item: -item[1])


def _email_candidates(lines: Sequence[OCRLine]) -> list[tuple[str, int]]:
    found: dict[str, int] = {}
    for index, line in enumerate(lines):
        windows = [line.text]
        if index + 1 < len(lines):
            windows.append(line.text + " " + lines[index + 1].text)
        if index + 2 < len(lines):
            windows.append(line.text + " " + lines[index + 1].text + " " + lines[index + 2].text)
        for raw in windows:
            prepared = unicodedata.normalize("NFKC", raw)
            prepared = (
                prepared.replace("＠", "@")
                .replace("﹫", "@")
                .replace("。", ".")
                .replace("．", ".")
                .replace("，", ".")
                .replace("、", ".")
                .replace("﹒", ".")
            )
            prepared = re.sub(r"\s*@\s*", "@", prepared)
            prepared = re.sub(r"\s*\.\s*", ".", prepared)
            candidates: list[str] = []
            direct = EMAIL_PATTERN.findall(prepared)
            candidates.extend(direct)
            compact_prepared = re.sub(r"\s+", "", prepared)
            candidates.extend(EMAIL_PATTERN.findall(compact_prepared))
            # normalize_email 同时处理图标替代 @、c0m、缺失点号和字段断行。
            candidates.extend((prepared, compact_prepared))
            for candidate in candidates:
                email = normalize_email(candidate)
                if not email:
                    continue
                context = _clean_text(raw).lower()
                score = 45
                if any(domain in email.lower() for domain in KNOWN_DOMAINS):
                    score += 25
                if any(label in context for label in ("邮箱", "电子邮箱", "email", "e-mail", "mail")):
                    score += 20
                compact_context = re.sub(r"\s+", "", context)
                if "@" not in compact_context:
                    # 无 @ 的结果只有在命中已知域名后才会生成。带邮箱标签时可信度高；
                    # 无标签时保守降分，避免把普通编号误当邮箱。
                    score += 8 if any(label in context for label in ("邮箱", "email", "e-mail", "mail")) else -8
                if re.search(r"(?i)c0m\b", compact_context):
                    score += 4
                if line.y <= 0.45:
                    score += 8
                score += min(5, round(line.score * 5))
                if len(email) > 80:
                    score -= 25
                key = email.lower()
                found[key] = max(score, found.get(key, 0))
    return sorted(((email, score) for email, score in found.items()), key=lambda item: -item[1])


def _valid_name(name: str) -> bool:
    name = re.sub(r"\s+", "", name)
    if not re.fullmatch(r"[\u3400-\u9fff·]{2,5}", name):
        return False
    if name in NAME_BLACKLIST:
        return False
    if any(part in name for part in NAME_BAD_PARTS):
        return False
    if any(part in name for part in LOCATION_PARTS):
        return False
    if name.endswith(("省", "市", "区", "县", "州", "旗", "盟")):
        return False
    if name.startswith(tuple(COMPOUND_SURNAMES)):
        return True
    return name[0] in COMMON_SURNAMES


def _add_name_candidate(
    store: dict[str, int],
    raw_name: str,
    base_score: int,
    line: OCRLine | None = None,
) -> None:
    raw_name = unicodedata.normalize("NFKC", raw_name or "")
    raw_name = re.sub(r"[（(\[]\s*[A-Za-z][A-Za-z .'-]{0,30}\s*[）)\]]", "", raw_name)
    raw_name = re.sub(
        r"(?i)(?:[-—_/| ]*(?:AI|AIGC|Java|Python)?(?:前端|后端|全栈|算法|开发|测试|运维|产品)"
        r"(?:开发)?(?:工程师|经理)?).*$",
        "",
        raw_name,
    )
    name = re.sub(r"[\s:：|丨,，;；()（）\[\]【】]", "", raw_name)
    name = name.strip("-—_·")
    if len(name) >= 3 and name.endswith("的"):
        name = name[:-1]
    if len(name) >= 3 and name.endswith(("男", "女")):
        name = name[:-1]
    if not _valid_name(name):
        return
    score = base_score
    if line is not None:
        if line.y <= 0.18:
            score += 10
        elif line.y <= 0.35:
            score += 5
        score += min(4, round(line.score * 4))
        if line.height >= 0.025:
            score += 5
        elif line.height >= 0.016:
            score += 2
    if name[:2] in COMPOUND_SURNAMES or name[0] in COMMON_SURNAMES:
        score += 6
    store[name] = max(score, store.get(name, 0))


def _name_candidates(lines: Sequence[OCRLine], source_file: str) -> list[tuple[str, int]]:
    found: dict[str, int] = {}
    filename = Path(source_file).stem
    filename = re.sub(r"(?i)screenshot[_\-\d]+", "", filename)
    filename = re.sub(r"[\(\)（）\[\]【】\d_.]+", " ", filename)

    for match in re.finditer(
        r"([\u3400-\u9fff]{2,5})(?:[（(][A-Za-z .'-]+[）)])?(?:的)?(?:个人)?简历|"
        r"([\u3400-\u9fff]{2,5})(?:[（(][A-Za-z .'-]+[）)])?[-—_ ]+"
        r"(?:(?:AI|AIGC|Java|Python)[-—_ ]*)?(?:前端|后端|全栈|开发|工程师)",
        filename,
        re.IGNORECASE,
    ):
        _add_name_candidate(found, match.group(1) or match.group(2), 72)

    for index, line in enumerate(lines[:80]):
        text = _clean_text(line.text)
        compact = re.sub(r"\s+", "", text)
        if not compact:
            continue

        label_patterns = (
            r"(?:个人信息|基本信息|姓名|姓名为|姓名是|名字)\s*[:：|]?\s*([\u3400-\u9fff·]{2,5})",
            r"姓\s*名\s*[:：|]?\s*([\u3400-\u9fff·]{2,5})",
            r"^名\s*[:：|]?\s*([\u3400-\u9fff·]{2,5})",
        )
        for pattern in label_patterns:
            match = re.search(pattern, text)
            if match:
                _add_name_candidate(found, match.group(1), 100, line)

        title_patterns = (
            r"^([\u3400-\u9fff·]{2,5}?)(?:[（(][A-Za-z .'-]+[）)])?[-—_ ]*(?:的)?(?:个人)?简历",
            r"^([\u3400-\u9fff·]{2,4})[-—_]",
            r"^([\u3400-\u9fff·]{2,5})(?:[（(][A-Za-z .'-]+[）)])?[-—_ ]+"
            r"(?:(?:AI|AIGC|Java|Python)[-—_ ]*)?(?:前端|后端|全栈|开发|工程师|本科)",
            r"^\d{1,3}([\u3400-\u9fff·]{2,5})[-—_ ]+(?:前端|后端|全栈|开发|工程师|本科)",
            r"^(?:前端|后端|全栈|开发)[-—_ ]+([\u3400-\u9fff·]{2,5})(?:[-—_ ]|$)",
            r"^([\u3400-\u9fff·]{2,5}?)(?:(?:AI|AIGC|Java|Python)[-—_ ]*)?"
            r"(?:前端|后端|全栈|算法|嵌入式(?:软件)?|开发|测试|运维)(?:开发)?(?:工程师|经理)?",
            r"^([\u3400-\u9fff·]{2,4})/(?:[A-Za-z])",
            r"^([\u3400-\u9fff·]{2,5}?)[+一]?\d+年(?:前端|后端|全栈|开发|工作)",
            r"^([\u3400-\u9fff·]{2,5})[_-]\d{6,}",
            r"^([\u3400-\u9fff·]{2,5})(?:个人简历|求职简历)$",
        )
        for pattern in title_patterns:
            match = re.search(pattern, compact, re.IGNORECASE)
            if match:
                _add_name_candidate(found, match.group(1), 86, line)

        standalone = re.fullmatch(
            r"([\u3400-\u9fff·]{2,5})(?:(?:[（(][A-Za-z .'-]+[）)])|(?:/[A-Za-z][A-Za-z .'-]{1,30}))?",
            compact,
        )
        if standalone:
            base = 66 if index < 35 else 54
            if line.source in {"contact", "enhanced", "header"}:
                base += 5
            _add_name_candidate(found, standalone.group(1), base, line)

        if index < 30 and ("@" in compact or "邮箱" in compact or "电话" in compact):
            for token in re.findall(r"[\u3400-\u9fff·]{2,5}", compact):
                _add_name_candidate(found, token, 52, line)

    return sorted(((name, score) for name, score in found.items()), key=lambda item: -item[1])


def _boss_filename_name_hint(source_file: str) -> tuple[str, int]:
    """Read the explicit candidate label from a BOSS-style exported filename.

    Only the strict ``【职位】姓名 X年`` shape is accepted. Ordinary filenames do
    not influence recognition, so a project title or random folder label cannot
    silently replace a name found in the resume itself.
    """
    source_path = Path(source_file)
    if source_path.suffix.lower() != ".pdf":
        return "", 0
    stem = unicodedata.normalize("NFKC", source_path.stem)
    match = re.search(
        r"】\s*([\u3400-\u9fff·]{2,8}|[A-Za-z][A-Za-z .'-]{1,39})\s+"
        r"(?:\d+\s*年(?:以上|应届生)?|应届生)\s*$",
        stem,
        re.IGNORECASE,
    )
    if not match:
        return "", 0
    raw_name = re.sub(r"\s+", " ", match.group(1)).strip(" -—_·")
    if re.fullmatch(r"[\u3400-\u9fff·]{2,8}", raw_name):
        # The strict export pattern is more authoritative than the built-in
        # surname list and must also preserve rare surnames/characters.
        return raw_name, 125
    if re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,39}", raw_name):
        return raw_name, 125
    return "", 0


def parse_contact(lines: Sequence[OCRLine], source_file: str) -> tuple[str, int, str, int, str, int]:
    emails = _email_candidates(lines)
    phones = _phone_candidates(lines)
    names = _name_candidates(lines, source_file)
    email, email_score = emails[0] if emails else ("", 0)
    phone, phone_score = phones[0] if phones else ("", 0)
    name, name_score = names[0] if names else ("", 0)
    filename_name, filename_name_score = _boss_filename_name_hint(source_file)
    if filename_name_score > name_score:
        name, name_score = filename_name, filename_name_score
    return name, name_score, email, email_score, phone, phone_score


def _document_signals(lines: Sequence[OCRLine]) -> tuple[int, int, bool, bool]:
    compact_lines = [_compact(line.text).lower() for line in lines if _compact(line.text)]
    joined = "\n".join(compact_lines)
    resume_hits = {term for term in RESUME_STRONG_TERMS if term.lower() in joined}
    non_resume_hits = {term for term in NON_RESUME_STRONG_TERMS if term.lower() in joined}
    resume_score = len(resume_hits)
    non_resume_score = len(non_resume_hits) * 3
    if any(term in joined for term in ("工作经历", "项目经历", "实习经历")) and any(
        term in joined for term in ("教育经历", "教育背景", "毕业院校")
    ):
        resume_score += 2
    if any(term in joined for term in ("邮箱", "电子邮箱", "email", "e-mail")):
        resume_score += 1
    if any(term in joined for term in ("姓名", "个人信息", "基本信息")):
        resume_score += 1
    if len(compact_lines) <= 9 and any(term in joined for term in ("加载中", "渲染异常", "请尝试刷新")):
        non_resume_score += 4
    if "加载中" in joined:
        non_resume_score += 4
    if "聊天" in joined and any(term in joined for term in ("新招呼", "仅沟通", "批量处理")):
        non_resume_score += 5

    email_trace = any(term in joined for term in ("邮箱", "电子邮箱", "email", "e-mail", "mail"))
    if not email_trace:
        email_trace = any(pattern.search(re.sub(r"\s+", "", joined)) for pattern, _ in KNOWN_DOMAIN_PATTERNS)
    name_trace = any(term in joined for term in ("姓名", "个人信息", "基本信息", "个人简历", "求职简历"))
    return resume_score, non_resume_score, email_trace, name_trace


def _classify_record(record: ResumeRecord, lines: Sequence[OCRLine]) -> None:
    resume_score, non_resume_score, email_trace, name_trace = _document_signals(lines)
    record.resume_score = resume_score
    record.non_resume_score = non_resume_score

    strong_non_resume = non_resume_score >= 5 and resume_score < 3
    if strong_non_resume:
        record.name = ""
        record.email = ""
        record.phone = ""
        record.name_score = 0
        record.email_score = 0
        record.phone_score = 0
        record.name_confidence = "低"
        record.email_confidence = "低"
        record.phone_confidence = ""
        record.status = "未纳入-非简历"
        record.material_type = "非简历图片"
        record.reason = "页面为聊天列表、加载页或渲染异常页，不是可用简历"
        return

    if record.name and record.email and (record.name.startswith("官") or "奥" in record.name):
        # 低分辨率简历中“官/宫”“奥/奕”极易混淆；真实姓名也可能合法包含这些字，
        # 因此不擅自替换，只把原识别结果保留下来供极少量人工确认。
        record.status = "需人工复核"
        record.material_type = "姓名字形疑似混淆"
        record.review_required = True
        record.review_reason = "姓名包含OCR高风险相似字（如官/宫、奥/奕），为避免写错姓名需确认"
        record.reason = record.review_reason
        return

    if record.name and record.email:
        record.status = "已纳入"
        record.material_type = "有效简历"
        record.reason = "姓名和邮箱同时存在；手机号为可选项"
        review_parts: list[str] = []
        if record.name_score < 58:
            review_parts.append("姓名置信度较低")
        if record.email_score < 62:
            review_parts.append("邮箱置信度较低")
        if review_parts:
            record.review_required = True
            record.review_reason = "；".join(review_parts)
        return

    if not record.email:
        if (record.name or record.phone or resume_score >= 2) and not email_trace:
            record.status = "未纳入-信息不足"
            record.material_type = "信息不足（无有效邮箱）"
            if record.name and record.phone:
                record.reason = "识别到姓名和手机号，但材料中没有可用邮箱"
            elif record.name:
                record.reason = "识别到姓名，但材料中没有可用邮箱"
            else:
                record.reason = "属于简历，但没有可用的姓名和邮箱组合"
            return
        if not record.name and not record.phone and resume_score == 0:
            record.status = "未纳入-非简历"
            record.material_type = "非简历图片"
            record.reason = "未发现简历结构或候选人联系方式"
            return
        record.status = "需人工复核"
        record.material_type = "疑似字段识别失败"
        record.review_required = True
        record.review_reason = "图片中疑似存在邮箱字段，但未能可靠恢复"
        record.reason = record.review_reason
        return

    # 有邮箱但没有姓名：若页面明确存在姓名/简历结构，说明更可能是姓名解析失败；
    # 完全没有姓名线索时，归入信息不足，避免把错误姓名写进主表。
    if name_trace or resume_score >= 2:
        record.status = "需人工复核"
        record.material_type = "疑似字段识别失败"
        record.review_required = True
        record.review_reason = "图片中存在简历或姓名线索，但未能可靠识别姓名"
        record.reason = record.review_reason
    else:
        record.status = "未纳入-信息不足"
        record.material_type = "信息不足（无有效姓名）"
        record.reason = "识别到邮箱，但材料中没有可靠姓名"


def _result_to_lines(result, image_height: int, image_width: int, source: str) -> list[OCRLine]:
    if result is None:
        return []
    if hasattr(result, "txts"):
        texts = list(result.txts) if result.txts is not None else []
        scores = list(result.scores) if result.scores is not None else [0.0] * len(texts)
        boxes = list(result.boxes) if result.boxes is not None else []
    elif isinstance(result, tuple) and len(result) >= 1:
        raw = result[0] or []
        texts, scores, boxes = [], [], []
        for item in raw:
            if len(item) >= 2:
                boxes.append(item[0])
                texts.append(item[1][0])
                scores.append(float(item[1][1]))
    else:
        return []

    lines: list[OCRLine] = []
    for idx, text in enumerate(texts):
        if not text:
            continue
        score = float(scores[idx]) if idx < len(scores) else 0.0
        y, x, width, height = 0.5, 0.0, 0.0, 0.0
        if idx < len(boxes) and boxes[idx] is not None:
            try:
                box = np.asarray(boxes[idx], dtype=float)
                x = float(box[:, 0].min()) / max(1, image_width)
                y = float(box[:, 1].min()) / max(1, image_height)
                width = float(box[:, 0].max() - box[:, 0].min()) / max(1, image_width)
                height = float(box[:, 1].max() - box[:, 1].min()) / max(1, image_height)
            except Exception:
                pass
        lines.append(OCRLine(_clean_text(str(text)), score, y, x, source, width, height))
    lines.sort(key=lambda item: (round(item.y, 3), item.x))
    return lines


def _prepare_image(image: Image.Image, variant: str = "full") -> Image.Image:
    image = ImageOps.exif_transpose(image).convert("RGB")
    if variant in {"contact", "enhanced", "header"}:
        crop_top = 0 if variant in {"contact", "header"} else max(0, int(image.height * 0.04))
        crop_ratio = 0.44 if variant == "header" else 0.62
        crop_bottom = max(crop_top + 1, int(image.height * crop_ratio))
        image = image.crop((0, crop_top, image.width, crop_bottom))
    target_width = {"full": 1620, "contact": 2160, "enhanced": 2400, "header": 3000}.get(variant, 1620)
    if image.width < target_width:
        ratio = min(3.0, target_width / max(1, image.width))
        image = image.resize(
            (round(image.width * ratio), round(image.height * ratio)),
            Image.Resampling.LANCZOS,
        )
    if variant == "full":
        image = ImageEnhance.Contrast(image).enhance(1.06)
        image = ImageEnhance.Sharpness(image).enhance(1.08)
    elif variant == "contact":
        image = ImageEnhance.Contrast(image).enhance(1.12)
        image = ImageEnhance.Sharpness(image).enhance(1.22)
    elif variant == "enhanced":
        image = ImageOps.autocontrast(ImageOps.grayscale(image)).convert("RGB")
        image = ImageEnhance.Contrast(image).enhance(1.18)
        image = ImageEnhance.Sharpness(image).enhance(1.35)
    elif variant == "header":
        image = ImageOps.autocontrast(ImageOps.grayscale(image), cutoff=1).convert("RGB")
        image = ImageEnhance.Contrast(image).enhance(1.28)
        image = ImageEnhance.Sharpness(image).enhance(1.55)
    return image


class ResumeExtractor:
    def __init__(self, logger: logging.Logger):
        from rapidocr import RapidOCR

        self.logger = logger
        self.engine = RapidOCR()

    def ocr_pil(self, image: Image.Image, source: str) -> list[OCRLine]:
        prepared = _prepare_image(image, variant=source)
        result = self.engine(np.asarray(prepared))
        return _result_to_lines(result, prepared.height, prepared.width, source)

    def ocr_image_path(self, path: Path) -> list[OCRLine]:
        with Image.open(path) as image:
            full = self.ocr_pil(image.copy(), "full")
            name, name_score, email, email_score, phone, _ = parse_contact(full, path.name)
            if email and name and phone and name_score >= 78 and email_score >= 78:
                return full
            contact = self.ocr_pil(image.copy(), "contact")
            combined = _merge_lines(contact, full)
            name, name_score, email, email_score, _, _ = parse_contact(combined, path.name)
            if email and name and name_score >= 70 and email_score >= 70:
                return combined
            enhanced = self.ocr_pil(image.copy(), "enhanced")
            combined = _merge_lines(enhanced, contact, full)
            name, _, email, _, _, _ = parse_contact(combined, path.name)
            if name and email:
                return combined
            # 最后一轮只放大页首联系方式区域，专门处理浅色小字、邮箱图标和
            # 被页面缩放压小的姓名/邮箱。正常样本不会额外运行这一轮。
            header = self.ocr_pil(image.copy(), "header")
            return _merge_lines(header, enhanced, contact, full)

    def ocr_pdf(self, path: Path) -> list[OCRLine]:
        import fitz

        lines: list[OCRLine] = []
        doc = fitz.open(path)
        try:
            for page_index in range(min(len(doc), MAX_PDF_PAGES)):
                page = doc[page_index]
                text = page.get_text("text") or ""
                if text.strip():
                    parts = [_clean_text(part) for part in text.splitlines() if _clean_text(part)]
                    total = max(1, len(parts))
                    lines.extend(
                        OCRLine(part, 1.0, min(0.99, idx / total), 0.0, "pdf-text")
                        for idx, part in enumerate(parts)
                    )
                if page_index <= 1:
                    pix = page.get_pixmap(matrix=fitz.Matrix(2.0, 2.0), alpha=False)
                    mode = "RGB" if pix.n == 3 else "RGBA"
                    image = Image.frombytes(mode, (pix.width, pix.height), pix.samples).convert("RGB")
                    lines.extend(self.ocr_pil(image, "full"))
        finally:
            doc.close()
        return _merge_lines(lines)


def _merge_lines(*groups: Iterable[OCRLine]) -> list[OCRLine]:
    best: dict[str, OCRLine] = {}
    for group in groups:
        for line in group:
            key = _compact(line.text).lower()
            if not key:
                continue
            current = best.get(key)
            if current is None or line.score > current.score:
                best[key] = line
    return sorted(best.values(), key=lambda item: (round(item.y, 3), item.x))


def _docx_lines(path: Path) -> list[OCRLine]:
    from docx import Document

    doc = Document(path)
    texts: list[str] = []
    texts.extend(paragraph.text for paragraph in doc.paragraphs if paragraph.text.strip())
    for table in doc.tables:
        for row in table.rows:
            texts.append(" ".join(cell.text for cell in row.cells if cell.text.strip()))
    total = max(1, len(texts))
    return [
        OCRLine(_clean_text(text), 1.0, min(0.99, idx / total), 0.0, "docx-text")
        for idx, text in enumerate(texts)
        if _clean_text(text)
    ]


def _txt_lines(path: Path) -> list[OCRLine]:
    data = ""
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            data = path.read_text(encoding=encoding)
            break
        except Exception:
            continue
    texts = [_clean_text(line) for line in data.splitlines() if _clean_text(line)]
    total = max(1, len(texts))
    return [
        OCRLine(text, 1.0, min(0.99, idx / total), 0.0, "text")
        for idx, text in enumerate(texts)
    ]


def _file_sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as file_obj:
        for chunk in iter(lambda: file_obj.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_extract_one(zip_path: Path, target: Path, prefix: str) -> list[Path]:
    extracted: list[Path] = []
    with zipfile.ZipFile(zip_path) as archive:
        for index, info in enumerate(archive.infolist(), 1):
            if info.is_dir():
                continue
            raw_name = Path(info.filename.replace("\\", "/")).name
            suffix = Path(raw_name).suffix.lower()
            if not suffix:
                continue
            safe_stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(raw_name).stem)
            safe_stem = safe_stem[:100] or f"file_{index:04d}"
            destination = target / f"{prefix}_{index:04d}_{safe_stem}{suffix}"
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)
            extracted.append(destination)
    return extracted


def extract_archives(zip_paths: Sequence[Path], work_dir: Path, logger: logging.Logger) -> list[tuple[str, Path]]:
    units: list[tuple[str, Path]] = []
    nested: list[tuple[str, Path, int]] = []
    for archive_index, zip_path in enumerate(zip_paths, 1):
        archive_dir = work_dir / f"archive_{archive_index:03d}"
        archive_dir.mkdir(parents=True, exist_ok=True)
        extracted = _safe_extract_one(zip_path, archive_dir, f"a{archive_index:03d}")
        for path in extracted:
            if path.suffix.lower() == ".zip":
                nested.append((zip_path.name, path, 1))
            elif path.suffix.lower() in SUPPORTED_SUFFIXES:
                units.append((zip_path.name, path))

    while nested:
        archive_name, nested_path, depth = nested.pop(0)
        if depth > 2:
            continue
        nested_dir = nested_path.parent / f"{nested_path.stem}_nested"
        nested_dir.mkdir(parents=True, exist_ok=True)
        try:
            extracted = _safe_extract_one(nested_path, nested_dir, f"n{depth}")
        except zipfile.BadZipFile:
            logger.warning("无法解压嵌套ZIP：%s", nested_path.name)
            continue
        for path in extracted:
            if path.suffix.lower() == ".zip":
                nested.append((archive_name, path, depth + 1))
            elif path.suffix.lower() in SUPPORTED_SUFFIXES:
                units.append((archive_name, path))

    if len(units) > MAX_FILES_PER_RUN:
        raise RuntimeError(f"文件数量超过上限 {MAX_FILES_PER_RUN}，请分批处理。")
    return units


def _make_record(
    extractor: ResumeExtractor,
    archive_name: str,
    path: Path,
    logger: logging.Logger,
) -> ResumeRecord:
    record = ResumeRecord(archive=archive_name, source_file=path.name, file_hash=_file_sha1(path))
    try:
        suffix = path.suffix.lower()
        if suffix in IMAGE_SUFFIXES:
            lines = extractor.ocr_image_path(path)
        elif suffix == ".pdf":
            lines = extractor.ocr_pdf(path)
        elif suffix == ".docx":
            lines = _docx_lines(path)
        elif suffix == ".txt":
            lines = _txt_lines(path)
        else:
            record.reason = "不支持的文件格式"
            return record

        name, name_score, email, email_score, phone, phone_score = parse_contact(lines, path.name)
        record.name = name
        record.email = email
        record.phone = phone
        record.name_score = name_score
        record.email_score = email_score
        record.phone_score = phone_score
        record.name_confidence = _confidence(name_score, high=82, medium=58)
        record.email_confidence = _confidence(email_score, high=85, medium=58)
        record.phone_confidence = _confidence(phone_score, high=90, medium=65) if phone else ""
        record.ocr_excerpt = " | ".join(line.text for line in lines[:24])[:1200]

        _classify_record(record, lines)
    except Exception as exc:
        logger.exception("处理失败：%s", path)
        record.status = "需人工复核"
        record.review_required = True
        record.review_reason = f"处理失败：{type(exc).__name__}: {exc}"
        record.reason = f"处理失败：{type(exc).__name__}: {exc}"
    return record


def _mark_review(record: ResumeRecord, reason: str) -> None:
    record.review_required = True
    existing = [item for item in record.review_reason.split("；") if item]
    if reason not in existing:
        existing.append(reason)
    record.review_reason = "；".join(existing)


def _copy_missing_phone(target: ResumeRecord, source: ResumeRecord) -> None:
    if not target.phone and source.phone:
        target.phone = source.phone
        target.phone_score = source.phone_score
        target.phone_confidence = source.phone_confidence


def deduplicate(records: list[ResumeRecord]) -> list[ResumeRecord]:
    by_identity: dict[tuple[str, str], ResumeRecord] = {}
    for record in records:
        if record.status != "已纳入" or not record.name or not record.email:
            continue
        identity = (_compact(record.name), record.email.lower())
        current = by_identity.get(identity)
        if current is None:
            by_identity[identity] = record
            continue
        if record.total_score > current.total_score:
            _copy_missing_phone(record, current)
            current.status = "重复简历"
            current.reason = f"姓名和邮箱均相同，保留来源：{record.source_file}"
            by_identity[identity] = record
        else:
            _copy_missing_phone(current, record)
            record.status = "重复简历"
            record.reason = f"姓名和邮箱均相同，保留来源：{current.source_file}"

    included = list(by_identity.values())
    by_email: dict[str, list[ResumeRecord]] = {}
    for record in included:
        by_email.setdefault(record.email.lower(), []).append(record)
    for group in by_email.values():
        if len({_compact(record.name) for record in group}) > 1:
            for record in group:
                _mark_review(record, "相同邮箱对应不同姓名，请核对")
                record.status = "需人工复核"
                record.material_type = "邮箱身份冲突"
                record.reason = record.review_reason
    # 重名是正常现象；只有姓名和邮箱都相同才算重复。邮箱对应不同姓名时先不写入
    # 主名单，避免后续邮件把错误姓名发给候选人。
    included = [record for record in included if record.status == "已纳入"]
    return sorted(included, key=lambda item: (item.archive.lower(), item.source_file.lower()))


def _style_header(cells, fill_color: str = "17324D") -> None:
    fill = PatternFill("solid", fgColor=fill_color)
    for cell in cells:
        cell.fill = fill
        cell.font = Font(name="Microsoft YaHei", size=11, bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _excel_safe_value(value):
    if isinstance(value, str):
        return _strip_excel_illegal_characters(value)
    return value


def _append_excel_row(worksheet, values: Sequence[object]) -> None:
    """Final safety gate so one dirty source string cannot abort the workbook."""
    worksheet.append([_excel_safe_value(value) for value in values])


def write_excel(records: list[ResumeRecord], output_path: Path) -> int:
    included = deduplicate(records)
    review_records = [
        record for record in records
        if record.review_required and record.status != "重复简历"
    ]
    duplicate_records = [record for record in records if record.status == "重复简历"]
    excluded_records = [record for record in records if record.status.startswith("未纳入-")]
    non_resume_records = [record for record in excluded_records if record.status == "未纳入-非简历"]
    insufficient_records = [record for record in excluded_records if record.status == "未纳入-信息不足"]
    no_phone_records = [record for record in included if not record.phone]
    workbook = Workbook()
    main = workbook.active
    main.title = "姓名邮箱名单"
    main.sheet_view.showGridLines = False
    main.freeze_panes = "A2"
    _append_excel_row(main, ["姓名", "邮箱", "手机号"])
    for record in included:
        _append_excel_row(main, [record.name, record.email, record.phone or None])
    _style_header(main[1])
    main.row_dimensions[1].height = 28
    main.column_dimensions["A"].width = 18
    main.column_dimensions["B"].width = 38
    main.column_dimensions["C"].width = 20
    for row in main.iter_rows(min_row=2):
        row[0].alignment = Alignment(horizontal="center", vertical="center")
        row[1].alignment = Alignment(vertical="center")
        row[2].alignment = Alignment(horizontal="center", vertical="center")
        row[2].number_format = "@"
        for cell in row:
            cell.font = Font(name="Microsoft YaHei", size=10, color="1E293B")
    if included:
        table = Table(displayName="CandidateContactTable", ref=f"A1:C{len(included) + 1}")
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        main.add_table(table)
    else:
        main.auto_filter.ref = "A1:C1"

    detail = workbook.create_sheet("识别明细")
    detail.sheet_view.showGridLines = False
    detail.freeze_panes = "A2"
    detail_headers = [
        "压缩包", "源文件", "姓名", "邮箱", "手机号", "姓名置信度", "邮箱置信度",
        "手机号置信度", "是否需复核", "复核原因", "处理结果", "材料分类", "简历特征分",
        "非简历特征分", "说明", "OCR片段",
    ]
    _append_excel_row(detail, detail_headers)
    for record in records:
        _append_excel_row(detail, [
            record.archive,
            record.source_file,
            record.name,
            record.email,
            record.phone or None,
            record.name_confidence,
            record.email_confidence,
            record.phone_confidence,
            "是" if record.review_required else "否",
            record.review_reason,
            record.status,
            record.material_type,
            record.resume_score,
            record.non_resume_score,
            record.reason,
            record.ocr_excerpt,
        ])
    _style_header(detail[1], "246B86")
    detail.auto_filter.ref = f"A1:P{max(1, len(records) + 1)}"
    widths = {
        "A": 24, "B": 36, "C": 14, "D": 34, "E": 18, "F": 13,
        "G": 13, "H": 15, "I": 13, "J": 34, "K": 18, "L": 24, "M": 13,
        "N": 15, "O": 42, "P": 80,
    }
    for col, width in widths.items():
        detail.column_dimensions[col].width = width
    for row in detail.iter_rows(min_row=2):
        for cell in row:
            cell.font = Font(name="Microsoft YaHei", size=9, color="334155")
            cell.alignment = Alignment(vertical="top", wrap_text=(cell.column in {10, 12, 15, 16}))
        row[4].number_format = "@"

    no_phone = workbook.create_sheet("无手机号名单")
    no_phone.sheet_view.showGridLines = False
    no_phone.freeze_panes = "A2"
    _append_excel_row(no_phone, ["姓名", "邮箱", "源文件"])
    for record in no_phone_records:
        _append_excel_row(no_phone, [record.name, record.email, record.source_file])
    _style_header(no_phone[1], "7C3E00")
    no_phone.auto_filter.ref = f"A1:C{max(1, len(no_phone_records) + 1)}"
    no_phone.column_dimensions["A"].width = 18
    no_phone.column_dimensions["B"].width = 38
    no_phone.column_dimensions["C"].width = 42

    excluded_sheet = workbook.create_sheet("未纳入材料")
    excluded_sheet.sheet_view.showGridLines = False
    excluded_sheet.freeze_panes = "A2"
    _append_excel_row(
        excluded_sheet,
        ["分类", "源文件", "姓名", "邮箱", "手机号", "未纳入原因"],
    )
    for record in excluded_records:
        _append_excel_row(excluded_sheet, [
            record.material_type,
            record.source_file,
            record.name,
            record.email,
            record.phone or None,
            record.reason,
        ])
    _style_header(excluded_sheet[1], "475569")
    excluded_sheet.auto_filter.ref = f"A1:F{max(1, len(excluded_records) + 1)}"
    for col, width in {"A": 28, "B": 42, "C": 18, "D": 38, "E": 18, "F": 54}.items():
        excluded_sheet.column_dimensions[col].width = width

    review_sheet = workbook.create_sheet("人工复核名单")
    review_sheet.sheet_view.showGridLines = False
    review_sheet.freeze_panes = "A2"
    _append_excel_row(review_sheet, ["源文件", "姓名", "邮箱", "手机号", "复核原因"])
    for record in review_records:
        _append_excel_row(review_sheet, [
            record.source_file, record.name, record.email, record.phone or None, record.review_reason,
        ])
    _style_header(review_sheet[1], "9A5B13")
    review_sheet.auto_filter.ref = f"A1:E{max(1, len(review_records) + 1)}"
    for col, width in {"A": 42, "B": 18, "C": 38, "D": 18, "E": 46}.items():
        review_sheet.column_dimensions[col].width = width

    duplicate_sheet = workbook.create_sheet("重复简历")
    duplicate_sheet.sheet_view.showGridLines = False
    duplicate_sheet.freeze_panes = "A2"
    _append_excel_row(duplicate_sheet, ["源文件", "姓名", "邮箱", "手机号", "重复依据"])
    for record in duplicate_records:
        _append_excel_row(duplicate_sheet, [
            record.source_file, record.name, record.email, record.phone or None, record.reason,
        ])
    _style_header(duplicate_sheet[1], "7F1D1D")
    duplicate_sheet.auto_filter.ref = f"A1:E{max(1, len(duplicate_records) + 1)}"
    for col, width in {"A": 42, "B": 18, "C": 38, "D": 18, "E": 46}.items():
        duplicate_sheet.column_dimensions[col].width = width

    summary = workbook.create_sheet("运行摘要")
    summary.sheet_view.showGridLines = False
    _append_excel_row(summary, ["项目", "数量/说明"])
    _style_header(summary[1])
    rows = [
        ("处理文件", len(records)),
        ("最终名单", len(included)),
        ("真正需人工复核", len(review_records)),
        ("未纳入-非简历图片", len(non_resume_records)),
        ("未纳入-信息不足", len(insufficient_records)),
        ("重复简历", len(duplicate_records)),
        ("无手机号码名单", len(no_phone_records)),
        ("生成时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("重要说明", "姓名和邮箱是进入最终名单的必要字段；手机号可为空。非简历和信息不足材料会单独归档，不再混入人工复核。重复简历仅按文件内容完全相同，或姓名和邮箱同时相同判定；同名不同邮箱不算重复。"),
    ]
    for row in rows:
        _append_excel_row(summary, row)
    summary.column_dimensions["A"].width = 24
    summary.column_dimensions["B"].width = 90
    for row in summary.iter_rows(min_row=2):
        row[0].font = Font(name="Microsoft YaHei", bold=True, color="475569")
        row[1].font = Font(name="Microsoft YaHei", color="334155")
        row[1].alignment = Alignment(wrap_text=True, vertical="top")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output_path)

    check = load_workbook(output_path, read_only=False, data_only=False)
    try:
        check_sheet = check["姓名邮箱名单"]
        actual = list(check_sheet.iter_rows(min_row=2, values_only=True))
        if len(actual) != len(included):
            raise RuntimeError("Excel复核失败：写入行数不一致。")
        identities = []
        for name, email, phone in actual:
            if not name or not email or not normalize_email(str(email)):
                raise RuntimeError(f"Excel复核失败：发现无效记录 {name!r}, {email!r}")
            if phone and normalize_phone(str(phone)) != str(phone):
                raise RuntimeError(f"Excel复核失败：发现无效手机号 {phone!r}")
            identities.append((_compact(str(name)), str(email).lower()))
        if len(identities) != len(set(identities)):
            raise RuntimeError("Excel复核失败：仍存在姓名和邮箱均相同的重复记录。")
        if check["无手机号名单"].max_row - 1 != len(no_phone_records):
            raise RuntimeError("Excel复核失败：无手机号名单数量不一致。")
        if check["人工复核名单"].max_row - 1 != len(review_records):
            raise RuntimeError("Excel复核失败：人工复核名单数量不一致。")
        if check["未纳入材料"].max_row - 1 != len(excluded_records):
            raise RuntimeError("Excel复核失败：未纳入材料数量不一致。")
        if check["重复简历"].max_row - 1 != len(duplicate_records):
            raise RuntimeError("Excel复核失败：重复简历数量不一致。")
    finally:
        check.close()
    return len(included)


def _review_file_component(value: str, fallback: str, max_length: int) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value or "")
    value = re.sub(r"\s+", "_", value).strip(" ._")
    return (value or fallback)[:max_length]


def _copy_review_files(
    records: Sequence[ResumeRecord],
    source_paths: dict[int, Path],
    output_dir: Path,
    timestamp: str,
    logger: logging.Logger,
) -> tuple[Path | None, int]:
    review_records = [
        record for record in records
        if record.review_required and record.status != "重复简历"
    ]
    if not review_records:
        return None, 0

    review_dir = output_dir / f"人工复核图片_{timestamp}"
    review_dir.mkdir(parents=True, exist_ok=True)
    manifest_lines = [
        "人工复核原文件说明",
        "====================",
        f"需人工复核：{len(review_records)} 个",
        "本文件夹保存需要人工核对的原始简历文件；具体原因同时记录在 Excel 的“人工复核名单”工作表。",
        "",
    ]
    copied = 0
    for index, record in enumerate(review_records, 1):
        source = source_paths.get(id(record))
        if source is None or not source.exists():
            logger.error("人工复核原文件不存在：%s", record.source_file)
            manifest_lines.append(
                f"{index:03d}. [复制失败] {record.source_file} | {record.review_reason or record.reason}"
            )
            continue

        person = _review_file_component(record.name, "姓名未识别", 16)
        archive = _review_file_component(Path(record.archive).stem, "压缩包", 24)
        source_stem = _review_file_component(source.stem, f"文件{index:03d}", 64)
        suffix = source.suffix.lower()
        filename = f"{index:03d}_{person}_{archive}_{source_stem}{suffix}"
        destination = review_dir / filename
        collision = 2
        while destination.exists():
            destination = review_dir / f"{Path(filename).stem}_{collision}{suffix}"
            collision += 1
        try:
            shutil.copy(source, destination)
        except Exception:
            logger.exception("复制人工复核原文件失败：%s", source)
            manifest_lines.append(
                f"{index:03d}. [复制失败] {record.source_file} | {record.review_reason or record.reason}"
            )
            continue
        copied += 1
        manifest_lines.append(
            f"{index:03d}. {destination.name} | 姓名：{record.name or '未识别'} | "
            f"邮箱：{record.email or '未识别'} | 原因：{record.review_reason or record.reason or '需人工核对'}"
        )

    (review_dir / "人工复核说明.txt").write_text(
        "\n".join(manifest_lines) + "\n",
        encoding="utf-8-sig",
    )
    logger.info("人工复核原文件已整理：%d/%d，目录：%s", copied, len(review_records), review_dir)
    return review_dir, copied


def _copy_excluded_files(
    records: Sequence[ResumeRecord],
    source_paths: dict[int, Path],
    output_dir: Path,
    timestamp: str,
    logger: logging.Logger,
) -> tuple[Path | None, int]:
    excluded_records = [record for record in records if record.status.startswith("未纳入-")]
    if not excluded_records:
        return None, 0

    root = output_dir / f"未纳入材料_{timestamp}"
    folder_names = {
        "未纳入-非简历": "01_非简历图片",
        "未纳入-信息不足": "02_信息不足_无有效姓名邮箱",
    }
    manifest_lines = [
        "未纳入材料说明",
        "================",
        f"共 {len(excluded_records)} 个。非简历图片和缺少有效姓名/邮箱的材料不会写入主名单，也不会混入人工复核。",
        "",
    ]
    copied = 0
    for index, record in enumerate(excluded_records, 1):
        source = source_paths.get(id(record))
        if source is None or not source.exists():
            logger.error("未纳入原文件不存在：%s", record.source_file)
            manifest_lines.append(f"{index:03d}. [复制失败] {record.source_file} | {record.reason}")
            continue
        target_dir = root / folder_names.get(record.status, "03_其他未纳入材料")
        target_dir.mkdir(parents=True, exist_ok=True)
        person = _review_file_component(record.name, "姓名未识别", 16)
        source_stem = _review_file_component(source.stem, f"文件{index:03d}", 72)
        suffix = source.suffix.lower()
        destination = target_dir / f"{index:03d}_{person}_{source_stem}{suffix}"
        collision = 2
        while destination.exists():
            destination = target_dir / f"{index:03d}_{person}_{source_stem}_{collision}{suffix}"
            collision += 1
        try:
            shutil.copy(source, destination)
        except Exception:
            logger.exception("复制未纳入原文件失败：%s", source)
            manifest_lines.append(f"{index:03d}. [复制失败] {record.source_file} | {record.reason}")
            continue
        copied += 1
        manifest_lines.append(
            f"{index:03d}. [{record.material_type}] {destination.name} | "
            f"姓名：{record.name or '未识别'} | 邮箱：{record.email or '未识别'} | "
            f"手机号：{record.phone or '未识别'} | 原因：{record.reason}"
        )

    root.mkdir(parents=True, exist_ok=True)
    (root / "未纳入材料说明.txt").write_text(
        "\n".join(manifest_lines) + "\n",
        encoding="utf-8-sig",
    )
    logger.info("未纳入材料已分类整理：%d/%d，目录：%s", copied, len(excluded_records), root)
    return root, copied


def process_archives(
    zip_paths: Sequence[Path],
    output_dir: Path,
    log_dir: Path,
    progress_callback: ProgressCallback | None = None,
    cancel_event=None,
) -> dict:
    """识别简历包。cancel_event 置位后在当前文件处理完即中断，
    已识别的记录照常去重、生成 Excel 与明细 JSON 并返回（cancelled=True）。"""
    progress = progress_callback or _default_progress
    zip_paths = [Path(path).resolve() for path in zip_paths]
    if not zip_paths:
        raise ValueError("没有选择ZIP压缩包。")
    for path in zip_paths:
        if not path.exists() or path.suffix.lower() != ".zip":
            raise ValueError(f"不是有效ZIP文件：{path}")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"运行日志_{timestamp}.log"
    logger = logging.getLogger(f"resume_extractor_{timestamp}")
    logger.setLevel(logging.INFO)
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.handlers.clear()
    logger.addHandler(handler)

    work_dir = log_dir / f"temp_{timestamp}"
    work_dir.mkdir(parents=True, exist_ok=True)
    result_json = log_dir / f"识别明细_{timestamp}.json"
    try:
        progress(0, 1, "正在解压压缩包……")
        units = extract_archives(zip_paths, work_dir, logger)
        if not units:
            raise RuntimeError("压缩包内未发现可处理的图片、PDF、DOCX或TXT文件。")
        logger.info("发现可处理文件 %d 个", len(units))

        progress(0, len(units), "正在初始化本地OCR模型……")
        extractor = ResumeExtractor(logger)
        records: list[ResumeRecord] = []
        source_paths: dict[int, Path] = {}
        seen_hashes: dict[str, ResumeRecord] = {}
        cancelled = False
        for index, (archive_name, path) in enumerate(units, 1):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                logger.info("用户中断识别，已处理 %d/%d 个文件", len(records), len(units))
                break
            progress(index - 1, len(units), f"正在识别 {index}/{len(units)}：{path.name}")
            record = _make_record(extractor, archive_name, path, logger)
            if record.file_hash in seen_hashes:
                record.status = "重复简历"
                record.review_required = False
                record.review_reason = ""
                record.reason = f"文件内容完全重复，首个来源：{seen_hashes[record.file_hash].source_file}"
            else:
                seen_hashes[record.file_hash] = record
            records.append(record)
            source_paths[id(record)] = path
            logger.info(
                "%s | %s | %s | %s | %s | %s",
                record.source_file,
                record.name,
                record.email,
                record.phone,
                record.status,
                record.reason,
            )

        progress(len(records), len(units),
                 "已中断，正在整理已提取结果……" if cancelled
                 else "正在去重、生成并复核Excel……")
        output_dir.mkdir(parents=True, exist_ok=True)
        preliminary = deduplicate(records)
        expected_count = len(preliminary)
        output_path = output_dir / f"简历姓名邮箱名单_{expected_count}人_{timestamp}.xlsx"
        final_count = write_excel(records, output_path)
        if final_count != expected_count:
            corrected = output_dir / f"简历姓名邮箱名单_{final_count}人_{timestamp}.xlsx"
            output_path.replace(corrected)
            output_path = corrected

        if cancelled:
            # 中断时跳过原文件分类整理，尽快把已提取结果交回界面
            review_folder, review_copied = output_dir, 0
            excluded_folder, excluded_copied = output_dir, 0
            result_json.write_text(
                json.dumps([asdict(record) for record in records],
                           ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            progress(len(records), len(units),
                     f"已中断：识别了 {len(records)}/{len(units)} 份")
            final_records = deduplicate(records)
            return {
                "output_path": str(output_path),
                "log_path": str(log_path),
                "detail_json": str(result_json),
                "processed_files": len(records),
                "total_files": len(units),
                "cancelled": True,
                "included": final_count,
                "review": sum(
                    record.review_required and record.status != "重复简历"
                    for record in records
                ),
                "review_folder": "",
                "review_copied": 0,
                "excluded": sum(
                    record.status.startswith("未纳入-") for record in records),
                "non_resume": sum(
                    record.status == "未纳入-非简历" for record in records),
                "insufficient": sum(
                    record.status == "未纳入-信息不足" for record in records),
                "excluded_folder": "",
                "excluded_copied": 0,
                "duplicate": sum(
                    record.status == "重复简历" for record in records),
                "no_phone": sum(not record.phone for record in final_records),
            }
        progress(len(units), len(units), "正在整理人工复核原文件……")
        review_folder, review_copied = _copy_review_files(
            records,
            source_paths,
            output_dir,
            timestamp,
            logger,
        )
        progress(len(units), len(units), "正在分类整理非简历和信息不足材料……")
        excluded_folder, excluded_copied = _copy_excluded_files(
            records,
            source_paths,
            output_dir,
            timestamp,
            logger,
        )

        result_json.write_text(
            json.dumps([asdict(record) for record in records], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        progress(len(units), len(units), f"完成：生成 {final_count} 条有效记录")
        final_records = deduplicate(records)
        return {
            "output_path": str(output_path),
            "log_path": str(log_path),
            "detail_json": str(result_json),
            "processed_files": len(records),
            "total_files": len(units),
            "cancelled": False,
            "included": final_count,
            "review": sum(
                record.review_required and record.status != "重复简历" for record in records
            ),
            "review_folder": str(review_folder) if review_folder else "",
            "review_copied": review_copied,
            "excluded": sum(record.status.startswith("未纳入-") for record in records),
            "non_resume": sum(record.status == "未纳入-非简历" for record in records),
            "insufficient": sum(record.status == "未纳入-信息不足" for record in records),
            "excluded_folder": str(excluded_folder) if excluded_folder else "",
            "excluded_copied": excluded_copied,
            "duplicate": sum(record.status == "重复简历" for record in records),
            "no_phone": sum(not record.phone for record in final_records),
        }
    finally:
        logger.removeHandler(handler)
        handler.close()
        shutil.rmtree(work_dir, ignore_errors=True)
