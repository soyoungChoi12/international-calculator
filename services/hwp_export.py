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
_CONTENT_FIELDS = {
    (1, 1): "purpose",
    (1, 2): "region",
    (1, 3): "schedule",
    (1, 4): "event",
    (1, 5): "traveler",
    (1, 6): "budget",
    (1, 7): "category",
}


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


def _ctrl_id(payload: bytes) -> str:
    if len(payload) < 4:
        return ""
    return payload[:4][::-1].decode("latin-1", errors="replace")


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
) -> None:
    extra_count = max(len(lines) - 1, 0)
    if extra_count and rebuilt:
        list_tag, _, list_payload = _unpack_packed(rebuilt[-1])
        if list_tag == HWPTAG_LIST_HEADER and len(list_payload) >= 4:
            old_nparas = struct.unpack_from("<I", list_payload, 0)[0]
            rebuilt[-1] = _set_list_nparas(rebuilt[-1], old_nparas + extra_count)
    first_payload = prefix + _encode_text(lines[0]) + suffix
    nchars = len(first_payload) // 2
    if header_rec and header_rec[1] == HWPTAG_PARA_HEADER:
        rebuilt.append(
            _header_with_nchars(
                header_rec,
                nchars,
                last=extra_count == 0,
                extra=False,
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


def _cell_span(payload: bytes) -> tuple[int, int, int, int] | None:
    if len(payload) < 24:
        return None
    col, row, colspan, rowspan = struct.unpack_from("<HHHH", payload, 8)
    if colspan > 20 or rowspan > 40:
        return None
    return col, row, colspan, rowspan


def _outer_cells(records: list) -> list[tuple[int, int, int, int]]:
    cells: list[tuple[int, int, int, int]] = []
    starts: list[tuple[int, int, int]] = []
    for index, (_header, tag, level, _extra, payload) in enumerate(records):
        if tag != HWPTAG_LIST_HEADER or level != 2:
            continue
        span = _cell_span(payload)
        if span is None:
            continue
        starts.append((index, span[0], span[1]))
    for pos, (index, col, row) in enumerate(starts):
        end = starts[pos + 1][0] if pos + 1 < len(starts) else len(records)
        cells.append((index, end, col, row))
    return cells


def _first_para_text_index(records: list, start: int, end: int) -> int | None:
    for index in range(start, end):
        if records[index][1] == HWPTAG_PARA_TEXT and records[index][2] == 3:
            return index
    return None


def _cell_plain_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _rewrite_para_text(records: list, pt_index: int, text: str) -> None:
    header, tag, level, extra, payload = records[pt_index]
    prefix, suffix = _split_prefix_suffix(payload)
    if not suffix:
        suffix = b"\r\x00"
    orig_content = payload[len(prefix) : len(payload) - len(suffix)]
    orig_n = max(len(orig_content) // 2, 0)
    encoded = _encode_text(_cell_plain_text(text))
    # Hangul rejects CR-only nested cells, and also extra wrapped
    # paragraphs whose nchars shrinks below existing LINE_SEG positions.
    if orig_n and len(encoded) // 2 < orig_n:
        encoded += b" \x00" * (orig_n - len(encoded) // 2)
    if not encoded:
        encoded = b" \x00"
    new_payload = prefix + encoded + suffix
    nchars = max(len(new_payload) // 2, 1)
    records[pt_index] = (header, tag, level, extra, new_payload)
    orig_nchars = max(len(payload) // 2, 1)
    if nchars == orig_nchars:
        return
    ph_index = pt_index - 1
    if ph_index >= 0 and records[ph_index][1] == HWPTAG_PARA_HEADER:
        hdr = bytearray(records[ph_index][4])
        flag = struct.unpack_from("<I", hdr, 0)[0] & 0x80000000
        struct.pack_into("<I", hdr, 0, flag | nchars)
        rec = records[ph_index]
        records[ph_index] = (rec[0], rec[1], rec[2], rec[3], bytes(hdr))
    cs_index = pt_index + 1
    if cs_index < len(records) and records[cs_index][1] == HWPTAG_PARA_CHAR_SHAPE:
        rec = records[cs_index]
        records[cs_index] = (rec[0], rec[1], rec[2], rec[3], _shape_payload(nchars, rec[4]))


def _nested_tables(records: list) -> list[tuple[int, int, int]]:
    tables: list[tuple[int, int, int]] = []
    for index, (_header, tag, level, _extra, payload) in enumerate(records):
        if tag == HWPTAG_CTRL_HEADER and _ctrl_id(payload) == "tbl " and level >= 3:
            tables.append((index, level, len(records)))
    for pos, (index, level, _end) in enumerate(tables):
        end = tables[pos + 1][0] if pos + 1 < len(tables) else len(records)
        tables[pos] = (index, level, end)
    return tables


def _nested_cells(records: list, start: int, end: int, table_level: int) -> dict[tuple[int, int], list[int]]:
    cells: dict[tuple[int, int], list[int]] = {}
    list_level = table_level + 1
    text_level = table_level + 2
    for index in range(start + 1, end):
        tag, level, payload = records[index][1], records[index][2], records[index][4]
        if tag == HWPTAG_LIST_HEADER and level < list_level:
            break
        if tag != HWPTAG_LIST_HEADER or level != list_level:
            continue
        span = _cell_span(payload)
        if span is None:
            continue
        col, row, _cs, _rs = span
        pts: list[int] = []
        for look in range(index + 1, end):
            look_tag, look_level = records[look][1], records[look][2]
            if look_tag == HWPTAG_LIST_HEADER and look_level <= list_level:
                break
            if look_tag == HWPTAG_PARA_TEXT and look_level == text_level:
                pts.append(look)
        if pts:
            cells[(col, row)] = pts
    return cells


def _clear_cell(records: list, cells: dict[tuple[int, int], list[int]], col: int, row: int) -> None:
    for pt_index in cells.get((col, row), ()):
        _rewrite_para_text(records, pt_index, "")


def _set_cell(records: list, cells: dict[tuple[int, int], list[int]], col: int, row: int, text: str) -> None:
    pts = cells.get((col, row), ())
    if not pts:
        return
    _rewrite_para_text(records, pts[0], text)
    for pt_index in pts[1:]:
        _rewrite_para_text(records, pt_index, "")


def _fill_schedule_table(records: list, rows: list[tuple[str, ...]]) -> None:
    tables = _nested_tables(records)
    if not tables:
        return
    start, level, end = tables[0]
    cells = _nested_cells(records, start, end, level)
    date_rows = sorted({row for col, row in cells if col == 0 and row >= 1})
    data = [tuple((part or "").strip() for part in row) + ("", "", "", "") for row in rows[1:]]
    for slot, date_row in enumerate(date_rows):
        next_date = date_rows[slot + 1] if slot + 1 < len(date_rows) else max(row for _col, row in cells) + 1
        if slot < len(data):
            day, when, detail, note = data[slot][:4]
            _set_cell(records, cells, 0, date_row, day)
            pm_row = date_row + 1 if next_date > date_row + 1 else date_row
            if when == "오후" and pm_row != date_row:
                _set_cell(records, cells, 1, date_row, "")
                _set_cell(records, cells, 2, date_row, "")
                _set_cell(records, cells, 1, pm_row, when)
                _set_cell(records, cells, 2, pm_row, detail)
            else:
                _set_cell(records, cells, 1, date_row, when)
                _set_cell(records, cells, 2, date_row, detail)
                if pm_row != date_row:
                    _clear_cell(records, cells, 1, pm_row)
                    _clear_cell(records, cells, 2, pm_row)
            _set_cell(records, cells, 3, date_row, note)
        else:
            _clear_cell(records, cells, 0, date_row)
            for row in range(date_row, next_date):
                _clear_cell(records, cells, 1, row)
                _clear_cell(records, cells, 2, row)
                _clear_cell(records, cells, 3, row)


def _fill_budget_table(records: list, rows: list[tuple[str, ...]]) -> None:
    tables = _nested_tables(records)
    if len(tables) < 2:
        return
    start, level, end = tables[1]
    cells = _nested_cells(records, start, end, level)
    by_label: dict[str, int] = {}
    for (col, row), pts in cells.items():
        if col != 0 or row < 1 or not pts:
            continue
        label = _visible_text(records[pts[0]][4]).replace(" ", "")
        if label:
            by_label[label] = row
    extras: dict[str, str] = {}
    mapped: list[tuple[str, str, str, str]] = []
    for raw in rows[1:]:
        parts = [(part or "").strip() for part in raw] + [""] * 4
        label, amount, people, detail = parts[:4]
        if label == "대중교통":
            extras["항공운임"] = " / ".join(
                part for part in (extras.get("항공운임", ""), f"대중교통 {amount}원") if part
            )
            continue
        mapped.append((label, amount, people, detail))
    for label, amount, people, detail in mapped:
        row = by_label.get(label.replace(" ", ""))
        if row is None:
            continue
        extra = extras.get(label, "")
        if extra:
            detail = f"{detail} {extra}".strip() if detail else extra
        _set_cell(records, cells, 2, row, amount)
        _set_cell(records, cells, 3, row, people)
        _set_cell(records, cells, 4, row, detail)
        if label == "준비금":
            note = detail if detail and "$" not in detail and "＄" not in detail else "여행자보험 등"
            _set_cell(records, cells, 1, row, note)


def _rewrite_cell_lines(records: list, start: int, end: int, lines: list[str], text_level: int = 3) -> None:
    pts = [
        index
        for index in range(start, end)
        if records[index][1] == HWPTAG_PARA_TEXT and records[index][2] == text_level
    ]
    if not pts:
        return
    for offset, pt_index in enumerate(pts):
        if offset == len(pts) - 1 and len(lines) > len(pts):
            text = " ".join(lines[offset:])
        elif offset < len(lines):
            text = lines[offset]
        else:
            text = ""
        _rewrite_para_text(records, pt_index, text)


def _replace_content(body: bytes, fields: dict[str, str]) -> bytes:
    records = list(_iter_records(body))
    for start, end, col, row in _outer_cells(records):
        key = _CONTENT_FIELDS.get((col, row))
        if key in {"purpose", "region", "event", "traveler", "category"}:
            _rewrite_cell_lines(records, start, end, _field_lines(fields[key]))
        elif key == "schedule":
            pt_index = _first_para_text_index(records, start, end)
            if pt_index is not None:
                _rewrite_para_text(records, pt_index, _field_lines(fields[key])[0])
        elif key == "budget":
            lines = _field_lines(fields[key])
            pt_index = _first_para_text_index(records, start, end)
            if pt_index is not None:
                _rewrite_para_text(records, pt_index, lines[0])
            seen = False
            wrote_note = False
            for index in range(start, end):
                if records[index][1] != HWPTAG_PARA_TEXT or records[index][2] != 3:
                    continue
                if not seen:
                    seen = True
                    continue
                vis = _visible_text(records[index][4]).strip()
                if vis.startswith("*") or vis.startswith("※"):
                    note = "※실비 정산 예정" if (not wrote_note and "실비 정산" in fields[key]) else ""
                    _rewrite_para_text(records, index, note)
                    wrote_note = True
    _fill_schedule_table(records, list(fields.get("schedule_table") or ()))
    _fill_budget_table(records, list(fields.get("budget_table") or ()))
    return b"".join(_pack_record(tag, level, payload) for _h, tag, level, _e, payload in records)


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
