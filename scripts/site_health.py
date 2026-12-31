#!/usr/bin/env python3
"""배포된 홈페이지가 열리고 집계 데이터가 최신인지 점검한다(review-watchdog.yml 이 매일 실행).

문제가 있으면 종료 코드 1 로 끝난다. SITE_URL 로 점검할 주소를 바꿀 수 있다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

SITE_URL = "https://aigovsensing.github.io/dataset-review/"
MAX_AGE = timedelta(hours=36)  # 집계는 매일 돈다. 예약 실행이 몇 시간 늦어지는 것은 정상이다.
ASSETS = ("", "app.js", "i18n.js", "i18n-en.js", "config.js", "style.css")
DATA = ("data/reviews.json", "data/papers.json")
CHECKS = ("data/licenses.json", "data/sources.json")  # 참고 정보라 문제가 있어도 경고만 한다


def fetch(url: str, attempts: int = 3) -> bytes:
    for i in range(attempts):
        try:
            with urllib.request.urlopen(f"{url}?health={int(time.time())}", timeout=30) as resp:  # noqa: S310
                return resp.read()
        except Exception:  # noqa: BLE001 - 일시 오류는 다시 시도하고 마지막 오류만 올린다
            if i == attempts - 1:
                raise
            time.sleep(5 * (i + 1))
    raise AssertionError("unreachable")


def data_problem(raw: bytes, now: datetime) -> str:
    """집계 JSON 의 문제를 설명한다(정상이면 빈 문자열)."""
    try:
        data = json.loads(raw)
        rows, exported = data["rows"], datetime.fromisoformat(data["exported_at"].replace("Z", "+00:00"))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return f"형식이 올바르지 않습니다({type(exc).__name__})"
    if not rows:
        return "검토 결과가 0건입니다"
    if now - exported > MAX_AGE:
        return f"마지막 집계가 {exported:%Y-%m-%d %H:%M} UTC 로 {MAX_AGE.total_seconds() / 3600:.0f}시간을 넘었습니다"
    return ""


def check_warning(raw: bytes, now: datetime) -> str:
    try:
        data = json.loads(raw)
        checked = datetime.fromisoformat(data["checked_at"].replace("Z", "+00:00"))
        failed = int(data.get("failed") or 0)
    except (ValueError, KeyError, TypeError, AttributeError):
        return "형식이 올바르지 않습니다"
    if now - checked > MAX_AGE:
        return f"마지막 확인이 {checked:%Y-%m-%d %H:%M} UTC 입니다"
    return f"최근 확인에서 {failed}건을 조회하지 못해 이전 결과를 보여 주고 있습니다" if failed else ""


def feed_warning(raw: bytes) -> str:
    try:
        entries = [e for e in ET.fromstring(raw) if e.tag.endswith("}entry")]
    except ET.ParseError:
        return "피드 형식이 올바르지 않습니다"
    return "" if entries else "피드에 검토 결과가 없습니다"


def render_problem(site: str, attempts: int = 3) -> str:
    """실제 브라우저로 열어 결과 표가 그려지는지 본다. 파일이 모두 열려도 스크립트 오류가 있으면 빈 화면이 되기 때문이다."""
    chrome = next(filter(None, map(shutil.which, ("google-chrome", "google-chrome-stable", "chromium"))), None)
    if not chrome:
        print("::warning::브라우저가 없어 화면 점검을 건너뜁니다")
        return ""
    for i in range(attempts):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            try:
                dom = subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu", f"--user-data-dir={profile}", "--virtual-time-budget=20000",
                                      "--dump-dom", f"{site}#dashboard/table"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90).stdout
            except subprocess.TimeoutExpired:
                dom = ""
        if 'class="ds-row' in dom:
            return ""
        time.sleep(5 * (i + 1) if i < attempts - 1 else 0)
    return "브라우저에서 결과 표가 그려지지 않습니다(스크립트 오류나 데이터 문제일 수 있습니다)"


def main() -> int:
    site = os.environ.get("SITE_URL") or SITE_URL
    problems: list[str] = []
    for path in (*ASSETS, *DATA):
        try:
            raw = fetch(site + path)
        except Exception as exc:  # noqa: BLE001 - 나머지 항목도 모두 점검한다
            problems.append(f"{path or 'index.html'}: 열 수 없습니다({type(exc).__name__} {getattr(exc, 'code', '')})")
            continue
        problem = data_problem(raw, datetime.now(timezone.utc)) if path in DATA else ("" if raw.strip() else "내용이 비어 있습니다")
        if problem:
            problems.append(f"{path or 'index.html'}: {problem}")
    for path in CHECKS:
        try:
            warning = check_warning(fetch(site + path), datetime.now(timezone.utc))
        except Exception as exc:  # noqa: BLE001
            warning = f"열 수 없습니다({type(exc).__name__})"
        if warning:
            print(f"::warning::{path}: {warning}")
    try:
        warning = feed_warning(fetch(site + "data/feed.xml"))
    except Exception as exc:  # noqa: BLE001
        warning = f"열 수 없습니다({type(exc).__name__})"
    if warning:
        print(f"::warning::data/feed.xml: {warning}")
    if not problems and (problem := render_problem(site)):  # 파일부터 문제면 화면은 볼 필요가 없다
        problems.append(f"화면: {problem}")
    for problem in problems:
        print(f"::error::{problem}")
    print("점검 결과: " + (f"문제 {len(problems)}건" if problems else "정상"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
