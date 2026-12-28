#!/usr/bin/env python3
"""
국토교통부 아파트 매매 실거래가 상세 자료 + 전월세 실거래가(전세) 수집 → real-estate-mvp용 JSON

- API 1: 국토교통부_아파트 매매 실거래가 상세 자료
  https://www.data.go.kr/data/15126468/openapi.do  (개발계정 자동승인, 일 10,000건 무료)
  GET https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev
      ?serviceKey=...&LAWD_CD=11710&DEAL_YMD=202612&pageNo=1&numOfRows=100
- API 2: 국토교통부_아파트 전월세 실거래가 자료 (같은 MOLIT_API_KEY 사용)
  GET https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent
      ?serviceKey=...&LAWD_CD=11710&DEAL_YMD=202612&pageNo=1&numOfRows=100
  → monthlyRent가 0/빈 값인 순수 전세만 골라 매매 거래·평형에 매칭하고 전세가율을 계산한다.

사용 예:
  export MOLIT_API_KEY="발급받은_서비스키"
  python3 fetch_molit.py                       # 수도권 전체 83개 지역(서울 25 + 경기 47 + 인천 11) × 최근 60개월
                                               # → data.json(전체, maru-calc 호환) + data/index.json + data/regions/{code}.json
  python3 fetch_molit.py --months 3 --num-rows 1000 --workers 6
                                               # 최근 3개월 전체 수도권(병렬 수집, 1~2분)
  python3 fetch_molit.py --months 3 --regions 11710,41117 --no-split --out part.json
                                               # 특정 지역만 수집 (41130은 성남 3개 구로 펼쳐 받음)
  python3 fetch_molit.py --self-test           # API 키 없이 파서·코멘트·분리 저장 자체 점검

index.html은 http(s) 환경에서 `data/index.json`을 먼저 읽고, 선택한 지역의
`data/regions/{code}.json`만 불러옵니다. `data.json`은 maru-calc 앱 호환용 전체 파일입니다.
(로컬에서 index.html을 열 때는 `python3 -m http.server 8000`으로 서빙하세요.)

의존성: 파이썬 표준 라이브러리만 사용 (urllib, xml.etree.ElementTree, json ...)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

API_URL = (
    "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
)
RENT_API_URL = (
    "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent"
)
# 전세-매매 전용면적 매칭 허용 오차(㎡). 전월세 API의 excluUseAr는 정수로 반올림되는 경우가 있어
# 매매 상세 자료(소수 둘째 자리까지)와 정확히 일치하지 않는다.
AREA_MATCH_TOL = 2.0
KST = timezone(timedelta(hours=9))

# 대상 지역
# - code: 화면·데이터에서 쓰는 지역(그룹) 코드. 성남시는 수정구·중원구·분당구를 하나로 묶는다.
# - lawdCodes: 실제 API 조회에 쓰는 법정동 코드 앞 5자리. 단지 ID는 원래 시군구 코드 prefix를 유지한다.
# - districts: 시군구 코드 → 화면 표시용 구 이름 (예: 성남시 분당구)
# 대상 지역 (수도권 전체: 서울 25개 구 + 경기 47개 시·군·구 + 인천 11개 구·군)
# - code: 화면·데이터에서 쓰는 지역 코드 = 법정동 코드 앞 5자리(LAWD_CD).
#   * 2026-02-01 화성특례시 구 설치: 41590(화성시) → 41591 만세구·41593 효행구·41595 병점구·41597 동탄구
#     (구 코드 41590은 API 0건이라 쓰지 않는다.)
#   * 2024-01-01 부천시 구 설치: 41190 → 41192 원미구·41194 소사구·41196 오정구
#   * 2026-07-01 인천 개편: 중구(28110)·동구(28140)·서구(28260) 폐지 →
#     28125 제물포구·28155 영종구·28275 서해구·28290 검단구 (옛 코드는 API 0건)
#   * 성남시(41130)는 41131 수정구·41133 중원구·41135 분당구로 나눠 넣는다.
#     (기존 딥링크/즐겨찾기의 41130은 fetch_molit.py와 index.html에서 세 구로 펼쳐 받는다.)
# - lawdCodes: 실제 API 조회에 쓰는 법정동 코드 앞 5자리. code와 같은 값 하나.
# - districts: 시군구 코드 → 화면 표시용 구 이름 (단일 코드 지역은 {}).
REGIONS = [
    # ---------- 서울 25개 구 ----------
    {"code": "11710", "name": "송파구", "short": "송파", "city": "서울", "lawdCodes": ["11710"], "districts": {}},
    {"code": "11740", "name": "강동구", "short": "강동", "city": "서울", "lawdCodes": ["11740"], "districts": {}},
    {"code": "11680", "name": "강남구", "short": "강남", "city": "서울", "lawdCodes": ["11680"], "districts": {}},
    {"code": "11650", "name": "서초구", "short": "서초", "city": "서울", "lawdCodes": ["11650"], "districts": {}},
    {"code": "11200", "name": "성동구", "short": "성동", "city": "서울", "lawdCodes": ["11200"], "districts": {}},
    {"code": "11215", "name": "광진구", "short": "광진", "city": "서울", "lawdCodes": ["11215"], "districts": {}},
    {"code": "11110", "name": "종로구", "short": "종로", "city": "서울", "lawdCodes": ["11110"], "districts": {}},
    {"code": "11140", "name": "중구", "short": "중구", "city": "서울", "lawdCodes": ["11140"], "districts": {}},
    {"code": "11170", "name": "용산구", "short": "용산", "city": "서울", "lawdCodes": ["11170"], "districts": {}},
    {"code": "11230", "name": "동대문구", "short": "동대문", "city": "서울", "lawdCodes": ["11230"], "districts": {}},
    {"code": "11260", "name": "중랑구", "short": "중랑", "city": "서울", "lawdCodes": ["11260"], "districts": {}},
    {"code": "11290", "name": "성북구", "short": "성북", "city": "서울", "lawdCodes": ["11290"], "districts": {}},
    {"code": "11305", "name": "강북구", "short": "강북", "city": "서울", "lawdCodes": ["11305"], "districts": {}},
    {"code": "11320", "name": "도봉구", "short": "도봉", "city": "서울", "lawdCodes": ["11320"], "districts": {}},
    {"code": "11350", "name": "노원구", "short": "노원", "city": "서울", "lawdCodes": ["11350"], "districts": {}},
    {"code": "11380", "name": "은평구", "short": "은평", "city": "서울", "lawdCodes": ["11380"], "districts": {}},
    {"code": "11410", "name": "서대문구", "short": "서대문", "city": "서울", "lawdCodes": ["11410"], "districts": {}},
    {"code": "11440", "name": "마포구", "short": "마포", "city": "서울", "lawdCodes": ["11440"], "districts": {}},
    {"code": "11470", "name": "양천구", "short": "양천", "city": "서울", "lawdCodes": ["11470"], "districts": {}},
    {"code": "11500", "name": "강서구", "short": "강서", "city": "서울", "lawdCodes": ["11500"], "districts": {}},
    {"code": "11530", "name": "구로구", "short": "구로", "city": "서울", "lawdCodes": ["11530"], "districts": {}},
    {"code": "11545", "name": "금천구", "short": "금천", "city": "서울", "lawdCodes": ["11545"], "districts": {}},
    {"code": "11560", "name": "영등포구", "short": "영등포", "city": "서울", "lawdCodes": ["11560"], "districts": {}},
    {"code": "11590", "name": "동작구", "short": "동작", "city": "서울", "lawdCodes": ["11590"], "districts": {}},
    {"code": "11620", "name": "관악구", "short": "관악", "city": "서울", "lawdCodes": ["11620"], "districts": {}},
    # ---------- 경기 47개 시·군·구 ----------
    {"code": "41111", "name": "수원 장안구", "short": "장안", "city": "경기", "lawdCodes": ["41111"], "districts": {}},
    {"code": "41113", "name": "수원 권선구", "short": "권선", "city": "경기", "lawdCodes": ["41113"], "districts": {}},
    {"code": "41115", "name": "수원 팔달구", "short": "팔달", "city": "경기", "lawdCodes": ["41115"], "districts": {}},
    {"code": "41117", "name": "수원 영통구", "short": "영통", "city": "경기", "lawdCodes": ["41117"], "districts": {}},
    {"code": "41131", "name": "성남 수정구", "short": "수정", "city": "경기", "lawdCodes": ["41131"], "districts": {}},
    {"code": "41133", "name": "성남 중원구", "short": "중원", "city": "경기", "lawdCodes": ["41133"], "districts": {}},
    {"code": "41135", "name": "성남 분당구", "short": "분당", "city": "경기", "lawdCodes": ["41135"], "districts": {}},
    {"code": "41150", "name": "의정부시", "short": "의정부", "city": "경기", "lawdCodes": ["41150"], "districts": {}},
    {"code": "41171", "name": "안양 만안구", "short": "만안", "city": "경기", "lawdCodes": ["41171"], "districts": {}},
    {"code": "41173", "name": "안양 동안구", "short": "동안", "city": "경기", "lawdCodes": ["41173"], "districts": {}},
    {"code": "41192", "name": "부천 원미구", "short": "원미", "city": "경기", "lawdCodes": ["41192"], "districts": {}},
    {"code": "41194", "name": "부천 소사구", "short": "소사", "city": "경기", "lawdCodes": ["41194"], "districts": {}},
    {"code": "41196", "name": "부천 오정구", "short": "오정", "city": "경기", "lawdCodes": ["41196"], "districts": {}},
    {"code": "41210", "name": "광명시", "short": "광명", "city": "경기", "lawdCodes": ["41210"], "districts": {}},
    {"code": "41220", "name": "평택시", "short": "평택", "city": "경기", "lawdCodes": ["41220"], "districts": {}},
    {"code": "41250", "name": "동두천시", "short": "동두천", "city": "경기", "lawdCodes": ["41250"], "districts": {}},
    {"code": "41271", "name": "안산 상록구", "short": "상록", "city": "경기", "lawdCodes": ["41271"], "districts": {}},
    {"code": "41273", "name": "안산 단원구", "short": "단원", "city": "경기", "lawdCodes": ["41273"], "districts": {}},
    {"code": "41281", "name": "고양 덕양구", "short": "덕양", "city": "경기", "lawdCodes": ["41281"], "districts": {}},
    {"code": "41285", "name": "고양 일산동구", "short": "일산동", "city": "경기", "lawdCodes": ["41285"], "districts": {}},
    {"code": "41287", "name": "고양 일산서구", "short": "일산서", "city": "경기", "lawdCodes": ["41287"], "districts": {}},
    {"code": "41290", "name": "과천시", "short": "과천", "city": "경기", "lawdCodes": ["41290"], "districts": {}},
    {"code": "41310", "name": "구리시", "short": "구리", "city": "경기", "lawdCodes": ["41310"], "districts": {}},
    {"code": "41360", "name": "남양주시", "short": "남양주", "city": "경기", "lawdCodes": ["41360"], "districts": {}},
    {"code": "41370", "name": "오산시", "short": "오산", "city": "경기", "lawdCodes": ["41370"], "districts": {}},
    {"code": "41390", "name": "시흥시", "short": "시흥", "city": "경기", "lawdCodes": ["41390"], "districts": {}},
    {"code": "41410", "name": "군포시", "short": "군포", "city": "경기", "lawdCodes": ["41410"], "districts": {}},
    {"code": "41430", "name": "의왕시", "short": "의왕", "city": "경기", "lawdCodes": ["41430"], "districts": {}},
    {"code": "41450", "name": "하남시", "short": "하남", "city": "경기", "lawdCodes": ["41450"], "districts": {}},
    {"code": "41461", "name": "용인 처인구", "short": "처인", "city": "경기", "lawdCodes": ["41461"], "districts": {}},
    {"code": "41463", "name": "용인 기흥구", "short": "기흥", "city": "경기", "lawdCodes": ["41463"], "districts": {}},
    {"code": "41465", "name": "용인 수지구", "short": "수지", "city": "경기", "lawdCodes": ["41465"], "districts": {}},
    {"code": "41480", "name": "파주시", "short": "파주", "city": "경기", "lawdCodes": ["41480"], "districts": {}},
    {"code": "41500", "name": "이천시", "short": "이천", "city": "경기", "lawdCodes": ["41500"], "districts": {}},
    {"code": "41550", "name": "안성시", "short": "안성", "city": "경기", "lawdCodes": ["41550"], "districts": {}},
    {"code": "41570", "name": "김포시", "short": "김포", "city": "경기", "lawdCodes": ["41570"], "districts": {}},
    {"code": "41591", "name": "화성 만세구", "short": "만세", "city": "경기", "lawdCodes": ["41591"], "districts": {}},
    {"code": "41593", "name": "화성 효행구", "short": "효행", "city": "경기", "lawdCodes": ["41593"], "districts": {}},
    {"code": "41595", "name": "화성 병점구", "short": "병점", "city": "경기", "lawdCodes": ["41595"], "districts": {}},
    {"code": "41597", "name": "화성 동탄구", "short": "동탄", "city": "경기", "lawdCodes": ["41597"], "districts": {}},
    {"code": "41610", "name": "광주시", "short": "광주", "city": "경기", "lawdCodes": ["41610"], "districts": {}},
    {"code": "41630", "name": "양주시", "short": "양주", "city": "경기", "lawdCodes": ["41630"], "districts": {}},
    {"code": "41650", "name": "포천시", "short": "포천", "city": "경기", "lawdCodes": ["41650"], "districts": {}},
    {"code": "41670", "name": "여주시", "short": "여주", "city": "경기", "lawdCodes": ["41670"], "districts": {}},
    {"code": "41800", "name": "연천군", "short": "연천", "city": "경기", "lawdCodes": ["41800"], "districts": {}},
    {"code": "41820", "name": "가평군", "short": "가평", "city": "경기", "lawdCodes": ["41820"], "districts": {}},
    {"code": "41830", "name": "양평군", "short": "양평", "city": "경기", "lawdCodes": ["41830"], "districts": {}},
    # ---------- 인천 11개 구·군 (2026-07-01 개편 코드) ----------
    {"code": "28125", "name": "제물포구", "short": "제물포", "city": "인천", "lawdCodes": ["28125"], "districts": {}},
    {"code": "28155", "name": "영종구", "short": "영종", "city": "인천", "lawdCodes": ["28155"], "districts": {}},
    {"code": "28177", "name": "미추홀구", "short": "미추홀", "city": "인천", "lawdCodes": ["28177"], "districts": {}},
    {"code": "28185", "name": "연수구", "short": "연수", "city": "인천", "lawdCodes": ["28185"], "districts": {}},
    {"code": "28200", "name": "남동구", "short": "남동", "city": "인천", "lawdCodes": ["28200"], "districts": {}},
    {"code": "28237", "name": "부평구", "short": "부평", "city": "인천", "lawdCodes": ["28237"], "districts": {}},
    {"code": "28245", "name": "계양구", "short": "계양", "city": "인천", "lawdCodes": ["28245"], "districts": {}},
    {"code": "28275", "name": "서해구", "short": "서해", "city": "인천", "lawdCodes": ["28275"], "districts": {}},
    {"code": "28290", "name": "검단구", "short": "검단", "city": "인천", "lawdCodes": ["28290"], "districts": {}},
    {"code": "28710", "name": "강화군", "short": "강화", "city": "인천", "lawdCodes": ["28710"], "districts": {}},
    {"code": "28720", "name": "옹진군", "short": "옹진", "city": "인천", "lawdCodes": ["28720"], "districts": {}},
]

# 옛 지역 코드 별칭 → 새 지역 코드 목록 (기존 딥링크·즐겨찾기 호환)
# 41130 성남시(수정·중원·분당 묶음)는 2026-12-28 분리됨.
LEGACY_REGION_ALIASES = {
    "41130": ["41131", "41133", "41135"],
}

def region_lawd_codes(region: dict) -> list[str]:
    return region.get("lawdCodes") or [region["code"]]


def public_region(region: dict) -> dict:
    """meta.regions에 저장할 공개 필드."""
    return {
        "code": region["code"],
        "name": region["name"],
        "short": region["short"],
        "city": region["city"],
        "lawdCodes": region_lawd_codes(region),
        "districts": region.get("districts") or {},
    }

RECENT_WINDOW_DAYS = 45   # "오늘의 실거래" 목록 기준: 기준일로부터 최근 N일 계약분
HISTORY_YEARS = 5
USER_AGENT = "real-estate-mvp/1.0 (MOLIT RTMS collector)"


class ApiError(RuntimeError):
    """공공데이터포털 API 호출/파싱 오류."""


# --------------------------------------------------------------------------- #
# 수집
# --------------------------------------------------------------------------- #
def month_list(months: int, as_of: date) -> list[str]:
    """as_of가 속한 월부터 거꾸로 `months`개월의 YYYYMM 목록 (오래된 순)."""
    out = []
    y, m = as_of.year, as_of.month
    for _ in range(months):
        out.append(f"{y:04d}{m:02d}")
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    return sorted(out)


def _build_url(base_url: str, service_key: str, lawd_cd: str, deal_ymd: str,
               page_no: int, num_rows: int) -> str:
    # data.go.kr 서비스키는 이미 URL 인코딩된 형태(Encoding Key)로 복사되는 경우가 많음.
    if "%" in service_key:
        key_qs = service_key  # 이미 인코딩됨 → 그대로 사용
    else:
        key_qs = urllib.parse.quote(service_key, safe="")
    qs = (
        f"serviceKey={key_qs}&LAWD_CD={lawd_cd}&DEAL_YMD={deal_ymd}"
        f"&pageNo={page_no}&numOfRows={num_rows}"
    )
    return f"{base_url}?{qs}"


def http_get(url: str, timeout: int = 30, retries: int = 3) -> bytes:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:  # 4xx는 재시도해도 소용없음
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            last_err = ApiError(f"HTTP {e.code} {e.reason} {body}")
            if 400 <= e.code < 500 and e.code not in (408, 429):
                break
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = e
        if attempt < retries - 1:
            time.sleep(1.5 * (attempt + 1))
    raise ApiError(f"요청 실패: {last_err}")


def parse_response(xml_bytes: bytes):
    """응답 XML → (result_code, result_msg, items(list[dict]), total_count)."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        snippet = xml_bytes[:200].decode("utf-8", "replace")
        raise ApiError(f"XML 파싱 실패 ({e}): {snippet!r}") from e

    code = (root.findtext("header/resultCode") or "").strip()
    msg = (root.findtext("header/resultMsg") or "").strip()
    body = root.find("body")
    items_el = body.find("items") if body is not None else None
    total_txt = (body.findtext("totalCount") or "0").strip() if body is not None else "0"
    try:
        total = int(total_txt)
    except ValueError:
        total = 0

    items: list[dict] = []
    if items_el is not None:
        for it in items_el.findall("item"):
            raw = {}
            for child in it:
                raw[child.tag] = (child.text or "").strip()
            items.append(raw)
    return code, msg, items, total


