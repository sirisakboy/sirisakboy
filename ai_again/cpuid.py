#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cpuid.py — ตรวจว่า firmware กล่อง ECU ใช้ CPU ตระกูลไหน
======================================================

ทำไมต้องมี
    ตอนจูน ถ้าต้องถอดรหัส/แก้ไฟล์ลึกกว่าระดับตาราง (เช่นหา checksum,
    หา routine ที่คุม limiter) สิ่งแรกที่ต้องรู้คือ **CPU อะไร** เพราะ:
      - ตัว disassembler/checksum algorithm ต่างกันคนละแบบ
      - base address ของ flash ต่างกัน
      - ถ้าเดา CPU ผิด เครื่องมือที่ใช้ต่อจะให้ผลผิดทั้งหมด

    ไฟล์ .bin ไม่มี header บอก CPU (ต่างจาก .elf) จึงต้องดูจาก
    **รูปแบบไบต์ของคำสั่งเครื่อง** (instruction pattern) เหมือนที่
    Detect It Easy ทำ

ที่มาของฐานข้อมูล
    ดัดแปลงจาก ECU-ArchID ของ AlexDev-TH
    https://github.com/AlexDev-TH/ECU-ArchID  (MIT License, © 2026 AlexDev-TH)
    ฐานข้อมูล 34 ตระกูล CPU · 237 pattern ที่ผ่านการถอดด้วย Ghidra/IDA มาแล้ว
    ไฟล์ต้นฉบับ: src/EcuArchId.Core/Signatures/signatures.json
    ไฟล์ในโปรเจกต์นี้: data/cpu_signatures.json (คงรูปแบบเดิมทุกไบต์)

    หลักการให้คะแนน (เหมือนต้นฉบับ):
      - แต่ละ pattern มี weight ตามความจำเพาะ
      - นับเฉพาะ pattern ที่ "ควรเจอ" (role prologue/call/return) และ
        หารด้วยจำนวนที่ควรเจอในไฟล์ขนาดนั้น → ได้อัตราการพบ
      - ตัด arch ที่อัตราต่ำกว่า 1/4 ของ arch ที่ดีที่สุดออก
      - ถ้าคะแนนสูงสุดไม่ถึงเกณฑ์ หรือห่างจากอันดับ 2 ไม่พอ → ตอบ "ไม่ทราบ"

    **ไม่เดา** — คืน "ไม่ทราบ" พร้อมเหตุผล ดีกว่าให้ CPU ผิด

ใช้ในโค้ด
    import cpuid
    r = cpuid.detect("/path/to/firmware.bin")
    r["cpu"]        # "v850" หรือ None
    r["confidence"] # 0-100
    r["reason"]     # อธิบายว่าทำไม
