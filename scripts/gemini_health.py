#!/usr/bin/env python3
"""Gemini API 키가 살아 있고 검토에 쓰는 모델이 아직 제공되는지 점검한다(review-watchdog.yml 이 매일 실행).

모델 정보만 조회하므로 생성 쿼터를 쓰지 않는다. 키 값은 출력하지 않고 Secret 이름만 표시한다.
검토가 불가능한 상태(쓸 수 있는 키가 없음, 어떤 단계의 모델이 모두 사라짐)일 때만 종료 코드 1 로 끝나고,
일부 키·모델의 문제는 경고로만 남긴다. 접속 장애처럼 판단할 수 없는 경우도 경고다.
"""
from __future__ import annotations

import os
import sys
import time
import urllib.error
import urllib.request

from dataset_review import build_final_model_chain, build_model_chain, build_ungrounded_model_chain, collect_api_keys

API = "https://generativelanguage.googleapis.com/v1beta"


def probe(path: str, key: str, attempts: int = 3) -> int:
    """HTTP 상태 코드를 돌려준다. 접속하지 못하면 0."""
    code = 0
    for i in range(attempts):
        try:
            request = urllib.request.Request(f"{API}/{path}", headers={"x-goog-api-key": key})
            with urllib.request.urlopen(request, timeout=30) as resp:  # noqa: S310 - 고정 주소
                return resp.status
        except urllib.error.HTTPError as exc:
            code = exc.code
            if code < 500 and code != 429:
                return code
        except Exception:  # noqa: BLE001 - 접속 오류. 키가 섞일 수 있는 예외 내용은 출력하지 않는다
            code = 0
        if i < attempts - 1:
            time.sleep(5 * (i + 1))
    return code


def check(keys: list[tuple[str, str]], chains: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """(오류, 경고) 목록을 돌려준다."""
    if not keys:
        return ["등록된 Gemini API 키가 없습니다"], []
    errors: list[str] = []
    warnings: list[str] = []
    usable = []
    rejected = 0
    for name, key in keys:
        code = probe("models?pageSize=1", key)
        if code == 200:
            usable.append(key)
        elif code in (400, 401, 403):
            rejected += 1
            warnings.append(f"{name}: 키가 거부되었습니다(HTTP {code}). 재발급하거나 목록에서 제거하세요")
        else:
            warnings.append(f"{name}: 확인하지 못했습니다(HTTP {code or '접속 실패'})")
    if rejected == len(keys):
        errors.append("모든 Gemini API 키가 거부되어 검토를 실행할 수 없습니다")
    if not usable:
        return errors, warnings

    models = list(dict.fromkeys(m for chain in chains.values() for m in chain))
    # 모델은 키(프로젝트)마다 다르게 열릴 수 있으므로, 모든 키에서 404 일 때만 사라진 것으로 본다.
    gone = {m for m in models if all(probe(f"models/{m}", key) == 404 for key in usable)}
    for model in models:
        if model in gone:
            warnings.append(f"모델 {model}: 더 이상 제공되지 않습니다. 모델 목록에서 교체하세요")
    for stage, chain in chains.items():
        if chain and gone.issuperset(chain):
            errors.append(f"{stage} 단계의 모델이 모두 사라졌습니다: {', '.join(chain)}")
    return errors, warnings


def main() -> int:
    chains = {
        "웹검색 검토": build_model_chain(os.environ.get("GEMINI_DEFAULT_MODEL") or "gemini-flash-latest"),
        "최종 작성": build_final_model_chain(),
        "웹검색 없는 검토": build_ungrounded_model_chain(),
    }
    errors, warnings = check(collect_api_keys(), chains)
    for text in warnings:
        print(f"::warning::{text}")
    for text in errors:
        print(f"::error::{text}")
    print(f"점검 결과: 오류 {len(errors)}건, 경고 {len(warnings)}건")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