def _to_int(value: str, default: int = 0) -> int:
    try:
        return int(str(value).replace(",", "").strip())
    except (ValueError, AttributeError):
        return default


def _to_float(value: str, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "").strip())
    except (ValueError, AttributeError):
        return default


def normalize_item(raw: dict) -> dict | None:
    """API item(dict) → 내부 거래 dict. 해제(cdealType=='O') 거래는 None."""
    if (raw.get("cdealType") or "").strip().upper() == "O":
        return None
    y = _to_int(raw.get("dealYear"))
    m = _to_int(raw.get("dealMonth"))
    d = _to_int(raw.get("dealDay"))
    price = _to_int(raw.get("dealAmount"), default=0)
    area = _to_float(raw.get("excluUseAr"), default=0.0)
    if not (y and m and d) or price <= 0 or area <= 0:
        return None
    return {
        "date": f"{y:04d}-{m:02d}-{d:02d}",
        "price": price,                    # 만원
        "area": round(area, 2),            # 전용면적 ㎡
        "floor": _to_int(raw.get("floor")),
        "dong": (raw.get("aptDong") or "").strip(),
        "dealingGbn": (raw.get("dealingGbn") or "").strip(),
    }


def normalize_rent_item(raw: dict) -> dict | None:
    """전월세 API item(dict) → 내부 전세 거래 dict. 순수 전세(monthlyRent 0/빈 값)만 반환, 월세·반전세는 None."""
    y = _to_int(raw.get("dealYear"))
    m = _to_int(raw.get("dealMonth"))
    d = _to_int(raw.get("dealDay"))
    deposit = _to_int(raw.get("deposit"), default=0)
    monthly = _to_int(raw.get("monthlyRent"), default=0)
    area = _to_float(raw.get("excluUseAr"), default=0.0)
    if not (y and m and d) or deposit <= 0 or area <= 0:
        return None
    if monthly > 0:
        return None  # 반전세·월세 제외
    return {
        "date": f"{y:04d}-{m:02d}-{d:02d}",
        "deposit": deposit,               # 보증금(전세금) 만원
        "area": round(area, 2),           # 전용면적 ㎡
        "floor": _to_int(raw.get("floor")),
    }


