#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ecutune.py — ผู้ช่วยจูน ECU สำหรับ AI Again
==========================================

ทำอะไร
    อ่านไฟล์ firmware ECU (.bin / .hex) แล้วตอบ 4 คำถามที่กินเวลาที่สุด
    ตอนจูนอยู่หน้างาน:

    1. ไฟล์นี้คือ ECU อะไร   → ถอดรหัส part number / ECU-ID
    2. แผนที่เชื้อเพลิง/ไฟจุดอยู่ตรงไหน → หา map จริง ไม่ใช่ flash ว่าง
    3. เปลี่ยนอะไรไปบ้างจากไฟล์ตั้งต้น → diff ทีละไบต์ บอกเป็นตาราง
    4. ตารางนี้ดันขึ้น/ลงเท่าไร → อ่านค่าเป็นตัวเลขจริง + เทียบกับไฟล์เดิม

หลักการที่ยึด
    - ไม่เดา ถ้าบอกไม่ได้จะบอกว่าบอกไม่ได้ (ไม่ปล่อย map ปลอมออกมา)
    - ไม่เขียนทับไฟล์ ECU เด็ดขาด (read-only ทุกฟังก์ชัน)
    - stdlib ล้วน ใช้งานบนมือถือ/Termux ได้
    - ไม่ต้องพึ่ง .xdf ก็อ่านตารางได้ (แต่ถ้ามี .xdf จะแม่นขึ้น)

ทำไมต้องเขียนเอง
    สคริปต์ ECU ชุดเดิม (love-u/skills/MotorBoy-ECU) มีบั๊กที่ทำให้หลงทาง:
    map_detector.py ประกาศ fuel map ที่ offset 0x0-0x40 ซึ่งเป็น flash ว่าง
    0xFF ล้วน (score 256 เต็ม เพราะ smoothness = 0) และพลาดแผนที่จริงที่
    offset 0x20000 → จูนผิดที่โดยไม่รู้ตัว ไฟล์นี้แก้โดยบังคับว่าห้ามมี fill
    byte เกิน 20% และต้องผ่านการทดสอบว่าเป็นตารางจริง

ใช้ในโค้ด
    import ecutune
    info = ecutune.fingerprint(path)
    maps = ecutune.find_maps(path)
    diff = ecutune.diff_files(old, new)
    out  = ecutune.export_table_csv(...)
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import struct
from pathlib import Path
from typing import Any

# ================================================================
# ค่าคงที่
# ================================================================

# ไบต์ที่ถือว่า "ว่าง" ใน flash ECU (ยังไม่ถูกเขียน)
FILL_BYTES = frozenset({0x00, 0xFF, 0xAA})

MAX_FILE_BYTES = 8 * 1024 * 1024  # firmware ใหญ่สุด 8 MB

# ขนาด flash ที่พบบ่อยใน ECU รถมอเตอร์ไซค์ (ไบต์)
STANDARD_SIZES = {
    256: "ECU-ID block (ไม่ใช่ firmware)",
    4096: "4 KB — ECU เล็ก/ที่เก็บข้อมูล",
    32768: "32 KB",
    65536: "64 KB",
    131072: "128 KB",
    262144: "256 KB",
    393216: "384 KB (393,216) — ตระกูล edacg",
    524288: "512 KB",
    1048576: "1 MB",
}

# ค่า ECU-ID ที่เจอบ่อยใน Honda (part number ขึ้นต้นด้วย 38770)
HONDA_PART_RE = re.compile(rb"38[0-9]{3}-?[A-Z0-9]{3}-?[A-Z0-9]{3}")

# สตริง ASCII ที่น่าจะเป็นรหัส ECU (6-20 ตัว มีทั้งตัวอักษรและตัวเลข)
ASCII_ID_RE = re.compile(rb"[ -~]{6,20}")

# marker ที่เจอจริงใน firmware ตระกูล edacg
KNOWN_MARKERS = (b"PARFW", b"xAzF")

# ================================================================
# 1. อ่านไฟล์ — รองรับ .bin และ .hex (ASCII hex dump)
# ================================================================


class EcuFileError(ValueError):
    """ไฟล์อ่านไม่ได้ / ไม่ใช่ firmware ที่รู้จัก"""


def read_firmware(path: str | os.PathLike[str]) -> tuple[bytes, str]:
    """
    อ่าน firmware แล้วคืน (data, kind)

    kind = "bin"  → ไบนารีตรง ๆ
    kind = "hex"  → ASCII hex dump (ไม่มี ':' ไม่มี newline แบบ Intel HEX)

    สำคัญ: .hex ของ MotorBoy **ไม่ใช่** Intel HEX record — ไม่มี ':' นำหน้า
    ไม่มี checksum ต่อบรรทัด เป็น hex string ยาว ๆ ต่อกัน ถ้าเอาไปเปิดด้วย
    เครื่องมือ Intel HEX จะพังทันที
    """
    p = Path(path)
    if not p.is_file():
        raise EcuFileError(f"ไม่พบไฟล์: {path}")

    size = p.stat().st_size
    if size == 0:
        raise EcuFileError(f"ไฟล์ว่าง 0 ไบต์: {p.name}")
    if size > MAX_FILE_BYTES:
        raise EcuFileError(
            f"ไฟล์ใหญ่เกิน {MAX_FILE_BYTES // 1024 // 1024} MB: {p.name} ({size:,} ไบต์)"
        )

    raw = p.read_bytes()

    # ถ้าเป็น hex dump: ตัวอักษรทุกตัวอยู่ใน 0-9a-fA-F และยาวเป็นเลขคู่
    if _looks_like_ascii_hex(raw):
        try:
            return bytes.fromhex(raw.decode("ascii")), "hex"
        except ValueError as exc:
            raise EcuFileError(f"hex dump เสียรูป: {p.name} ({exc})") from exc

    return raw, "bin"


