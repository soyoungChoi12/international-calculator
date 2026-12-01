"""한글 HWP 표를 셀 단위로 읽는지 검증."""

from __future__ import annotations

from pathlib import Path

from services.hangul_reader import extract_document
from services.plan_parser import parse_plan_bytes, schedule_preview_rows, budget_preview_rows

AROUNDX_HWP = Path(r"C:\Users\ccei\Desktop\참고\해외여비계산기\예시\1") / (
    "1. 공무국외출장 심사신청서(AroundX 5인)_260915 (3).hwp"
)


def test_hwp_extracts_schedule_and_budget_tables_if_present():
    if not AROUNDX_HWP.exists():
        return
    extracted = extract_document(AROUNDX_HWP.read_bytes(), AROUNDX_HWP.name)
    assert extracted.source == "hwp"
    blobs = [" ".join(cell for row in table.rows for cell in row) for table in extracted.tables]
    assert any("일정" in blob and "세부일정" in blob for blob in blobs)
    assert any("항공운임" in blob and "숙박" in blob for blob in blobs)
    assert "김기현" in extracted.text


def test_hwp_plan_keeps_five_travelers_and_preview_tables_if_present():
    if not AROUNDX_HWP.exists():
        return
    plan = parse_plan_bytes(AROUNDX_HWP.read_bytes(), filename=AROUNDX_HWP.name)
    assert [item.name for item in plan.travelers] == ["김기현", "이한주", "이지연", "최소영", "구가은"]
    schedule = schedule_preview_rows(plan)
    assert schedule
    assert any("10.25" in " ".join(row.values()) for row in schedule)
    budget = budget_preview_rows(plan)
    assert budget
    assert any("항공" in " ".join(row.values()) for row in budget)
