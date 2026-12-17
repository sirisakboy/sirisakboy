# -*- coding: utf-8 -*-
"""
fundamentals.py — ความรู้พื้นฐานที่ติดมากับ RCMB
====================================================

ชั้นนี้แยกจาก knowledge.json ซึ่งเก็บความรู้เฉพาะทางที่เจ้าของสอน:
- วัน/วันที่/เวลา คำนวณสดจากนาฬิกาของเครื่องทุกครั้ง
- คณิตศาสตร์พื้นฐานที่ประเมินด้วยตัวแปลนิพจน์แบบ whitelist (ไม่ใช้ eval)
- ข้อเท็จจริงพื้นฐานที่คัดไว้และมีเงื่อนไขกำกับเมื่อจำเป็น

ไม่ได้เป็นสารานุกรมหรือโมเดลภาษา: คำถามนอกขอบเขตที่ระบุไว้ยังต้องถามเจ้าของ
"""

from __future__ import annotations

import ast
import datetime as dt
import re
from decimal import Decimal, DecimalException, localcontext

import config as C


# คำถามเวลาแบบตรง ๆ ที่ระบบเดิมรองรับ รวมคำถามวัน/วันที่ไว้ต่างหากด้านล่าง
_TIME_QUESTION_MARKERS = (
    "กี่โมงแล้ว",
    "ตอนนี้กี่โมง",
    "เวลาเท่าไหร่",
    "เวลาเท่าไร",
    "ตอนนี้เวลา",
    "what time",
    "current time",
    "time now",
)
_TIME_CONTEXT_MARKERS = (
    "ร้าน", "เปิด", "ปิด", "ทำการ", "นัด", "ตาราง",
    "store", "shop", "open", "opening", "close", "business hours", "schedule",
)
_DATE_QUESTION_MARKERS = (
    "วันอะไร",
    "วันไหน",
    "วันที่เท่าไหร่",
    "วันที่เท่าไร",
    "วันที่เท่าใด",
    "วันอะไรแล้ว",
    "วันไหนแล้ว",
    "what day",
    "which day",
    "what date",
    "what is the date",
    "the date",
)
_RELATIVE_DAYS = (
    ("วันนี้", 0, "วันนี้"),
    ("พรุ่งนี้", 1, "พรุ่งนี้"),
    ("เมื่อวาน", -1, "เมื่อวาน"),
    ("today", 0, "วันนี้"),
    ("tomorrow", 1, "พรุ่งนี้"),
    ("yesterday", -1, "เมื่อวาน"),
)


def _result(kind: str, topic: str, reply: str) -> dict[str, str]:
    """รูปแบบผลลัพธ์ร่วมสำหรับสมองกลาง"""
    return {"kind": kind, "topic": topic, "reply": reply}


def _matched_relative_days(normalized: str) -> set[tuple[int, str]]:
    return {
        (offset, label)
        for phrase, offset, label in _RELATIVE_DAYS
        if phrase in normalized
    }


def _asks_date(normalized: str) -> bool:
    if any(marker in normalized for marker in _DATE_QUESTION_MARKERS):
        return True
    # ถามเป็นภาษาอังกฤษแบบสั้น เช่น "date today" หรือ "today's date".
    return any(phrase in normalized for phrase in ("date today", "today date", "today s date"))


def _weekday_date(value: dt.date) -> str:
    weekday = C.THAI_DAYS[value.weekday()]
    return f"วัน{weekday}ที่ {C.thai_date(value)}"