def _looks_like_ascii_hex(raw: bytes, sample: int = 4096) -> bool:
    """เดาว่าเป็น ASCII hex dump ไหม (ดูแค่ช่วงต้นก็พอ)"""
    if len(raw) < 32 or len(raw) % 2 != 0:
        return False
    chunk = raw[:sample] if len(raw) > sample else raw
    if len(chunk) % 2 != 0:
        chunk = chunk[:-1]
    allowed = set(b"0123456789abcdefABCDEF")
    # ต้องเป็น hex ล้วนเกิน 99% (เผื่อ \r\n คั่นบ้าง)
    ok = sum(1 for b in chunk if b in allowed or b in b"\r\n\t ")
    return ok / len(chunk) > 0.99


def fingerprint(path: str | os.PathLike[str]) -> dict[str, Any]:
    """
    ลายนิ้วมือของไฟล์ — ใช้ระบุว่า ECU ตัวไหน โดยไม่ต้องเชื่อชื่อไฟล์

    คืน: size, md5, sha256, kind, first_16 (hex), ecuid candidates,
         alignment (ค่าหารลงตัวที่มากที่สุด), standard_class
    """
    data, kind = read_firmware(path)
    p = Path(path)

    return {
        "file": str(p),
        "name": p.name,
        "kind": kind,
        "size": len(data),
        "md5": hashlib.md5(data).hexdigest(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "first_16": data[:16].hex(),
        "alignment": _alignment(len(data)),
        "standard_class": STANDARD_SIZES.get(len(data), "ขนาดไม่มาตรฐาน"),
        "ecu_ids": extract_ids(data),
        "fill_ratio": round(_fill_ratio(data), 3),
        "data_ratio": round(_data_ratio(data), 3),
    }


def _alignment(size: int) -> int:
    """หาค่ากำลังสองที่มากที่สุดที่ size หารลงตัว (บอกชนิดชิป/ขอบเขต flash)"""
    if size <= 0:
        return 0
    best = 1
    for shift in range(1, 25):
        step = 1 << shift
        if step > size:
            break
        if size % step == 0:
            best = step
    return best


def _fill_ratio(data: bytes) -> float:
    """
    สัดส่วนไบต์ที่เป็น fill (0x00/0xFF/0xAA)

    ระวัง: firmware จริงก็มี fill สูง (80-99%) เพราะ flash ส่วนใหญ่ยังไม่เขียน
    ตัวเลขนี้ใช้ดูภาพรวมเท่านั้น **ห้ามใช้ตัดสินว่าไฟล์เสีย** — ใช้ data_ratio
    """
    if not data:
        return 1.0
    return sum(1 for b in data if b in FILL_BYTES) / len(data)


def _data_ratio(data: bytes) -> float:
    """
    สัดส่วนไบต์ที่อยู่ในช่วงข้อมูลจริง (ไม่ใช่ fill ติดกันยาว)

    ใช้ตัดสินว่าไฟล์ "ว่างเปล่าจริง" หรือแค่ "flash มีที่ว่างเยอะ"
    ไฟล์ที่ได้ 0.0 = ไม่มีข้อมูลเลย → แฟลชแล้ว ECU ตายแน่นอน
    """
    if not data:
        return 0.0
    runs = _data_runs(data, max_gap=8, min_len=1)
    total = sum(e - s for s, e in runs)
    return total / len(data)


# ================================================================
# 2. ถอดรหัส ECU-ID
# ================================================================


def extract_ids(data: bytes, limit: int = 12) -> list[dict[str, Any]]:
    """
    หารหัส ECU ใน firmware

    ลำดับความน่าเชื่อถือ
      1. Honda part number 38770-xxx-xxx (เชื่อถือได้สูงสุด)
      2. marker ที่รู้จัก (PARFW / xAzF)
      3. สตริง ASCII ที่มีทั้งตัวอักษรและตัวเลข (เดา — ต้องยืนยันกับ ECU จริง)
    """
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    for m in HONDA_PART_RE.finditer(data):
        text = m.group().decode("ascii", "replace")
        if text in seen:
            continue
        seen.add(text)
        found.append(
            {
                "value": text,
                "offset": m.start(),
                "offset_hex": hex(m.start()),
                "kind": "honda_part_number",
                "confidence": 90,
            }
        )

    for marker in KNOWN_MARKERS:
        idx = data.find(marker)
        if idx >= 0 and marker.decode() not in seen:
            seen.add(marker.decode())
            found.append(
                {
                    "value": marker.decode(),
                    "offset": idx,
                    "offset_hex": hex(idx),
                    "kind": "known_marker",
                    "confidence": 75,
                }
            )

    # สตริง ASCII ที่มีทั้งตัวอักษรและตัวเลข ผสมกัน (เช่น 3718023K0071)
    for m in ASCII_ID_RE.finditer(data):
        if len(found) >= limit:
            break
        start, end = m.start(), m.end()
        # ต้องมีขอบเขตเป็น fill byte หรือจุดเริ่ม/จบไฟล์ (ไม่ใช่กลางข้อมูลสุ่ม)
        if start > 0 and data[start - 1] not in FILL_BYTES and data[start - 1] > 0x20:
            continue
        if end < len(data) and data[end] not in FILL_BYTES and data[end] > 0x20:
            continue
        text = m.group().decode("ascii", "replace").strip()
        if not (any(c.isdigit() for c in text) and any(c.isalpha() for c in text)):
            continue
        if text in seen:
            continue
        seen.add(text)
        found.append(
            {
                "value": text,
                "offset": start,
                "offset_hex": hex(start),
                "kind": "ascii_candidate",
                "confidence": 50,  # เดา — บอกผู้ใช้ให้ยืนยัน
            }
        )

    found.sort(key=lambda x: (-x["confidence"], x["offset"]))
    return found[:limit]


# ================================================================
# 3. หา map — ต้องแยก "ตารางจริง" ออกจาก "flash ว่าง"
# ================================================================

# ขนาดตารางที่พบบ่อย (ไบต์ = rows × cols × bytes_per_cell)
COMMON_DIMS = [
    (16, 16, 1),
    (16, 16, 2),
    (12, 12, 1),
    (8, 8, 1),
    (20, 20, 1),
    (32, 16, 1),
    (10, 10, 1),
    (24, 16, 1),
]


def find_maps(
    path: str | os.PathLike[str],
    max_maps: int = 20,
) -> dict[str, Any]:
    """
    หาแผนที่เชื้อเพลิง/ไฟจุดใน firmware

    วิธีคิด (แก้บั๊กของสคริปต์เดิมที่ปล่อย map ปลอม)
      1. หา "ช่วงข้อมูลจริง" ก่อน — ช่วงที่ไม่มี fill byte 0xFF/0x00/0xAA
         ติดกันยาว ๆ (ยอมให้มี fill คั่นได้ไม่เกิน 8 ไบต์)
         → flash ว่างถูกตัดออกตั้งแต่ต้น จึงไม่มีทางถูกนับเป็น map
      2. ในแต่ละช่วง ลองขนาดตารางที่พบบ่อย (8×8, 16×16, ...)
      3. ให้คะแนนจากความเนียนทั้งแนวตั้งและแนวนอน (ตาราง ECU จริงเนียนทั้งสองทาง)
      4. ต้องมีค่าแตกต่างกันพอสมควร + อยู่ในย่านเชื้อเพลิง/ไฟจุด
      5. รวมผลที่ทับกัน เก็บอันคะแนนดีสุด

    ทำไมไม่ใช้หน้าต่าง 1 KB แบบเดิม: ตาราง 16×16 = 256 ไบต์ ถ้าอยู่กลาง
    flash ว่าง หน้าต่าง 1 KB จะมี fill 75% แล้วถูกคัดทิ้ง → พลาดตารางจริง
    """
    data, kind = read_firmware(path)

    if len(data) < 64:
        return {
            "file": str(path),
            "kind": kind,
            "size": len(data),
            "maps": [],
            "best": None,
            "note": "ไฟล์เล็กเกินกว่าจะมีตาราง (น่าจะเป็น ECU-ID block ไม่ใช่ firmware)",
        }

    runs = _data_runs(data)
    candidates: list[dict[str, Any]] = []

    for run_start, run_end in runs:
        run = data[run_start:run_end]
        if len(run) < 64:
            continue
        candidates.extend(_scan_run(data, run_start, run_end))

    merged = _merge_overlapping(candidates)
    merged.sort(key=lambda m: -m["score"])
    merged = merged[:max_maps]

    best = None
    if merged:
        top = merged[0]
        dims = _guess_dimensions(data, top["offset"], top["size"])
        best = {
            "offset": top["offset"],
            "offset_hex": top["offset_hex"],
            "score": top["score"],
            "rows": top["rows"],
            "cols": top["cols"],
            "dimensions": dims,
        }

    note = ""
    if not merged:
        note = (
            "ไม่เจอตารางที่มั่นใจได้ — ไฟล์นี้อาจเข้ารหัสไว้ หรือยังไม่มีข้อมูลจูน "
            "อย่าเดาเอง ให้ยึด .xdf หรือคู่มือรุ่นนี้"
        )
    elif merged[0]["score"] < 55:
        note = (
            "เจอแต่ตารางที่คะแนนไม่สูง (ต่ำกว่า 55) — ยังไม่ควรเชื่อ "
            "ให้ยืนยันด้วย .xdf หรือเทียบกับค่าที่อ่านจาก OBD ก่อน"
        )

    return {
        "file": str(path),
        "kind": kind,
        "size": len(data),
        "fill_ratio": round(_fill_ratio(data), 3),
        "data_regions": len(runs),
        "maps": merged,
        "best": best,
        "note": note,
    }


def _data_runs(data: bytes, max_gap: int = 8, min_len: int = 64) -> list[tuple[int, int]]:
    """
    หาช่วงที่มีข้อมูลจริง (ไม่ใช่ fill)

    max_gap = ยอมให้มี fill byte คั่นได้กี่ไบต์ก่อนตัดจบช่วง
              (ตาราง ECU อาจมีค่า 0x00/0xFF จริงอยู่ในตารางบ้าง)
    """
    runs: list[tuple[int, int]] = []
    start = None
    gap = 0

    for i, b in enumerate(data):
        if b in FILL_BYTES:
            if start is not None:
                gap += 1
                if gap > max_gap:
                    end = i - gap + 1
                    if end - start >= min_len:
                        runs.append((start, end))
                    start = None
                    gap = 0
            continue
        gap = 0
        if start is None:
            start = i

    if start is not None:
        end = len(data)
        if end - start >= min_len:
            runs.append((start, end))

    return runs


def _scan_run(data: bytes, run_start: int, run_end: int) -> list[dict[str, Any]]:
    """ลองหาตารางทุกขนาดที่พบบ่อยในแต่ละตำแหน่งของช่วงข้อมูล (ก้าวละ 16 ไบต์)"""
    out: list[dict[str, Any]] = []
    run_len = run_end - run_start

    for dims_rows, dims_cols, bpc in COMMON_DIMS:
        need = dims_rows * dims_cols * bpc
        if need > run_len:
            continue

        for offset in range(run_start, run_end - need + 1, 16):
            block = data[offset : offset + need]
            if sum(1 for b in block if b in FILL_BYTES) / need > 0.20:
                continue
            lo, hi = min(block), max(block)
            if hi < 0x20 or hi - lo < 6:
                continue
            if len(set(block)) < 6:
                continue

            smooth = _grid_smoothness(block, dims_rows, dims_cols)
            if smooth is None:
                continue
            row_d, col_d = smooth
            if row_d > 14 or col_d > 14:
                continue

            score = 100.0 - (row_d + col_d) * 2.2
            score += min(15.0, (hi - lo) / 8.0)
            score = round(max(0.0, min(100.0, score)), 1)
            if score < 30:
                continue

            out.append(
                {
                    "offset": offset,
                    "offset_hex": hex(offset),
                    "size": need,
                    "rows": dims_rows,
                    "cols": dims_cols,
                    "bytes_per_cell": bpc,
                    "score": score,
                    "smoothness_v": round(row_d, 2),
                    "smoothness_h": round(col_d, 2),
                    "value_min": lo,
                    "value_max": hi,
                }
            )

    return out


def _merge_overlapping(maps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    รวมผลที่ทับกัน — ตารางเดียวกันอาจถูกเจอหลายตำแหน่ง/หลายขนาด

    เก็บอันที่คะแนนสูงสุดในแต่ละกลุ่มที่ทับกันเกิน 50%
    """
    if not maps:
        return []
    maps = sorted(maps, key=lambda m: (m["offset"], -m["score"]))
    used: list[dict[str, Any]] = []

    for m in maps:
        m_end = m["offset"] + m["size"]
        overlap_idx = None
        for i, u in enumerate(used):
            u_end = u["offset"] + u["size"]
            ov = min(m_end, u_end) - max(m["offset"], u["offset"])
            if ov > 0 and ov > 0.5 * min(m["size"], u["size"]):
                overlap_idx = i
                break
        if overlap_idx is None:
            used.append(m)
        elif m["score"] > used[overlap_idx]["score"]:
            used[overlap_idx] = m
    return used


def _guess_dimensions(data: bytes, offset: int, size: int) -> dict[str, Any]:
    """
    เดาขนาดตาราง (rows × cols) จากข้อมูลจริง

    วิธี: ลองขนาดที่พบบ่อย แล้วดูว่าแถวเรียงกันเนียนกว่าการอ่านแบบต่อเนื่องไหม
    ถ้าใช่ = ขนาดนั้นน่าจะถูก (ตาราง ECU จริงจะเนียนทั้งแนวตั้งและแนวนอน)
    """
    best = {"rows": 0, "cols": 0, "confidence": 0, "hexdump_hint": ""}
    best_score = -1.0

    for rows, cols, bpc in COMMON_DIMS:
        need = rows * cols * bpc
        if offset + need > len(data):
            continue
        block = data[offset : offset + need]
        if sum(1 for b in block if b in FILL_BYTES) / len(block) > 0.20:
            continue

        row_d, col_d = _grid_smoothness(block, rows, cols)
        if row_d is None:
            continue
        # ตารางจริง: ทั้งแนวตั้งและแนวนอนต้องเนียน
        combined = 100.0 - (row_d + col_d) * 2.0
        if combined > best_score:
            best_score = combined
            best = {
                "rows": rows,
                "cols": cols,
                "confidence": round(max(0.0, min(100.0, combined)), 0),
            }

    if best["rows"]:
        sample = data[offset : offset + min(64, len(data) - offset)]
        best["hexdump_hint"] = sample.hex()
    return best


def _grid_smoothness(block: bytes, rows: int, cols: int) -> tuple[float, float] | None:
    """ค่าเฉลี่ยผลต่างระหว่างช่องข้างเคียง แนวตั้ง/แนวนอน (ยิ่งต่ำยิ่งเนียน)"""
    if rows * cols > len(block):
        return None
    row_diffs, col_diffs = [], []
    for r in range(rows):
        base = r * cols
        for c in range(cols):
            v = block[base + c]
            if c + 1 < cols:
                row_diffs.append(abs(v - block[base + c + 1]))
            if r + 1 < rows:
                col_diffs.append(abs(v - block[(r + 1) * cols + c]))
    if not row_diffs or not col_diffs:
        return None
    return sum(row_diffs) / len(row_diffs), sum(col_diffs) / len(col_diffs)


# ================================================================
# 4. อ่านตารางเป็นตัวเลขจริง (พร้อมตัวคูณ)
# ================================================================


def read_table(
    data: bytes,
    offset: int,
    rows: int,
    cols: int,
    bytes_per_cell: int = 1,
    factor: float = 1.0,
    offset_value: float = 0.0,
    byte_order: str = "big",
) -> list[list[float]]:
    """
    แปลงไบต์ใน firmware เป็นตารางตัวเลข

    factor/offset_value คือการแปลงค่านอกเหนือจากไบต์ดิบ เช่น
        ค่าไฟจุด: raw × 0.3515625 - 22.5 = องศา BTDC
        ค่าเชื้อเพลิง: raw × 0.1 = ms

    ถ้าไม่รู้ค่าแปลง ให้ปล่อย 1.0/0.0 ไว้ แล้วค่อยใส่ทีหลัง (ค่าดิบก็ยัง
    เอาไปเทียบสองไฟล์ได้)
    """
    need = rows * cols * bytes_per_cell
    if offset < 0 or offset + need > len(data):
        raise EcuFileError(
            f"ตารางที่ offset {hex(offset)} ขนาด {rows}×{cols}×{bytes_per_cell} "
            f"เกินขอบไฟล์ ({len(data):,} ไบต์)"
        )

    table: list[list[float]] = []
    for r in range(rows):
        row: list[float] = []
        for c in range(cols):
            pos = offset + (r * cols + c) * bytes_per_cell
            if bytes_per_cell == 1:
                raw = data[pos]
            else:
                raw = int.from_bytes(
                    data[pos : pos + bytes_per_cell],
                    "big" if byte_order == "big" else "little",
                )
            row.append(round(raw * factor + offset_value, 4))
        table.append(row)
    return table


def read_table_from_file(
    path: str | os.PathLike[str],
    offset: int,
    rows: int,
    cols: int,
    **kwargs: Any,
) -> list[list[float]]:
    """อ่านตารางจากไฟล์โดยตรง (ห่อ read_firmware + read_table)"""
    data, _kind = read_firmware(path)
    return read_table(data, offset, rows, cols, **kwargs)


def table_stats(table: list[list[float]]) -> dict[str, Any]:
    """สรุปตาราง: ต่ำสุด/สูงสุด/เฉลี่ย + ตำแหน่งที่ค่าสูงสุด"""
    flat = [v for row in table for v in row]
    if not flat:
        return {"min": 0, "max": 0, "avg": 0, "max_at": None}
    hi = max(flat)
    max_at = None
    for r, row in enumerate(table):
        for c, v in enumerate(row):
            if v == hi:
                max_at = (r, c)
                break
        if max_at:
            break
    return {
        "min": round(min(flat), 4),
        "max": round(hi, 4),
        "avg": round(sum(flat) / len(flat), 4),
        "max_at": max_at,
        "cells": len(flat),
    }


def export_table_csv(
    table: list[list[float]],
    out_path: str | os.PathLike[str],
    row_axis: list[float] | None = None,
    col_axis: list[float] | None = None,
) -> str:
    """
    เขียนตารางเป็น CSV เปิดใน Excel/Google Sheets ได้เลย

    ถ้าให้ row_axis/col_axis มาจะใส่หัวตารางด้วย (เช่น RPM × TPS)
    """
    import csv

    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)

    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        if col_axis:
            head = [""] + [f"{v:g}" for v in col_axis]
            writer.writerow(head)
        for r, row in enumerate(table):
            line: list[Any] = []
            if row_axis:
                line.append(f"{row_axis[r]:g}" if r < len(row_axis) else r)
            line.extend(f"{v:g}" for v in row)
            writer.writerow(line)
    return str(p)


# ================================================================
# 5. เทียบสองไฟล์ — "เปลี่ยนอะไรไปบ้าง" (ใช้บ่อยที่สุดตอนจูน)
# ================================================================


def diff_files(
    old_path: str | os.PathLike[str],
    new_path: str | os.PathLike[str],
    max_regions: int = 50,
) -> dict[str, Any]:
    """
    เทียบ firmware เก่า/ใหม่ ทีละไบต์

    ตอบคำถามที่กินเวลาที่สุดตอนจูน: "ชั้นแก้อะไรไปแล้วบ้าง"
    หรือ "ไฟล์ที่ลูกค้าเอามา เหมือนของเดิมเราไหม"

    คืน regions[] = ช่วงที่ต่างกัน (offset, len, ค่าเดิม→ค่าใหม่)
    """
    old, ok = read_firmware(old_path)
    new, nk = read_firmware(new_path)

    result: dict[str, Any] = {
        "old": str(old_path),
        "new": str(new_path),
        "old_size": len(old),
        "new_size": len(new),
        "same_size": len(old) == len(new),
        "identical": False,
        "diff_bytes": 0,
        "regions": [],
        "truncated": False,
    }

    if old == new:
        result["identical"] = True
        return result

    common = min(len(old), len(new))
    regions: list[dict[str, Any]] = []
    i = 0
    while i < common:
        if old[i] == new[i]:
            i += 1
            continue
        start = i
        # ขยายช่วงที่ต่างกัน (ยอมให้มีไบต์ที่ตรงกันคั่นได้ไม่เกิน 3 ไบต์
        # เพื่อไม่ให้แตกเป็นพันช่วงจาก noise)
        gap = 0
        last_diff = i
        while i < common:
            if old[i] != new[i]:
                last_diff = i
                gap = 0
            else:
                gap += 1
                if gap > 3:
                    break
            i += 1
        end = last_diff + 1
        regions.append(_describe_region(old, new, start, end))
        if len(regions) >= max_regions:
            result["truncated"] = True
            break

    result["diff_bytes"] = sum(r["length"] for r in regions)
    result["regions"] = regions
    result["old_kind"] = ok
    result["new_kind"] = nk

    # ขนาดต่างกัน → บอกด้วยว่าส่วนที่เกินคืออะไร
    if len(old) != len(new):
        longer = "new" if len(new) > len(old) else "old"
        tail = (new[common:] if longer == "new" else old[common:])
        result["tail"] = {
            "source": longer,
            "length": len(tail),
            "fill_only": all(b in FILL_BYTES for b in tail),
            "offset": common,
        }

    return result


def _describe_region(old: bytes, new: bytes, start: int, end: int) -> dict[str, Any]:
    """อธิบายช่วงที่ต่างกัน — ให้อ่านรู้เรื่อง ไม่ใช่ hex ล้วน"""
    o = old[start:end]
    n = new[start:end]
    region: dict[str, Any] = {
        "offset": start,
        "offset_hex": hex(start),
        "length": end - start,
        "old_hex": o[:32].hex(),
        "new_hex": n[:32].hex(),
        "old_min": min(o) if o else 0,
        "old_max": max(o) if o else 0,
        "new_min": min(n) if n else 0,
        "new_max": max(n) if n else 0,
        "direction": _direction(o, n),
    }
    if end - start > 32:
        region["truncated"] = True
    return region


def _direction(old: bytes, new: bytes) -> str:
    """
    ทิศทางการเปลี่ยน — สำคัญมากตอนจูน

    "ขึ้น" = ค่าเพิ่ม (เติมน้ำมันมากขึ้น / ไฟแก่ขึ้น)
    "ลง"  = ค่าลด
    "ปนกัน" = บางช่องขึ้นบางช่องลง (มักเป็นตารางที่แก้เฉพาะจุด)
    """
    ups = sum(1 for a, b in zip(old, new) if b > a)
    downs = sum(1 for a, b in zip(old, new) if b < a)
    if ups and not downs:
        return "ขึ้น"
    if downs and not ups:
        return "ลง"
    if ups and downs:
        return "ปนกัน"
    return "เท่าเดิม"


# ================================================================
# 6. คลังความรู้ ECU (ไม่ต้องมี DB ภายนอก)
# ================================================================

ECU_KNOWLEDGE = {
    "38770-K1M-T01": {
        "model": "PCX 150",
        "flash": 393216,
        "checksum_offset": 0x3FFF8,
        "note": "checksum อยู่ท้ายไฟล์ ไม่ใช่ท้ายข้อมูล — ต้องระบุ offset เอง",
    },
    "38770-KZR-601": {
        "model": "Wave 110i",
        "flash": 262144,
        "checksum_offset": None,
        "note": "ยังไม่ยืนยัน checksum offset — ห้ามเดา",
    },
    "38770-K45-N01": {
        "model": "CBR150R",
        "flash": 262144,
        "checksum_offset": None,
        "note": "ยังไม่ยืนยัน checksum offset — ห้ามเดา",
    },
}


def lookup_ecu(part_number: str) -> dict[str, Any] | None:
    """ค้น ECU ในคลังความรู้ (คืน None ถ้าไม่มี — ไม่เดา)"""
    key = (part_number or "").upper().replace(" ", "")
    if not key:
        return None
    for part, info in ECU_KNOWLEDGE.items():
        if part.upper() == key:
            return {"part_number": part, **info}
    return None


# ================================================================
# 7. บันทึกงานจูน (ไว้ดูย้อนหลังว่าทำอะไรกับรถคันไหน)
# ================================================================


def session_record(
    job: str,
    old_path: str,
    new_path: str,
    notes: str = "",
) -> dict[str, Any]:
    """
    สร้างบันทึกงานจูน 1 ครั้ง — เก็บไว้เป็นหลักฐานว่าทำอะไรไป

    ใช้คู่กับ /จด ของ AI Again: เก็บทั้งตัวเลข (diff) และคำอธิบาย
    """
    d = diff_files(old_path, new_path)
    old_fp = fingerprint(old_path)
    new_fp = fingerprint(new_path)

    ups = sum(1 for r in d["regions"] if r["direction"] == "ขึ้น")
    downs = sum(1 for r in d["regions"] if r["direction"] == "ลง")
    mixed = sum(1 for r in d["regions"] if r["direction"] == "ปนกัน")

    return {
        "job": job,
        "when": _now(),
        "old": old_fp,
        "new": new_fp,
        "diff": d,
        "summary": {
            "identical": d["identical"],
            "regions": len(d["regions"]),
            "diff_bytes": d["diff_bytes"],
            "up": ups,
            "down": downs,
            "mixed": mixed,
        },
        "notes": notes,
    }


def _now() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y-%m-%d %H:%M")


def save_session(record: dict[str, Any], memory_dir: str | os.PathLike[str]) -> str:
    """เก็บบันทึกงานจูนลง memory/ecu_sessions.json"""
    p = Path(memory_dir) / "ecu_sessions.json"
    p.parent.mkdir(parents=True, exist_ok=True)

    data = []
    if p.exists():
        try:
            with p.open(encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, list):
                data = []
        except (json.JSONDecodeError, OSError):
            data = []

    data.append(record)
    tmp = p.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    return str(p)


def load_sessions(memory_dir: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """อ่านบันทึกงานจูนทั้งหมด"""
    p = Path(memory_dir) / "ecu_sessions.json"
    if not p.exists():
        return []
    try:
        with p.open(encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


# ================================================================
# 8. ตรวจความสมเหตุสมผลก่อนแฟลช (กัน ECU ตาย)
# ================================================================


def pre_flash_check(
    original_path: str | os.PathLike[str],
    tuned_path: str | os.PathLike[str],
) -> dict[str, Any]:
    """
    ตรวจก่อนแฟลช — ชุดคำถามที่ถ้าตอบไม่ได้แล้วแฟลชคือการเสี่ยง

    ตรวจ:
      1. ขนาดไฟล์ต้องเท่ากัน (ถ้าไม่เท่า = ไฟล์ผิดรุ่น → ECU ตาย)
      2. ต้องมี ECU-ID ตรงกัน
      3. ต้องไม่ใช่ไฟล์ flash ว่าง
      4. บอกจำนวนไบต์ที่เปลี่ยน (ถ้าเปลี่ยนเกิน 30% = น่าสงสัย)
      5. เตือนเรื่อง checksum (ไฟล์นี้ไม่คำนวณ checksum ให้ เพราะแต่ละรุ่น
         คนละอัลกอริทึม — ต้องใช้เครื่องมือของรุ่นนั้นยืนยัน)

    คืน dict: ok (bool), blockers[] (ห้ามแฟลช), warnings[]
    """
    blockers: list[str] = []
    warnings: list[str] = []

    try:
        o_fp = fingerprint(original_path)
        t_fp = fingerprint(tuned_path)
    except EcuFileError as exc:
        return {"ok": False, "blockers": [str(exc)], "warnings": []}

    if o_fp["size"] != t_fp["size"]:
        blockers.append(
            f"ขนาดไฟล์ไม่เท่ากัน ({o_fp['size']:,} vs {t_fp['size']:,} ไบต์) "
            "— ไฟล์อาจเป็นคนละรุ่น ห้ามแฟลช"
        )

    o_ids = {i["value"] for i in o_fp["ecu_ids"] if i["confidence"] >= 75}
    t_ids = {i["value"] for i in t_fp["ecu_ids"] if i["confidence"] >= 75}
    if o_ids and t_ids and not (o_ids & t_ids):
        blockers.append(
            f"ECU-ID ไม่ตรงกัน ({sorted(o_ids)} vs {sorted(t_ids)}) — ห้ามแฟลช"
        )

    t_data = t_fp.get("data_ratio", 0.0)
    o_data = o_fp.get("data_ratio", 0.0)
    if t_data == 0.0:
        blockers.append(
            "ไฟล์จูนไม่มีข้อมูลจริงเลย (เป็น flash ว่าง) — แฟลชแล้ว ECU ตาย"
        )
    elif o_data > 0 and t_data < o_data * 0.5:
        blockers.append(
            f"ข้อมูลในไฟล์จูนหายไปกว่าครึ่ง (เดิม {o_data * 100:.1f}% เหลือ "
            f"{t_data * 100:.1f}%) — ไฟล์อาจถูกตัดทอน"
        )
    if t_fp["fill_ratio"] > 0.999 and o_data > 0.01:
        blockers.append("ไฟล์จูนเป็น fill ล้วน 99.9% — ผิดปกติ")

    try:
        d = diff_files(original_path, tuned_path, max_regions=200)
        if d["diff_bytes"] > o_fp["size"] * 0.30:
            warnings.append(
                f"เปลี่ยนไป {d['diff_bytes']:,} ไบต์ "
                f"({d['diff_bytes'] / max(1, o_fp['size']) * 100:.0f}% ของไฟล์) — มากผิดปกติ"
            )
    except EcuFileError:
        pass

    warnings.append(
        "ไฟล์นี้ไม่ได้คำนวณ checksum ให้ — ECU แต่ละรุ่นคนละอัลกอริทึม "
        "ต้องยืนยันด้วยเครื่องมือของรุ่นนั้นก่อนแฟลช"
    )
    warnings.append("สำรองไฟล์เดิมไว้ก่อนทุกครั้ง และอย่าแฟลชตอนแบตอ่อน")

    return {
        "ok": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "original": o_fp,
        "tuned": t_fp,
    }


# ================================================================
# 9. CLI (ไว้ทดสอบ/ใช้งานเดี่ยว ๆ ได้)
# ================================================================


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        description="ecutune — อ่าน/หา/เทียบ firmware ECU (อ่านอย่างเดียว)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_fp = sub.add_parser("fingerprint", help="ลายนิ้วมือ + ECU-ID")
    p_fp.add_argument("path")
    p_fp.add_argument("--json", action="store_true")

    p_map = sub.add_parser("maps", help="หาแผนที่เชื้อเพลิง/ไฟจุด")
    p_map.add_argument("path")
    p_map.add_argument("--json", action="store_true")

    p_diff = sub.add_parser("diff", help="เทียบสองไฟล์")
    p_diff.add_argument("old")
    p_diff.add_argument("new")
    p_diff.add_argument("--json", action="store_true")

    p_tbl = sub.add_parser("table", help="อ่านตารางเป็นตัวเลข/CSV")
    p_tbl.add_argument("path")
    p_tbl.add_argument("--offset", required=True, help="เช่น 0x20000")
    p_tbl.add_argument("--rows", type=int, default=16)
    p_tbl.add_argument("--cols", type=int, default=16)
    p_tbl.add_argument("--bpc", type=int, default=1, help="bytes per cell")
    p_tbl.add_argument("--factor", type=float, default=1.0)
    p_tbl.add_argument("--offset-value", type=float, default=0.0)
    p_tbl.add_argument("--csv")

    p_chk = sub.add_parser("check", help="ตรวจก่อนแฟลช")
    p_chk.add_argument("original")
    p_chk.add_argument("tuned")

    args = parser.parse_args(argv)

    try:
        if args.cmd == "fingerprint":
            r = fingerprint(args.path)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                print(f"ไฟล์      : {r['name']}  ({r['kind']})")
                print(f"ขนาด      : {r['size']:,} ไบต์ — {r['standard_class']}")
                print(f"md5       : {r['md5']}")
                print(f"alignment : {r['alignment']:,}")
                print(f"fill      : {r['fill_ratio'] * 100:.1f}%")
                print("ECU-ID:")
                for i in r["ecu_ids"][:6]:
                    print(
                        f"  {i['value']:<20} @ {i['offset_hex']:<9} "
                        f"{i['kind']} ({i['confidence']}%)"
                    )

        elif args.cmd == "maps":
            r = find_maps(args.path)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                print(f"ไฟล์: {Path(args.path).name}  ({r['size']:,} ไบต์)")
                if r["note"]:
                    print(f"⚠️  {r['note']}")
                for m in r["maps"][:10]:
                    print(
                        f"  {m['offset_hex']:<10} {m['rows']}x{m['cols']:<3} "
                        f"score {m['score']:<6} เนียน {m['smoothness_v']}/{m['smoothness_h']} "
                        f"ค่า {m['value_min']}-{m['value_max']}"
                    )
                if r["best"]:
                    b = r["best"]
                    print(
                        f"→ น่าจะเป็นตาราง {b['rows']}×{b['cols']} "
                        f"ที่ {b['offset_hex']} (คะแนน {b['score']})"
                    )

        elif args.cmd == "diff":
            r = diff_files(args.old, args.new)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                if r["identical"]:
                    print("✅ สองไฟล์เหมือนกันทุกไบต์")
                else:
                    print(f"ต่างกัน {r['diff_bytes']:,} ไบต์ / {len(r['regions'])} ช่วง")
                    for g in r["regions"][:15]:
                        print(
                            f"  {g['offset_hex']:<10} {g['length']:>4} ไบต์  "
                            f"{g['old_hex'][:16]} → {g['new_hex'][:16]}  ({g['direction']})"
                        )

        elif args.cmd == "table":
            table = read_table_from_file(
                args.path,
                int(args.offset, 0),
                args.rows,
                args.cols,
                bytes_per_cell=args.bpc,
                factor=args.factor,
                offset_value=args.offset_value,
            )
            st = table_stats(table)
            print(f"ตาราง {args.rows}×{args.cols} @ {args.offset}")
            print(f"ต่ำสุด {st['min']}  สูงสุด {st['max']}  เฉลี่ย {st['avg']}")
            for row in table[:8]:
                print("  " + " ".join(f"{v:7.2f}" for v in row[:10]))
            if args.csv:
                print("บันทึก:", export_table_csv(table, args.csv))

        elif args.cmd == "check":
            r = pre_flash_check(args.original, args.tuned)
            if r["ok"]:
                print("✅ ผ่านการตรวจเบื้องต้น")
            else:
                print("🛑 ห้ามแฟลช:")
                for b in r["blockers"]:
                    print("  -", b)
            for w in r["warnings"]:
                print("⚠️ ", w)

    except EcuFileError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
