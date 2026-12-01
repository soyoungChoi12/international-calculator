"""국외출장 심사신청서 HWP 생성.

원본 템플릿은 복사만 하고 수정하지 않는다.
"""

from __future__ import annotations

import re
import struct
import zlib
from datetime import date
from pathlib import Path

from services.cfb_writer import rebuild_ole
from services.plan_parser import PlanDocument
from services.travel_calculator import PartyResult, TravelResult, truncate_to_ten

TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "templates" / "국외출장 심사신청서.hwp"
HWPTAG_PARA_HEADER = 66
HWPTAG_PARA_TEXT = 67
HWPTAG_PARA_CHAR_SHAPE = 68
HWPTAG_PARA_LINE_SEG = 69
HWPTAG_CTRL_HEADER = 71
HWPTAG_LIST_HEADER = 72
HWPTAG_TABLE = 77
_DOW = "월화수목금토일"
_NESTED_TBL_MARK = bytes.fromhex("0b00206c627400000000000000000b00")
_TEMPLATE_TBL_CTRL = bytes.fromhex(
    "206c627410032a08000000000000000005a500000be0000000000000"
    "1b011b011b011b018510a54e000000000000"
)
_SCHEDULE_WIDTHS = (5557, 27296)
_BUDGET_WIDTHS = (9400, 21355)
_NESTED_SHAPE_HEAD = bytes.fromhex("000000000a000000")
_NESTED_SHAPE_DATA = bytes.fromhex("000000000b000000")
_NESTED_LINE_SEG = bytes.fromhex("0000000000000000b0040000b0040000fc0300005802000000000000ac18000000000600")
_NESTED_PARA_HEADER = bytes.fromhex("050000800000000001000000010000000100000000800000")
_NESTED_FILL_HEAD = 0x000A
_NESTED_FILL_DATA = 0x0009
_NESTED_CELL_FLAGS = 0x00000020


def hwp_filename(traveler_name: str, title: str, when: date, extra_count: int = 0) -> str:
    safe_name = re.sub(r'[\\/:*?"<>|]', "", (traveler_name or "").strip()) or "미기재"
    if extra_count:
        safe_name = f"{safe_name}외{extra_count}"
        extra = ""
    else:
        safe_title = re.sub(r'[\\/:*?"<>|]', "", (title or "").strip())
        extra = f" {safe_title}" if safe_title else ""
    return f"({when.strftime('%y%m%d')}) 국외출장 심사신청서 ({safe_name}{extra}).hwp"


def hwp_filename_for_party(party: list[PartyResult], when: date) -> str:
    names = [item.member.name for item in party]
    first = names[0] if names else ""
    title = party[0].member.title if party else ""
    extra = max(len(names) - 1, 0)
    return hwp_filename(first, title, when, extra_count=extra)


def build_hwp_bytes(
    result: TravelResult,
    traveler_name: str,
    *,
    title: str = "",
    team: str = "",
    plan: PlanDocument | None = None,
    departure: date | None = None,
    return_on: date | None = None,
    approval_date: date | None = None,
    party: list[PartyResult] | None = None,
) -> bytes:
    if not TEMPLATE_PATH.exists():
        raise FileNotFoundError(f"HWP 템플릿을 찾을 수 없습니다: {TEMPLATE_PATH}")
    fields = build_hwp_fields(
        result,
        traveler_name,
        title=title,
        team=team,
        plan=plan,
        departure=departure,
        return_on=return_on,
        party=party,
    )
    return rebuild_ole(TEMPLATE_PATH, _fill_template(TEMPLATE_PATH, fields))


def build_hwp_fields(
    result: TravelResult,
    traveler_name: str,
    *,
    title: str = "",
    team: str = "",
    plan: PlanDocument | None = None,
    departure: date | None = None,
    return_on: date | None = None,
    party: list[PartyResult] | None = None,
) -> dict[str, str]:
    primary = party[0].result if party else result
    stay = primary.stays[0] if primary.stays else None
    country = stay.country if stay else (plan.country if plan else "")
    city = stay.city if stay else (plan.city if plan else "")
    grade = (stay.grade if stay else "") or (plan.grade if plan else "") or (primary.grade.split("/")[0] if primary.grade else "")
    place = " ".join(part for part in (country, city) if part)
    nights = primary.lodging_nights
    days = primary.trip_days
    start = departure or (plan.departure if plan else None)
    end = return_on or (plan.return_on if plan else None)
    results = [item.result for item in party] if party else [result]
    count = len(results)
    return {
        "purpose": _purpose_text(plan),
        "region": f"◦ {place} (‘{grade}’ 등급)" if place else "◦",
        "schedule": _schedule_text(start, end, nights, days, plan),
        "schedule_table": _schedule_table_rows(start, end, nights, days, plan),
        "event": _event_text(plan),
        "traveler": _traveler_text(traveler_name, title, team, plan, party=party),
        "budget_who": "" if count > 1 else _budget_who_text(traveler_name, title),
        "budget": _budget_text(results, plan, grade, nights, days),
        "budget_table": _budget_table_rows(results, plan, grade, nights, days),
        "category": _category_text(plan),
        "category_who": f"출장자 {count}인",
    }


def _plan_get(plan: PlanDocument | None, name: str, default=""):
    if plan is None:
        return default
    return getattr(plan, name, default)


