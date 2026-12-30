"""简历提取适配层：复用 vendored resume_core 的真实 API。

- 包内有图片/PDF：走 resume_core.process_archives（需要 rapidocr 等依赖），
  从其识别明细 JSON 读回每条记录分类。
- 包内只有 DOCX/TXT：直接用 resume_core 的 _docx_lines/_txt_lines/
  parse_contact/_classify_record/deduplicate，不需要 OCR 引擎。
- 依赖缺失：抛 DependencyError，界面显示中文提示，不崩溃。
"""
from __future__ import annotations

import importlib.util
import json
import logging
import shutil
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .db import Database
from .importer import RawRow, classify_rows, commit_import

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[int, int, str], None]

# (模块名, pip 包名, 用途)
DEPENDENCIES = (
    ("rapidocr", "rapidocr", "图片/PDF 文字识别"),
    ("onnxruntime", "onnxruntime", "OCR 模型运行"),
    ("fitz", "PyMuPDF", "PDF 读取"),
    ("docx", "python-docx", "DOCX 读取"),
    ("PIL", "Pillow", "图片处理"),
    ("numpy", "numpy", "图片数组处理"),
    ("openpyxl", "openpyxl", "Excel 读写"),
)

CATEGORY_LABELS = {
    "included": "成功提取",
    "duplicate": "重复简历",
    "review": "需人工复核",
    "excluded": "非简历/信息不足",
}


class DependencyError(RuntimeError):
    pass


def missing_dependencies() -> list[tuple[str, str, str]]:
    return [
        (mod, pkg, use)
        for mod, pkg, use in DEPENDENCIES
        if importlib.util.find_spec(mod) is None
    ]


def dependency_hint(missing: list[tuple[str, str, str]]) -> str:
    lines = ["简历识别组件不完整，缺少："]
    for _mod, pkg, use in missing:
        lines.append(f"· {pkg}（{use}）")
    lines.append("请重新运行安装程序，或在软件目录执行：pip install -r requirements.txt")
    return "\n".join(lines)


@dataclass
class ExtractedRecord:
    name: str = ""
    email: str = ""
    phone: str = ""
    category: str = "excluded"  # included/duplicate/review/excluded
    reason: str = ""
    source_file: str = ""


@dataclass
class ExtractResult:
    records: list[ExtractedRecord] = field(default_factory=list)
    output_excel: str = ""
    cancelled: bool = False
    total_files: int = 0  # 包内可处理文件总数（中断时 records 只是已识别部分）

    @property
    def counts(self) -> dict[str, int]:
        result = {"total": len(self.records)}
        for record in self.records:
            result[record.category] = result.get(record.category, 0) + 1
        for key in CATEGORY_LABELS:
            result.setdefault(key, 0)
        return result

    @property
    def included(self) -> list[ExtractedRecord]:
        return [r for r in self.records if r.category == "included"]


def _status_to_category(status: str, review_required: bool) -> str:
    if status == "已纳入":
        return "included"
    if status == "重复简历":
        return "duplicate"
    if status.startswith("未纳入"):
        return "excluded"
    return "review"


def _zip_suffixes(zip_path: Path) -> set[str]:
    suffixes: set[str] = set()
    with zipfile.ZipFile(zip_path) as archive:
        for name in archive.namelist():
            suffix = Path(name).suffix.lower()
            if suffix:
                suffixes.add(suffix)
            if suffix == ".zip":  # 嵌套一层
                try:
                    import io

                    inner = zipfile.ZipFile(io.BytesIO(archive.read(name)))
                    suffixes.update(
                        Path(n).suffix.lower() for n in inner.namelist() if Path(n).suffix
                    )
                except Exception:
                    pass
    return suffixes


def extract_zip(
    zip_path: Path,
    work_dir: Path,
    progress: ProgressCallback | None = None,
    cancel_event=None,
) -> ExtractResult:
    """识别一个简历 ZIP。progress(current, total, message)。

    cancel_event（threading.Event）置位后，当前文件处理完即中断，
    返回已识别部分（result.cancelled=True），不抛异常。
    """
    zip_path = Path(zip_path)
    if not zip_path.exists() or zip_path.suffix.lower() != ".zip":
        raise ValueError(f"不是有效 ZIP 文件：{zip_path}")
    from . import resume_core as rc

    suffixes = _zip_suffixes(zip_path)
    needs_ocr = bool(suffixes & (rc.IMAGE_SUFFIXES | {".pdf"}))
    missing = missing_dependencies()
    if needs_ocr:
        critical = [m for m in missing if m[0] in
                    ("rapidocr", "onnxruntime", "fitz", "PIL", "numpy", "openpyxl")]
        if critical:
            raise DependencyError(dependency_hint(critical))
        return _extract_with_core(zip_path, Path(work_dir), progress, cancel_event)
    # 只有 DOCX/TXT（或无可处理文件）：不需要 OCR 引擎
    docx_missing = [m for m in missing if m[0] == "docx"] if ".docx" in suffixes else []
    if docx_missing:
        raise DependencyError(dependency_hint(docx_missing))
    if not (suffixes & rc.SUPPORTED_SUFFIXES):
        raise ValueError("压缩包内未发现可处理的图片、PDF、DOCX 或 TXT 文件。")
    return _extract_text_only(zip_path, Path(work_dir), progress, cancel_event)