def _is_retryable_error(msg: str) -> bool:
    """API 일시 오류(요청 한도 초과·서버 오류·연결 끊김)면 재시도."""
    m = msg.lower()
    return ("resultcode=22" in m or "resultcode=20" in m or "limited" in m
            or "http 429" in m or "http 500" in m or "http 502" in m or "http 503" in m
            or "http 504" in m or "timed out" in m or "remote end closed" in m
            or "connection reset" in m or "요청 실패" in m)


def fetch_month(base_url: str, service_key: str, lawd_cd: str, deal_ymd: str,
                num_rows: int = 100, max_pages: int = 30, retries: int = 3):
    """한 지역·한 계약월의 모든 페이지를 수집 → (원본 item(dict) 리스트, 요청 페이지 수).
    요청 한도 초과/일시 오류는 지수 백오프로 재시도한다."""
    all_items: list[dict] = []
    page = 1
    total = None
    while True:
        url = _build_url(base_url, service_key, lawd_cd, deal_ymd, page, num_rows)
        attempt = 0
        while True:
            try:
                xml_bytes = http_get(url)
                code, msg, items, total_cnt = parse_response(xml_bytes)
                if code not in ("00", "000"):
                    raise ApiError(f"{lawd_cd}/{deal_ymd} API 오류 resultCode={code} {msg}")
                break
            except ApiError as e:
                if attempt >= retries - 1 or not _is_retryable_error(str(e)):
                    raise
                attempt += 1
                time.sleep(1.5 * (2 ** (attempt - 1)))
        total = total_cnt if total is None else total
        all_items.extend(items)
        if not items or len(all_items) >= total or page >= max_pages:
            break
        page += 1
    return all_items, page


def _run_fetch_tasks(tasks: list[tuple], base_url: str, service_key: str,
                     num_rows: int, max_pages: int, delay: float, workers: int,
                     verbose: bool = False, label: str = "") -> dict:
    """(key, lawd_cd, ymd) 작업 목록을 ThreadPoolExecutor로 병렬 수집.
    반환: {key: (items, pages) | Exception}. 결과는 tasks 순서와 무관하게 채워진다."""
    results: dict = {}
    total = len(tasks)

    def run(task):
        _, lawd_cd, ymd = task
        if delay:
            time.sleep(delay)
        return fetch_month(base_url, service_key, lawd_cd, ymd, num_rows, max_pages)

    if workers <= 1:
        for t in tasks:
            try:
                results[t[0]] = run(t)
            except Exception as e:  # noqa: BLE001 - 작업별 오류를 모아 계속 진행
                results[t[0]] = e
        return results

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(run, t): t for t in tasks}
        for fut in as_completed(fut_map):
            t = fut_map[fut]
            try:
                results[t[0]] = fut.result()
            except Exception as e:  # noqa: BLE001
                results[t[0]] = e
            done += 1
            if verbose and (done % 25 == 0 or done == total):
                print(f"  · {label} 진행 {done}/{total}", flush=True)
    return results

# --------------------------------------------------------------------------- #
# 전세(전월세 실거래) 수집·매칭
# --------------------------------------------------------------------------- #
def collect_rent(apartments: dict[str, dict], regions: list[dict], months: list[str],
                 base_url: str, service_key: str, num_rows: int, max_pages: int,
                 delay: float, verbose: bool = False, workers: int = 6):
    """매매 실거래로 모은 단지(apartments)에 전월세 API의 순수 전세 거래를 매칭해 모은다.
    (지역·법정동코드·월) 단위 요청을 병렬로 받은 뒤, 지역 순서대로 매칭한다."""
    by_seq: dict[str, str] = {}
    by_name: dict[tuple, str] = {}
    for aid, apt in apartments.items():
        if apt.get("aptSeq"):
            by_seq[apt["aptSeq"]] = aid
        by_name[(apt.get("lawdCode", ""), apt.get("dong", ""), apt.get("name", ""))] = aid

    stats = {"requests": 0, "total": 0, "jeonse": 0, "monthlyExcluded": 0,
             "invalidSkipped": 0, "duplicates": 0, "unmatched": 0, "warnings": []}
    seen: set[tuple] = set()
    per_apt: dict[str, list[dict]] = {}

    tasks = []
    for region in regions:
        for lawd_cd in region_lawd_codes(region):
            for ymd in months:
                tasks.append(((region["code"], lawd_cd, ymd), lawd_cd, ymd))
    results = _run_fetch_tasks(tasks, base_url, service_key, num_rows, max_pages,
                               delay, workers, verbose, "전세")

    for region in regions:
        code = region["code"]
        region_jeonse = 0
        for lawd_cd in region_lawd_codes(region):
            for ymd in months:
                res = results.get((code, lawd_cd, ymd))
                if res is None:
                    continue
                if isinstance(res, Exception):
                    stats["warnings"].append(f"rent {lawd_cd}/{ymd}: {res}")
                    print(f"  ! rent {lawd_cd}/{ymd} 실패: {res}", file=sys.stderr)
                    continue
                raw_items, pages = res
                stats["requests"] += pages
                if verbose:
                    print(f"  · rent {lawd_cd}/{ymd}: {len(raw_items)}건")
                for raw in raw_items:
                    stats["total"] += 1
                    monthly = _to_int(raw.get("monthlyRent"), default=0)
                    rent = normalize_rent_item(raw)
                    if rent is None:
                        if monthly > 0:
                            stats["monthlyExcluded"] += 1
                        else:
                            stats["invalidSkipped"] += 1
                        continue
                    apt_seq = (raw.get("aptSeq") or "").strip()
                    name = (raw.get("aptNm") or "").strip()
                    dong = (raw.get("umdNm") or "").strip()
                    sgg = (raw.get("sggCd") or lawd_cd).strip()
                    aid = by_seq.get(apt_seq) if apt_seq else None
                    if aid is None:
                        aid = by_name.get((sgg, dong, name)) or by_name.get((lawd_cd, dong, name))
                    if aid is None:
                        stats["unmatched"] += 1
                        continue
                    key = (aid, rent["date"], rent["deposit"], rent["area"], rent["floor"])
                    if key in seen:
                        stats["duplicates"] += 1
                        continue
                    seen.add(key)
                    per_apt.setdefault(aid, []).append(rent)
                    stats["jeonse"] += 1
                    region_jeonse += 1
        print(f"[{code} {region['name']}] 전세(순수 전세) {region_jeonse}건 수집", flush=True)
    return per_apt, stats

def _mode_area(deals: list[dict]) -> float:
    """평형 버킷 안에서 가장 많이 거래된 전용면적(표본 전용면적)."""
    counts: dict[float, int] = {}
    for d in deals:
        counts[d["area"]] = counts.get(d["area"], 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], -kv[0]))[0][0]


def attach_jeonse_to_apt(apt: dict, jeonse: list[dict], stats: dict) -> None:
    """단지 하나에 순수 전세 목록을 붙여 거래별 전세가율과 평형별 전세 요약을 계산한다.

    - 매칭 규칙: 같은 단지 안에서 |전세 전용면적 - 매매 전용면적| <= AREA_MATCH_TOL
    - 전세 평균가(jeonseAvg)·건수(jeonseCount)·최근 전세가(jeonseLatest)·최근 계약일(jeonseDate)
    - 전세가율 = round(jeonseAvg / 매매가 * 100, 1)
    - 전세 거래가 없는 거래·평형은 전세가율을 넣지 않는다(0%로 쓰지 않음).
    """
    deals = apt.get("deals") or []
    jl = sorted(jeonse or [], key=lambda j: (j["date"], j["deposit"]))
    stats["dealsTotal"] += len(deals)
    if not jl:
        return
    stats["apartmentsWithJeonse"] += 1

    for d in deals:
        matched = [j for j in jl if abs(j["area"] - d["area"]) <= AREA_MATCH_TOL]
        if not matched:
            continue
        avg = sum(j["deposit"] for j in matched) / len(matched)
        latest = max(matched, key=lambda j: (j["date"], j["deposit"]))
        d["jeonseAvg"] = int(round(avg))
        d["jeonseCount"] = len(matched)
        d["jeonseLatest"] = latest["deposit"]
        d["jeonseDate"] = latest["date"]
        d["jeonseRate"] = round(avg / d["price"] * 100, 1)
        stats["dealsMatched"] += 1
        stats["rateSum"] += d["jeonseRate"]

    by_bucket: dict[int, list[dict]] = {}
    for d in deals:
        by_bucket.setdefault(area_bucket(d["area"]), []).append(d)
    summary: dict[str, dict] = {}
    for b in sorted(by_bucket):
        lst = by_bucket[b]
        ref = _mode_area(lst)
        trade_avg = sum(d["price"] for d in lst) / len(lst)
        entry = {
            "bucket": b,
            "refArea": ref,
            "tradeAvg": int(round(trade_avg)),
            "tradeCount": len(lst),
        }
        stats["bucketsTotal"] += 1
        matched = [j for j in jl if abs(j["area"] - ref) <= AREA_MATCH_TOL]
        if matched:
            avg = sum(j["deposit"] for j in matched) / len(matched)
            latest = max(matched, key=lambda j: (j["date"], j["deposit"]))
            entry.update({
                "jeonseAvg": int(round(avg)),
                "jeonseCount": len(matched),
                "jeonseLatest": latest["deposit"],
                "jeonseDate": latest["date"],
                "rate": round(avg / trade_avg * 100, 1),
            })
            stats["bucketsMatched"] += 1
        summary[str(b)] = entry
    apt["jeonseByBucket"] = summary
    # 단지 대표 전세가율: 거래가 가장 많은 평형 중 전세 매칭이 되는 평형 기준
    for b in sorted(by_bucket, key=lambda x: (-len(by_bucket[x]), x)):
        e = summary[str(b)]
        if "rate" in e:
            apt["jeonseRate"] = e["rate"]
            apt["jeonseRateBucket"] = b
            break