def _purpose_text(plan: PlanDocument | None) -> str:
    if not plan:
        return "◦"
    lines = [line.strip() for line in _plan_get(plan, "purpose_lines", ()) if str(line).strip()]
    if not lines:
        purpose = (plan.purpose or "").strip()
        if purpose:
            lines.append(purpose)
        event = (plan.event_name or "").strip()
        if event and event not in purpose:
            lines.append(f"{event} 참관 및 현지 네트워킹 지원")
    return "\n".join(f"◦ {line.lstrip('◦').strip()}" for line in lines) if lines else "◦"


def _event_text(plan: PlanDocument | None) -> str:
    if not plan or not plan.event_name:
        return "◦"
    return f"◦ {plan.event_name.strip()}"


def _traveler_text(
    name: str,
    title: str,
    team: str,
    plan: PlanDocument | None,
    party: list[PartyResult] | None = None,
) -> str:
    hq = (_plan_get(plan, "headquarters") if plan else "") or ""
    if party and len(party) > 1:
        use_team = team or party[0].member.team or ""
        people = ", ".join(
            f"{item.member.name} {item.member.title}".strip() if item.member.title else item.member.name
            for item in party
            if item.member.name
        )
        parts = [part for part in (hq, use_team, people) if part]
        return "◦ " + " ".join(parts) if parts else "◦"
    person = plan.travelers[0] if plan and plan.travelers else None
    use_name = name or (person.name if person else "")
    use_title = title or (person.title if person else "")
    use_team = team or (person.team if person else "")
    parts = [part for part in (hq, use_team, use_name, use_title) if part]
    return "◦ " + " ".join(parts) if parts else "◦"


def _dow(value: date) -> str:
    return _DOW[value.weekday()]


def _fmt_date(value: date, with_year: bool = True) -> str:
    dow = _dow(value)
    if with_year:
        return f"{value.year}.{value.month}.{value.day}.({dow})"
    return f"{value.year % 100}.{value.month}.{value.day}({dow})"


def _schedule_text(
    start: date | None,
    end: date | None,
    nights: int,
    days: int,
    plan: PlanDocument | None,
) -> str:
    if start is None or end is None:
        return "◦"
    lines = [f"◦ {_fmt_date(start)}.~{end.year}.{end.month}.{end.day}({_dow(end)}), {nights}박 {days}일"]
    by_day = {item[0]: item[1] for item in _plan_get(plan, "itinerary", ())}
    event = (plan.event_name.strip() if plan and plan.event_name else "") or "현지 일정"
    city = (plan.city.strip() if plan and plan.city else "")
    from_gimpo = bool(plan and "김포" in (_plan_get(plan, "airfare_note") or ""))
    span = (end - start).days
    seen: set[str] = set()
    for offset in range(span + 1):
        day = date.fromordinal(start.toordinal() + offset)
        summary = by_day.get(day) or _default_day_summary(offset, span, event, city, from_gimpo)
        key = _fmt_date(day, with_year=False)
        if key in seen:
            continue
        seen.add(key)
        lines.append(f" - {key} : {summary}")
    lines.append("※ 세부일정은 현지 상황에 따라 변동될 수 있음")
    return "\n".join(lines)


def _short_md(value: date) -> str:
    return f"{value.month}.{value.day}.({_dow(value)})"


def _schedule_cells(raw: tuple[str, ...]) -> tuple[str, str, str, str]:
    cells = [re.sub(r"\s+", " ", (part or "").replace("\n", " ")).strip() for part in raw]
    while cells and not cells[-1]:
        cells.pop()
    if len(cells) >= 4:
        return (cells[0], cells[1], cells[2], cells[3])
    if len(cells) == 3:
        if cells[1] in {"오전", "오후"}:
            return (cells[0], cells[1], cells[2], "")
        return (cells[0], "", cells[1], cells[2])
    if len(cells) == 2:
        return (cells[0], "", cells[1], "")
    return (cells[0] if cells else "", "", "", "")


def _schedule_table_rows(
    start: date | None,
    end: date | None,
    nights: int,
    days: int,
    plan: PlanDocument | None,
) -> list[tuple[str, ...]]:
    if start is None or end is None:
        return []
    rows: list[tuple[str, ...]] = [("일정", "시간", "세부일정", "비고")]
    seen: set[str] = set()
    source = list(_plan_get(plan, "schedule_rows", ()) or ())
    for raw in source:
        if not raw:
            continue
        blob = "".join(raw).replace(" ", "")
        if blob.startswith("일자") or blob.startswith("일정") or "세부일정" in blob:
            continue
        label = re.sub(r"\s+", "", raw[0] or "")
        if not label or label.startswith("※") or label in {"시간", "비고"}:
            continue
        key = f"{label}|{raw[1] if len(raw) > 1 else ''}"
        if key in seen:
            continue
        seen.add(key)
        rows.append(_schedule_cells(raw))
    if len(rows) == 1:
        by_day = {item[0]: item[1] for item in _plan_get(plan, "itinerary", ())}
        event = (plan.event_name.strip() if plan and plan.event_name else "") or "현지 일정"
        city = (plan.city.strip() if plan and plan.city else "")
        from_gimpo = bool(plan and "김포" in (_plan_get(plan, "airfare_note") or ""))
        span = (end - start).days
        for offset in range(span + 1):
            day = date.fromordinal(start.toordinal() + offset)
            summary = by_day.get(day) or _default_day_summary(offset, span, event, city, from_gimpo)
            note = "직항" if "직항" in summary else ""
            if note:
                summary = summary.replace("직항", "").strip(" ,")
            when = "오후" if offset == 0 else ("오전" if offset == span else "")
            rows.append((_short_md(day), when, summary, note))
    return rows