def answer_dynamic(text: str, now: dt.datetime | None = None) -> dict[str, str] | None:
    """ตอบคำถามวัน/วันที่/เวลาที่เปลี่ยนตามนาฬิกาจริง โดยไม่ค้นคลังความจำ"""
    normalized = C.normalize(text)
    if not normalized:
        return None

    moment = now if now is not None else C.now()
    time_question = (
        any(marker in normalized for marker in _TIME_QUESTION_MARKERS)
        and not any(marker in normalized for marker in _TIME_CONTEXT_MARKERS)
    )
    relative_days = _matched_relative_days(normalized)

    # ไม่ตอบคำถามเวลาของวันอนาคต/อดีตด้วยเวลาปัจจุบัน และไม่เดาเมื่อถามหลายวันพร้อมกัน
    offsets = {offset for offset, _label in relative_days}
    if len(offsets) > 1:
        return None
    if time_question:
        if offsets and offsets != {0}:
            return None
        reply = (
            f"ตอนนี้{_weekday_date(moment.date())} เวลา {moment.strftime('%H:%M')} น. ครับพี่"
        )
        return _result("clock", "เวลาปัจจุบันจากนาฬิกาเครื่อง", reply)

    if not _asks_date(normalized):
        return None

    # คำถาม "วันอะไรแล้ว" / "what day is it" โดยไม่มีคำบอกวัน หมายถึงวันนี้
    if not relative_days and any(
        phrase in normalized for phrase in ("วันอะไรแล้ว", "วันไหนแล้ว", "what day is it", "what is the date")
    ):
        relative_days = {(0, "วันนี้")}
        offsets = {0}
    if len(relative_days) != 1:
        return None

    offset, label = next(iter(relative_days))
    target_date = moment.date() + dt.timedelta(days=offset)
    reply = f"{label}คือ{_weekday_date(target_date)} ครับพี่"
    return _result("calendar", f"ปฏิทิน: {label}", reply)