# --------------------------------------------------------------------------- #
# 집계·코멘트
# --------------------------------------------------------------------------- #
def won(manwon: float) -> str:
    """279000 → '27억 9,000만 원'"""
    v = int(round(manwon))
    eok, rest = divmod(v, 10000)
    if eok and rest:
        return f"{eok}억 {rest:,}만 원"
    if eok:
        return f"{eok}억 원"
    return f"{rest:,}만 원"


def area_bucket(area: float) -> int:
    """JS(Math.floor)와 동일한 면적 버킷: 84.97 → 84, 59.97 → 59"""
    return int(math.floor(area))


def _shift_date(as_of: date, days: int) -> str:
    return (as_of - timedelta(days=days)).isoformat()


# --------------------------------------------------------------------------- #
# 데일리 공개(최초 수집일 firstSeen) 판별
# --------------------------------------------------------------------------- #
# 국토교통부 실거래 API에는 공개일이 없고 계약일만 있다. 그래서 직전 스냅샷에는 없던
# 거래가 이번 수집에서 새로 나타나면 그 수집일을 "데일리 공개일"로 본다.
# 거래 객체에는 `fs`(firstSeen, YYYY-MM-DD)로 짧게 기록한다.
def deal_match_key(apt_id: str, d: dict) -> tuple:
    """거래 매칭 키: 같은 단지·계약일·가격·전용면적·층.
    동 번호·거래유형은 API 정정으로 뒤늦게 채워질 수 있어 키에서 뺀다.
    같은 키의 거래가 여러 건일 수 있으므로 개수가 아니라 멀티셋으로 맞춘다."""
    return (
        str(apt_id or ""),
        str(d.get("date") or ""),
        int(d.get("price") or 0),
        round(float(d.get("area") or 0.0), 2),
        int(d.get("floor") or 0),
    )


def load_previous_data(out_path: Path | None, split_dir: Path | None = None):
    """직전 스냅샷에서 지역별 거래 키 → firstSeen 목록(deque)과 기준선을 아는 지역 집합을 만든다.
    통합 data.json(out_path)을 먼저 읽고, 그 파일에 없는 지역은 분리 저장 regions/*.json에서 보완한다."""
    prev: dict[str, dict[tuple, deque]] = {}
    known: set[str] = set()
    covered: set[str] = set()

    def add_apts(apts, region_hint: str = "") -> None:
        for apt in apts or []:
            region = str(apt.get("region") or region_hint or str(apt.get("id") or "").split("-")[0])
            if not region:
                continue
            known.add(region)
            covered.add(region)
            bucket = prev.setdefault(region, defaultdict(deque))
            aid = apt.get("id") or apt.get("aptSeq") or ""
            for d in apt.get("deals") or []:
                if d.get("canceled"):
                    continue
                bucket[deal_match_key(aid, d)].append(str(d.get("fs") or ""))

    out_done = False
    if out_path and Path(out_path).is_file():
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                old = json.load(f)
            for r in (old.get("meta") or {}).get("regions") or []:
                code = str(r.get("code") or "")
                if code:
                    known.add(code)
                    covered.add(code)
            add_apts(old.get("apartments") or [])
            out_done = True
        except (OSError, ValueError) as e:
            print(f"  ! 직전 통합 데이터를 읽지 못했습니다({out_path}): {e}", file=sys.stderr)
    if split_dir:
        regions_dir = Path(split_dir) / "regions"
        if regions_dir.is_dir():
            for fp in sorted(regions_dir.glob("*.json")):
                code_hint = fp.stem
                if code_hint in covered:
                    continue  # 통합 파일에서 이미 읽은 지역
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        payload = json.load(f)
                except (OSError, ValueError):
                    continue
                reg = payload.get("region") or {}
                code = str(reg.get("code") or code_hint)
                known.add(code)
                covered.add(code)
                add_apts(payload.get("apartments") or [], code)
    if not out_done and not covered:
        return {}, set()
    return prev, known


def apply_first_seen(apartments: dict[str, dict], prev: dict | None = None,
                     known_regions: set | None = None, today: str = "") -> dict:
    """직전 스냅샷과 멀티셋으로 맞춰 새로 등장한 거래에만 fs=오늘을 붙이고, 기존 거래의 fs는 보존한다.
    직전 스냅샷이 없는 지역(새로 추가된 지역)은 기준선으로 보고 아무 fs도 붙이지 않는다."""
    prev = prev or {}
    known = set(known_regions or ())
    stats = {"newDeals": 0, "preserved": 0, "newRegions": [], "perRegion": {}}
    for apt in apartments.values():
        region = str(apt.get("region") or "")
        if region not in known:
            if region not in stats["newRegions"]:
                stats["newRegions"].append(region)
            continue
        pq = prev.get(region) or {}
        aid = apt.get("id") or apt.get("aptSeq") or ""
        for d in apt.get("deals") or []:
            q = pq.get(deal_match_key(aid, d))
            if q:
                fs = q.popleft()
                if fs:
                    d["fs"] = fs
                    stats["preserved"] += 1
            else:
                d["fs"] = today
                stats["newDeals"] += 1
                stats["perRegion"][region] = stats["perRegion"].get(region, 0) + 1
    stats["newRegions"].sort()
    return stats


def latest_first_seen(apartments: dict[str, dict], fallback: str) -> str:
    """데일리 공개 기준일(dailyDate) = 거래에 기록된 fs(최초 수집일) 중 가장 최근 날짜.
    오늘 새 거래가 1건 이상 있으면 fs=오늘인 거래가 생겨 오늘이 dailyDate가 되고,
    오늘 신규 거래가 0건인 날(주말·업데이트 전)에는 직전 공개일이 그대로 유지된다.
    fs가 하나도 없는 경우에만 fallback(수집 기준일)을 쓴다."""
    latest = ""
    for apt in apartments.values():
        for d in apt.get("deals") or []:
            fs = str(d.get("fs") or "")
            if len(fs) >= 10 and fs > latest:
                latest = fs
    return latest or fallback