def _default_day_summary(offset: int, span: int, event: str, city: str, from_gimpo: bool) -> str:
    if offset == 0:
        return f"김포에서 {city}, 숙소 이동" if from_gimpo and city else "출국"
    if offset == span:
        extra = f"{city}에서 김포" if from_gimpo and city else "귀국"
        return f"{event} {offset}일차, {extra}" if event else extra
    return f"{event} {offset}일차"


def _won(amount: int) -> str:
    return f"{int(amount):,}원"


def _table_lines(rows: list[tuple[str, ...]] | tuple[tuple[str, ...], ...]) -> list[str]:
    lines: list[str] = []
    for index, row in enumerate(rows):
        cells = [re.sub(r"\s+", " ", (cell or "").replace("\n", " ")).strip() for cell in row]
        line = " | ".join(cells).strip(" |")
        if not line:
            continue
        lines.append(line if index == 0 else f" {line}")
    return lines


def _budget_text(
    results: TravelResult | list[TravelResult],
    plan: PlanDocument | None,
    grade: str,
    nights: int,
    days: int,
) -> str:
    items = results if isinstance(results, list) else [results]
    count = max(len(items), 1)
    first = items[0]
    airfare = sum(truncate_to_ten(item.airfare_krw) for item in items)
    domestic_one = truncate_to_ten(int(_plan_get(plan, "domestic_krw", 0) or 0) if plan else 0)
    domestic = domestic_one * count
    transport = airfare + domestic
    lodging_krw = sum(truncate_to_ten(item.lodging.ceiling_krw) for item in items)
    daily_krw = sum(truncate_to_ten(item.daily.amount_krw) for item in items)
    meal_krw = sum(truncate_to_ten(item.meal.amount_krw) for item in items)
    allow = lodging_krw + daily_krw + meal_krw
    prep = sum(truncate_to_ten(item.preparation_krw) for item in items)
    total = transport + allow + prep
    lodging_rates = {item.lodging.rate_usd for item in items}
    daily_rates = {item.daily.rate_usd for item in items}
    meal_rates = {item.meal.rate_usd for item in items}
    rate = first.lodging.rate_usd if len(lodging_rates) == 1 else 0
    lodging_usd = sum(item.lodging.ceiling_usd for item in items)
    lodging_boost_nights = sum(item.lodging_boost_nights for item in items)
    daily_usd = sum(item.daily.amount_usd for item in items)
    meal_usd = sum(item.meal.amount_usd for item in items)
    grade_label = f"{grade} 지역" if grade else ""
    head = f"◦ 출장여비: 총 {_won(total)}"
    extras = [part for part in (grade_label, f"{nights}박 {days}일" if nights and days else "", f"{count}인" if count > 1 else "") if part]
    if extras:
        head += f"({', '.join(extras)})"
    person_label = f"{count}인"
    breakfast_nights = sum(item.breakfast_nights for item in items)
    daily_rate = first.daily.rate_usd if len(daily_rates) == 1 else 0
    meal_rate = first.meal.rate_usd if len(meal_rates) == 1 else 0
    if lodging_boost_nights:
        lodging_detail = f"${lodging_usd}, 숙박 {lodging_boost_nights}박 1.5배"
    elif rate and nights:
        per = rate * nights
        lodging_detail = f"${rate}x{nights}=${per}" if count == 1 else f"${rate}x{nights}=${per} × {count}인"
    else:
        lodging_detail = ""
    if daily_rate and days:
        per_daily = daily_rate * days
        daily_detail = f"${daily_rate}x{days}=${per_daily}" if count == 1 else f"${daily_rate}x{days}=${per_daily} × {count}인"
    else:
        daily_detail = ""
    if breakfast_nights:
        meal_detail = f"${meal_usd}, 조식 {breakfast_nights}일 1/3 공제"
    elif meal_rate and days:
        per_meal = meal_rate * days
        meal_detail = f"${meal_rate}x{days}=${per_meal}" if count == 1 else f"${meal_rate}x{days}=${per_meal} × {count}인"
    else:
        meal_detail = ""
    prep_note = "여행자보험 등"
    prep_items = _plan_get(plan, "preparation_items", ()) if plan else ()
    if prep_items:
        prep_note = ", ".join(f"{label} {_won(truncate_to_ten(amount) * count)}" for label, amount in prep_items)
    lines = [
        head,
        f"  - 교통비 : {_won(transport)}",
        f"   ·왕복항공료 : {_won(airfare)}{_plan_get(plan, 'airfare_note') if plan else ''}",
    ]
    if domestic:
        lines.append(f"   ·대중교통운임비(공항) : {_won(domestic)}")
    lines.append(f"  - 출장비 : {_won(allow)}")
    usd_note = ""
    if lodging_boost_nights:
        usd_note = f"(${lodging_usd}, 숙박 {lodging_boost_nights}박 1.5배)"
    elif rate and nights:
        per = rate * nights
        usd_note = f"(${rate}x{nights}=${per})" if count == 1 else f"(${rate}x{nights}=${per} × {count}인)"
    lines.append(f"   ·숙박비 : {_won(lodging_krw)}{usd_note}")
    lines.append("    ※실비 정산 예정")
    if daily_rate and days:
        per_daily = daily_rate * days
        daily_note = f"(${daily_rate}x{days}=${per_daily})" if count == 1 else f"(${daily_rate}x{days}=${per_daily} × {count}인)"
        lines.append(f"   ·일  비 : {_won(daily_krw)}{daily_note}")
    else:
        lines.append(f"   ·일  비 : {_won(daily_krw)}")
    if breakfast_nights:
        lines.append(
            f"   ·식  비 : {_won(meal_krw)}(${meal_usd}, 조식 {breakfast_nights}일 1/3 공제)"
        )
    elif meal_rate and days:
        per_meal = meal_rate * days
        meal_note = f"(${meal_rate}x{days}=${per_meal})" if count == 1 else f"(${meal_rate}x{days}=${per_meal} × {count}인)"
        lines.append(f"   ·식  비 : {_won(meal_krw)}{meal_note}")
    else:
        lines.append(f"   ·식  비 : {_won(meal_krw)}")
    lines.append(f"  - 준비금 : {_won(prep)}")
    prep_items = _plan_get(plan, "preparation_items", ()) if plan else ()
    if prep_items:
        for label, amount in prep_items:
            lines.append(f"    ·{label} : {_won(truncate_to_ten(amount) * count)}")
    return "\n".join(lines)