# คำตอบเหล่านี้เป็นรายการที่ตั้งใจคัดให้แคบ ตรง และตรวจสอบได้
# เงื่อนไขในคำตอบ (เช่น ความดัน 1 บรรยากาศ) เป็นส่วนหนึ่งของข้อเท็จจริง
_BUILTIN_FACTS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "หนึ่งนาทีมีกี่วินาที",
        (
            "หนึ่งนาทีมีกี่วินาที",
            "1 นาทีมีกี่วินาที",
            "หนึ่งนาทีเท่ากับกี่วินาที",
            "how many seconds in one minute",
        ),
        "หนึ่งนาทีมี 60 วินาทีครับพี่",
    ),
    (
        "หนึ่งชั่วโมงมีกี่นาที",
        (
            "หนึ่งชั่วโมงมีกี่นาที",
            "1 ชั่วโมงมีกี่นาที",
            "หนึ่งชั่วโมงเท่ากับกี่นาที",
            "how many minutes in one hour",
        ),
        "หนึ่งชั่วโมงมี 60 นาทีครับพี่",
    ),
    (
        "หนึ่งวันมีกี่ชั่วโมง",
        (
            "หนึ่งวันมีกี่ชั่วโมง",
            "1 วันมีกี่ชั่วโมง",
            "หนึ่งวันเท่ากับกี่ชั่วโมง",
            "how many hours in a day",
        ),
        "หนึ่งวันมี 24 ชั่วโมงครับพี่ (ตามวันสุริยคติเฉลี่ย)",
    ),
    (
        "หนึ่งสัปดาห์มีกี่วัน",
        (
            "หนึ่งสัปดาห์มีกี่วัน",
            "1 สัปดาห์มีกี่วัน",
            "หนึ่งอาทิตย์มีกี่วัน",
            "หนึ่งสัปดาห์เท่ากับกี่วัน",
            "how many days in a week",
        ),
        "หนึ่งสัปดาห์มี 7 วันครับพี่",
    ),
    (
        "หนึ่งปีมีกี่เดือน",
        (
            "หนึ่งปีมีกี่เดือน",
            "1 ปีมีกี่เดือน",
            "หนึ่งปีปฏิทินมีกี่เดือน",
            "how many months in a year",
        ),
        "หนึ่งปีปฏิทินมี 12 เดือนครับพี่",
    ),
    (
        "หนึ่งกิโลเมตรมีกี่เมตร",
        (
            "หนึ่งกิโลเมตรมีกี่เมตร",
            "1 กิโลเมตรมีกี่เมตร",
            "หนึ่งกิโลเมตรเท่ากับกี่เมตร",
            "how many meters in a kilometer",
        ),
        "1 กิโลเมตรเท่ากับ 1,000 เมตรครับพี่",
    ),
    (
        "หนึ่งเมตรมีกี่เซนติเมตร",
        (
            "หนึ่งเมตรมีกี่เซนติเมตร",
            "1 เมตรมีกี่เซนติเมตร",
            "หนึ่งเมตรเท่ากับกี่เซนติเมตร",
            "how many centimeters in a meter",
        ),
        "1 เมตรเท่ากับ 100 เซนติเมตรครับพี่",
    ),
    (
        "หนึ่งเซนติเมตรมีกี่มิลลิเมตร",
        (
            "หนึ่งเซนติเมตรมีกี่มิลลิเมตร",
            "1 เซนติเมตรมีกี่มิลลิเมตร",
            "หนึ่งเซนติเมตรเท่ากับกี่มิลลิเมตร",
            "how many millimeters in a centimeter",
        ),
        "1 เซนติเมตรเท่ากับ 10 มิลลิเมตรครับพี่",
    ),
    (
        "หนึ่งกิโลกรัมมีกี่กรัม",
        (
            "หนึ่งกิโลกรัมมีกี่กรัม",
            "1 กิโลกรัมมีกี่กรัม",
            "หนึ่งกิโลกรัมเท่ากับกี่กรัม",
            "how many grams in a kilogram",
        ),
        "1 กิโลกรัมเท่ากับ 1,000 กรัมครับพี่",
    ),
    (
        "สูตรเคมีของน้ำ",
        (
            "น้ำมีสูตรเคมีอะไร",
            "สูตรเคมีของน้ำ",
            "what is the chemical formula for water",
            "chemical formula of water",
        ),
        "สูตรเคมีของน้ำคือ H₂O: ไฮโดรเจน 2 อะตอมและออกซิเจน 1 อะตอมครับพี่",
    ),
    (
        "น้ำบริสุทธิ์เดือดที่อุณหภูมิเท่าใด",
        (
            "น้ำบริสุทธิ์เดือดกี่องศา",
            "น้ำเดือดกี่องศา",
            "อุณหภูมิที่น้ำบริสุทธิ์เดือด",
            "what temperature does water boil",
        ),
        "ที่ความดัน 1 บรรยากาศ น้ำบริสุทธิ์เดือดใกล้ 100 °C ครับพี่; จุดเดือดเปลี่ยนได้ตามความดันและสิ่งเจือปน",
    ),
    (
        "โลกโคจรรอบอะไร",
        (
            "โลกโคจรรอบอะไร",
            "โลกโคจรรอบดวงอะไร",
            "what does earth orbit",
            "what does the earth orbit",
        ),
        "โลกโคจรรอบดวงอาทิตย์ครับพี่",
    ),
)


# แปลง alias ล่วงหน้าเพื่อให้การค้นหาคงที่และไม่พึ่ง fuzzy matching
_NORMALIZED_FACTS = tuple(
    (topic, tuple(C.normalize(alias) for alias in aliases), reply)
    for topic, aliases, reply in _BUILTIN_FACTS
)
_MATH_EXPRESSION = re.compile(
    r"(?<!\d)(\d+(?:\.\d+)?(?:\s*[+\-*/]\s*\d+(?:\.\d+)?)+)(?!\d)"
)
_MATH_WORDS = (
    "คำนวณ", "คิดเลข", "บวก", "ลบ", "คูณ", "หาร", "เท่ากับ",
    "calculate", "equals", "what is",
)


