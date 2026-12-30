"""Excel 名单导入：列名自动识别、导入前预览分类、确认后写入。

兼容旧 auto_email 的 recipients.xlsx 列（是否已发送/发送日期/发送结果/
失败原因/是否重复数据），以便把历史发送状态迁移进来，避免重复发送。
分类思路复用旧 send_emails.py 的 scan_recipients，并增加跨邮箱去重与勿扰。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .db import Database, normalize_email

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")

COLUMN_ALIASES = {
    "name": ("姓名", "候选人", "候选人姓名", "name", "名字"),
    "email": ("邮箱", "电子邮箱", "邮件", "email", "e-mail", "mail"),
    "phone": ("手机号", "手机", "电话", "联系电话", "phone", "mobile", "tel"),
    "legacy_sent": ("是否已发送",),
    "legacy_sent_date": ("发送日期",),
    "legacy_result": ("发送结果",),
    "legacy_error": ("失败原因",),
    "legacy_duplicate": ("是否重复数据",),
}

# 预览分类 -> 中文名
CATEGORY_LABELS = {
    "pending": "正常待发送",
    "sent": "已发送（旧表迁移）",
    "failed_permanent": "永久失败（旧表迁移）",
    "failed_transient": "临时失败（旧表迁移）",
    "duplicate": "重复",
    "conflict": "与另一邮箱冲突",
    "invalid": "无效",
    "blocked": "勿扰名单",
}


@dataclass
class RawRow:
    name: str = ""
    email: str = ""
    phone: str = ""
    legacy_sent: str = ""
    legacy_sent_date: str = ""
    legacy_result: str = ""
    legacy_error: str = ""
    legacy_duplicate: str = ""
    # Excel 其他列（职位/城市/公司/面试时间等任意列名）保留为模板变量数据
    extra: dict = field(default_factory=dict)


@dataclass
class ClassifiedRow:
    raw: RawRow
    category: str
    reason: str = ""
    overwrite: bool = False  # 本邮箱已有记录，确认后按新文件覆盖


@dataclass
class ImportPreview:
    rows: list[ClassifiedRow] = field(default_factory=list)
    # 三级去重提示（不阻止导入）：同手机号不同邮箱 / 同姓名不同邮箱
    phone_warnings: int = 0
    name_warnings: int = 0
    overwrite_count: int = 0
    existing_count: int = 0  # 本邮箱已存在（未选覆盖时按重复跳过）

    @property
    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for row in self.rows:
            result[row.category] = result.get(row.category, 0) + 1
        return result

    def summary_text(self) -> str:
        counts = self.counts
        lines = [f"共读取 {len(self.rows)} 行："]
        for key, label in CATEGORY_LABELS.items():
            if counts.get(key):
                lines.append(f"· {label}：{counts[key]}")
        extra_cols: list[str] = []
        for row in self.rows:
            for key in row.raw.extra:
                if key not in extra_cols:
                    extra_cols.append(key)
        custom = [c for c in extra_cols
                  if c.lower() not in {a.lower() for aliases in
                                       (COLUMN_ALIASES["name"], COLUMN_ALIASES["email"],
                                        COLUMN_ALIASES["phone"]) for a in aliases}]
        if custom:
            lines.append(
                "· 自定义变量列：" + "、".join(custom)
                + "（模板里写 {列名} 即可，如 {" + custom[0] + "}）")
        if self.overwrite_count:
            lines.append(
                f"· 其中覆盖原记录：{self.overwrite_count} 人"
                "（姓名/手机号/变量列与状态按新文件更新；新文件是待发送的，"
                "覆盖后会重新进入待发送，可能重复发送）")
        if self.phone_warnings:
            lines.append(
                f"⚠ 同手机号、不同邮箱：{self.phone_warnings} 人"
                "（可能是同一人换了邮箱，警告不阻止导入，请留意是否重复打扰）"
            )
        if self.name_warnings:
            lines.append(
                f"· 同姓名、不同邮箱：{self.name_warnings} 人"
                "（仅提示，同名不同人很常见，不阻止导入）"
            )
        return "\n".join(lines)


def valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match(normalize_email(email)))


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def parse_excel(path: Path) -> list[RawRow]:
    """读取 Excel 第一张含姓名/邮箱列的工作表（旧表的工作表名为「收件人」）。"""
    from openpyxl import load_workbook

    workbook = load_workbook(Path(path), read_only=True, data_only=True)
    try:
        best: tuple[int, object, dict[str, int]] | None = None
        for sheet in workbook.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            if not rows:
                continue
            header = [_cell_text(c).lower() for c in rows[0]]
            mapping: dict[str, int] = {}
            for field_name, aliases in COLUMN_ALIASES.items():
                for idx, title in enumerate(header):
                    if title in [a.lower() for a in aliases]:
                        mapping[field_name] = idx
                        break
            score = ("email" in mapping) * 2 + ("name" in mapping)
            if best is None or score > best[0]:
                best = (score, rows, mapping)
        if best is None or "email" not in best[2]:
            raise ValueError(
                "没有找到「邮箱」列。请确认表格第一行有列名：姓名、邮箱、手机号。"
            )
        _, rows, mapping = best
        original_header = [_cell_text(c) for c in rows[0]]
        legacy_idx = {mapping[k] for k in mapping if k.startswith("legacy_")}
        result: list[RawRow] = []
        for values in rows[1:]:
            if values is None or all(v is None or str(v).strip() == "" for v in values):
                continue

            def get(field_name: str) -> str:
                idx = mapping.get(field_name)
                if idx is None or idx >= len(values):
                    return ""
                return _cell_text(values[idx])

            extra: dict[str, str] = {}
            for idx, title in enumerate(original_header):
                if not title or idx in legacy_idx or idx >= len(values):
                    continue
                value = _cell_text(values[idx])
                if title not in extra or value:
                    extra[title] = value
            result.append(
                RawRow(
                    name=get("name"),
                    email=get("email"),
                    phone=get("phone"),
                    legacy_sent=get("legacy_sent"),
                    legacy_sent_date=get("legacy_sent_date"),
                    legacy_result=get("legacy_result"),
                    legacy_error=get("legacy_error"),
                    legacy_duplicate=get("legacy_duplicate"),
                    extra=extra,
                )
            )
        return result
    finally:
        workbook.close()


_PERMANENT_HINTS = (
    "user not found", "no such user", "mailbox not found", "invalid recipient",
    "recipient address rejected", "does not exist", "unknown user", "550", "551",
    "553", "554",
)


def classify_legacy_failure(error_text: str) -> str:
    text = (error_text or "").lower()
    if any(hint in text for hint in _PERMANENT_HINTS):
        return "failed_permanent"
    return "failed_transient"


def _normalize_phone(value: object) -> str:
    digits = re.sub(r"\D", "", str(value or ""))
    if digits.startswith("86") and len(digits) == 13:
        digits = digits[2:]
    return digits


def classify_rows(db: Database, slot: str, raw_rows: list[RawRow],
                  overwrite_existing: bool = False) -> ImportPreview:
    """导入前分类（不写库）。顺序：无效 → 勿扰 → 文件内重复 → 本邮箱已存在
    → 另一邮箱冲突 → 旧表状态迁移 → 待发送。

    三级去重：同邮箱硬阻止（duplicate/conflict）；同手机号不同邮箱警告计数；
    同姓名不同邮箱提示计数。后两级不阻止导入，只在预览明示。
    """
    preview = ImportPreview()
    seen_in_file: dict[str, str] = {}  # email_norm -> 首现姓名
    phone_to_emails: dict[str, set[str]] = {}
    name_to_emails: dict[str, set[str]] = {}
    for row in db.phone_name_index():
        phone = _normalize_phone(row["phone"])
        if phone:
            phone_to_emails.setdefault(phone, set()).add(row["email_norm"])
        name_key = str(row["name"] or "").strip()
        if name_key:
            name_to_emails.setdefault(name_key, set()).add(row["email_norm"])

    def note_warnings(raw: RawRow, email_norm: str) -> None:
        phone = _normalize_phone(raw.phone)
        if phone:
            known = phone_to_emails.get(phone, set())
            if known and email_norm not in known:
                preview.phone_warnings += 1
            phone_to_emails.setdefault(phone, set()).add(email_norm)
        name_key = raw.name.strip()
        if name_key:
            known = name_to_emails.get(name_key, set())
            if known and email_norm not in known:
                preview.name_warnings += 1
            name_to_emails.setdefault(name_key, set()).add(email_norm)
    for raw in raw_rows:
        email_norm = normalize_email(raw.email)
        name = raw.name.strip()
        if not email_norm or not valid_email(email_norm):
            preview.rows.append(ClassifiedRow(raw, "invalid", "邮箱为空或格式不正确"))
            continue
        if not name:
            preview.rows.append(ClassifiedRow(raw, "invalid", "姓名为空"))
            continue
        if db.is_do_not_contact(email_norm):
            preview.rows.append(ClassifiedRow(raw, "blocked", "在勿扰名单中，永不发送"))
            continue
        if email_norm in seen_in_file:
            reason = (
                "文件内重复（姓名和邮箱相同）"
                if seen_in_file[email_norm] == name
                else "文件内相同邮箱对应不同姓名，请核对"
            )
            preview.rows.append(ClassifiedRow(raw, "duplicate", reason))
            continue
        seen_in_file[email_norm] = name
        existing = db.find_recipient(slot, email_norm)
        overwrite = False
        existing_label = ""
        if existing is not None:
            from .db import STATUS_LABELS

            existing_label = STATUS_LABELS.get(
                existing["status"], existing["status"])
            if not overwrite_existing:
                preview.existing_count += 1
                preview.rows.append(
                    ClassifiedRow(
                        raw, "duplicate",
                        f"本邮箱名单已存在（当前状态：{existing_label}）",
                    )
                )
                continue
            overwrite = True
        other = None if overwrite else db.find_other_slot_recipient(slot, email_norm)
        if other is not None:
            preview.rows.append(
                ClassifiedRow(
                    raw, "conflict",
                    f"另一个邮箱已有此收件人，避免重复打扰，不进入待发送",
                )
            )
            continue
        if raw.legacy_duplicate.strip() == "是":
            preview.rows.append(ClassifiedRow(raw, "duplicate", "旧表标记为重复数据"))
            continue
        result_text = raw.legacy_result.strip()
        if raw.legacy_sent.strip() == "是" or "已接受" in result_text or "成功" in result_text:
            category, reason = "sent", "旧表显示已发送，迁移后不重复发"
        elif raw.legacy_error.strip() or result_text.startswith("失败"):
            category = classify_legacy_failure(raw.legacy_error or result_text)
            reason = f"旧表发送失败：{(raw.legacy_error or result_text)[:120]}"
        else:
            category, reason = "pending", ""
            note_warnings(raw, email_norm)
        if overwrite:
            preview.overwrite_count += 1
            reason = f"覆盖原记录（原状态：{existing_label}）" + (
                f"；{reason}" if reason else "")
        preview.rows.append(ClassifiedRow(raw, category, reason, overwrite))
    return preview


def commit_import(
    db: Database, slot: str, preview: ImportPreview, source: str = "Excel导入"
) -> dict[str, int]:
    """确认后写入。重复/无效/冲突/勿扰也落库留痕（可清理），但不进入待发送。

    写入前自动备份数据库（Backup 子文件夹，保留最近 7 份）。
    """
    if preview.rows:
        db.auto_backup("before-import")
    import uuid as _uuid
    batch = _uuid.uuid4().hex[:16]
    inserted: dict[str, int] = {}
    for row in preview.rows:
        if not normalize_email(row.raw.email):
            continue
        status = row.category
        fail_kind = ""
        if status == "failed_permanent":
            fail_kind = "permanent"
        elif status == "failed_transient":
            fail_kind = "transient"
        write = db.upsert_recipient if row.overwrite else db.insert_recipient
        rid = write(
            slot=slot,
            name=row.raw.name,
            email=row.raw.email,
            phone=row.raw.phone,
            status=status,
            source=source,
            fail_kind=fail_kind,
            fail_reason=row.reason,
            sent_at=row.raw.legacy_sent_date.strip() if status == "sent" else "",
            import_batch=batch,
            extra=row.raw.extra,
        )
        if rid is not None:
            inserted[status] = inserted.get(status, 0) + 1
            if row.overwrite:
                inserted["overwritten"] = inserted.get("overwritten", 0) + 1
    if inserted.get("pending"):
        db.set_last_import_batch(slot, batch)
    return inserted


def parse_email_list_file(path: Path) -> list[str]:
    """勿扰名单文件：Excel（取邮箱列或第一列）或纯文本（一行一个邮箱）。"""
    path = Path(path)
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        try:
            return [row.email for row in parse_excel(path) if row.email]
        except ValueError:
            from openpyxl import load_workbook

            workbook = load_workbook(path, read_only=True, data_only=True)
            try:
                sheet = workbook.worksheets[0]
                return [
                    _cell_text(values[0])
                    for values in sheet.iter_rows(values_only=True)
                    if values and _cell_text(values[0])
                ]
            finally:
                workbook.close()
    text = path.read_text(encoding="utf-8-sig", errors="ignore")
    return [line.strip() for line in text.splitlines() if line.strip()]