def build_commentary(apt: dict, as_of: date, window_days: int = RECENT_WINDOW_DAYS) -> dict | None:
    """단지 하나의 대표 면적에 대해 규칙 기반 한국어 시장 코멘트 생성.

    반환: {"area": 84, "paragraphs": [...], "generatedAt": "..."} 또는 None
    (index.html의 자동 시장 코멘트 블록과 같은 규칙을 사용합니다.)
    """
    deals = [d for d in apt.get("deals", []) if not d.get("canceled")]
    if not deals:
        return None
    start5 = _shift_date(as_of, 365 * HISTORY_YEARS + 1)
    deals = [d for d in deals if d["date"] >= start5]
    if not deals:
        return None

    by_bucket: dict[int, list[dict]] = {}
    for d in deals:
        by_bucket.setdefault(area_bucket(d["area"]), []).append(d)
    for lst in by_bucket.values():
        lst.sort(key=lambda x: (x["date"], x["price"]))

    # 대표 면적 = 거래가 가장 많은 면적 (동률이면 최근 거래가 있는 면적)
    bucket = sorted(by_bucket.items(), key=lambda kv: (-len(kv[1]), -int(kv[1][-1]["date"].replace("-", ""))))[0][0]
    lst = by_bucket[bucket]

    prices = [d["price"] for d in lst]
    high, low = max(prices), min(prices)
    hi_deal = max(lst, key=lambda x: (x["price"], x["date"]))
    latest = lst[-1]
    avg5 = sum(prices) / len(prices)

    cut3 = _shift_date(as_of, 91)
    cut6 = _shift_date(as_of, 182)
    recent3 = [d for d in lst if d["date"] >= cut3]
    prev3 = [d for d in lst if cut6 <= d["date"] < cut3]
    avg3 = sum(d["price"] for d in recent3) / len(recent3) if recent3 else None

    # 기준일 시점의 5년 최고가 (기준일 이후 데이터는 없음)
    pos_high = latest["price"] / high * 100
    vs_low = (latest["price"] / low - 1) * 100

    paragraphs: list[str] = []

    # 1) 가격 위치
    p1 = (
        f"{apt['name']} {bucket}㎡의 최근 거래는 {latest['date']} {latest['floor']}층 "
        f"{won(latest['price'])}으로, 5년 최고가 {won(high)}({hi_deal['date']})의 {pos_high:.1f}% 수준이고 "
        f"5년 최저가 {won(low)}보다 {vs_low:.1f}% 높은 위치입니다."
    )
    if avg3 is not None:
        diff_avg = (avg3 / avg5 - 1) * 100
        if diff_avg > 0.5:
            p1 += f" 최근 3개월 평균 거래가는 {won(avg3)}으로 5년 전체 평균({won(avg5)})보다 {abs(diff_avg):.1f}% 높은 수준입니다."
        elif diff_avg < -0.5:
            p1 += f" 최근 3개월 평균 거래가는 {won(avg3)}으로 5년 전체 평균({won(avg5)})보다 {abs(diff_avg):.1f}% 낮은 수준입니다."
        else:
            p1 += f" 최근 3개월 평균 거래가는 {won(avg3)}으로 5년 전체 평균({won(avg5)})과 비슷한 수준입니다."
    else:
        p1 += f" 다만 최근 3개월 내 거래는 없었고, 5년 전체 평균 거래가는 {won(avg5)}입니다."
    paragraphs.append(p1)

    # 2) 거래량 흐름
    monthly_avg = len(lst) / (HISTORY_YEARS * 12)
    r3n, p3n = len(recent3), len(prev3)
    if p3n == 0 and r3n == 0:
        p2 = "최근 3개월과 직전 3개월 모두 거래가 없어 최근 거래 흐름은 뚜렷하지 않습니다."
    elif p3n == 0:
        p2 = f"최근 3개월 거래는 {r3n}건으로 직전 3개월(0건) 이후 거래가 다시 나타났고, 5년 월평균({monthly_avg:.1f}건)과 비교하면 {r3n / 3:.1f}건/월 수준입니다."
    else:
        diff = r3n - p3n
        if diff > 0:
            trend = f"{abs(diff)}건 증가"
        elif diff < 0:
            trend = f"{abs(diff)}건 감소"
        else:
            trend = "동일"
        p2 = (
            f"최근 3개월 거래량은 {r3n}건으로 직전 3개월({p3n}건) 대비 {trend}했고, "
            f"5년 월평균 거래량({monthly_avg:.1f}건)의 약 {r3n / 3 / monthly_avg:.1f}배 수준입니다."
            if monthly_avg > 0 else
            f"최근 3개월 거래량은 {r3n}건으로 직전 3개월({p3n}건) 대비 {trend}했습니다."
        )
    paragraphs.append(p2)

    # 3) 면적별 동향
    bucket_summaries = []
    for b, bl in sorted(by_bucket.items(), key=lambda kv: -len(kv[1])):
        bp = [d["price"] for d in bl]
        bhi = max(bp)
        blast = bl[-1]
        bucket_summaries.append({
            "bucket": b, "count": len(bl), "high": bhi,
            "latest_price": blast["price"], "latest_date": blast["date"],
            "pct_of_high": blast["price"] / bhi * 100,
            "unit": sum(bp) / len(bp) / b,  # 만원/㎡
        })
    if len(bucket_summaries) >= 2:
        parts = []
        for s in bucket_summaries[:3]:
            parts.append(
                f"{s['bucket']}㎡ {s['count']}건(최근 {won(s['latest_price'])}, 5년 최고가 대비 {s['pct_of_high']:.1f}%)"
            )
        strong = max(bucket_summaries[:3], key=lambda s: s["pct_of_high"])
        weak = min(bucket_summaries[:3], key=lambda s: s["pct_of_high"])
        if strong["bucket"] == weak["bucket"]:
            area_tail = "면적별로 최근 거래가 모두 5년 최고가 부근에서 이뤄져 큰 차이가 없습니다."
        else:
            area_tail = (
                f"최근 거래 기준으로 5년 최고가에 가장 가까운 면적은 {strong['bucket']}㎡, "
                f"고점 대비 낙폭이 가장 큰 면적은 {weak['bucket']}㎡"
                + (f"({weak['pct_of_high'] - 100:.1f}%)" if weak["pct_of_high"] < 100 else "")
                + "입니다."
            )
        p3 = (
            f"면적별로는 {', '.join(parts)} 순으로 거래가 이뤄졌습니다. "
            + area_tail
            + f" 최근 거래의 ㎡당 평균 단가는 {bucket}㎡ 약 {sum(prices) / len(prices) / bucket:,.0f}만 원입니다."
        )
    else:
        p3 = (
            f"이 단지에서 최근 5년간 거래가 확인된 면적은 {bucket}㎡뿐이며, "
            f"㎡당 평균 단가는 약 {sum(prices) / len(prices) / bucket:,.0f}만 원입니다."
        )
    paragraphs.append(p3)

    # 4) 종합
    vs_high_pct = (latest["price"] / high - 1) * 100
    if vs_high_pct >= -0.5:
        pos_word = "5년 최고가에 도달하거나 근접한 고점권"
    elif vs_high_pct <= -10:
        pos_word = "5년 최고가 대비 10% 이상 낮은 조정 국면"
    elif vs_high_pct <= -3:
        pos_word = "5년 최고가 대비 소폭 낮은 상단부"
    else:
        pos_word = "5년 최고가 바로 아래 수준"
    vol_word = ("늘어난" if r3n > p3n else ("줄어든" if r3n < p3n else "비슷한"))
    cut_win = _shift_date(as_of, window_days)
    recent_win = [d for d in lst if d["date"] >= cut_win]
    new_high_cnt = 0
    run_high = None
    for d in lst:
        if run_high is not None and d["price"] > run_high and d["date"] >= cut_win:
            new_high_cnt += 1
        run_high = d["price"] if run_high is None else max(run_high, d["price"])
    p4 = (
        f"종합하면 최근 거래는 {pos_word}에 위치하고, 최근 3개월 거래량은 직전 3개월보다 {vol_word} 흐름입니다. "
        f"최근 {window_days}일(기준일 {as_of.isoformat()} 이전) 신고가 거래는 {new_high_cnt}건입니다. "
        f"이 코멘트는 실거래 데이터를 규칙 기반으로 자동 요약한 참고용 정보입니다."
    )
    paragraphs.append(p4)

    return {"area": bucket, "paragraphs": paragraphs}


# --------------------------------------------------------------------------- #
# 실행
# --------------------------------------------------------------------------- #
def collect(regions: list[dict], months: list[str], base_url: str, service_key: str,
            num_rows: int, max_pages: int, delay: float, verbose: bool = False,
            workers: int = 6) -> dict:
    """매매 실거래를 (지역·법정동코드·월) 단위로 병렬 수집한 뒤 지역 순서대로 단지·거래를 만든다."""
    apartments: dict[str, dict] = {}
    warnings: list[str] = []
    requests_made = 0
    canceled_skipped = 0
    invalid_skipped = 0
    seen_deals: set[tuple] = set()

    tasks = []
    for region in regions:
        for lawd_cd in region_lawd_codes(region):
            for ymd in months:
                tasks.append(((region["code"], lawd_cd, ymd), lawd_cd, ymd))
    results = _run_fetch_tasks(tasks, base_url, service_key, num_rows, max_pages,
                               delay, workers, verbose, "매매")

    for region in regions:
        code = region["code"]
        districts = region.get("districts") or {}
        region_deals = 0
        for lawd_cd in region_lawd_codes(region):
            district = districts.get(lawd_cd, "")
            for ymd in months:
                res = results.get((code, lawd_cd, ymd))
                if res is None:
                    continue
                if isinstance(res, Exception):
                    warnings.append(f"{lawd_cd}/{ymd}: {res}")
                    print(f"  ! {lawd_cd}/{ymd} 실패: {res}", file=sys.stderr)
                    continue
                raw_items, pages = res
                requests_made += pages
                if verbose:
                    print(f"  · {lawd_cd}/{ymd}: {len(raw_items)}건")
                for raw in raw_items:
                    name = (raw.get("aptNm") or "").strip()
                    if not name:
                        invalid_skipped += 1
                        continue
                    if (raw.get("cdealType") or "").strip().upper() == "O":
                        canceled_skipped += 1
                        continue
                    deal = normalize_item(raw)
                    if deal is None:
                        invalid_skipped += 1
                        continue
                    apt_seq = (raw.get("aptSeq") or "").strip()
                    # 단지 ID는 원래 시군구 코드 prefix(예: 41135-...)를 유지해 충돌을 막는다.
                    apt_id = apt_seq if apt_seq else f"{lawd_cd}-{name.replace(' ', '')}"
                    dedupe_key = (apt_id, deal["date"], deal["price"], deal["area"],
                                  deal["floor"], deal["dong"], deal["dealingGbn"])
                    if dedupe_key in seen_deals:
                        continue
                    seen_deals.add(dedupe_key)

                    apt = apartments.get(apt_id)
                    if apt is None:
                        apt = {
                            "id": apt_id,
                            "aptSeq": apt_seq,
                            "name": name,
                            "region": code,
                            "lawdCode": lawd_cd,
                            "district": district,
                            "dong": (raw.get("umdNm") or "").strip(),
                            "buildYear": _to_int(raw.get("buildYear")) or None,
                            "households": 0,
                            "deals": [],
                        }
                        apartments[apt_id] = apt
                    elif not apt.get("dong") and raw.get("umdNm"):
                        apt["dong"] = raw["umdNm"].strip()
                    apt["deals"].append(deal)
                    region_deals += 1
        label = f"{region['name']}" + (f" ({'/'.join(region_lawd_codes(region))})" if len(region_lawd_codes(region)) > 1 else "")
        print(f"[{code} {label}] {len(months)}개월 · {region_deals}건 수집", flush=True)

    return {
        "apartments": apartments,
        "warnings": warnings,
        "requests": requests_made,
        "canceled_skipped": canceled_skipped,
        "invalid_skipped": invalid_skipped,
    }