def _per_person(amount: int, count: int) -> str:
    if count < 1:
        return ""
    return f"{amount // count:,}원"


def _budget_table_rows(
    results: TravelResult | list[TravelResult],
    plan: PlanDocument | None,
    grade: str,
    nights: int,
    days: int,
) -> list[tuple[str, ...]]:
    items = results if isinstance(results, list) else [results]
    count = max(len(items), 1)
    first = items[0]
    airfare = sum(truncate_to_ten(item.airfare_krw) for item in items)
    domestic_one = truncate_to_ten(int(_plan_get(plan, "domestic_krw", 0) or 0) if plan else 0)
    domestic = domestic_one * count
    lodging_krw = sum(truncate_to_ten(item.lodging.ceiling_krw) for item in items)
    daily_krw = sum(truncate_to_ten(item.daily.amount_krw) for item in items)
    meal_krw = sum(truncate_to_ten(item.meal.amount_krw) for item in items)
    prep = sum(truncate_to_ten(item.preparation_krw) for item in items)
    total = airfare + domestic + lodging_krw + daily_krw + meal_krw + prep
    person_label = f"{count}인"
    fx = getattr(first, "exchange_rate", 0) or 0
    lodging_rates = {item.lodging.rate_usd for item in items}
    rate = first.lodging.rate_usd if len(lodging_rates) == 1 else 0
    lodging_boost_nights = sum(item.lodging_boost_nights for item in items)
    daily_rates = {item.daily.rate_usd for item in items}
    meal_rates = {item.meal.rate_usd for item in items}
    daily_rate = first.daily.rate_usd if len(daily_rates) == 1 else 0
    meal_rate = first.meal.rate_usd if len(meal_rates) == 1 else 0
    if lodging_boost_nights and rate:
        lodging_detail = f"${rate}*150%*{fx:g}원*{lodging_boost_nights}(박)"
    elif rate and nights:
        lodging_detail = f"${rate}*{nights}(박)"
    else:
        lodging_detail = _per_person(lodging_krw, count)
    meal_detail = f"${meal_rate}*{days}(일)" if meal_rate and days else _per_person(meal_krw, count)
    daily_detail = f"${daily_rate}*{days}(일)" if daily_rate and days else _per_person(daily_krw, count)
    airfare_note = (_plan_get(plan, "airfare_note") or "").strip()
    airfare_detail = airfare_note.strip("() ").strip() if airfare_note else _per_person(airfare, count)
    prep_note = "여행자보험 등"
    prep_items = _plan_get(plan, "preparation_items", ()) if plan else ()
    if prep_items:
        prep_note = ", ".join(f"{label} {_won(truncate_to_ten(amount) * count)}" for label, amount in prep_items)
    rows: list[tuple[str, ...]] = [
        ("구분", "비용(원)", "인원수", "산출내역(1인기준)"),
        ("항공운임", f"{airfare:,}", person_label, airfare_detail),
    ]
    if domestic:
        rows.append(("대중교통", f"{domestic:,}", person_label, _per_person(domestic, count)))
    rows.extend(
        [
            ("숙박", f"{lodging_krw:,}", person_label, lodging_detail),
            ("식비", f"{meal_krw:,}", person_label, meal_detail),
            ("일비", f"{daily_krw:,}", person_label, daily_detail),
            ("준비금", f"{prep:,}", person_label, prep_note),
            ("합계", f"{total:,}", f"1인 기준({_won(total // count)})" if count else "", ""),
        ]
    )
    return rows