def _evaluate_node(node: ast.AST, expression: str, depth: int = 0) -> Decimal:
    """ประเมินเฉพาะตัวเลขและเครื่องหมาย + - * /; โหนดอื่นทั้งหมดถูกปฏิเสธ"""
    if depth > 20:
        raise ValueError("นิพจน์ลึกเกินไป")

    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        literal = ast.get_source_segment(expression, node) or str(node.value)
        if len(literal) > 40:
            raise ValueError("ตัวเลขยาวเกินไป")
        value = Decimal(literal)
        if not value.is_finite() or abs(value) > Decimal("1e30"):
            raise ValueError("ตัวเลขอยู่นอกขอบเขต")
        return value

    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _evaluate_node(node.operand, expression, depth + 1)
        return value if isinstance(node.op, ast.UAdd) else -value

    if isinstance(node, ast.BinOp):
        left = _evaluate_node(node.left, expression, depth + 1)
        right = _evaluate_node(node.right, expression, depth + 1)
        if isinstance(node.op, ast.Add):
            value = left + right
        elif isinstance(node.op, ast.Sub):
            value = left - right
        elif isinstance(node.op, ast.Mult):
            value = left * right
        elif isinstance(node.op, ast.Div):
            if right == 0:
                raise ZeroDivisionError
            value = left / right
        else:
            raise ValueError("ใช้เครื่องหมายนี้ไม่ได้")
        if not value.is_finite() or abs(value) > Decimal("1e30"):
            raise ValueError("ผลลัพธ์อยู่นอกขอบเขต")
        return value

    raise ValueError("โหนดนิพจน์นี้ไม่อนุญาต")


def _calculate(text: str) -> str | None:
    raw = str(text or "")
    normalized = C.normalize(raw)
    has_math_word = any(word in normalized for word in _MATH_WORDS)
    has_operator = any(symbol in raw for symbol in ("+", "*", "/", "×", "÷", "="))
    has_spaced_minus = bool(re.search(r"\d\s+-\s+\d", raw))
    if not (has_math_word or has_operator or has_spaced_minus):
        return None

    prepared = raw.replace("×", "*").replace("÷", "/")
    operators = (
        (r"บวก(?:กับ)?|plus", "+"),
        (r"ลบ(?:ด้วย)?|minus", "-"),
        (r"คูณ(?:ด้วย)?|multiply", "*"),
        (r"หาร(?:ด้วย)?|divide", "/"),
    )
    for word_pattern, symbol in operators:
        prepared = re.sub(
            rf"(?<=\d)\s*(?:{word_pattern})\s*(?=\d)",
            symbol,
            prepared,
            flags=re.IGNORECASE,
        )

    match = _MATH_EXPRESSION.search(prepared)
    if not match or len(match.group(1)) > 100:
        return None
    expression = match.group(1).replace("×", "*").replace("÷", "/")

    try:
        tree = ast.parse(expression, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 40:
            return None
        with localcontext() as context:
            context.prec = 50
            value = _evaluate_node(tree.body, expression)
    except ZeroDivisionError:
        return "หารด้วยศูนย์ไม่ได้ครับพี่"
    except (ArithmeticError, DecimalException, SyntaxError, ValueError):
        return None

    if value == 0:
        return "0"
    if value == value.to_integral_value():
        return format(value.quantize(Decimal(1)), "f")
    rendered = format(value.normalize(), "f")
    if len(rendered) > 40:
        rendered = format(value, ".12g")
    return rendered


def answer_general(text: str) -> dict[str, str] | None:
    """ตอบเฉพาะคณิตศาสตร์พื้นฐานและข้อเท็จจริง curated ที่ไม่เปลี่ยนตามเวลา."""
    calculation = _calculate(text)
    if calculation is not None:
        reply = calculation if calculation.endswith("ครับพี่") else f"คำตอบคือ {calculation} ครับพี่"
        return _result("math", "คณิตศาสตร์พื้นฐาน", reply)

    normalized = C.normalize(text)
    if not normalized:
        return None

    # ไม่ตอบด้วยข้อเท็จจริงเรื่องจุดเดือดหากผู้ถามต้องการองศาฟาเรนไฮต์
    asks_fahrenheit = "ฟาเรนไฮต์" in normalized or "fahrenheit" in normalized
    for topic, aliases, reply in _NORMALIZED_FACTS:
        if topic == "น้ำบริสุทธิ์เดือดที่อุณหภูมิเท่าใด" and asks_fahrenheit:
            continue
        if any(alias and alias in normalized for alias in aliases):
            return _result("fact", topic, reply)
    return None