def build_dataset(apartments: dict[str, dict], as_of: date, regions: list[dict],
                  months: list[str], warnings: list[str], requests: int,
                  canceled_skipped: int, base_url: str,
                  rent_by_apt: dict[str, list[dict]] | None = None,
                  rent_stats: dict | None = None,
                  rent_base_url: str = RENT_API_URL,
                  daily_date: str | None = None) -> dict:
    cutoff = _shift_date(as_of, 365 * HISTORY_YEARS + 1)
    reg_order = {r["code"]: i for i, r in enumerate(REGIONS)}
    rent_by_apt = rent_by_apt or {}
    rent_stats = rent_stats or {}
    jstats = {"apartmentsWithJeonse": 0, "dealsTotal": 0, "dealsMatched": 0,
              "bucketsTotal": 0, "bucketsMatched": 0, "rateSum": 0.0}
    out_apts = []
    for apt in apartments.values():
        deals = sorted((d for d in apt["deals"] if d["date"] >= cutoff),
                       key=lambda d: (d["date"], d["price"]))
        if not deals:
            continue
        apt2 = dict(apt)
        apt2["deals"] = deals
        attach_jeonse_to_apt(apt2, rent_by_apt.get(apt["id"], []), jstats)
        apt2["commentary"] = build_commentary(apt2, as_of)
        out_apts.append(apt2)
    out_apts.sort(key=lambda a: (reg_order.get(a["region"], 99), -len(a["deals"]), a["name"]))

    deals_matched = jstats["dealsMatched"]
    jeonse_summary = {
        "areaMatchTolerance": AREA_MATCH_TOL,
        "jeonseCollected": rent_stats.get("jeonse", 0),
        "apartmentsWithJeonse": jstats["apartmentsWithJeonse"],
        "dealsTotal": jstats["dealsTotal"],
        "dealsMatched": deals_matched,
        "dealMatchRate": round(deals_matched / jstats["dealsTotal"] * 100, 1) if jstats["dealsTotal"] else None,
        "avgRate": round(jstats["rateSum"] / deals_matched, 1) if deals_matched else None,
        "bucketsTotal": jstats["bucketsTotal"],
        "bucketsMatched": jstats["bucketsMatched"],
    }
    now_kst = datetime.now(KST).replace(microsecond=0).isoformat()
    meta = {
        "schemaVersion": 2,
        "source": "molit",
        "sourceLabel": "공공데이터포털 국토교통부 아파트 매매·전월세 실거래가",
        "notice": "공공데이터포털 국토교통부 아파트 매매·전월세 실거래가 공개자료 (매일 수집 시 자동 반영)",
        "asOfDate": as_of.isoformat(),
        # 데일리 공개 기준일: fs(최초 수집일) 최신값, 없으면 기준일
        "dailyDate": daily_date or as_of.isoformat(),
        "generatedAt": now_kst,
        "recentWindowDays": RECENT_WINDOW_DAYS,
        "historyYears": HISTORY_YEARS,
        "priceUnit": "만원",
        "regions": [public_region(r) for r in regions],
        "monthsCovered": list(months),
        "monthsRange": [months[0], months[-1]] if months else [],
        "api": {"endpoint": base_url, "requests": requests,
                "canceledSkipped": canceled_skipped},
        "rent": {"endpoint": rent_base_url, "requests": rent_stats.get("requests", 0),
                 "totalItems": rent_stats.get("total", 0),
                 "jeonse": rent_stats.get("jeonse", 0),
                 "monthlyExcluded": rent_stats.get("monthlyExcluded", 0),
                 "unmatched": rent_stats.get("unmatched", 0),
                 "duplicates": rent_stats.get("duplicates", 0)},
        "jeonse": jeonse_summary,
        "warnings": (warnings + list(rent_stats.get("warnings", [])))[:50],
        "disclaimer": (
            "이 자료는 국토교통부 실거래가 공개자료(공공데이터포털)를 바탕으로 자동 정리한 것입니다. "
            "매매·전월세(순수 전세) 실거래를 포함하며 계약일 기준이고 신고 지연·정정·해제에 따라 실제와 다를 수 있습니다. "
            "전세가율은 최근 3개월 순수 전세(월세 0원) 평균가를 같은 단지·유사 전용면적 매매가와 비교한 참고 수치입니다. "
            "중요한 판단 전에는 국토교통부 실거래가 공개시스템(rt.molit.go.kr)에서 확인하세요."
        ),
    }
    return {"meta": meta, "apartments": out_apts}


# --------------------------------------------------------------------------- #
# 지역별 분리 저장 (data/index.json + data/regions/{code}.json)
# --------------------------------------------------------------------------- #
def compute_region_stats(apts: list[dict], as_of: date, window_days: int = RECENT_WINDOW_DAYS,
                         daily_date: str | None = None) -> dict:
    """지역 하나의 요약 통계. index.html의 prepare()와 같은 규칙으로 최근 N일 건수·신고가·급락을 센다.
    dailyDeals·dailyNewHigh는 최근 N일 목록 중 fs(최초 수집일)가 daily_date인 거래(와 그중 신고가)를 센다."""
    cut = _shift_date(as_of, window_days)
    deals_total = 0
    recent_deals = 0
    matched_deals = 0
    rate_sum = 0.0
    new_high = 0
    drop = 0
    daily_deals = 0
    daily_new_high = 0
    for apt in apts:
        deals = apt.get("deals") or []
        deals_total += len(deals)
        for d in deals:
            if d.get("jeonseRate") is not None:
                matched_deals += 1
                rate_sum += float(d["jeonseRate"])
        by_bucket: dict[int, list[dict]] = {}
        for d in deals:
            by_bucket.setdefault(area_bucket(d["area"]), []).append(d)
        for lst in by_bucket.values():
            lst.sort(key=lambda d: (d["date"], d["price"]))
            high = max(d["price"] for d in lst)
            run_high = None
            for d in lst:
                is_new_high = run_high is not None and d["price"] > run_high
                run_high = d["price"] if run_high is None else max(run_high, d["price"])
                if d["date"] >= cut:
                    recent_deals += 1
                    if is_new_high:
                        new_high += 1
                    if d["price"] <= high * 0.9 + 1e-9:
                        drop += 1
                    if daily_date and d.get("fs") == daily_date:
                        daily_deals += 1
                        if is_new_high:
                            daily_new_high += 1
    return {
        "complexes": len(apts),
        "deals": deals_total,
        "recentDeals": recent_deals,
        "newHigh": new_high,
        "drop": drop,
        "dailyDeals": daily_deals,
        "dailyNewHigh": daily_new_high,
        "jeonseDeals": matched_deals,
        "avgJeonseRate": round(rate_sum / matched_deals, 1) if matched_deals else None,
    }