def _extract_with_core(
    zip_path: Path, work_dir: Path, progress: ProgressCallback | None,
    cancel_event=None,
) -> ExtractResult:
    from . import resume_core as rc

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = work_dir / f"output_{timestamp}"
    log_dir = work_dir / f"logs_{timestamp}"
    result = rc.process_archives(
        [zip_path], output_dir, log_dir, progress_callback=progress,
        cancel_event=cancel_event,
    )
    records: list[ExtractedRecord] = []
    detail_path = Path(result.get("detail_json", ""))
    if detail_path.exists():
        for item in json.loads(detail_path.read_text(encoding="utf-8")):
            records.append(
                ExtractedRecord(
                    name=item.get("name", ""),
                    email=item.get("email", ""),
                    phone=item.get("phone", ""),
                    category=_status_to_category(
                        item.get("status", ""), bool(item.get("review_required"))
                    ),
                    reason=item.get("reason", "") or item.get("review_reason", ""),
                    source_file=item.get("source_file", ""),
                )
            )
    return ExtractResult(
        records=records, output_excel=result.get("output_path", ""),
        cancelled=bool(result.get("cancelled")),
        total_files=int(result.get("total_files", len(records))),
    )


def _extract_text_only(
    zip_path: Path, work_dir: Path, progress: ProgressCallback | None,
    cancel_event=None,
) -> ExtractResult:
    """DOCX/TXT 专用路径：复用 resume_core 的文本行提取与联系方式解析。"""
    from . import resume_core as rc

    progress = progress or (lambda c, t, m: None)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    unpack_dir = work_dir / f"text_{timestamp}"
    unpack_dir.mkdir(parents=True, exist_ok=True)
    try:
        units = rc.extract_archives([zip_path], unpack_dir, logger)
        records = []
        seen_hashes: dict[str, object] = {}
        cancelled = False
        for index, (archive_name, path) in enumerate(units, 1):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            progress(index - 1, len(units), f"正在识别 {index}/{len(units)}：{path.name}")
            record = rc.ResumeRecord(
                archive=archive_name, source_file=path.name,
                file_hash=rc._file_sha1(path),
            )
            try:
                if path.suffix.lower() == ".docx":
                    lines = rc._docx_lines(path)
                else:
                    lines = rc._txt_lines(path)
                name, ns, email, es, phone, ps = rc.parse_contact(lines, path.name)
                record.name, record.email, record.phone = name, email, phone
                record.name_score, record.email_score, record.phone_score = ns, es, ps
                rc._classify_record(record, lines)
            except Exception as exc:
                record.status = "需人工复核"
                record.review_required = True
                record.reason = f"处理失败：{type(exc).__name__}: {exc}"
            if record.file_hash in seen_hashes:
                record.status = "重复简历"
                record.reason = "文件内容完全重复"
            else:
                seen_hashes[record.file_hash] = record
            records.append(record)
        rc.deduplicate(records)  # 原地标记重复/身份冲突
        progress(len(records), len(units),
                 f"已中断：识别了 {len(records)}/{len(units)} 份"
                 if cancelled else "识别完成")
        return ExtractResult(
            cancelled=cancelled,
            total_files=len(units),
            records=[
                ExtractedRecord(
                    name=r.name, email=r.email, phone=r.phone,
                    category=_status_to_category(r.status, r.review_required),
                    reason=r.reason or r.review_reason,
                    source_file=r.source_file,
                )
                for r in records
            ]
        )
    finally:
        shutil.rmtree(unpack_dir, ignore_errors=True)


def export_records_excel(records: list[ExtractedRecord], target: Path) -> Path:
    """导出提取结果 Excel（成功名单 + 全部结果两张表）。"""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "姓名邮箱名单"
    sheet.append(["姓名", "邮箱", "手机号"])
    for record in records:
        if record.category == "included":
            sheet.append([record.name, record.email, record.phone])
    detail = workbook.create_sheet("全部结果")
    detail.append(["姓名", "邮箱", "手机号", "分类", "原因", "来源文件"])
    for record in records:
        detail.append([
            record.name, record.email, record.phone,
            CATEGORY_LABELS.get(record.category, record.category),
            record.reason, record.source_file,
        ])
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(target)
    return target


def transfer_to_recipients(
    db: Database, slot: str, records: list[ExtractedRecord], source: str = "简历提取"
) -> dict[str, int]:
    """把成功提取的记录转入当前邮箱待发送名单；与两个邮箱的历史都去重
    （走 importer 的统一分类：本邮箱重复、跨邮箱冲突、勿扰都不会进待发送）。"""
    raw_rows = [
        RawRow(name=r.name, email=r.email, phone=r.phone)
        for r in records
        if r.category == "included"
    ]
    preview = classify_rows(db, slot, raw_rows)
    return commit_import(db, slot, preview, source=source)
