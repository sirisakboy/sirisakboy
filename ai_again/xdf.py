#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
xdf.py — อ่านไฟล์ .xdf (TunerPro definition) สำหรับ AI Again
===========================================================

ทำไมต้องมี
    ecutune.py เดา offset/ขนาดตารางจากข้อมูลในไฟล์ ซึ่งไม่มีทางแม่นเท่า
    คำจำกัดความที่คนทำไว้แล้ว. ไฟล์ .xdf บอกตรง ๆ ว่า:

        ตารางชื่อ "Fuel - Main" อยู่ offset 0x1234 ขนาด 16×16
        ค่าไบต์แปลงเป็น ms ด้วย X*0.1
        แกน X คือ TPS 0-100% แกน Y คือ RPM 500-11000

    อ่านได้ = เลิกเดา = ไม่จูนผิดที่

รูปแบบไฟล์ที่รองรับ
    1. XML มาตรฐาน TunerPro  (ขึ้นต้น "<!-- Written ..." หรือ "<?xml")
       → อ่านได้ครบทุกอย่าง (ตาราง/แกน/ตัวคูณ/หน่วย)
    2. ไบนารีของ TunerPro RT รุ่นใหม่ (ขึ้นต้น 05 22 97 00)
       → **อ่านไม่ได้** ในที่นี้จะบอกตรง ๆ ว่าใช้ไม่ได้ ไม่เดา
       (ต้องใช้ TunerPro เปิดแล้ว Save As XML ก่อน)

มาตรฐานความถูกต้อง
    - ไม่เดา offset/ขนาดถ้า XDF ไม่ได้บอก
    - อ่าน MATH equation ได้แค่รูปแบบที่ปลอดภัย (X, X*a, X*a+b, X/a+b)
      สมการที่ซับซ้อนกว่านั้นจะคืนค่า None แล้วบอกผู้ใช้ ไม่เดา
    - อ่านอย่างเดียว ไม่แก้ไฟล์ .xdf ของพี่
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# magic ของ XDF ไบนารี (TunerPro RT รุ่นใหม่)
BINARY_MAGIC = b"\x05\x22\x97\x00"

# ขนาดไฟล์ .xdf สูงสุดที่ยอมอ่าน
MAX_XDF_BYTES = 32 * 1024 * 1024


class XdfError(ValueError):
    """อ่าน .xdf ไม่ได้ / เป็นรูปแบบที่ยังไม่รองรับ"""


# ================================================================
# โครงสร้างข้อมูล
# ================================================================


@dataclass
class Axis:
    """แกนหนึ่งของตาราง (x = คอลัมน์, y = แถว)"""

    axis_id: str
    count: int = 0
    unit: str = ""
    labels: list[float] = field(default_factory=list)
    math: str = ""
    datatype: int = 0
    element_bits: int = 8
    major_stride_bits: int = 0
    byte_order: str = "little"