def write_split(dataset: dict, split_dir: Path) -> dict:
    """전체 데이터셋을 지역별 JSON으로 나눠 저장한다.
    - {split_dir}/index.json : meta + 지역 목록·요약 통계(단지 수·매매 건수·최근 N일 건수·신고가·평균 전세가율·파일 크기)
    - {split_dir}/regions/{code}.json : 해당 지역 단지·거래 배열
    반환: index 객체(요약 통계 포함)."""
    split_dir = Path(split_dir)
    regions_dir = split_dir / "regions"
    regions_dir.mkdir(parents=True, exist_ok=True)
    meta = dataset["meta"]
    as_of = date.fromisoformat(meta["asOfDate"])
    window_days = int(meta.get("recentWindowDays") or RECENT_WINDOW_DAYS)
    daily_date = meta.get("dailyDate")
    by_region: dict[str, list[dict]] = {}
    for apt in dataset.get("apartments", []):
        by_region.setdefault(apt.get("region", ""), []).append(apt)

    index_regions = []
    valid_files = set()
    for region in meta.get("regions", []):
        code = region["code"]
        apts = by_region.get(code, [])
        stats = compute_region_stats(apts, as_of, window_days, daily_date)
        payload = {
            "schemaVersion": meta.get("schemaVersion", 2),
            "region": region,
            "asOfDate": meta["asOfDate"],
            "generatedAt": meta.get("generatedAt"),
            "recentWindowDays": window_days,
            "apartments": apts,
        }
        fname = f"regions/{code}.json"
        fpath = split_dir / fname
        with open(fpath, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        stats["bytes"] = fpath.stat().st_size
        valid_files.add(f"{code}.json")
        entry = dict(region)
        entry["file"] = fname
        entry["stats"] = stats
        index_regions.append(entry)

    # 목록에서 빠진 예전 지역 파일 정리
    for old in regions_dir.glob("*.json"):
        if old.name not in valid_files:
            try:
                old.unlink()
            except OSError:
                pass

    index_obj = {
        "meta": meta,
        "regions": index_regions,
        "totals": {
            "regions": len(index_regions),
            "complexes": sum(r["stats"]["complexes"] for r in index_regions),
            "deals": sum(r["stats"]["deals"] for r in index_regions),
            "recentDeals": sum(r["stats"]["recentDeals"] for r in index_regions),
            "newHigh": sum(r["stats"]["newHigh"] for r in index_regions),
            "drop": sum(r["stats"]["drop"] for r in index_regions),
            "dailyDeals": sum(r["stats"]["dailyDeals"] for r in index_regions),
            "dailyNewHigh": sum(r["stats"]["dailyNewHigh"] for r in index_regions),
            "bytes": sum(r["stats"]["bytes"] for r in index_regions),
        },
    }
    with open(split_dir / "index.json", "w", encoding="utf-8") as f:
        json.dump(index_obj, f, ensure_ascii=False, separators=(",", ":"))
    return index_obj

def run_self_test() -> int:
    """API 키 없이 XML 파서·정규화·집계·코멘트 생성을 검증."""
    sample_xml = """<?xml version="1.0" encoding="utf-8"?>
<response>
  <header><resultCode>000</resultCode><resultMsg>OK</resultMsg></header>
  <body>
    <items>
      <item>
        <aptNm>헬리오시티</aptNm>
        <aptSeq>11710-1234</aptSeq>
        <buildYear>2018</buildYear>
        <dealAmount>279,000</dealAmount>
        <dealDay>15</dealDay><dealMonth>12</dealMonth><dealYear>2026</dealYear>
        <dealingGbn>중개거래</dealingGbn>
        <excluUseAr>84.97</excluUseAr>
        <floor>21</floor><aptDong>812</aptDong>
        <cdealType></cdealType><cdealDay></cdealDay>
        <umdNm>가락동</umdNm><sggCd>11710</sggCd>
      </item>
      <item>
        <aptNm>헬리오시티</aptNm><aptSeq>11710-1234</aptSeq><buildYear>2018</buildYear>
        <dealAmount>275,000</dealAmount>
        <dealDay>2</dealDay><dealMonth>11</dealMonth><dealYear>2026</dealYear>
        <dealingGbn>중개거래</dealingGbn><excluUseAr>84.97</excluUseAr>
        <floor>9</floor><aptDong></aptDong><cdealType></cdealType><cdealDay></cdealDay>
        <umdNm>가락동</umdNm><sggCd>11710</sggCd>
      </item>
      <item>
        <aptNm>헬리오시티</aptNm><aptSeq>11710-1234</aptSeq><buildYear>2018</buildYear>
        <dealAmount>250,000</dealAmount>
        <dealDay>3</dealDay><dealMonth>10</dealMonth><dealYear>2026</dealYear>
        <dealingGbn>중개거래</dealingGbn><excluUseAr>84.97</excluUseAr>
        <floor>5</floor><aptDong>812</aptDong><cdealType>O</cdealType><cdealDay>2026-10-20</cdealDay>
        <umdNm>가락동</umdNm><sggCd>11710</sggCd>
      </item>
      <item>
        <aptNm>헬리오시티</aptNm><aptSeq>11710-1234</aptSeq><buildYear>2018</buildYear>
        <dealAmount>190,000</dealAmount>
        <dealDay>20</dealDay><dealMonth>5</dealMonth><dealYear>2022</dealYear>
        <dealingGbn>중개거래</dealingGbn><excluUseAr>59.97</excluUseAr>
        <floor>12</floor><aptDong>801</aptDong><cdealType></cdealType><cdealDay></cdealDay>
        <umdNm>가락동</umdNm><sggCd>11710</sggCd>
      </item>
    </items>
    <numOfRows>100</numOfRows><pageNo>1</pageNo><totalCount>4</totalCount>
  </body>
</response>""".encode("utf-8")
    code, msg, items, total = parse_response(sample_xml)
    assert code == "000" and msg == "OK" and total == 4 and len(items) == 4, (code, msg, total, len(items))

    apts: dict[str, dict] = {}
    canceled = 0
    for raw in items:
        if (raw.get("cdealType") or "").strip().upper() == "O":
            canceled += 1
            continue
        deal = normalize_item(raw)
        assert deal is not None
        apt_id = raw.get("aptSeq") or raw["aptNm"]
        apt = apts.setdefault(apt_id, {
            "id": apt_id, "aptSeq": raw.get("aptSeq", ""), "name": raw["aptNm"],
            "region": "11710", "dong": raw.get("umdNm", ""), "buildYear": 2018,
            "households": 0, "deals": [],
        })
        apt["deals"].append(deal)
    assert canceled == 1 and len(apts) == 1
    apt = next(iter(apts.values()))
    assert len(apt["deals"]) == 3

    ds = build_dataset(apts, date(2026, 12, 22), REGIONS, ["202612"], [], 1, canceled, "self-test")
    assert ds["meta"]["source"] == "molit"
    a = ds["apartments"][0]
    assert a["commentary"] and a["commentary"]["area"] == 84
    assert len(a["commentary"]["paragraphs"]) == 4
    assert "27억 9,000만 원" in a["commentary"]["paragraphs"][0]

    # 전월세(순수 전세만) 파서·매칭·전세가율 점검
    rent_xml = """<?xml version="1.0" encoding="utf-8"?>
<response>
  <header><resultCode>000</resultCode><resultMsg>OK</resultMsg></header>
  <body>
    <items>
      <item><aptNm>헬리오시티</aptNm><aptSeq>11710-1234</aptSeq><dealYear>2026</dealYear><dealMonth>12</dealMonth><dealDay>3</dealDay><deposit>150,000</deposit><monthlyRent>0</monthlyRent><excluUseAr>84.97</excluUseAr><floor>10</floor><umdNm>가락동</umdNm><sggCd>11710</sggCd></item>
      <item><aptNm>헬리오시티</aptNm><aptSeq>11710-1234</aptSeq><dealYear>2026</dealYear><dealMonth>11</dealMonth><dealDay>20</dealDay><deposit>145,000</deposit><monthlyRent>0</monthlyRent><excluUseAr>84</excluUseAr><floor>4</floor><umdNm>가락동</umdNm><sggCd>11710</sggCd></item>
      <item><aptNm>헬리오시티</aptNm><aptSeq>11710-1234</aptSeq><dealYear>2026</dealYear><dealMonth>11</dealMonth><dealDay>21</dealDay><deposit>50,000</deposit><monthlyRent>80</monthlyRent><excluUseAr>84.97</excluUseAr><floor>7</floor><umdNm>가락동</umdNm><sggCd>11710</sggCd></item>
    </items>
    <numOfRows>100</numOfRows><pageNo>1</pageNo><totalCount>3</totalCount>
  </body>
</response>""".encode("utf-8")
    rc, rmsg, ritems, rtotal = parse_response(rent_xml)
    assert rc == "000" and rtotal == 3 and len(ritems) == 3
    jeonse = [j for j in (normalize_rent_item(r) for r in ritems) if j]
    assert len(jeonse) == 2, jeonse  # 월세(monthlyRent 80) 1건 제외
    assert {j["deposit"] for j in jeonse} == {150000, 145000}
    # 데일리 공개(최초 수집일 fs): 12-15 거래에만 오늘 날짜를 붙여 통계에 잡히는지 확인
    apts["11710-1234"]["deals"][0]["fs"] = "2026-12-22"
    ds2 = build_dataset(apts, date(2026, 12, 22), REGIONS, ["202612"], [], 1, canceled, "self-test",
                        rent_by_apt={"11710-1234": jeonse}, rent_stats={"jeonse": 2})
    a2 = ds2["apartments"][0]
    d84 = [d for d in a2["deals"] if area_bucket(d["area"]) == 84]
    d59 = [d for d in a2["deals"] if area_bucket(d["area"]) == 59]
    assert all(d["jeonseCount"] == 2 and d["jeonseAvg"] == 147500 for d in d84)
    assert d84[-1]["jeonseLatest"] == 150000 and d84[-1]["jeonseDate"] == "2026-12-03"
    assert d84[-1]["jeonseRate"] == round(147500 / d84[-1]["price"] * 100, 1)
    assert "jeonseRate" not in d59[0]  # 전세 거래 없는 평형은 전세가율을 넣지 않는다
    assert a2["jeonseRateBucket"] == 84 and a2["jeonseByBucket"]["84"]["jeonseAvg"] == 147500
    assert "rate" not in a2["jeonseByBucket"]["59"]
    # 오늘 신규 1건(fs=2026-12-22) → dailyDate=오늘
    assert latest_first_seen(apts, "2026-12-22") == "2026-12-22"
    assert ds2["meta"]["dailyDate"] == "2026-12-22"
    assert ds2["meta"]["jeonse"]["dealsMatched"] == 2 and ds2["meta"]["jeonse"]["dealsTotal"] == 3
    print("  - 전세: 순수 전세 2건(월세 1건 제외) · 84㎡ 평균 14억 7,500만 · 전세가율", a2["jeonseRate"], "%")
    # 금액 포맷터 확인
    assert won(279000) == "27억 9,000만 원" and won(9500) == "9,500만 원" and won(30000) == "3억 원"
    assert area_bucket(84.97) == 84 and area_bucket(59.97) == 59
    # 월 목록 확인
    ml = month_list(60, date(2026, 12, 22))
    assert ml[0] == "202201" and ml[-1] == "202612" and len(ml) == 60, (ml[0], ml[-1], len(ml))
    # 지역 목록·별칭·분리 저장 점검
    assert len(REGIONS) == 83, len(REGIONS)
    assert len({r["code"] for r in REGIONS}) == 83
    assert [r["city"] for r in REGIONS].count("서울") == 25
    assert [r["city"] for r in REGIONS].count("경기") == 47
    assert [r["city"] for r in REGIONS].count("인천") == 11
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        idx = write_split(ds2, Path(td))
        assert (Path(td) / "index.json").exists() and (Path(td) / "regions" / "11710.json").exists()
        r11710 = next(r for r in idx["regions"] if r["code"] == "11710")
        assert r11710["stats"]["complexes"] == 1 and r11710["stats"]["deals"] == 3
        assert r11710["stats"]["jeonseDeals"] == 2 and r11710["stats"]["avgJeonseRate"] == a2["jeonseRate"]
        assert r11710["stats"]["dailyDeals"] == 1 and r11710["stats"]["dailyNewHigh"] == 1, r11710["stats"]
        assert idx["meta"]["dailyDate"] == "2026-12-22" and idx["totals"]["dailyDeals"] == 1
        assert idx["totals"]["regions"] == 83
    # 최초 수집일(fs) 보존·멀티셋 매칭·새 지역 기준선 점검
    with tempfile.TemporaryDirectory() as td:
        prev_payload = {"meta": {"regions": [{"code": "11111"}]},
                        "apartments": [{"id": "11111-1", "region": "11111", "deals": [
                            {"date": "2026-12-01", "price": 100000, "area": 84.5, "floor": 3, "fs": "2026-12-20"},
                            {"date": "2026-12-02", "price": 100000, "area": 84.5, "floor": 4}]}]}
        prev_out = Path(td) / "data.json"
        prev_out.write_text(json.dumps(prev_payload, ensure_ascii=False), encoding="utf-8")
        pd_map, pk = load_previous_data(prev_out, None)
        assert pk == {"11111"}
        newapts = {
            "11111-1": {"id": "11111-1", "region": "11111", "deals": [
                {"date": "2026-12-01", "price": 100000, "area": 84.5, "floor": 3},  # 기존 → fs 보존
                {"date": "2026-12-02", "price": 100000, "area": 84.5, "floor": 4},  # 기존(fs 없음) → 그대로
                {"date": "2026-12-02", "price": 100000, "area": 84.5, "floor": 4},  # 같은 키 중복 1건 더 → 신규
            ]},
            "22222-9": {"id": "22222-9", "region": "22222", "deals": [
                {"date": "2026-12-03", "price": 90000, "area": 59.0, "floor": 1},  # 새 지역 → 기준선
            ]},
        }
        st_fs = apply_first_seen(newapts, pd_map, pk, "2026-12-22")
        dd = newapts["11111-1"]["deals"]
        assert dd[0].get("fs") == "2026-12-20" and "fs" not in dd[1] and dd[2].get("fs") == "2026-12-22"
        assert "fs" not in newapts["22222-9"]["deals"][0]
        assert st_fs["newDeals"] == 1 and st_fs["preserved"] == 1 and st_fs["newRegions"] == ["22222"]
        assert latest_first_seen(newapts, "2026-12-22") == "2026-12-22"
    # 직전 공개일 폴백: 오늘 신규가 0건이면 가장 최근 fs가 dailyDate로 유지되고 그 날 기준으로 집계된다
    fb_apts = {"11710-9": {"id": "11710-9", "aptSeq": "11710-9", "name": "폴백단지", "region": "11710",
                           "lawdCode": "11710", "district": "", "dong": "가락동", "buildYear": 2010,
                           "households": 0, "deals": [
        {"date": "2026-12-10", "price": 100000, "area": 84.5, "floor": 3, "fs": "2026-12-20"},
        {"date": "2026-12-11", "price": 110000, "area": 84.5, "floor": 4, "fs": "2026-12-24"}]}}
    fd = latest_first_seen(fb_apts, "2026-12-26")
    assert fd == "2026-12-24", fd
    ds3 = build_dataset(fb_apts, date(2026, 12, 26), REGIONS, ["202612"], [], 1, 0, "self-test", daily_date=fd)
    assert ds3["meta"]["dailyDate"] == "2026-12-24", ds3["meta"]["dailyDate"]
    with tempfile.TemporaryDirectory() as td:
        idx3 = write_split(ds3, Path(td))
        r11710_fb = next(r for r in idx3["regions"] if r["code"] == "11710")
        assert idx3["totals"]["dailyDeals"] == 1 and idx3["totals"]["dailyNewHigh"] == 1, idx3["totals"]
        assert r11710_fb["stats"]["dailyDeals"] == 1 and r11710_fb["stats"]["dailyNewHigh"] == 1, r11710_fb["stats"]
    # fs가 하나도 없으면 수집 기준일로 폴백
    assert latest_first_seen({"x": {"deals": [{"date": "2026-12-10"}]}}, "2026-12-26") == "2026-12-26"
    print("self-test OK")
    print("  - 파서: 4 item (해제 1건 제외 3건)")
    print("  - 코멘트[0]:", a["commentary"]["paragraphs"][0])
    print("  - 코멘트[1]:", a["commentary"]["paragraphs"][1])
    print("  - 코멘트[2]:", a["commentary"]["paragraphs"][2])
    print("  - 코멘트[3]:", a["commentary"]["paragraphs"][3])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="국토교통부 아파트 매매 실거래가 상세 자료 수집 → real-estate-mvp data.json 생성"
    )
    parser.add_argument("--months", type=int, default=60, help="수집할 최근 개월 수 (기본 60 = 5년)")
    parser.add_argument("--as-of", default=None, help="기준일 YYYY-MM-DD (기본: 오늘 KST)")
    parser.add_argument("--regions", default=",".join(r["code"] for r in REGIONS),
                        help="지역 코드 쉼표 구분 (기본: " + ",".join(r["code"] for r in REGIONS) + ")")
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent / "data.json"),
                        help="출력 JSON 경로 (기본: 스크립트와 같은 폴더의 data.json)")
    parser.add_argument("--delay", type=float, default=0.05, help="요청 전 대기(초, 워커별)")
    parser.add_argument("--workers", type=int, default=6, help="병렬 요청 워커 수 (기본 6, 1이면 순차)")
    parser.add_argument("--num-rows", type=int, default=1000, help="페이지당 건수 (기본 1000)")
    parser.add_argument("--max-pages", type=int, default=30, help="월별 최대 페이지")
    parser.add_argument("--split-dir", default=str(Path(__file__).resolve().parent / "data"),
                        help="지역별 분리 저장 폴더 (기본: 스크립트 폴더의 data/ → index.json + regions/{code}.json)")
    parser.add_argument("--no-split", action="store_true", help="지역별 분리 저장(index.json·regions/*.json) 생략")
    parser.add_argument("--base-url", default=API_URL, help="매매 API 엔드포인트 (테스트용)")
    parser.add_argument("--rent-base-url", default=RENT_API_URL, help="전월세 API 엔드포인트")
    parser.add_argument("--no-rent", action="store_true", help="전월세(전세) 수집 생략")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--self-test", action="store_true", help="API 키 없이 파서·코멘트 자체 점검")
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    service_key = (os.environ.get("MOLIT_API_KEY") or "").strip()
    if not service_key:
        print(
            "오류: 환경변수 MOLIT_API_KEY 가 없습니다.\n"
            "  1) https://www.data.go.kr/data/15126468/openapi.do 에서 '활용신청' (개발계정 자동승인)\n"
            "  2) 마이페이지 > 인증키(Encoding) 복사\n"
            "  3) export MOLIT_API_KEY='복사한키'  후 다시 실행하세요.\n"
            "  (키 없이 파서만 확인하려면: python3 fetch_molit.py --self-test)",
            file=sys.stderr,
        )
        return 2

    as_of = date.fromisoformat(args.as_of) if args.as_of else datetime.now(KST).date()
    wanted = [c.strip() for c in args.regions.split(",") if c.strip()]
    # 옛 묶음 코드(41130 성남시)는 세 구(41131/41133/41135)로 펼쳐 받는다.
    expanded: list[str] = []
    for c in wanted:
        if c in LEGACY_REGION_ALIASES:
            expanded.extend(LEGACY_REGION_ALIASES[c])
        else:
            expanded.append(c)
    by_code = {r["code"]: r for r in REGIONS}
    matched_codes: set[str] = set()
    missing: list[str] = []
    for c in expanded:
        hit = None
        for r in REGIONS:
            if c == r["code"] or c in region_lawd_codes(r):
                hit = r
                break
        if hit is None:
            missing.append(c)
        else:
            matched_codes.add(hit["code"])
    regions = [r for r in REGIONS if r["code"] in matched_codes]
    if missing:
        print(f"알 수 없는 지역 코드(무시): {', '.join(missing)}", file=sys.stderr)
    if not regions:
        print("수집할 지역이 없습니다.", file=sys.stderr)
        return 2

    months = month_list(args.months, as_of)
    print(f"MOLIT 실거래가 수집 시작 · 기준일 {as_of.isoformat()} · {args.months}개월({months[0]}~{months[-1]}) · "
          f"{len(regions)}개 지역")
    if args.months < HISTORY_YEARS * 12:
        print(f"  참고: 5년 최고/최저가 계산에는 {HISTORY_YEARS * 12}개월이 필요합니다 (현재 {args.months}개월).",
              file=sys.stderr)

    out_path = Path(args.out)
    split_dir = Path(args.split_dir)
    # 직전 스냅샷(기존 data.json / data/regions/*.json)을 먼저 읽어 두어 데일리 공개 판별에 쓴다.
    prev_deals, prev_known = load_previous_data(out_path, None if args.no_split else split_dir)
    if prev_known:
        print(f"직전 스냅샷: {len(prev_known)}개 지역 거래와 비교해 새로 등장한 거래를 데일리 공개로 기록합니다")
    else:
        print("직전 스냅샷 없음: 이번 수집분은 기준선으로만 기록합니다(오늘 신규 태깅 없음)")

    t0 = time.time()
    collected = collect(regions, months, args.base_url, service_key,
                        args.num_rows, args.max_pages, args.delay, args.verbose,
                        workers=args.workers)
    # 기존 거래의 fs(최초 수집일)는 보존하고, 새로 등장한 거래에만 오늘 날짜를 부여
    fs_stats = apply_first_seen(collected["apartments"], prev_deals, prev_known, as_of.isoformat())
    # 데일리 공개 기준일: fs(최초 수집일)가 실제로 존재하는 거래 중 가장 최근 날짜.
    # 오늘 새 거래가 있으면 오늘(fs=as_of)·0건이면 직전 공개일이 유지되고, fs가 전혀 없을 때만 기준일 사용.
    daily_date = latest_first_seen(collected["apartments"], as_of.isoformat())
    print(f"데일리 공개(수집일 {as_of.isoformat()}): 신규 {fs_stats['newDeals']}건 · 기존 fs 보존 {fs_stats['preserved']}건 · "
          f"dailyDate {daily_date}" + (" (오늘 신규 0건 → 직전 공개일 유지)" if daily_date != as_of.isoformat() and any(
              d.get('fs') for a in collected['apartments'].values() for d in a.get('deals') or []) else "")
          + (f" · 직전 스냅샷 없는 새 지역 {len(fs_stats['newRegions'])}개는 기준선 처리" if fs_stats['newRegions'] else ""))
    rent_by_apt: dict[str, list[dict]] = {}
    rent_stats: dict = {}
    if not args.no_rent:
        print("MOLIT 전월세 실거래 수집 시작(순수 전세만 매칭)")
        rent_by_apt, rent_stats = collect_rent(
            collected["apartments"], regions, months, args.rent_base_url, service_key,
            args.num_rows, args.max_pages, args.delay, args.verbose,
            workers=args.workers)
    dataset = build_dataset(collected["apartments"], as_of, regions, months,
                            collected["warnings"], collected["requests"],
                            collected["canceled_skipped"], args.base_url,
                            rent_by_apt=rent_by_apt, rent_stats=rent_stats,
                            rent_base_url=args.rent_base_url, daily_date=daily_date)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, separators=(",", ":"))

    elapsed = time.time() - t0
    if not args.no_split:
        idx = write_split(dataset, split_dir)
        t = idx["totals"]
        print(f"분리 저장: {args.split_dir}/index.json + regions/*.json ({t['regions']}개 지역 · {t['bytes']:,}바이트 · "
              f"{daily_date} 공개 {t.get('dailyDeals', 0)}건·신고가 {t.get('dailyNewHigh', 0)}건)")
    else:
        print(f"분리 저장 생략 (--no-split) · data.json {out_path.stat().st_size:,}바이트")

    n_deals = sum(len(a["deals"]) for a in dataset["apartments"])
    n_comment = sum(1 for a in dataset["apartments"] if a.get("commentary"))
    print(f"완료: 단지 {len(dataset['apartments'])}개 · 거래 {n_deals:,}건 · 코멘트 {n_comment}개 · "
          f"해제 제외 {collected['canceled_skipped']}건 · 경고 {len(collected['warnings']) + len(rent_stats.get('warnings', []))}건")
    j = dataset["meta"].get("jeonse") or {}
    print(f"전세: 수집 {j.get('jeonseCollected', 0):,}건 · 전세가율 매칭 거래 {j.get('dealsMatched', 0):,}/{j.get('dealsTotal', 0):,}건 "
          f"({j.get('dealMatchRate')}%) · 평균 전세가율 {j.get('avgRate')}% · 평형 매칭 {j.get('bucketsMatched', 0)}/{j.get('bucketsTotal', 0)}")
    print(f"저장: {out_path} ({out_path.stat().st_size:,}바이트) · 수집 소요 {elapsed:.1f}초 · API 요청 {collected['requests'] + rent_stats.get('requests', 0)}회")
    print("이제 같은 폴더에서 `python3 -m http.server 8000` 후 index.html을 열면 실데이터가 반영됩니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
