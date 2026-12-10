"""2026-12-10: lines for a short's description that lead its viewers to the channel's latest longform.

Owner: shorts viewers should flow to the longform on their own. The longform's upload receipts
(longform_system/state/uploads/longform-<day>.json: url, title, format, topic) are plain JSON committed to the
repository, so the shorts side only reads them; it imports nothing from longform_system and never raises: a short
must go out whether or not a longform exists.

Which longform: one from the last few days. The "same event, two readings" video whose event is the short's own comes
first, then any such video, then the day's briefing.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

RECEIPTS = Path(__file__).resolve().parents[2] / "longform_system" / "state" / "uploads"
WINDOW_DAYS = 3
_DAY = re.compile(r"longform-(\d{4}-\d{2}-\d{2})$")
_STOP = {"대통령", "정부", "국회", "오늘", "관련", "대한", "위해", "정치", "속보", "종합", "단독", "기자"}


def _words(text: str) -> set[str]:
    """Content words by their first three letters (a particle must not hide a shared word); same rule as the longform's."""
    words = set(re.findall(r"[가-힣A-Za-z]{2,}", str(text or ""))) - _STOP
    return {word[:3] if len(word) > 3 else word for word in words}


def recent_longforms(receipts: Path, today: date, days: int = WINDOW_DAYS) -> list[dict]:
    """Uploaded longforms of the last `days` days, newest first: [{'url', 'format', 'topic', 'day'}]."""
    found = []
    try:
        files = sorted(Path(receipts).glob("longform-*.json"), reverse=True)
    except OSError:
        return found
    for path in files:
        match = _DAY.search(path.stem)
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            day = date.fromisoformat(match[1]) if match else None
        except (OSError, ValueError):
            continue
        if not isinstance(row, dict) or not day or row.get("status") != "uploaded" or not row.get("url"):
            continue
        if 0 <= (today - day).days <= days:
            found.append(dict(url=row["url"], format=row.get("format") or "brief", topic=row.get("topic") or "", day=day))
    return found


def link_lines(headline: str, today: date | None = None, receipts: Path | None = None) -> list[str]:
    """Description lines (label, url) for the short about `headline`; empty when there is no recent longform."""
    try:
        today = today or datetime.now().astimezone().date()
        videos = recent_longforms(receipts or RECEIPTS, today)
        mine = _words(headline)
        readings = [v for v in videos if v["format"] == "viewpoints"]
        same_event = [v for v in readings if len(mine & _words(v["topic"])) >= 2]
        if same_event:
            return ["▶ 이 사건을 진보·보수 매체의 시각으로 나눠 본 5분 영상", same_event[0]["url"]]
        if readings:
            return ["▶ 같은 사건, 진보·보수 매체는 어떻게 다르게 볼까? 비교 영상", readings[0]["url"]]
        if videos:
            return ["▶ 오늘의 정치 5분 영상", videos[0]["url"]]
    except Exception:  # noqa: BLE001 - a missing or odd receipt must never stop a short
        pass
    return []