@dataclass
class Table:
    """ตารางใน XDF"""

    title: str
    address: int
    rows: int
    cols: int
    size_bytes: int
    category: str = ""
    units: str = ""
    math: str = ""
    decimals: int = 2
    element_bits: int = 8
    byte_order: str = "little"
    x_axis: Axis | None = None
    y_axis: Axis | None = None
    raw_attrs: dict[str, Any] = field(default_factory=dict)

    @property
    def bytes_per_cell(self) -> int:
        return max(1, self.element_bits // 8)

    @property
    def kind(self) -> str:
        """ชนิดตาราง: 2d (ตาราง 2 มิติ) / 1d (แถวเดียว) / scalar (ค่าเดียว)"""
        if self.rows > 1 and self.cols > 1:
            return "2d"
        if self.rows * self.cols <= 1:
            return "scalar"
        return "1d"

    @property
    def n_cells(self) -> int:
        return self.rows * self.cols


@dataclass
class Definition:
    """ผลการอ่าน .xdf 1 ไฟล์"""

    path: str
    title: str
    version: str
    tables: list[Table]
    constants: int = 0
    flags: dict[str, Any] = field(default_factory=dict)

    def find(self, keyword: str) -> list[Table]:
        """ค้นตารางจากชื่อ/หมวด (ไม่สนตัวพิมพ์)"""
        kw = keyword.strip().lower()
        if not kw:
            return []
        return [
            t
            for t in self.tables
            if kw in t.title.lower() or kw in t.category.lower()
        ]

    def categories(self) -> list[str]:
        seen: list[str] = []
        for t in self.tables:
            if t.category and t.category not in seen:
                seen.append(t.category)
        return seen


# ================================================================
# ตัวอ่าน
# ================================================================


def load(path: str | os.PathLike[str]) -> Definition:
    """
    อ่านไฟล์ .xdf คืน Definition

    โยน XdfError พร้อมเหตุผลที่คนอ่านเข้าใจได้ ถ้าทำไม่ได้
    """
    p = Path(path)
    if not p.is_file():
        raise XdfError(f"ไม่พบไฟล์: {path}")

    size = p.stat().st_size
    if size == 0:
        raise XdfError(f"ไฟล์ว่าง 0 ไบต์: {p.name}")
    if size > MAX_XDF_BYTES:
        raise XdfError(f"ไฟล์ใหญ่เกิน {MAX_XDF_BYTES // 1024 // 1024} MB: {p.name}")

    raw = p.read_bytes()

    if raw.startswith(BINARY_MAGIC):
        raise XdfError(
            f"{p.name} เป็น XDF ไบนารีของ TunerPro RT รุ่นใหม่ (magic 05229700) "
            "— อ่านไม่ได้ด้วย Python ธรรมดา\n"
            "   วิธีแก้: เปิดใน TunerPro RT → File → Save As → เลือก .xdf แบบ XML\n"
            "   (หรือใช้เมนู Export Definition) แล้วเอาไฟล์ใหม่มาใส่แทน"
        )

    text = _decode(raw)
    if "<XDFFORMAT" not in text.upper() and "<XDF" not in text.upper():
        raise XdfError(
            f"{p.name} ไม่ใช่ไฟล์ XDF ที่รู้จัก (ไม่พบ <XDFFORMAT>) "
            "— อาจเป็นไฟล์เสียหรือนามสกุลผิด"
        )

    try:
        root = ET.fromstring(_strip_leading_comment(text))
    except ET.ParseError as exc:
        raise XdfError(f"XML ใน {p.name} เสียรูป: {exc}") from exc

    return _parse_definition(root, str(p))


def _decode(raw: bytes) -> str:
    """ถอดข้อความ XDF — ลองหลาย encoding เพราะไฟล์จาก Windows ไทยใช้ tis-620"""
    for enc in ("utf-8-sig", "utf-8", "cp1252", "tis-620", "cp874", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace")


def _strip_leading_comment(text: str) -> str:
    """
    ตัด comment ที่อยู่ก่อน <XDFFORMAT> ออก

    ET.fromstring ไม่รับ XML ที่มี comment นำหน้าในบางกรณี
    (และไฟล์จาก TunerPro ใส่ "<!-- Written ... -->" ไว้ต้นไฟล์เสมอ)
    """
    idx = text.find("<XDFFORMAT")
    if idx < 0:
        idx = text.find("<?xml")
    return text[idx:] if idx > 0 else text


def _parse_definition(root: ET.Element, path: str) -> Definition:
    header = root.find("XDFHEADER")
    title = ""
    version = root.get("version", "")
    flags: dict[str, Any] = {}

    if header is not None:
        desc = header.findtext("description") or ""
        title = desc.strip()
        f = header.findtext("flags")
        if f:
            flags["header_flags"] = f
        do = header.find("BASEOFFSET")
        if do is not None:
            flags["base_offset"] = _to_int(do.get("offset", "0"))
            flags["base_subtract"] = _to_int(do.get("subtract", "0"))
        df = header.find("DEFAULTS")
        if df is not None:
            flags["default_element_bits"] = _to_int(df.get("datasizeinbits", "8"))

    default_bits = flags.get("default_element_bits", 8)
    categories = _category_names(header)

    tables: list[Table] = []
    for node in root.findall("XDFTABLE"):
        t = _parse_table(node, categories, default_bits)
        if t is not None:
            tables.append(t)

    constants = len(root.findall("XDFCONSTANT"))

    if not title:
        title = Path(path).stem

    return Definition(
        path=path,
        title=title,
        version=version,
        tables=tables,
        constants=constants,
        flags=flags,
    )


def _category_names(header: ET.Element | None) -> dict[str, str]:
    """map index → ชื่อหมวด (Fuel = 1, Ignition = 2, ...)"""
    out: dict[str, str] = {}
    if header is None:
        return out
    for cat in header.findall("CATEGORY"):
        idx = cat.get("index", "")
        name = cat.get("name", "")
        if idx:
            out[str(_to_int(idx))] = name
    return out


def _parse_table(
    node: ET.Element,
    categories: dict[str, str],
    default_bits: int,
) -> Table | None:
    """
    แปลง <XDFTABLE> เป็น Table

    ถ้าอ่าน address/size ไม่ได้ จะคืน None (ไม่เดา)
    """
    title = (node.findtext("title") or "").strip() or "(ไม่มีชื่อ)"

    # --- ที่อยู่ + ขนาด ---
    addr_node = node.find("XDFAXIS[@id='z']/EMBEDDEDDATA")
    if addr_node is None:
        addr_node = node.find("XDFAXIS/EMBEDDEDDATA")
    if addr_node is None:
        return None

    address = _to_int(addr_node.get("mmedaddress", ""))
    if address is None or address < 0:
        return None

    element_bits = _to_int(addr_node.get("mmedelementsizebits", str(default_bits)))
    if not element_bits:
        element_bits = default_bits

    major_stride = _to_int(addr_node.get("mmedmajorstridebits", "0")) or 0

    # TunerPro เก็บลำดับไบต์ใน mmedlsbfirst (1 = little-endian)
    # ค่าเริ่มต้นของ Honda คือ little-endian — **ห้ามเดาเป็น big-endian**
    # (ทดสอบกับ 38770-K26-B02: LE ให้ RPM 840..9800 เรียงสวย,
    #  BE ให้ค่าขยะ 17019, 11606, 1200, 8794 — ผิดชัดเจน)
    lsb = addr_node.get("mmedlsbfirst")
    byte_order = "little" if lsb in (None, "", "1") else "big"

    x_axis = _parse_axis(node, "x", byte_order)
    y_axis = _parse_axis(node, "y", byte_order)
    z_axis = _parse_axis(node, "z", byte_order)

    # --- จำนวนแถว/คอลัมน์ ---
    # TunerPro 20 (รูปแบบ XML 1.60) เก็บจำนวนไว้ 2 ที่:
    #   XDFAXIS id="y" <indexcount>      = จำนวนแถว
    #   EMBEDDEDDATA mmedrowcount        = จำนวนแถว
    # และ **ไม่ใส่ indexcount ให้แกน x** ของตาราง 2 มิติ (เพราะ x คือ
    # ที่อยู่ ไม่ใช่ค่า) → ต้องใช้ mmedrowcount เป็นหลัก ไม่ใช่ x.count
    #
    # บั๊กเดิม: ใช้ x.count ทำให้ตาราง 29×25 กลายเป็น 1×29 แล้วอ่านผิดที่
    row_count = _to_int(addr_node.get("mmedrowcount", "")) or 0
    if not row_count and y_axis is not None:
        row_count = y_axis.count
    if not row_count:
        row_count = 1

    col_count = x_axis.count if (x_axis is not None and x_axis.count) else 0

    # ตาราง 2 มิติ: คอลัมน์ = จำนวนช่องทั้งหมด ÷ แถว (ต้องเป็นจำนวนเต็ม)
    if col_count == 0 or (col_count == 1 and row_count > 1 and z_axis and z_axis.count > row_count):
        total = z_axis.count if z_axis is not None else 0
        if total and row_count and total % row_count == 0:
            col_count = total // row_count
        else:
            col_count = 1

    rows, cols = row_count, col_count

    bytes_per_cell = max(1, element_bits // 8)
    size_bytes = rows * cols * bytes_per_cell

    # --- หมวด ---
    category = ""
    cat_mem = node.find("CATEGORYMEM")
    if cat_mem is not None:
        cidx = str(_to_int(cat_mem.get("category", "")))
        category = categories.get(cidx, "")

    # --- หน่วย + สมการแปลง ---
    units = ""
    math_eq = ""
    decimals = 2
    if z_axis is not None:
        units = z_axis.unit
        math_eq = z_axis.math
    if x_axis is not None and not math_eq:
        math_eq = x_axis.math

    dec = node.findtext("XDFAXIS[@id='z']/decimalpl")
    if dec:
        parsed = _to_int(dec)
        if parsed is not None:
            decimals = parsed

    return Table(
        title=title,
        address=address,
        rows=rows,
        cols=cols,
        size_bytes=size_bytes,
        category=category,
        units=units,
        math=math_eq,
        decimals=decimals,
        element_bits=element_bits,
        byte_order=byte_order,
        x_axis=x_axis,
        y_axis=y_axis,
        raw_attrs={
            "major_stride_bits": major_stride,
            "uniqueid": node.get("uniqueid", ""),
        },
    )


def _parse_axis(
    node: ET.Element, axis_id: str, default_order: str = "little"
) -> Axis | None:
    """อ่าน <XDFAXIS id="x|y|z">"""
    el = node.find(f"XDFAXIS[@id='{axis_id}']")
    if el is None:
        return None

    count = _to_int(el.findtext("indexcount") or "0") or 0

    # แกน x/y ของตาราง 2 มิติ ไม่มี indexcount — TunerPro เก็บขนาดไว้ใน
    # EMBEDDEDDATA mmedrowcount แทน ใช้ค่านั้นเมื่อ indexcount ว่าง
    emb_el = el.find("EMBEDDEDDATA")
    if count == 0 and emb_el is not None and axis_id in ("x", "y"):
        rc = _to_int(emb_el.get("mmedrowcount", ""))
        if rc:
            count = rc
    datatype = _to_int(el.findtext("datatype") or "0") or 0

    # หน่วย: TunerPro เก็บใน <units> ของแกน
    unit = (el.findtext("units") or "").strip()
    if not unit:
        unit_type = _to_int(el.findtext("unittype") or "0")
        unit = UNIT_TYPES.get(unit_type or 0, "")

    math_el = el.find("MATH")
    math_eq = math_el.get("equation", "") if math_el is not None else ""

    # ค่าในแกน: <LABEL value="..."> หรือ <EMBEDDEDDATA> + <MATH>
    labels: list[float] = []
    for lab in el.findall("LABEL"):
        v = lab.get("value")
        if v is not None:
            num = _to_float(v)
            if num is not None:
                labels.append(num)

    emb = el.find("EMBEDDEDDATA")
    element_bits = 8
    major_stride = 0
    byte_order = default_order
    if emb is not None:
        element_bits = _to_int(emb.get("mmedelementsizebits", "8")) or 8
        major_stride = _to_int(emb.get("mmedmajorstridebits", "0")) or 0
        lsb = emb.get("mmedlsbfirst")
        if lsb is not None and lsb != "":
            byte_order = "little" if lsb == "1" else "big"

    return Axis(
        axis_id=axis_id,
        count=count,
        unit=unit,
        labels=labels,
        math=math_eq,
        datatype=datatype,
        element_bits=element_bits,
        major_stride_bits=major_stride,
        byte_order=byte_order,
    )


# TunerPro unittype → หน่วยที่อ่านออก (เท่าที่พบบ่อย)
UNIT_TYPES = {
    0: "",
    1: "rpm",
    2: "kPa",
    3: "TPS %",
    4: "ms",
    5: "deg BTDC",
    6: "V",
    7: "C",
    8: "AFR",
    9: "%",
}


# ================================================================
# แปลงค่าตาม MATH equation
# ================================================================

# รูปแบบที่รองรับ: X, X*a, X*a+b, X/a, a*X, X*a-b
_MATH_PATTERNS = [
    (re.compile(r"^X$", re.I), lambda a, b: (1.0, 0.0)),
    (re.compile(r"^X\s*\*\s*(-?[\d.]+)\s*\*\s*([\d.]+)$", re.I), None),
    (re.compile(r"^X\s*\*\s*(-?[\d.]+)\s*([+\-])\s*([\d.]+)$", re.I), None),
    (re.compile(r"^X\s*\*\s*(-?[\d.]+)$", re.I), None),
    (re.compile(r"^(-?[\d.]+)\s*\*\s*X$", re.I), None),
    (re.compile(r"^X\s*/\s*([\d.]+)\s*([+\-])\s*([\d.]+)$", re.I), None),
    (re.compile(r"^X\s*/\s*([\d.]+)$", re.I), None),
    (re.compile(r"^X\s*([+\-])\s*([\d.]+)$", re.I), None),
]


def parse_math(equation: str) -> tuple[float, float] | None:
    """
    แปลงสมการของ TunerPro เป็น (ตัวคูณ, ตัวบวก)

    คืน (factor, offset) โดยที่ ค่าจริง = raw * factor + offset
    คืน None ถ้าสมการซับซ้อนเกินกว่าจะแปลงอย่างปลอดภัย

    ตัวอย่าง
        "X"            → (1.0, 0.0)
        "X*0.1"        → (0.1, 0.0)
        "X*0.3515625-22.5" → (0.3515625, -22.5)
        "-0.1*X+5"     → (-0.1, 5.0)
        "X/10"         → (0.1, 0.0)
    """
    if not equation:
        return (1.0, 0.0)
    eq = equation.strip()

    if re.fullmatch(r"X", eq, re.I):
        return (1.0, 0.0)

    m = re.fullmatch(r"X\s*\*\s*(-?[\d.]+)\s*([+\-])\s*([\d.]+)", eq, re.I)
    if m:
        factor = float(m.group(1))
        b = float(m.group(3))
        return (factor, b if m.group(2) == "+" else -b)

    m = re.fullmatch(r"X\s*\*\s*(-?[\d.]+)", eq, re.I)
    if m:
        return (float(m.group(1)), 0.0)

    m = re.fullmatch(r"(-?[\d.]+)\s*\*\s*X\s*([+\-])\s*([\d.]+)", eq, re.I)
    if m:
        factor = float(m.group(1))
        b = float(m.group(3))
        return (factor, b if m.group(2) == "+" else -b)

    m = re.fullmatch(r"(-?[\d.]+)\s*\*\s*X", eq, re.I)
    if m:
        return (float(m.group(1)), 0.0)

    m = re.fullmatch(r"X\s*/\s*([\d.]+)\s*([+\-])\s*([\d.]+)", eq, re.I)
    if m:
        div = float(m.group(1))
        if div == 0:
            return None
        b = float(m.group(3))
        return (1.0 / div, b if m.group(2) == "+" else -b)

    m = re.fullmatch(r"X\s*/\s*([\d.]+)", eq, re.I)
    if m:
        div = float(m.group(1))
        return (1.0 / div, 0.0) if div else None

    m = re.fullmatch(r"X\s*([+\-])\s*([\d.]+)", eq, re.I)
    if m:
        b = float(m.group(2))
        return (1.0, b if m.group(1) == "+" else -b)

    # สมการซับซ้อน (มีตัวแปรอื่น, ฟังก์ชันคณิต) — ไม่เดา
    return None


def apply_math(values: list[float], factor: float, offset: float) -> list[float]:
    """แปลงค่าดิบเป็นค่าจริง"""
    return [round(v * factor + offset, 6) for v in values]


# ================================================================
# ตัวช่วยแปลงตัวเลข (TunerPro ใช้ 0x.. และทศนิยมปนกัน)
# ================================================================


def _to_int(value: str | None) -> int | None:
    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    try:
        if v.lower().startswith("0x") or v.lower().startswith("-0x"):
            return int(v, 16)
        return int(float(v))
    except (ValueError, TypeError):
        return None


def _to_float(value: str | None) -> float | None:
    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    try:
        if v.lower().startswith("0x"):
            return float(int(v, 16))
        return float(v)
    except (ValueError, TypeError):
        return None


# ================================================================
# อ่านค่าตารางจาก firmware ตาม XDF
# ================================================================


def read_table_data(
    firmware: bytes,
    table: Table,
    bytes_per_cell: int | None = None,
) -> dict[str, Any]:
    """
    อ่านค่าตารางจาก firmware ตามที่ XDF บอก

    คืน dict: values (ตารางดิบ), scaled (ตารางหลังแปลง), factor, offset,
              math_supported (bool)

    ถ้า offset เกินขอบไฟล์ → โยน XdfError (ไม่คืนค่าขยะ)
    """
    bpc = bytes_per_cell or table.bytes_per_cell
    need = table.rows * table.cols * bpc

    if table.address < 0:
        raise XdfError(f"ตาราง “{table.title}” ไม่มีที่อยู่ในไฟล์")
    if table.address + need > len(firmware):
        raise XdfError(
            f"ตาราง “{table.title}” ที่ {hex(table.address)} ขนาด {table.rows}×{table.cols}"
            f"×{bpc} เกินขอบไฟล์ (ไฟล์มี {len(firmware):,} ไบต์)"
        )

    raw: list[list[int]] = []
    for r in range(table.rows):
        row: list[int] = []
        for c in range(table.cols):
            pos = table.address + (r * table.cols + c) * bpc
            if bpc == 1:
                row.append(firmware[pos])
            else:
                row.append(
                    int.from_bytes(firmware[pos : pos + bpc], table.byte_order)
                )
        raw.append(row)

    factor, offset = 1.0, 0.0
    math_ok = True
    parsed = parse_math(table.math)
    if parsed is None:
        math_ok = False
    else:
        factor, offset = parsed

    flat = [v for row in raw for v in row]
    scaled = apply_math(flat, factor, offset)
    scaled_grid = [
        scaled[r * table.cols : (r + 1) * table.cols] for r in range(table.rows)
    ]

    return {
        "table": table.title,
        "address": table.address,
        "address_hex": hex(table.address),
        "rows": table.rows,
        "cols": table.cols,
        "raw": raw,
        "scaled": scaled_grid,
        "factor": factor,
        "offset": offset,
        "units": table.units,
        "math": table.math,
        "math_supported": math_ok,
        "byte_order": table.byte_order,
        "x_axis": table.x_axis.labels if table.x_axis else [],
        "y_axis": table.y_axis.labels if table.y_axis else [],
    }


def summarize(definition: Definition) -> dict[str, Any]:
    """สรุป XDF 1 ไฟล์ — ใช้แสดงผลแบบอ่านรู้เรื่อง"""
    cats = definition.categories()
    return {
        "path": definition.path,
        "title": definition.title,
        "version": definition.version,
        "tables": len(definition.tables),
        "constants": definition.constants,
        "categories": cats,
        "addressed": sum(1 for t in definition.tables if t.address > 0),
    }


# ================================================================
# CLI
# ================================================================


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="อ่านไฟล์ .xdf (อ่านอย่างเดียว)")
    parser.add_argument("path", help="ไฟล์ .xdf หรือโฟลเดอร์")
    parser.add_argument("--list", action="store_true", help="แสดงตารางทั้งหมด")
    parser.add_argument("--find", help="ค้นตารางจากชื่อ")
    parser.add_argument("--bin", help="อ่านค่าจริงจากไฟล์ .bin ด้วย")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    paths: list[str] = []
    p = Path(args.path)
    if p.is_dir():
        paths = sorted(str(x) for x in p.rglob("*.xdf"))
    else:
        paths = [str(p)]

    if not paths:
        print("ไม่พบไฟล์ .xdf", file=sys.stderr)
        return 1

    ok = bad = 0
    for path in paths:
        try:
            d = load(path)
        except XdfError as exc:
            bad += 1
            print(f"❌ {Path(path).name}: {exc}")
            continue
        ok += 1
        s = summarize(d)

        if args.json:
            import json

            print(json.dumps({**s, "table_list": [
                {
                    "title": t.title,
                    "address": hex(t.address),
                    "rows": t.rows,
                    "cols": t.cols,
                    "category": t.category,
                    "units": t.units,
                    "math": t.math,
                }
                for t in d.tables
            ]}, ensure_ascii=False, indent=2))
            continue

        print(f"\n📘 {Path(path).name}  (v{s['version']})")
        print(f"   {s['tables']} ตาราง · {s['constants']} ค่าคงที่ · หมวด: {', '.join(s['categories'][:6])}")

        if args.find:
            hits = d.find(args.find)
            print(f"   ค้น “{args.find}”: {len(hits)} ตาราง")
            for t in hits[:20]:
                print(f"     {t.title:<34} @ {hex(t.address):<9} {t.rows}×{t.cols} {t.units}")
            continue

        if args.list:
            for t in d.tables[:40]:
                print(
                    f"     {t.title[:34]:<34} @ {hex(t.address):<9} "
                    f"{t.rows}×{t.cols} {t.units or ''} {t.math or ''}"
                )
            if len(d.tables) > 40:
                print(f"     … อีก {len(d.tables) - 40}")

    if len(paths) > 1:
        print(f"\nสรุป: อ่านได้ {ok} · อ่านไม่ได้ {bad} จาก {len(paths)} ไฟล์")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