def _budget_who_text(name: str, title: str) -> str:
    name = (name or "").strip()
    title = (title or "").strip()
    if name and title:
        return f"{name}\n{title}"
    return _wrap_text(name or title, 4)


def _category_text(plan: PlanDocument | None) -> str:
    if not plan or not plan.budget_category:
        return "◦"
    return _wrap_text("◦" + plan.budget_category.strip().lstrip("◦").strip(), 40)


def _wrap_text(text: str, width: int) -> str:
    parts = []
    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        parts.extend(_wrap_one(raw, width))
    return "\n".join(parts) if parts else (text or "")


def _wrap_one(text: str, width: int) -> list[str]:
    if width < 1 or len(text) <= width:
        return [text] if text else [""]
    out: list[str] = []
    rest = text
    seps = (" – ", " - ", "–", "-", " ")
    min_keep = max(1, width // 3)
    while len(rest) > width:
        window = rest[: width + 1]
        cut = None
        for sep in seps:
            pos = window.rfind(sep)
            if pos >= min_keep:
                cut = pos
                break
        if cut is None:
            cut = width
            out.append(rest[:cut])
            rest = rest[cut:]
        else:
            out.append(rest[:cut].rstrip())
            rest = rest[cut:].lstrip(" –-")
    if rest:
        out.append(rest)
    return out


def _fill_template(path: Path, fields: dict[str, str]) -> dict[str, bytes]:
    import olefile

    ole = olefile.OleFileIO(str(path))
    header = ole.openstream("FileHeader").read()
    raw = ole.openstream("BodyText/Section0").read()
    ole.close()
    compressed = bool(header[36] & 1)
    body = _decompress(raw) if compressed else raw
    body = _replace_content(body, fields)
    section = _compress(body) if compressed else body
    prv = _prv_text(fields).encode("utf-16le")
    if not prv.endswith(b"\x00\x00"):
        prv += b"\x00\x00"
    return {"BodyText/Section0": section, "PrvText": prv}


def _decompress(raw: bytes) -> bytes:
    for wbits in (-15, 15, zlib.MAX_WBITS):
        try:
            return zlib.decompress(raw, wbits)
        except zlib.error:
            continue
    raise RuntimeError("HWP 본문을 풀지 못했습니다.")


def _compress(data: bytes) -> bytes:
    compressor = zlib.compressobj(wbits=-15)
    return compressor.compress(data) + compressor.flush()


def _iter_records(data: bytes):
    pos = 0
    while pos + 4 <= len(data):
        header = struct.unpack_from("<I", data, pos)[0]
        tag = header & 0x3FF
        level = (header >> 10) & 0x3FF
        size = (header >> 20) & 0xFFF
        pos += 4
        extra = False
        if size == 0xFFF:
            extra = True
            size = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        payload = data[pos : pos + size]
        pos += size
        yield header, tag, level, extra, payload


def _pack_record(tag: int, level: int, payload: bytes) -> bytes:
    size = len(payload)
    if size < 0xFFF:
        header = tag | (level << 10) | (size << 20)
        return struct.pack("<I", header) + payload
    header = tag | (level << 10) | (0xFFF << 20)
    return struct.pack("<I", header) + struct.pack("<I", size) + payload


def _visible_text(payload: bytes) -> str:
    chars: list[str] = []
    i = 0
    while i + 1 < len(payload):
        code = struct.unpack_from("<H", payload, i)[0]
        if 1 <= code <= 8 or code == 11:
            i += 16
            continue
        if code in (0, 13):
            i += 2
            continue
        if code == 10:
            chars.append("\n")
            i += 2
            continue
        chars.append(chr(code))
        i += 2
    return "".join(chars)


def _has_table_control(payload: bytes) -> bool:
    i = 0
    while i + 1 < len(payload):
        code = struct.unpack_from("<H", payload, i)[0]
        if 1 <= code <= 8:
            if code == 2:
                return True
            i += 16
            continue
        i += 2
    return False


def _split_prefix_suffix(payload: bytes) -> tuple[bytes, bytes]:
    i = 0
    while i + 1 < len(payload):
        code = struct.unpack_from("<H", payload, i)[0]
        if 1 <= code <= 8:
            i += 16
            continue
        break
    prefix = payload[:i]
    rest = payload[i:]
    suffix = b""
    if len(rest) >= 2 and struct.unpack_from("<H", rest, len(rest) - 2)[0] == 0x000D:
        suffix = rest[-2:]
    return prefix, suffix


def _encode_text(text: str) -> bytes:
    out = bytearray()
    for char in text.replace("\r\n", "\n").replace("\r", "\n"):
        if char == "\n":
            continue
        out.extend(char.encode("utf-16le"))
    return bytes(out)


def _field_lines(value: str) -> list[str]:
    text = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return lines or [""]


def _header_with_nchars(
    header_rec: tuple,
    nchars: int,
    *,
    last: bool,
    extra: bool,
    table: bool = False,
) -> bytes:
    hdr = bytearray(header_rec[4])
    flag = 0x80000000 if last else 0
    struct.pack_into("<I", hdr, 0, flag | nchars)
    if extra:
        struct.pack_into("<I", hdr, 4, 0)
        if len(hdr) >= 12:
            hdr[10] = 0
            hdr[11] = 0
        if len(hdr) >= 24:
            struct.pack_into("<I", hdr, 20, 0)
    elif table and len(hdr) >= 8:
        mask = struct.unpack_from("<I", hdr, 4)[0]
        struct.pack_into("<I", hdr, 4, mask | 0x00000800)
    return _pack_record(header_rec[1], header_rec[2], bytes(hdr))


def _shape_payload(nchars: int, original: bytes, *, extra: bool = False) -> bytes:
    pairs = []
    for offset in range(0, len(original) - 7, 8):
        pos, sid = struct.unpack_from("<II", original, offset)
        pairs.append((pos, sid))
    if not pairs:
        return original
    first_id = pairs[0][1]
    last_id = first_id if extra else pairs[-1][1]
    new_pairs = [(0, first_id)]
    if last_id != first_id and nchars > 1:
        new_pairs.append((nchars - 1, last_id))
    return b"".join(struct.pack("<II", pos, sid) for pos, sid in new_pairs)


def _line_seg_payload(original: bytes, line_index: int) -> bytes:
    if len(original) < 8:
        return original
    payload = bytearray(original)
    line_height = struct.unpack_from("<i", original, 8)[0] if len(original) >= 12 else 1000
    spacing = struct.unpack_from("<i", original, 20)[0] if len(original) >= 24 else 500
    step = max(line_height, 0) + max(spacing, 0)
    struct.pack_into("<i", payload, 4, line_index * step)
    return bytes(payload)


def _unpack_packed(blob: bytes) -> tuple[int, int, bytes]:
    header = struct.unpack_from("<I", blob, 0)[0]
    tag = header & 0x3FF
    level = (header >> 10) & 0x3FF
    size = (header >> 20) & 0xFFF
    offset = 4
    if size == 0xFFF:
        size = struct.unpack_from("<I", blob, 4)[0]
        offset = 8
    return tag, level, blob[offset : offset + size]


def _set_list_nparas(packed: bytes, nparas: int) -> bytes:
    tag, level, payload = _unpack_packed(packed)
    payload = bytearray(payload)
    struct.pack_into("<I", payload, 0, nparas)
    return _pack_record(tag, level, bytes(payload))


def _take_para_tail(records: list, start: int):
    shape_rec = line_seg_rec = ctrl_rec = None
    j = start
    if j < len(records) and records[j][1] == HWPTAG_PARA_CHAR_SHAPE:
        shape_rec = records[j]
        j += 1
    if j < len(records) and records[j][1] == HWPTAG_PARA_LINE_SEG:
        line_seg_rec = records[j]
        j += 1
    if j < len(records) and records[j][1] == HWPTAG_CTRL_HEADER:
        ctrl_rec = records[j]
        j += 1
    return shape_rec, line_seg_rec, ctrl_rec, j


def _nested_table_payload(n_rows: int, n_cols: int) -> bytes:
    payload = struct.pack("<IHH", 0x0400000D, n_rows, n_cols)
    payload += struct.pack("<HHHHH", 0, 510, 510, 141, 141)
    payload += struct.pack("<" + "H" * n_rows, *([n_cols] * n_rows))
    payload += struct.pack("<HH", 3, 0)
    return payload


def _cell_list_header(col: int, row: int, width: int, height: int, header: bool) -> bytes:
    fill = _NESTED_FILL_HEAD if header else _NESTED_FILL_DATA
    payload = bytearray(47)
    struct.pack_into("<II", payload, 0, 1, _NESTED_CELL_FLAGS)
    struct.pack_into("<HHHH", payload, 8, col, row, 1, 1)
    struct.pack_into("<II", payload, 16, width, height)
    struct.pack_into("<HHHH", payload, 24, 510, 510, 141, 141)
    struct.pack_into("<H", payload, 32, fill)
    struct.pack_into("<I", payload, 34, width)
    return bytes(payload)


def _nested_ctrl_header(n_rows: int, instance: int, kind: str) -> bytes:
    widths = _SCHEDULE_WIDTHS if kind == "schedule" else _BUDGET_WIDTHS
    row_h = 1656 if kind == "schedule" else 1748
    ctrl = bytearray(_TEMPLATE_TBL_CTRL)
    if len(ctrl) == 46:
        ctrl.extend(b"\x00\x00")
    attr = struct.unpack_from("<I", ctrl, 4)[0] | 0x00002000
    struct.pack_into("<I", ctrl, 4, attr)
    struct.pack_into("<I", ctrl, 16, sum(widths))
    struct.pack_into("<I", ctrl, 20, row_h * max(n_rows, 1))
    struct.pack_into("<I", ctrl, 24, 1 if kind == "schedule" else 2)
    struct.pack_into("<I", ctrl, 36, instance)
    return bytes(ctrl)


def _two_col_rows(rows: list[tuple[str, ...]], kind: str) -> list[tuple[str, str]]:
    converted: list[tuple[str, str]] = []
    for index, row in enumerate(rows):
        cells = [(part or "").strip() for part in row] + [""] * 4
        if kind == "schedule":
            if index == 0:
                converted.append(("일정", "세부일정"))
                continue
            detail = " ".join(part for part in (cells[1], cells[2]) if part)
            if cells[3]:
                detail = f"{detail} ({cells[3]})".strip()
            converted.append((cells[0], detail))
        else:
            if index == 0:
                converted.append(("구분", "비용(원)"))
                continue
            extras: list[str] = []
            if cells[2] and cells[2] != "1인":
                extras.append(cells[2])
            detail = cells[3]
            amount_digits = cells[1].replace(",", "").replace("원", "")
            detail_digits = detail.replace(",", "").replace("원", "")
            if detail and detail_digits != amount_digits:
                extras.append(detail)
            right = cells[1]
            if extras:
                right = f"{right} ({', '.join(extras)})"
            converted.append((cells[0], right))
    return converted


def _emit_nested_cell(
    rebuilt: list[bytes],
    col: int,
    text: str,
    header: bool,
    row: int,
    text_level: int,
    width: int,
    height: int,
) -> None:
    list_hdr = _cell_list_header(col, row, width, height, header)
    shape = _NESTED_SHAPE_HEAD if header else _NESTED_SHAPE_DATA
    cell_level = text_level + 1
    inner_level = text_level + 2
    rebuilt.append(_pack_record(HWPTAG_LIST_HEADER, cell_level, list_hdr))
    payload = _encode_text(text) + b"\r\x00"
    nchars = max(len(payload) // 2, 1)
    para = bytearray(_NESTED_PARA_HEADER)
    struct.pack_into("<I", para, 0, 0x80000000 | nchars)
    rebuilt.append(_pack_record(HWPTAG_PARA_HEADER, cell_level, bytes(para)))
    rebuilt.append(_pack_record(HWPTAG_PARA_TEXT, inner_level, payload))
    rebuilt.append(_pack_record(HWPTAG_PARA_CHAR_SHAPE, inner_level, _shape_payload(nchars, shape)))
    rebuilt.append(_pack_record(HWPTAG_PARA_LINE_SEG, inner_level, _NESTED_LINE_SEG))


def _emit_nested_table(
    rebuilt: list[bytes],
    rows: list[tuple[str, ...]],
    text_level: int,
    instance: int,
    kind: str = "schedule",
) -> None:
    rows = _two_col_rows(rows, kind)
    if len(rows) < 2:
        return
    n_cols = 2
    widths = _SCHEDULE_WIDTHS if kind == "schedule" else _BUDGET_WIDTHS
    row_h = 1656 if kind == "schedule" else 1748
    rebuilt.append(_pack_record(HWPTAG_CTRL_HEADER, text_level, _nested_ctrl_header(len(rows), instance, kind)))
    rebuilt.append(_pack_record(HWPTAG_TABLE, text_level + 1, _nested_table_payload(len(rows), n_cols)))
    for index, row in enumerate(rows):
        for col in range(n_cols):
            text = re.sub(r"\s+", " ", (row[col] if col < len(row) else "") or "").replace("\n", " ").strip()
            width = widths[col] if col < len(widths) else widths[-1]
            _emit_nested_cell(
                rebuilt,
                col,
                text,
                header=index == 0,
                row=index,
                text_level=text_level,
                width=width,
                height=row_h,
            )


def _emit_paragraphs(
    rebuilt: list[bytes],
    header_rec,
    text_tag: int,
    text_level: int,
    prefix: bytes,
    suffix: bytes,
    lines: list[str],
    shape_rec,
    line_seg_rec,
    ctrl_rec,
    nested_rows: list[tuple[str, ...]] | None = None,
    nested_instance: int = 0x4748F441,
    nested_kind: str = "schedule",
) -> None:
    extra_count = max(len(lines) - 1, 0)
    has_table = bool(nested_rows and len(nested_rows) >= 2)
    if extra_count and rebuilt:
        list_tag, _, list_payload = _unpack_packed(rebuilt[-1])
        if list_tag == HWPTAG_LIST_HEADER and len(list_payload) >= 4:
            old_nparas = struct.unpack_from("<I", list_payload, 0)[0]
            rebuilt[-1] = _set_list_nparas(rebuilt[-1], old_nparas + extra_count)
    first_prefix = prefix + _NESTED_TBL_MARK if has_table else prefix
    first_payload = first_prefix + _encode_text(lines[0]) + suffix
    nchars = len(first_payload) // 2
    if header_rec and header_rec[1] == HWPTAG_PARA_HEADER:
        rebuilt.append(
            _header_with_nchars(
                header_rec,
                nchars,
                last=extra_count == 0,
                extra=False,
                table=has_table,
            )
        )
    rebuilt.append(_pack_record(text_tag, text_level, first_payload))
    if shape_rec:
        rebuilt.append(
            _pack_record(shape_rec[1], shape_rec[2], _shape_payload(nchars, shape_rec[4]))
        )
    if line_seg_rec:
        rebuilt.append(
            _pack_record(
                line_seg_rec[1],
                line_seg_rec[2],
                _line_seg_payload(line_seg_rec[4], 0),
            )
        )
    if ctrl_rec:
        rebuilt.append(_pack_record(ctrl_rec[1], ctrl_rec[2], ctrl_rec[4]))
    if has_table:
        _emit_nested_table(rebuilt, nested_rows, text_level, nested_instance, kind=nested_kind)
    for extra_i, extra in enumerate(lines[1:], start=1):
        extra_payload = _encode_text(extra) + suffix
        extra_nchars = len(extra_payload) // 2
        if header_rec and header_rec[1] == HWPTAG_PARA_HEADER:
            rebuilt.append(
                _header_with_nchars(
                    header_rec,
                    extra_nchars,
                    last=extra_i == extra_count,
                    extra=True,
                )
            )
        rebuilt.append(_pack_record(text_tag, text_level, extra_payload))
        if shape_rec:
            rebuilt.append(
                _pack_record(
                    shape_rec[1],
                    shape_rec[2],
                    _shape_payload(extra_nchars, shape_rec[4], extra=True),
                )
            )
        if line_seg_rec:
            rebuilt.append(
                _pack_record(
                    line_seg_rec[1],
                    line_seg_rec[2],
                    _line_seg_payload(line_seg_rec[4], extra_i),
                )
            )


def _replace_content(body: bytes, fields: dict[str, str]) -> bytes:
    records = list(_iter_records(body))
    texts: list[tuple[int, str, bytes]] = []
    for index, (_header, tag, _level, _extra, payload) in enumerate(records):
        if tag != HWPTAG_PARA_TEXT:
            continue
        texts.append((index, _visible_text(payload), payload))

    bullet_ids = []
    empty_ids = []
    for rec_index, visible, payload in texts:
        stripped = visible.replace(" ", "").strip()
        if stripped in {"◦", "◦I"}:
            bullet_ids.append(rec_index)
        elif visible.strip() == "" and _has_table_control(payload):
            empty_ids.append(rec_index)

    mapping: dict[int, str] = {}
    keys = ["purpose", "region", "schedule", "event", "traveler", "budget", "category"]
    for rec_index, key in zip(bullet_ids, keys):
        mapping[rec_index] = fields[key]
    if empty_ids:
        mapping[empty_ids[0]] = fields["budget_who"]

    header_inserts: dict[int, str] = {}
    for index, (_header, tag, _level, _extra, _payload) in enumerate(records):
        if tag != HWPTAG_PARA_HEADER:
            continue
        nxt = records[index + 1][1] if index + 1 < len(records) else None
        if nxt != HWPTAG_PARA_TEXT:
            header_inserts[index] = _wrap_text(fields.get("category_who", "출장자 1인"), 4)

    rebuilt: list[bytes] = []
    i = 0
    while i < len(records):
        _header, tag, level, _extra, payload = records[i]
        orig_index = i
        if tag == HWPTAG_PARA_HEADER and orig_index in header_inserts:
            lines = _field_lines(header_inserts[orig_index])
            shape_rec, line_seg_rec, ctrl_rec, j = _take_para_tail(records, i + 1)
            _emit_paragraphs(
                rebuilt,
                records[i],
                HWPTAG_PARA_TEXT,
                3,
                b"",
                b"\r\x00",
                lines,
                shape_rec,
                line_seg_rec,
                ctrl_rec,
            )
            i = j
            continue
        if tag == HWPTAG_PARA_TEXT and orig_index in mapping:
            field_key = next((key for key, rec_index in zip(keys, bullet_ids) if rec_index == orig_index), "")
            lines = _field_lines(mapping[orig_index])
            nested_rows = None
            nested_instance = 0x4755E157
            nested_kind = "schedule"
            if field_key == "schedule":
                nested_rows = fields.get("schedule_table") or None
                lines = [lines[0]] + [line for line in lines[1:] if line.startswith("※")]
            elif field_key == "budget":
                nested_rows = fields.get("budget_table") or None
                nested_instance = 0x4755E15A
                nested_kind = "budget"
                lines = [lines[0]] + [line for line in lines[1:] if line.startswith("※")]
            header_rec = records[i - 1] if i else None
            if rebuilt and header_rec and header_rec[1] == HWPTAG_PARA_HEADER:
                rebuilt.pop()
            prefix, suffix = _split_prefix_suffix(payload)
            if not suffix:
                suffix = b"\r\x00"
            shape_rec, line_seg_rec, ctrl_rec, j = _take_para_tail(records, i + 1)
            _emit_paragraphs(
                rebuilt,
                header_rec,
                tag,
                level,
                prefix,
                suffix,
                lines,
                shape_rec,
                line_seg_rec,
                ctrl_rec,
                nested_rows=nested_rows,
                nested_instance=nested_instance,
                nested_kind=nested_kind,
            )
            i = j
            continue
        rebuilt.append(_pack_record(tag, level, payload))
        i += 1
    return b"".join(rebuilt)


def _prv_text(fields: dict[str, str]) -> str:
    def one_line(value: str) -> str:
        return re.sub(r"\s+", " ", value).strip()

    return (
        " <국외출장 심사신청서>\r\n"
        "<구  분><내        용>\r\n"
        f"<1. 출장목적><{one_line(fields['purpose'])}>\r\n"
        f"<2. 출장지역><{one_line(fields['region'])}>\r\n"
        f"<3. 출장일정><{one_line(fields['schedule'])}>\r\n"
        f"<4. 방문기관   또는 행사명><{one_line(fields['event'])}>\r\n"
        f"<5. 출 장 자><{one_line(fields['traveler'])}>\r\n"
        f"<6. 소요예산><{one_line(fields['budget_who'])}><{one_line(fields['budget'])}>\r\n"
        f"<7. 예산과목><{one_line(fields.get('category_who', '출장자 1인'))}><{one_line(fields['category'])}>\r\n"
    )
