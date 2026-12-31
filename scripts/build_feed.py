#!/usr/bin/env python3
"""새로 나온 검토 결과를 구독할 수 있는 Atom 피드(docs/data/feed.xml)를 만든다.

집계(docs/data/reviews.json)만 읽고 외부에 접속하지 않는다. 같은 집계에서는 항상 같은 내용이 나오므로 불필요한 커밋이 생기지 않는다.
재검토하면 검토 시각이 바뀌어 새 글로 나타나고, 판정이 달라졌으면 제목에 적는다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "docs" / "data"
SITE_URL = "https://aigovsensing.github.io/dataset-review/"
MAX_ENTRIES = 50
_CITE = r"(?:\[[^\]\n]*\]\(https?:[^)]*\)|\[(?:출처\s*)?\d+\])"
_CITES = rf"{_CITE}(?:[\s,;·]*{_CITE})*"  # docs/app.js 의 withoutCites 와 같은 규칙
NS = "http://www.w3.org/2005/Atom"
# XML 1.0 이 허용하지 않는 문자. 하나라도 섞이면 피드 전체를 읽을 수 없게 된다.
NOT_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def text(value: object) -> str:
    return NOT_XML.sub("", str(value or "")).strip()


def add(parent: ET.Element, tag: str, value: str = "", **attrs: str) -> ET.Element:
    node = ET.SubElement(parent, f"{{{NS}}}{tag}", attrs)
    node.text = value or None
    return node


def plain(value: object) -> str:
    """`[출처](주소)` 각주와 굵게 표시를 뺀 글."""
    return text(re.sub(rf"\s*\({_CITES}\)|\s*{_CITES}|\*\*", "", str(value or "")))


def summary(row: dict) -> str:
    previous = row.get("previous_verdict")
    lines = [f"종합 판정: {row['verdict']}" + (f" (재검토 전: {previous})" if previous else "")]
    for label, key in (("라이선스", "license"), ("수집 방식", "collection"), ("개인정보", "privacy")):
        value = plain(row.get(f"{key}_judgment")) or plain(row.get(f"{key}_check"))
        lines += [f"{label}: {value}"] if value else []
    lines += [f"소송 여부: {row['litigation']}"] if row.get("litigation") else []
    lines += ["주의: 자료를 조회하지 않고 작성된 결과입니다."] if row.get("evidence") == "없음" else []
    lines += [f"주의: 항목 판단이 종합 판정보다 엄격합니다({text(row['verdict_gap'])})"] if row.get("verdict_gap") else []
    lines += [f"주의: {text(row['concerns'])}"] if row.get("concerns") else []
    return "\n".join(lines)


def build(rows: list[dict], site: str = SITE_URL) -> bytes:
    done = [r for r in rows if r.get("verdict") and r.get("reviewed_at") and r.get("url")]
    done.sort(key=lambda r: (r["reviewed_at"], int(r["issue"])), reverse=True)
    ET.register_namespace("", NS)
    feed = ET.Element(f"{{{NS}}}feed")
    add(feed, "title", "똘똘이 비글 · 데이터셋 검토 결과")
    add(feed, "id", f"{site}data/feed.xml")
    add(feed, "link", rel="self", type="application/atom+xml", href=f"{site}data/feed.xml")
    add(feed, "link", rel="alternate", type="text/html", href=f"{site}#results")
    add(feed, "updated", done[0]["reviewed_at"] if done else "1970-01-01T00:00:00Z")
    add(add(feed, "author"), "name", "똘똘이 비글")
    for row in done[:MAX_ENTRIES]:
        entry = add(feed, "entry")
        name, previous = text(row.get("dataset")) or f"#{row['issue']}", row.get("previous_verdict")
        if row.get("verdict_since", row["reviewed_at"]) != row["reviewed_at"]:
            previous = ""  # 예전에 바뀐 판정이 재검토에서 그대로 유지됐다. 다시 바뀐 것처럼 알리지 않는다
        add(entry, "title", f"{name}: {previous} → {row['verdict']}" if previous else f"{name}: {row['verdict']}")
        add(entry, "id", f"{row['url']}#{row['reviewed_at']}")
        add(entry, "link", rel="alternate", type="text/html", href=text(row["url"]))
        add(entry, "updated", row["reviewed_at"])
        add(entry, "category", term=row["verdict"])
        add(entry, "content", summary(row), type="text")
    ET.indent(feed)
    return ET.tostring(feed, encoding="utf-8", xml_declaration=True) + b"\n"


def main() -> int:
    try:
        rows = json.loads((DATA / "reviews.json").read_text(encoding="utf-8"))["rows"]
        content = build(rows, os.environ.get("SITE_URL") or SITE_URL)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"::warning::구독용 피드를 만들지 못했습니다({type(exc).__name__}). 이전 피드를 그대로 둡니다.", file=sys.stderr)
        return 1
    (DATA / "feed.xml").write_bytes(content)
    print(f"피드 저장: {content.count(b'<entry>')}건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
