# -*- coding: utf-8 -*-
"""Local model/image inventory plus scoped MotorBoy research findings.

The scanner never calls a provider, never deserializes checkpoints, and never
copies or persists scanned data. Safetensors inspection reads only its bounded
JSON header; image checks inspect only a bounded header prefix. The bundled
research lookup is narrow and explicitly labels its search limits.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import struct
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MODEL_ROOT_ENV = "AI_AGAIN_MODEL_ASSET_ROOT"
WEIGHT_EXTENSIONS = {".safetensors", ".ckpt", ".bin", ".pt", ".pth"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
SKIP_DIR_NAMES = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    ".cache", ".next", "build", "dist", "target", "memory", "generated_images",
}
MAX_SCAN_FILES = 25_000
MAX_SCAN_DEPTH = 16
MAX_SAFETENSORS_HEADER_BYTES = 8 * 1024 * 1024
MAX_IMAGE_HEADER_BYTES = 1024 * 1024
MAX_REPORT_FILES = 250
MAX_TRIGGER_CHARS = 200
MAX_RESEARCH_NOTE_BYTES = 64 * 1024
RESEARCH_AS_OF_DATE = "2026-12-12"
RESEARCH_NOTE_RELATIVE_PATH = "research/motorboy_ai_asset_findings.md"
RESEARCH_NOTE_PATH = Path(__file__).resolve().parent / RESEARCH_NOTE_RELATIVE_PATH
_PROJECT_CUES = ("motorboy", "motor boy", "มอเตอร์บอย", "rcmb")
_ASSET_CUES = (
    "model file", "model asset", "model weight", "weight", "weights", "lora", "trigger",
    "pose", "mascot", "asset", "dataset", "training", "train", "found", "search", "ผลค้น", "ค้นพบ",
    "ไฟล์", "โมเดล", "เวท", "โลรา", "ชุดฝึก", "ฝึก", "ภาพ", "โพส", "มาสคอต",
)

_IMAGE_MAGIC = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".bmp": "bmp",
    ".gif": "gif",
    ".tif": "tiff",
    ".tiff": "tiff",
}
_TRIGGER_KEYS = {
    "trigger", "trigger_word", "trigger_words", "trigger_phrase", "trigger_phrases",
    "ss_trigger_word", "ss_trigger_words", "modelspec.trigger_phrase",
    "modelspec.trigger_words",
}
_LORA_METADATA_MARKERS = {
    "ss_network_module", "ss_network_dim", "ss_network_alpha", "lycoris",
}


def _safe_text(value: object, limit: int = 240) -> str:
    """Remove terminal/control/bidi characters from local filenames and metadata."""
    text = str(value or "")
    cleaned = "".join(
        char for char in text
        if not unicodedata.category(char).startswith("C")
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:limit]


def _utc_mtime(timestamp: float) -> str:
    try:
        return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (OverflowError, OSError, ValueError):
        return "unknown"


def _human_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.2f} MiB"


def _extract_trigger(metadata: dict[str, Any], model_path: Path) -> tuple[str | None, str | None]:
    for key, value in metadata.items():
        if str(key).casefold() not in _TRIGGER_KEYS or not isinstance(value, str):
            continue
        trigger = _safe_text(value, MAX_TRIGGER_CHARS)
        if trigger:
            return trigger, "safetensors metadata"

    # Read only explicit trigger fields in small sibling sidecars; never infer a
    # trigger from a filename, arbitrary caption, or common tag list.
    for sidecar in (model_path.with_suffix(".json"), model_path.with_suffix(".txt")):
        try:
            if sidecar.is_symlink() or not sidecar.is_file() or sidecar.stat().st_size > 32 * 1024:
                continue
            text = sidecar.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        if sidecar.suffix.casefold() == ".json":
            try:
                payload = json.loads(text)
            except (ValueError, RecursionError):
                continue
            if isinstance(payload, dict):
                for key, value in payload.items():
                    if str(key).casefold() in _TRIGGER_KEYS and isinstance(value, str):
                        trigger = _safe_text(value, MAX_TRIGGER_CHARS)
                        if trigger:
                            return trigger, f"sidecar {sidecar.name}"
        else:
            match = re.search(
                r"(?im)^\s*(?:trigger(?:[_ -](?:word|phrase))?)\s*[:=]\s*(.+?)\s*$",
                text,
            )
            if match:
                trigger = _safe_text(match.group(1), MAX_TRIGGER_CHARS)
                if trigger:
                    return trigger, f"sidecar {sidecar.name}"
    return None, None


def _inspect_safetensors(path: Path, file_size: int) -> dict[str, Any]:
    """Validate only the safetensors header and offsets; never read tensor payloads."""
    result: dict[str, Any] = {
        "format": "safetensors",
        "status": "unreadable_header",
        "tensor_count": 0,
        "trigger_word": None,
        "trigger_source": None,
        "lora_hint": None,
    }
    if file_size < 10:
        result["status"] = "invalid_header"
        return result
    try:
        with path.open("rb") as handle:
            prefix = handle.read(8)
            if len(prefix) != 8:
                result["status"] = "invalid_header"
                return result
            header_length = struct.unpack("<Q", prefix)[0]
            if (
                header_length < 2
                or header_length > MAX_SAFETENSORS_HEADER_BYTES
                or header_length > file_size - 8
            ):
                result["status"] = "invalid_header"
                return result
            raw_header = handle.read(header_length)
        header = json.loads(raw_header.decode("utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError, struct.error):
        result["status"] = "invalid_header"
        return result

    if not isinstance(header, dict):
        result["status"] = "invalid_header"
        return result
    metadata = header.get("__metadata__", {})
    if not isinstance(metadata, dict) or any(not isinstance(v, str) for v in metadata.values()):
        result["status"] = "invalid_header"
        return result

    payload_length = file_size - 8 - header_length
    tensors = 0
    offset_ranges: list[tuple[int, int]] = []
    for name, description in header.items():
        if name == "__metadata__":
            continue
        if not isinstance(name, str) or not name or not isinstance(description, dict):
            result["status"] = "invalid_header"
            return result
        dtype = description.get("dtype")
        shape = description.get("shape")
        offsets = description.get("data_offsets")
        if (
            not isinstance(dtype, str)
            or not dtype
            or not isinstance(shape, list)
            or any(type(dimension) is not int or dimension < 0 for dimension in shape)
            or not isinstance(offsets, list)
            or len(offsets) != 2
            or type(offsets[0]) is not int
            or type(offsets[1]) is not int
            or offsets[0] < 0
            or offsets[1] < offsets[0]
            or offsets[1] > payload_length
        ):
            result["status"] = "invalid_header"
            return result
        offset_ranges.append((offsets[0], offsets[1]))
        tensors += 1

    previous_end = 0
    for start, end in sorted(offset_ranges):
        if start < previous_end:
            result["status"] = "invalid_header"
            return result
        previous_end = max(previous_end, end)

    result["tensor_count"] = tensors
    result["status"] = "header_valid" if tensors else "header_valid_empty"
    trigger, trigger_source = _extract_trigger(metadata, path)
    result["trigger_word"] = trigger
    result["trigger_source"] = trigger_source
    metadata_keys = {str(key).casefold() for key in metadata}
    result["lora_hint"] = (
        True if "lora" in path.name.casefold() or metadata_keys.intersection(_LORA_METADATA_MARKERS)
        else None
    )
    return result


def _jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    index = 2
    while index + 4 <= len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        while index < len(data) and data[index] == 0xFF:
            index += 1
        if index >= len(data):
            break
        marker = data[index]
        index += 1
        if marker in {0xD8, 0xD9, 0x01} or 0xD0 <= marker <= 0xD7:
            continue
        if index + 2 > len(data):
            break
        segment_length = int.from_bytes(data[index:index + 2], "big")
        if segment_length < 2:
            break
        if marker in sof_markers and index + 7 <= len(data):
            height = int.from_bytes(data[index + 3:index + 5], "big")
            width = int.from_bytes(data[index + 5:index + 7], "big")
            return (width, height) if width and height else None
        index += segment_length
    return None


def _inspect_image(path: Path, file_size: int) -> dict[str, Any]:
    extension = path.suffix.casefold()
    expected = _IMAGE_MAGIC.get(extension)
    result: dict[str, Any] = {
        "format": None,
        "mime_type": mimetypes.guess_type(path.name)[0],
        "width": None,
        "height": None,
        "status": "unrecognized_header",
    }
    if file_size <= 0:
        result["status"] = "empty_file"
        return result
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_IMAGE_HEADER_BYTES)
    except OSError:
        result["status"] = "unreadable"
        return result

    actual: str | None = None
    dimensions: tuple[int, int] | None = None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        actual = "png"
        if len(data) >= 24 and data[12:16] == b"IHDR":
            width, height = struct.unpack(">II", data[16:24])
            if width and height:
                dimensions = (width, height)
    elif data.startswith(b"\xff\xd8"):
        actual = "jpeg"
        dimensions = _jpeg_dimensions(data)
    elif data.startswith((b"GIF87a", b"GIF89a")):
        actual = "gif"
        if len(data) >= 10:
            width, height = struct.unpack("<HH", data[6:10])
            if width and height:
                dimensions = (width, height)
    elif data.startswith(b"BM"):
        actual = "bmp"
        if len(data) >= 26:
            width, height = struct.unpack("<ii", data[18:26])
            if width and height:
                dimensions = (abs(width), abs(height))
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        actual = "webp"
        if len(data) >= 30 and data[12:16] == b"VP8X":
            width = int.from_bytes(data[24:27], "little") + 1
            height = int.from_bytes(data[27:30], "little") + 1
            dimensions = (width, height)
    elif data.startswith((b"II*\x00", b"MM\x00*")):
        actual = "tiff"

    result["format"] = actual
    if dimensions:
        result["width"], result["height"] = dimensions
    if actual is None:
        result["status"] = "unrecognized_header"
    elif expected and actual != expected:
        result["status"] = "extension_mismatch"
    else:
        result["status"] = "signature_detected"
    return result


def _candidate_files(root: Path, max_files: int, max_depth: int):
    stack: list[tuple[Path, int]] = [(root, 0)]
    examined = 0
    errors = 0
    depth_limited = False
    while stack:
        directory, depth = stack.pop()
        try:
            with os.scandir(directory) as entries:
                ordered = sorted(entries, key=lambda entry: entry.name.casefold())
        except OSError:
            errors += 1
            continue
        child_dirs: list[Path] = []
        for entry in ordered:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.casefold() in SKIP_DIR_NAMES:
                        continue
                    if depth < max_depth:
                        child_dirs.append(Path(entry.path))
                    else:
                        depth_limited = True
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                examined += 1
                if examined > max_files:
                    return True, errors
                path = Path(entry.path)
                extension = path.suffix.casefold()
                if extension not in WEIGHT_EXTENSIONS and extension not in IMAGE_EXTENSIONS:
                    continue
                try:
                    file_stat = entry.stat(follow_symlinks=False)
                except OSError:
                    errors += 1
                    continue
                yield path, file_stat
            except OSError:
                errors += 1
        for child in reversed(child_dirs):
            stack.append((child, depth + 1))
    return depth_limited, errors


def scan_model_assets(
    root: str | os.PathLike[str] | None = None,
    *,
    max_files: int = MAX_SCAN_FILES,
    max_depth: int = MAX_SCAN_DEPTH,
) -> dict[str, Any]:
    """Scan one explicit local folder for model weights and image assets only."""
    root_input = root if root is not None else os.environ.get(MODEL_ROOT_ENV)
    if not root_input:
        return {"status": "not_configured", "root": None, "files": [], "errors": 0, "truncated": False}
    try:
        raw_path = Path(os.path.expanduser(os.fspath(root_input)))
        if raw_path.is_symlink():
            return {"status": "unsafe_root", "root": _safe_text(raw_path), "files": [], "errors": 0, "truncated": False}
        root_path = raw_path.resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError):
        return {"status": "missing_root", "root": _safe_text(root_input), "files": [], "errors": 0, "truncated": False}
    if not root_path.is_dir():
        return {"status": "not_directory", "root": _safe_text(root_path), "files": [], "errors": 0, "truncated": False}

    try:
        file_limit = min(MAX_SCAN_FILES, max(1, int(max_files)))
    except (TypeError, ValueError, OverflowError):
        file_limit = MAX_SCAN_FILES
    try:
        depth_limit = min(MAX_SCAN_DEPTH, max(0, int(max_depth)))
    except (TypeError, ValueError, OverflowError):
        depth_limit = MAX_SCAN_DEPTH

    records: list[dict[str, Any]] = []
    errors = 0
    truncated = False
    generator = _candidate_files(root_path, file_limit, depth_limit)
    while True:
        try:
            path, file_stat = next(generator)
        except StopIteration as stop:
            if isinstance(stop.value, tuple) and len(stop.value) == 2:
                truncated = bool(stop.value[0])
                errors += int(stop.value[1])
            break
        except (OSError, ValueError):
            errors += 1
            break
        extension = path.suffix.casefold()
        if extension in WEIGHT_EXTENSIONS:
            if extension == ".safetensors":
                details = _inspect_safetensors(path, int(file_stat.st_size))
            else:
                details = {
                    "format": extension.lstrip("."),
                    "status": "present_not_loaded",
                    "tensor_count": None,
                    "trigger_word": None,
                    "trigger_source": None,
                    "lora_hint": None,
                }
            record = {
                "kind": "weight",
                "name": path.name,
                "path": str(path),
                "extension": extension,
                "size_bytes": int(file_stat.st_size),
                "modified_time": _utc_mtime(file_stat.st_mtime),
                "modified_timestamp": float(file_stat.st_mtime),
                **details,
            }
        else:
            record = {
                "kind": "image",
                "name": path.name,
                "path": str(path),
                "extension": extension,
                "size_bytes": int(file_stat.st_size),
                "modified_time": _utc_mtime(file_stat.st_mtime),
                "modified_timestamp": float(file_stat.st_mtime),
                **_inspect_image(path, int(file_stat.st_size)),
            }
        records.append(record)

    weights = [item for item in records if item["kind"] == "weight"]
    images = [item for item in records if item["kind"] == "image"]
    safetensors = [item for item in weights if item["extension"] == ".safetensors"]
    lora_candidates = [item for item in safetensors if item.get("lora_hint") is True]
    latest_safetensors = max(safetensors, key=lambda item: item["modified_timestamp"], default=None)
    latest_lora = max(lora_candidates, key=lambda item: item["modified_timestamp"], default=None)
    return {
        "status": "ok",
        "root": str(root_path),
        "files": sorted(records, key=lambda item: (item["kind"], item["path"].casefold())),
        "weights": weights,
        "images": images,
        "latest_safetensors": latest_safetensors,
        "latest_lora": latest_lora,
        "errors": errors,
        "truncated": truncated,
        "safe_scan_only": True,
    }


def load_research_notes() -> dict[str, str]:
    """Read the fixed, bundled research note; never accepts a caller-supplied path."""
    try:
        if RESEARCH_NOTE_PATH.is_symlink() or not RESEARCH_NOTE_PATH.is_file():
            return {"status": "unavailable", "text": ""}
        if RESEARCH_NOTE_PATH.stat().st_size > MAX_RESEARCH_NOTE_BYTES:
            return {"status": "too_large", "text": ""}
        content = RESEARCH_NOTE_PATH.read_bytes()
    except OSError:
        return {"status": "unavailable", "text": ""}
    if len(content) > MAX_RESEARCH_NOTE_BYTES:
        return {"status": "too_large", "text": ""}
    try:
        text = content.decode("utf-8")
    except UnicodeError:
        return {"status": "invalid_encoding", "text": ""}
    return {"status": "ok", "text": text}


def answer_research_question(text: str) -> dict[str, Any] | None:
    """Answer a narrow MotorBoy asset query from the checked-in research record."""
    query = str(text or "").casefold()
    if not any(cue in query for cue in _PROJECT_CUES):
        return None
    if not any(cue in query for cue in _ASSET_CUES):
        return None

    citation = (
        f"แหล่ง: {RESEARCH_NOTE_RELATIVE_PATH} (ผลค้นเดิมลงวันที่ {RESEARCH_AS_OF_DATE}; "
        "ขอบเขตไม่ครอบคลุมทุก archive/branch/service)"
    )
    if any(cue in query for cue in ("trigger", "ทริกเกอร์", "trigger word", "triggerword")):
        reply = (
            "ยังไม่มี trigger word หรือ model weights/LoRA ของ MotorBoy/RCMB ที่ยืนยันได้จากผลค้นที่บันทึกไว้ครับ "
            "ใน scope เดิมไม่พบผล `.safetensors`/`.ckpt`/`lora` ที่ใช้ยืนยันได้; "
            "ยังไม่ได้ตรวจ archive ทุกไฟล์หรือทุกบริการ จึงสรุปว่าไม่มีที่อื่นไม่ได้\n\n"
            + citation
        )
    elif any(cue in query for cue in ("dataset", "training", "train", "ชุดฝึก", "ฝึก")):
        reply = (
            "ยังยืนยันไม่ได้ว่าภาพ pose ที่พบถูกใช้ฝึกโมเดลหรือเป็น dataset ที่ครบถ้วนครับ "
            "Drive มีภาพ pose 18 ไฟล์รวม 5.332 MiB และ GitHub tree ที่ตรวจมี visual assets 25 ไฟล์; "
            "การพบภาพประกอบไม่ใช่หลักฐานว่ามี training set หรือ weights\n\n"
            + citation
        )
    elif any(cue in query for cue in ("image", "images", "pose", "mascot", "ภาพ", "โพส", "มาสคอต")):
        reply = (
            "บันทึกเดิมพบภาพ pose 18 ไฟล์ใน Drive รวม 5,591,525 bytes (5.332 MiB) "
            "และ visual assets 25 ไฟล์ใน GitHub tree ที่ตรวจครับ; ภาพเหล่านี้จัดเป็นภาพประกอบที่พบ "
            "ไม่ใช่หลักฐานว่าเป็นข้อมูลฝึก. Drive metadata ระบุ MIME `image/jpeg` ให้ไฟล์ `.png` 7 ไฟล์ "
            "แต่ยังไม่ได้ตรวจไฟล์ภาพจริง\n\n"
            + citation
        )
    else:
        reply = (
            "จากผลค้น MotorBoy/RCMB ที่บันทึกไว้ ยังไม่มี weights หรือ LoRA ที่ยืนยันได้ใน scope ที่ตรวจครับ: "
            "Drive search ไม่พบ `.safetensors`/`.ckpt`/`lora`; `.bin` ได้ 0 เฉพาะในโฟลเดอร์ "
            "`motorboy-model-final`, ส่วน `.pt` ที่พบเป็นโฟลเดอร์ `pt-br`. GitHub `main` tree "
            "มีภาพประกอบ 25 รายการแต่ไม่พบ weights ใน tree นั้น. ผลนี้ไม่ยืนยันว่าไม่มีไฟล์ใน archive, "
            "branch, release หรือบริการอื่น และยังไม่มี trigger word ที่ยืนยันได้\n\n"
            + citation
        )
    return {
        "kind": "motorboy_asset_research",
        "topic": "MotorBoy/RCMB model assets",
        "reply": reply,
        "source": RESEARCH_NOTE_RELATIVE_PATH,
        "as_of": RESEARCH_AS_OF_DATE,
    }


def format_inventory(result: dict[str, Any]) -> str:
    """Produce a terminal-safe, non-technical Thai inventory report."""
    status = result.get("status")
    if status == "not_configured":
        return (
            "ยังไม่ได้ระบุโฟลเดอร์ assets ครับ\n"
            f"ใช้ `/model-assets scan <path>` หรือกำหนด environment `{MODEL_ROOT_ENV}` แล้วเรียก `/model-assets`; "
            "สแกนเฉพาะเครื่อง ไม่อัปโหลดไฟล์"
        )
    if status == "missing_root":
        return f"ไม่พบโฟลเดอร์ที่ระบุ: {_safe_text(result.get('root'))}"
    if status == "not_directory":
        return f"path ที่ระบุไม่ใช่โฟลเดอร์: {_safe_text(result.get('root'))}"
    if status == "unsafe_root":
        return "ไม่สแกน root ที่เป็น symbolic link เพื่อหลีกเลี่ยงการตาม path ออกนอกโฟลเดอร์ครับ"
    if status != "ok":
        return "สแกนรายการไฟล์ไม่สำเร็จครับ"

    weights = result.get("weights", [])
    images = result.get("images", [])
    total_bytes = sum(int(item.get("size_bytes", 0)) for item in result.get("files", []))
    lines = [
        f"🗂️ Model asset inventory — {_safe_text(result.get('root'), 500)}",
        f"พบ {len(weights)} weight files และ {len(images)} image files; รวม {_human_size(total_bytes)}",
        "หมายเหตุ: สแกนเฉพาะ metadata/header; ไม่โหลดโมเดล, ไม่รันไฟล์, ไม่ส่งข้อมูลออก และไม่บันทึกผลถาวร",
    ]

    latest_lora = result.get("latest_lora")
    latest_safetensors = result.get("latest_safetensors")
    if latest_lora:
        trigger = latest_lora.get("trigger_word")
        trigger_note = f"; trigger word: {_safe_text(trigger)}" if trigger else "; ไม่พบ trigger field ที่ระบุชัดใน metadata/sidecar"
        lines.append(
            f"Latest LoRA candidate: {_safe_text(latest_lora.get('path'), 500)} "
            f"({_human_size(int(latest_lora.get('size_bytes', 0)))}, {latest_lora.get('modified_time')})"
            f"{trigger_note}"
        )
    elif latest_safetensors:
        lines.append(
            f"Latest .safetensors: {_safe_text(latest_safetensors.get('path'), 500)} "
            f"({_human_size(int(latest_safetensors.get('size_bytes', 0)))}, {latest_safetensors.get('modified_time')}); "
            "ยังยืนยันไม่ได้ว่าเป็น LoRA"
        )
    else:
        lines.append("ไม่พบ .safetensors; ยังไม่มี trigger word ที่ยืนยันได้จากข้อมูลที่อ่าน (checkpoint ไม่ได้เปิดอ่าน)")

    display_files = result.get("files", [])[:MAX_REPORT_FILES]
    if display_files:
        lines.append("ไฟล์:")
        for item in display_files:
            path = _safe_text(item.get("path"), 500)
            status_text = _status_label(item)
            dimensions = ""
            if item.get("width") and item.get("height"):
                dimensions = f" · {item['width']}×{item['height']} px"
            trigger = item.get("trigger_word")
            if trigger:
                status_text += f" · trigger: {_safe_text(trigger)}"
            lines.append(
                f"  • {path} — {_human_size(int(item.get('size_bytes', 0)))}; "
                f"{item.get('modified_time', 'unknown')}{dimensions}; {status_text}"
            )
    if len(result.get("files", [])) > len(display_files):
        lines.append(f"  … ซ่อนอีก {len(result['files']) - len(display_files)} รายการเพื่อจำกัดความยาวรายงาน")
    if result.get("truncated"):
        lines.append("⚠️ สแกนไม่ครบเพราะถึงเพดานจำนวนไฟล์หรือความลึกที่กำหนด; ผลลัพธ์อาจไม่ครบ")
    if result.get("errors"):
        lines.append(f"⚠️ มี {result['errors']} path ที่อ่าน metadata ไม่ได้")
    return "\n".join(lines)


def _status_label(item: dict[str, Any]) -> str:
    status = item.get("status")
    if item.get("kind") == "image":
        if status == "signature_detected":
            return f"ตรวจพบหัวไฟล์ {item.get('format')} (ยังไม่ได้ decode ทั้งภาพ)"
        if status == "extension_mismatch":
            return f"นามสกุลไม่ตรงกับหัวไฟล์: จริงเป็น {item.get('format')}"
        if status == "empty_file":
            return "ไฟล์ว่าง"
        if status == "unreadable":
            return "อ่านหัวไฟล์ไม่ได้"
        return "ยังยืนยันชนิดภาพจาก signature ไม่ได้"
    if item.get("extension") == ".safetensors":
        if status == "header_valid":
            return (
                f"JSON/offset เบื้องต้นผ่าน ({item.get('tensor_count')} tensors); "
                "ยังไม่ได้ตรวจ dtype/shape/payload หรือความสมบูรณ์ทั้งไฟล์"
            )
        if status == "header_valid_empty":
            return "header JSON ผ่านเบื้องต้นแต่ไม่พบ tensors; ไม่ยืนยันว่าเป็น model file ที่ใช้ได้"
        return "header ไม่สมบูรณ์/อ่านไม่ได้; ยังไม่ถือว่าใช้ได้"
    return "มีไฟล์ แต่ไม่ deserialize เพื่อความปลอดภัย; ต้องตรวจด้วย runtime ที่เชื่อถือได้"