"""

from __future__ import annotations

import json
import os
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ================================================================
# ค่าคงที่
# ================================================================

DATA_FILE = Path(__file__).parent / "data" / "cpu_signatures.json"

# เกณฑ์เดียวกับ ECU-ArchID ต้นฉบับ
UNKNOWN_THRESHOLD = 6.0   # ต่ำกว่านี้ = ไม่กล้าฟันธง
PATTERN_CAP = 30.0        # เพดานคะแนนต่อ pattern
MIN_MARGIN = 2.0          # ต้องชนะอันดับ 2 อย่างน้อยเท่านี้
# ไฟล์เล็กกว่านี้ไม่พอให้ตัดสิน
MIN_FILE_BYTES = 2048

# ขนาดที่ใช้สุ่มตัวอย่าง (อ่านทั้งไฟล์ถ้าเล็กกว่านี้)
SAMPLE_BYTES = 512 * 1024


# ================================================================
# Pattern — รูปแบบไบต์พร้อม mask
# ================================================================


@dataclass
class Pattern:
    """
    รูปแบบไบต์ เช่น "000B 0009" หรือ "[40/F0]0B 0009"

    XX = ไบต์ตรงตัว, ?? = อะไรก็ได้, X? / ?X = ครึ่งไบต์,
    [VV/MM] = (byte & MM) == VV
    """

    text: str
    values: bytes
    masks: bytes
    name: str = ""
    role: str = ""
    weight: float = 1.0

    @property
    def length(self) -> int:
        return len(self.values)

    @property
    def fixed_bits(self) -> int:
        """จำนวนบิตที่ตรึง — บอกว่า pattern จำเพาะแค่ไหน"""
        return sum(bin(m).count("1") for m in self.masks)

    def matches_at(self, data: bytes, pos: int) -> bool:
        """ตรวจว่าตรงที่ตำแหน่งนี้ไหม"""
        if pos + self.length > len(data):
            return False
        for i in range(self.length):
            if data[pos + i] & self.masks[i] != self.values[i]:
                return False
        return True


def parse_pattern(text: str, name: str = "", role: str = "", weight: float = 1.0) -> Pattern:
    """
    แปลงสตริง pattern เป็น Pattern

    รองรับทั้งแบบมีช่องว่างคั่น ("000B 0009") และติดกัน ("000B0009")
    """
    values = bytearray()
    masks = bytearray()
    s = text.replace(" ", "")

    i = 0
    while i < len(s):
        if s[i] == "[":
            end = s.find("]", i)
            if end < 0:
                raise ValueError(f"วงเล็บ [ ไม่ปิดใน pattern: {text}")
            parts = s[i + 1 : end].split("/")
            if len(parts) != 2:
                raise ValueError(f"ต้องเป็น [VV/MM] ใน pattern: {text}")
            mask = int(parts[1], 16)
            value = int(parts[0], 16)
            if value & ~mask & 0xFF:
                raise ValueError(f"ค่าอยู่นอก mask ใน pattern: {text}")
            values.append(value)
            masks.append(mask)
            i = end + 1
            continue

        if i + 1 >= len(s):
            raise ValueError(f"hex ไม่ครบคู่ใน pattern: {text}")

        v = 0
        m = 0
        for n in range(2):
            c = s[i + n]
            v <<= 4
            m <<= 4
            if c == "?":
                continue
            v |= int(c, 16)
            m |= 0x0F
        values.append(v)
        masks.append(m)
        i += 2

    if not values:
        raise ValueError(f"pattern ว่าง: {text}")

    return Pattern(text, bytes(values), bytes(masks), name, role, weight)


# ================================================================
# ฐานข้อมูล
# ================================================================


@dataclass
class Arch:
    """CPU 1 ตระกูล"""

    id: str
    name: str
    family: str
    endian: str
    align: int
    patterns: list[Pattern] = field(default_factory=list)
    ghidra: str = ""
    ida: str = ""
    ecus: str = ""


_database: list[Arch] | None = None
_load_error: str = ""


def load_database(path: str | os.PathLike[str] | None = None) -> list[Arch]:
    """
    โหลดฐานข้อมูล CPU (cache ไว้)

    ถ้าโหลดไม่ได้จะคืน [] และเก็บเหตุผลไว้ใน last_error()
    """
    global _database, _load_error

    if _database is not None and path is None:
        return _database

    target = Path(path) if path else DATA_FILE
    if not target.is_file():
        _load_error = f"ไม่พบไฟล์ฐานข้อมูล: {target}"
        return []

    try:
        with target.open(encoding="utf-8") as fh:
            raw = json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        _load_error = f"อ่านฐานข้อมูลไม่ได้: {exc}"
        return []

    archs: list[Arch] = []
    for item in raw.get("architectures", []):
        patterns: list[Pattern] = []
        for p in item.get("patterns", []):
            try:
                patterns.append(
                    parse_pattern(
                        p["bytes"],
                        name=p.get("name", ""),
                        role=p.get("role", ""),
                        weight=float(p.get("weight", 1.0)),
                    )
                )
            except (ValueError, KeyError):
                continue  # pattern เสีย 1 อันไม่ควรทำให้ทั้งฐานหาย

        archs.append(
            Arch(
                id=item.get("id", "?"),
                name=item.get("name", "?"),
                family=item.get("family", ""),
                endian=item.get("endian", ""),
                align=int(item.get("align", 1) or 1),
                patterns=patterns,
                ghidra=item.get("ghidra", ""),
                ida=item.get("ida", ""),
                ecus=item.get("ecus", ""),
            )
        )

    if not archs:
        _load_error = "ฐานข้อมูลว่างเปล่า"
        return []

    if path is None:
        _database = archs
    return archs


def last_error() -> str:
    return _load_error



# ================================================================
# ตัวถอดรหัสคำสั่ง call (พอร์ตจาก CallDecoders.cs ของ ECU-ArchID)
# ================================================================
# หลักคิด: ถ้า "jsr.w rel16" ของ M16C กระโดดไปตกที่ "จุดเริ่มฟังก์ชัน"
# บ่อยกว่าการสุ่มอย่างมีนัยสำคัญ = ไฟล์นี้เป็นโค้ด M16C จริง
# นี่คือหลักฐานที่แข็งแรงที่สุดของ M16C/H8 และเป็นตัวที่ทำให้ต้นฉบับ
# รายงาน 94-100% (pattern อย่างเดียวให้แค่ 40-50%)

CALL_DECODERS: dict[str, dict[str, Any]] = {
    # --- พอร์ตตรงจาก CallDecoders.cs (ห้ามแต่งเอง: pattern ที่ไม่มีในต้นฉบับ
    #     เช่น [ED/F0] จะถูก BytePattern.Parse ปฏิเสธเพราะค่าอยู่นอก mask) ---
    "m16c-jsra": {
        "name": "jsr.a abs20",
        "bytes": "FD????[00/F0]",
        "align": 1,
        "target": lambda d, p: d[p + 1] | (d[p + 2] << 8) | ((d[p + 3] & 0x0F) << 16),
    },
    "m16c-jsrw": {
        "name": "jsr.w rel16",
        "bytes": "F5????",
        "align": 1,
        "target": lambda d, p: p + 1 + _le16_signed(d, p + 1),
    },
    "m32c-jsra": {
        "name": "jsr.a abs24",
        "bytes": "CD??????",
        "align": 1,
        "target": lambda d, p: d[p + 1] | (d[p + 2] << 8) | (d[p + 3] << 16),
    },
    "h8-jsr24": {
        "name": "jsr @abs24",
        "bytes": "5E??????",
        "align": 2,
        "target": lambda d, p: (d[p + 1] << 16) | (d[p + 2] << 8) | d[p + 3],
    },
    "c166-calls": {
        "name": "calls seg,addr",
        "bytes": "DA??????",
        "align": 2,
        "target": lambda d, p: (d[p + 1] << 16) | d[p + 2] | (d[p + 3] << 8),
    },
    "c166-calla": {
        "name": "calla cc_UC,addr",
        "bytes": "CA00????",
        "align": 2,
        "target": lambda d, p: d[p + 2] | (d[p + 3] << 8),
    },
    "v850-jarl22": {
        "name": "jarl disp22,lp",
        "bytes": "[0D/1F]??????",
        "align": 2,
        "target": lambda d, p: _v850_jarl22_disp(d, p),
    },
    "v850-jarl32": {
        "name": "jarl disp32,lp",
        "bytes": "FF02[00/01]??????",
        "align": 2,
        "target": lambda d, p: p + _le32_signed(d, p + 2),
    },
    "rl78-call": {
        "name": "call !addr16",
        "bytes": "FD????",
        "align": 1,
        "target": lambda d, p: d[p + 1] | (d[p + 2] << 8),
    },
}

CALL_WEIGHT = 0.8
CALL_CAP = 30.0


def _le16_signed(d: bytes, p: int) -> int:
    v = d[p] | (d[p + 1] << 8)
    return v - 0x10000 if v >= 0x8000 else v


def _v850_jarl22_disp(d: bytes, p: int) -> int:
    """
    disp22 ของ V850 jarl (มีเครื่องหมาย + คูณ 2)

    ต้นฉบับ: p + Sext(((Le16(d,p) & 0x3F) << 16) | Le16(d,p+2), 22)
    """
    v = ((d[p] | (d[p + 1] << 8)) & 0x3F) << 16 | (d[p + 2] | (d[p + 3] << 8))
    if v >= 0x200000:
        v -= 0x400000
    return v + p  # คืน target ตรง ๆ (ไม่คูณ 2 ตามต้นฉบับ)


def _le32_signed(d: bytes, p: int) -> int:
    v = d[p] | (d[p + 1] << 8) | (d[p + 2] << 16) | (d[p + 3] << 24)
    return v - 0x100000000 if v >= 0x80000000 else v


# ================================================================
# การตรวจ
# ================================================================


def detect(
    path: str | os.PathLike[str],
    data: bytes | None = None,
) -> dict[str, Any]:
    """
    ตรวจ CPU ของ firmware

    คืน dict:
        cpu          id ของ CPU ที่มั่นใจที่สุด (None = ไม่ทราบ)
        name         ชื่อเต็ม
        confidence   0-100
        reason       เหตุผลที่คนอ่านเข้าใจ
        candidates   อันดับทั้งหมดพร้อมคะแนน (ไว้ดูหลักฐาน)
        samples      จำนวนตำแหน่งที่สแกน
    """
    if data is None:
        p = Path(path)
        if not p.is_file():
            return _unknown(f"ไม่พบไฟล์: {path}")
        size = p.stat().st_size
        if size == 0:
            return _unknown("ไฟล์ว่าง 0 ไบต์")
        if size < MIN_FILE_BYTES:
            return _unknown(
                f"ไฟล์เล็กเกินไป ({size} ไบต์) — ต้องอย่างน้อย {MIN_FILE_BYTES} ไบต์"
            )
        # อ่านเฉพาะส่วนต้นถ้าไฟล์ใหญ่ (CPU pattern กระจายทั่วไฟล์อยู่แล้ว)
        with p.open("rb") as fh:
            data = fh.read(SAMPLE_BYTES)
    elif len(data) < MIN_FILE_BYTES:
        return _unknown(f"ข้อมูลเล็กเกินไป ({len(data)} ไบต์)")

    archs = load_database()
    if not archs:
        return _unknown(f"โหลดฐานข้อมูล CPU ไม่ได้: {last_error()}")

    # --- ให้คะแนนทุก arch ---
    scored: list[dict[str, Any]] = []
    for arch in archs:
        s = _score_arch(arch, data)
        if s is None:
            continue
        scored.append(s)

    if not scored:
        active, _f = active_bytes(data)
        if active == 0:
            return _unknown(
                "ไฟล์นี้เป็น flash ว่างทั้งไฟล์ (หรือข้อมูลซ้ำแบบเดียว) — ไม่มีโค้ดให้ตรวจ"
            )
        return _unknown("ไม่พบ pattern ของ CPU ใดเลย")

    scored.sort(key=lambda x: -x["score"])
    best = scored[0]

    # --- ตัดสิน ---
    if best["score"] < UNKNOWN_THRESHOLD:
        return _unknown(
            f"หลักฐานไม่พอ (คะแนนสูงสุด {best['score']:.1f} < {UNKNOWN_THRESHOLD}) — "
            "ไฟล์อาจเป็นข้อมูล calibration ล้วน ไม่ใช่โค้ดโปรแกรม",
            candidates=scored[:5],
        )

    if not best.get("corroborated"):
        return _unknown(
            f"เจอหลักฐานของ {best['id']} แต่มาจากแหล่งเดียว "
            "(ต้องมีอย่างน้อย 2 แหล่งอิสระจึงจะยืนยัน)",
            candidates=scored[:5],
        )

    runner_up = scored[1] if len(scored) > 1 else None
    margin = best["score"] - (runner_up["score"] if runner_up else 0.0)

    if runner_up and margin < MIN_MARGIN:
        return _unknown(
            f"แยกไม่ออกระหว่าง {best['id']} ({best['score']:.1f}) กับ "
            f"{runner_up['id']} ({runner_up['score']:.1f}) — ห่างกันแค่ {margin:.1f} "
            f"(ต้องห่าง {MIN_MARGIN})",
            candidates=scored[:5],
        )

    # ความมั่นใจ = ส่วนแบ่งกำลังสอง × saturation
    # (สูตรเดียวกับต้นฉบับ — evidence ดิบ 11.3 ไม่ได้แปลว่า 11% เพราะ
    #  มันเป็น log10 ของ p-value ไม่ใช่เปอร์เซ็นต์)
    import math

    sum_sq = sum(c["score"] ** 2 for c in scored if c["score"] > 0)
    share = (best["score"] ** 2 / sum_sq) if sum_sq > 0 else 0.0
    saturation = 1.0 - math.exp(-best["score"] / 10.0)
    conf = round(100.0 * share * saturation, 0)

    return {
        "cpu": best["id"],
        "name": best["name"],
        "family": best["family"],
        "endian": best["endian"],
        "ghidra": best["ghidra"],
        "ida": best["ida"],
        "ecus": best["ecus"],
        "confidence": round(conf, 1),
        "reason": (
            f"เจอ pattern ของ {best['id']} ตรงกว่า CPU อื่น "
            f"({best['score']:.1f} คะแนน, ห่างอันดับ 2 {margin:.1f})"
        ),
        "candidates": scored[:5],
        "samples": len(data),
        "ok": True,
    }


def _unknown(reason: str, candidates: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """คำตอบ "ไม่ทราบ" — พร้อมเหตุผลเสมอ ไม่เดา"""
    return {
        "cpu": None,
        "name": None,
        "confidence": 0.0,
        "reason": reason,
        "candidates": candidates or [],
        "ok": False,
    }



def _function_starts(arch: Arch, data: bytes, mask: bytearray) -> list[bool]:
    """
    หาตำแหน่งที่ "ฟังก์ชันเริ่มได้"

    วิธีเดียวกับต้นฉบับ:
      1. ตามหลังคำสั่ง return (+ delay slot/alignment ไม่เกิน 8 ไบต์)
         โดยข้าม fill ที่คั่นอยู่ (ไม่เกิน 64 ไบต์)
      2. ที่ pattern prologue ที่ยาว >= 16 บิต
    """
    n = len(data)
    starts = [False] * n
    slack = 8
    max_fill = 64

    # 1) ตามหลัง return
    returns = [p for p in arch.patterns if p.role == "return"]
    return_ends = [False] * (n + 1)
    any_return = False
    for pat in returns:
        pos = 0
        while pos + pat.length <= n:
            idx = data.find(bytes([pat.values[0]]), pos) if False else -1
            if pat.matches_at(data, pos) and mask[pos]:
                return_ends[pos + pat.length] = True
                any_return = True
            pos += 1

    if any_return:
        fill = 0
        for o in range(1, n):
            fill = fill + 1 if data[o - 1] in (0x00, 0xFF) else 0
            q = o - min(fill, max_fill)
            lo = max(0, q - slack)
            if any(return_ends[lo : o + 1]) and mask[o]:
                starts[o] = True

    # 2) prologue ที่ยาวพอ
    for pat in arch.patterns:
        if pat.role != "prologue" or pat.fixed_bits < 16:
            continue
        pos = 0
        while pos + pat.length <= n:
            if pat.matches_at(data, pos) and mask[pos]:
                starts[pos] = True
            pos += 1

    return starts


def _call_landing(
    arch: Arch, data: bytes, mask: bytearray, starts: list[bool]
) -> tuple[float, int, int]:
    """
    ตรวจว่า call ของ CPU นี้กระโดดไปตกที่จุดเริ่มฟังก์ชันบ่อยแค่ไหน

    คืน (surprise, hits, expected)

    หลักคิด: ถ้าเป็นโค้ดของ CPU นี้จริง call ส่วนใหญ่จะตกที่จุดเริ่มฟังก์ชัน
    ถ้าเป็น CPU อื่น การถอดรหัสจะให้ address สุ่ม → ตกที่จุดเริ่มน้อยมาก
    """
    calls = _arch_calls(arch)
    if not calls:
        return 0.0, 0, 0

    best_surprise = 0.0
    best_hits = 0
    best_expected = 0

    for dec_id in calls:
        dec = CALL_DECODERS.get(dec_id)
        if dec is None:
            continue
        pat = parse_pattern(dec["bytes"])
        align = dec.get("align", 1)
        n = len(data)
        hits = 0
        landings = 0

        pos = 0
        while pos + pat.length <= n:
            if pat.matches_at(data, pos) and mask[pos] and pos % align == 0:
                target = dec["target"](data, pos)
                hits += 1
                if 0 <= target < n and starts[target]:
                    landings += 1
                pos += pat.length
            else:
                pos += 1

        if hits == 0:
            continue

        total_starts = sum(starts)
        null_rate = total_starts / n if n else 0.0
        expected = hits * null_rate * 1.5 + 1.0
        surprise = _poisson_surprise(landings, expected)

        if surprise > best_surprise:
            best_surprise = surprise
            best_hits = hits
            best_expected = round(expected, 2)

    return best_surprise, best_hits, best_expected


def _arch_calls(arch: Arch) -> list[str]:
    """รหัส call decoder ของ arch นี้"""
    return _ARCH_CALLS.get(arch.id, [])


# map arch id → call decoder ids (จาก signatures.json ต้นฉบับ)
_ARCH_CALLS = {
    "m16c": ["m16c-jsra", "m16c-jsrw"],
    "m32c": ["m32c-jsra"],
    "h8": ["h8-jsr24"],
    "c166": ["c166-calls", "c166-calla"],
    "v850": ["v850-jarl22", "v850-jarl32"],
    "rl78": ["rl78-call"],
}


def _score_arch(arch: Arch, data: bytes, freq: dict[int, float] | None = None) -> dict[str, Any] | None:
    """
    ให้คะแนน arch หนึ่งตัว ด้วยวิธีเดียวกับ ECU-ArchID ต้นฉบับ

    หลักคิด (สำคัญ: ไม่ใช่ "นับว่ามี pattern หรือเปล่า" — แบบนั้นจะหลงง่าย
    เพราะ pattern สั้น ๆ ไปเจอในไฟล์ CPU อื่นได้ด้วยความบังเอิญ):

      1. lambda = จำนวนครั้งที่ "คาดว่าจะเจอถ้าไม่ใช่ CPU นี้"
         = max(โอกาสบังเอิญจากไบต์ในไฟล์, อัตราที่วัดได้ในโค้ด CPU อื่น) × 1.25 + 0.1
      2. surprise = -log10(P(X >= k | Poisson(lambda)))
         คือ "เจอบ่อยกว่าที่ควรอย่างมีนัยสำคัญแค่ไหน"
      3. points = min(weight/1.5, 1) × min(surprise, 30)
         pattern ที่มี fixed bits <= 8 และไม่ต้อง align = ไม่มีข้อมูล → 0 คะแนน
      4. เลือก 3 อันดับแรก คูณ rank [1.0, 0.8, 0.6] รวมกัน
      5. ถ้ามี return ที่แข็งแรง (>= 16 bits) แต่ไม่เจอเลยในไฟล์ใหญ่ → หาร 2
      6. ต้องมีหลักฐานจาก >= 2 แหล่งอิสระ ไม่งั้นคะแนนถูกกด
    """
    if not arch.patterns:
        return None

    n = len(data)
    active, freq, mask = analyse(data)
    if active == 0:
        return None

    align = max(1, arch.align)
    positions = max(1, active // align)

    scored_points: list[float] = []
    items: list[dict[str, Any]] = []
    max_surprise = 0.0
    strong_returns: list[tuple[float, int]] = []  # (surprise, fixed_bits)

    for pat in arch.patterns:
        hits = _count_hits(pat, data, limit=2000, mask=mask, align=align)
        lam = _baseline(pat, positions, hits, freq)

        surprise = _poisson_surprise(hits, lam)

        # pattern ที่ไม่มีข้อมูล (1 ไบต์ ไม่ align) ไม่ควรได้คะแนน
        informative = pat.fixed_bits > 8 or arch.align > 1
        points = min(1.0, pat.weight / 1.5) * min(surprise, PATTERN_CAP) if informative else 0.0
        scored_points.append(points)

        if pat.role == "return" and pat.fixed_bits >= 16:
            strong_returns.append((surprise, pat.fixed_bits))

        max_surprise = max(max_surprise, surprise)
        items.append(
            {
                "name": pat.name or pat.text,
                "role": pat.role,
                "hits": hits,
                "lambda": round(lam, 3),
                "surprise": round(surprise, 2),
                "points": round(points, 2),
            }
        )

    # --- รวม 3 อันดับแรก ---
    scored_points.sort(reverse=True)
    ranks = (1.0, 0.8, 0.6)
    pattern_evidence = sum(v * ranks[i] for i, v in enumerate(scored_points[:3]))

    # return ที่ควรมีแต่ไม่มี → น่าสงสัย
    if strong_returns and max(s for s, _b in strong_returns) < 3 and n >= 16 * 1024:
        pattern_evidence *= 0.5

    # --- นับแหล่งหลักฐานอิสระ ---
    # ต้นฉบับนับ pattern ที่ surprise >= 3 **โดยไม่สน points**
    # (pattern weight 0 เช่น "rts" ยังเป็นหลักฐานได้ แม้ให้คะแนน 0)
    # บั๊กเดิมของผม: กรอง points >= 1 ทำให้ M16C เหลือแหล่งเดียว
    # แล้วถูกกดคะแนนจนตอบ "ไม่ทราบ" ทั้งที่ rts เจอ 217 ครั้ง
    corroborating = [it for it in items if it["surprise"] >= 3]
    non_return = {it["name"] for it in corroborating if it["role"] != "return"}
    has_return = any(it["role"] == "return" for it in corroborating)
    sources = len(non_return) + (1 if has_return else 0)

    # pattern เดียวยาว ๆ ที่เด่นมาก อาจพอเป็น 2 แหล่ง
    if sources == 1 and len(corroborating) == 1 and corroborating[0]["role"] != "return":
        if corroborating[0]["surprise"] >= 20 and _fixed_bits_of(arch, corroborating[0]["name"]) >= 20:
            sources = 2

    # --- หลักฐานที่ 2: call ต้องตกที่จุดเริ่มฟังก์ชัน ---
    call_evidence = 0.0
    call_hits = 0
    call_expected = 0
    if _arch_calls(arch):
        starts = _function_starts(arch, data, mask)
        surprise_c, call_hits, call_expected = _call_landing(arch, data, mask, starts)
        call_evidence = CALL_WEIGHT * min(surprise_c, CALL_CAP)
        if surprise_c >= 3 and call_hits:
            sources += 1
            corroborating.append(
                {
                    "name": f"call target ({arch.id})",
                    "role": "call",
                    "hits": call_hits,
                    "lambda": call_expected,
                    "surprise": round(surprise_c, 2),
                    "points": round(call_evidence, 2),
                }
            )

    evidence = pattern_evidence + call_evidence
    corroborated = sources >= 2
    if not corroborated and evidence > UNKNOWN_THRESHOLD - 1:
        evidence = UNKNOWN_THRESHOLD - 1

    if evidence <= 0:
        return None

    return {
        "id": arch.id,
        "name": arch.name,
        "family": arch.family,
        "endian": arch.endian,
        "ghidra": arch.ghidra,
        "ida": arch.ida,
        "ecus": arch.ecus,
        "score": round(evidence, 2),
        "found_patterns": len(corroborating),
        "sources": sources,
        "corroborated": corroborated,
        "call_evidence": round(call_evidence, 2),
        "call_hits": call_hits,
        "details": sorted(
            items + [c for c in corroborating if c["role"] == "call"],
            key=lambda x: -x["surprise"],
        )[:10],
    }



def _count_hits(
    pat: Pattern,
    data: bytes,
    limit: int = 2000,
    mask: bytearray | None = None,
    align: int = 1,
) -> int:
    """
    นับจำนวนครั้งที่เจอ pattern (ไม่นับซ้ำในหน้าต่างที่ทับกัน)

    ใช้ bytes.find() หาไบต์ที่ mask เต็มตัวแรกก่อน แล้วค่อยตรวจ mask ครบ
    — เร็วกว่าไล่ทีละตำแหน่งหลายเท่า เพราะ pattern ส่วนใหญ่มีไบต์ตรงตัว
    """
    n = len(data)
    if pat.length > n:
        return 0

    hits = 0
    pos = 0
    step = max(1, pat.length)

    def _ok(p: int) -> bool:
        if align > 1 and p % align:
            return False
        if mask is not None and not mask[p]:
            return False
        return True

    anchor_idx = -1
    for i, m in enumerate(pat.masks):
        if m == 0xFF:
            anchor_idx = i
            break

    if anchor_idx < 0:
        while pos + pat.length <= n:
            if _ok(pos) and pat.matches_at(data, pos):
                hits += 1
                if hits >= limit:
                    return hits
                pos += step
            else:
                pos += 1
        return hits

    anchor = bytes([pat.values[anchor_idx]])
    while pos + pat.length <= n:
        idx = data.find(anchor, pos + anchor_idx)
        if idx < 0:
            break
        start = idx - anchor_idx
        if start < 0:
            pos = idx + 1
            continue
        if start + pat.length > n:
            break
        if _ok(start) and pat.matches_at(data, start):
            hits += 1
            if hits >= limit:
                return hits
            pos = start + step
        else:
            pos = start + 1
    return hits


def _fixed_bits_of(arch: Arch, name: str) -> int:
    for p in arch.patterns:
        if (p.name or p.text) == name:
            return p.fixed_bits
    return 0


BLOCK_SIZE = 256


def active_bytes(data: bytes) -> tuple[int, dict[int, float]]:
    """
    แยก "flash ที่ใช้จริง" ออกจาก "flash ว่าง"

    วิธีเดียวกับ ECU-ArchID: แบ่งไฟล์เป็นบล็อก 256 ไบต์
      - ถ้าไบต์ใดไบต์หนึ่งกิน >= 97% ของบล็อก → เป็น flash ว่าง (erased)
      - บล็อกที่เหลือ = active (มีโค้ดหรือข้อมูล)

    สำคัญมาก: ไฟล์ ECU จริงมี flash ว่าง 90-99% ถ้าเอาไปคิดเป็น
    "โอกาสบังเอิญ" ด้วย lambda จะพุ่งสูงจน pattern จริงถูกกลบ
    """
    n = len(data)
    if n == 0:
        return 0, {}

    counts = [0] * 256
    active = 0

    for start in range(0, n, BLOCK_SIZE):
        block = data[start : start + BLOCK_SIZE]
        if len(block) < 16:
            continue
        bc = [0] * 256
        for x in block:
            bc[x] += 1
        if max(bc) >= len(block) * 0.97:
            continue  # flash ว่าง
        active += len(block)
        for i in range(256):
            counts[i] += bc[i]

    if active == 0:
        return 0, {}

    # ความถี่แบบ smoothing (เหมือนต้นฉบับ) — กันไบต์ที่ไม่เคยเจอทำให้ prob = 0
    freq = {i: (counts[i] + 0.5) / (active + 128.0) for i in range(256)}
    return active, freq


_ANALYSIS_CACHE_LIMIT = 16
# ใช้ bytes เป็น key และเก็บ reference ไว้ด้วย: id(data) อาจถูกนำกลับมาใช้
# กับไฟล์คนละไฟล์ที่มีความยาวเท่ากัน แล้วคืนสถิติเก่าจนจัด CPU ผิดได้
_analysis_cache: OrderedDict[bytes, tuple[int, dict[int, float], bytearray]] = OrderedDict()


def analyse(data: bytes) -> tuple[int, dict[int, float], bytearray]:
    """
    วิเคราะห์ไฟล์ครั้งเดียวแล้วใช้ซ้ำ (active bytes + freq + mask)

    สำคัญ: detect() ถูกเรียก 34 ครั้ง (1 ครั้งต่อ arch) ถ้าคำนวณซ้ำทุกครั้ง
    จะช้า 30 เท่าโดยไม่จำเป็น ใช้เนื้อหา bytes เป็น cache key เพื่อไม่ให้
    ไฟล์ใหม่ที่มี id/ความยาวซ้ำกับไฟล์ก่อนหน้าได้รับสถิติเก่า
    """
    cacheable = isinstance(data, bytes) and len(data) <= SAMPLE_BYTES
    if cacheable:
        cached = _analysis_cache.get(data)
        if cached is not None:
            _analysis_cache.move_to_end(data)
            return cached

    active, freq = active_bytes(data)
    mask = active_mask(data)
    result = (active, freq, mask)
    if cacheable:
        _analysis_cache[data] = result
        _analysis_cache.move_to_end(data)
        while len(_analysis_cache) > _ANALYSIS_CACHE_LIMIT:
            _analysis_cache.popitem(last=False)
    return result


def active_mask(data: bytes) -> bytearray:
    """
    คืน mask ขนาดเท่าไฟล์: 1 = บล็อกนั้นเป็นโค้ด/ข้อมูลจริง, 0 = flash ว่าง

    ใช้ตัดไบต์ fill ออกจากการนับ pattern — สำคัญมาก เพราะ 0xFF ที่อยู่ใน
    บล็อก active (ระหว่างตาราง) ถ้านับด้วยจะทำให้ pattern ที่มี FF ขึ้นสูง
    เกินจริง และกลบ pattern จริง
    """
    n = len(data)
    mask = bytearray(n)
    for start in range(0, n, BLOCK_SIZE):
        block = data[start : start + BLOCK_SIZE]
        if len(block) < 16:
            continue
        bc = [0] * 256
        for x in block:
            bc[x] += 1
        if max(bc) >= len(block) * 0.97:
            continue
        mask[start : start + len(block)] = b"\x01" * len(block)
    return mask


def _match_probability(pat: Pattern, freq: dict[int, float]) -> float:
    """โอกาสที่ไบต์สุ่มตาม distribution ของไฟล์จะตรง pattern นี้"""
    prob = 1.0
    for i in range(pat.length):
        m = pat.masks[i]
        v = pat.values[i]
        if m == 0xFF:
            prob *= freq.get(v, 1.0 / 256)
        elif m == 0:
            continue
        else:
            # ครึ่งไบต์: รวมความน่าจะเป็นของทุกไบต์ที่ตรง
            total = 0.0
            for byte, f in freq.items():
                if byte & m == v:
                    total += f
            prob *= total if total > 0 else (1.0 / 16)
    return prob


def _baseline(pat: Pattern, positions: int, hits: int, freq: dict[int, float]) -> float:
    """
    จำนวนครั้งที่คาดว่าจะเจอถ้าไฟล์นี้ไม่ใช่โค้ดของ CPU นี้

    ใช้ค่ามากที่สุดจาก:
      - โอกาสบังเอิญตามความถี่ไบต์จริงในไฟล์
      - อัตราที่วัดได้ในโค้ด CPU อื่น (foreign rate จาก calibration.json)
    """
    iid = positions * _match_probability(pat, freq)
    # Foreign.Rate ใน calibration.json ถูกวัดเป็น "ครั้งต่อ KB" แต่ถูกใช้เป็น
    # ค่าคาดหวังทั้งไฟล์ (ดูผลทดสอบ: ถ้าคูณ KB อีกชั้น lambda จะพุ่งจน
    # pattern จริงอย่าง rts (216 ครั้ง) ไม่มีนัยสำคัญ และ Honda ทุกตัว
    # ตกไปที่ 5.4 คะแนน = ตอบ "ไม่ทราบ" ทั้งที่ CPU ถูก)
    foreign = _foreign_rate(pat)
    return max(iid, foreign) * 1.25 + 0.1


_foreign_cache: dict[str, float] | None = None


def _foreign_rate(pat: Pattern) -> float:
    """
    อัตราการเจอ pattern นี้ในโค้ด CPU อื่น (ต่อ KB)

    อ่านจาก data/cpu_calibration.json ที่วัดจาก cpu_rec corpus
    ถ้าไม่มีข้อมูล → ใช้ 0 (ถือว่าไม่มีข้อมูลต่างประเทศ)
    """
    global _foreign_cache
    if _foreign_cache is None:
        _foreign_cache = {}
        path = Path(__file__).parent / "data" / "cpu_calibration.json"
        if path.is_file():
            try:
                with path.open(encoding="utf-8") as fh:
                    raw = json.load(fh)
                for key, val in raw.get("Foreign", {}).items():
                    if isinstance(val, dict):
                        _foreign_cache[key] = float(val.get("Rate", 0.0) or 0.0)
            except (json.JSONDecodeError, OSError, ValueError):
                _foreign_cache = {}
    # key ใน calibration คือ "arch-id/pattern-name"
    for key, rate in _foreign_cache.items():
        if "/" in key:
            _arch_id, _, name = key.partition("/")
            if name == (pat.name or ""):
                return rate
    return 0.0


def _poisson_surprise(k: int, lam: float) -> float:
    """
    -log10(P(X >= k)) เมื่อ X ~ Poisson(lam)

    ค่ามาก = เจอบ่อยกว่าที่ควรอย่างมีนัยสำคัญ
    (พอร์ตจาก ECU-ArchID Stat.PoissonSurprise — ใช้ log-gamma ของ stdlib)
    """
    if k <= 0:
        return 0.0
    lam = max(lam, 1e-9)
    if k <= lam:
        return 0.0

    import math

    log_pmf = k * math.log(lam) - lam - math.lgamma(k + 1.0)

    # log(1 + λ/(k+1) + λ²/((k+1)(k+2)) + …)
    total = 1.0
    term = 1.0
    for j in range(1, 2000):
        term *= lam / (k + j)
        total += term
        if term < 1e-12 * total:
            break

    log_tail = log_pmf + math.log(total)
    return max(0.0, -log_tail / math.log(10))


# ================================================================
# ตัวช่วยแสดงผล
# ================================================================


def describe(result: dict[str, Any]) -> list[str]:
    """แปลงผลเป็นบรรทัดที่อ่านรู้เรื่อง (สำหรับ CLI/AI Again)"""
    if not result.get("ok"):
        lines = [f"❓ บอกไม่ได้ว่า CPU อะไร — {result['reason']}"]
        for c in result.get("candidates", [])[:3]:
            lines.append(f"   (เกือบ ๆ: {c['id']} {c['score']})")
        return lines

    lines = [
        f"🧠 CPU: {result['name']}",
        f"   ตระกูล: {result['family']} · {result['endian']}-endian",
        f"   ความมั่นใจ: {result['confidence']}%",
    ]
    if result.get("ghidra"):
        lines.append(f"   เปิดใน Ghidra ด้วยภาษา: {result['ghidra']}")
    if result.get("ida"):
        lines.append(f"   IDA processor: {result['ida']}")
    if result.get("ecus"):
        lines.append(f"   พบใน: {result['ecus'][:100]}")
    return lines


# ================================================================
# CLI
# ================================================================


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        description="ตรวจ CPU ของ firmware ECU (ดัดแปลงจาก ECU-ArchID, MIT)",
    )
    parser.add_argument("path", help="ไฟล์ .bin/.hex หรือโฟลเดอร์")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--detail", action="store_true", help="แสดงหลักฐานทุกข้อ")
    args = parser.parse_args(argv)

    p = Path(args.path)
    paths: list[Path] = []
    if p.is_dir():
        paths = sorted(
            x for x in p.rglob("*") if x.is_file() and x.suffix.lower() in (".bin", ".hex", ".ori")
        )
    elif p.is_file():
        paths = [p]
    else:
        print(f"ไม่พบ: {p}", file=sys.stderr)
        return 1

    if not paths:
        print("ไม่พบไฟล์ .bin/.hex", file=sys.stderr)
        return 1

    for path in paths:
        # .hex ของ MotorBoy เป็น ASCII hex → แปลงก่อนตรวจ
        data = None
        if path.suffix.lower() == ".hex":
            try:
                import ecutune

                data, kind = ecutune.read_firmware(path)
                if kind != "hex":
                    pass  # ไม่ใช่ ASCII hex ก็ใช้ไบต์ดิบ
            except Exception:
                data = None

        r = detect(path, data)
        if args.json:
            print(json.dumps({"file": str(path), **r}, ensure_ascii=False))
            continue

        print(f"\n📄 {path.name}")
        if args.detail and r.get("candidates"):
            for c in r["candidates"][:4]:
                print(f"   {c['id']:<12} {c['score']:>6} ({c['found_patterns']} pattern)")
                for det in c["details"]:
                    if det["hits"]:
                        print(f"      ✓ {det['name'][:40]:<40} {det['hits']}x (คาด {det['lambda']})")
        for line in describe(r):
            print("   " + line)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
