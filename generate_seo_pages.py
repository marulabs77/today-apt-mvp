#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""today-apt-mvp 정적 SEO 페이지 생성기.

`data/index.json` + `data/regions/{code}.json`(국토교통부 실거래가 정리 데이터)을 읽어
검색 봇이 JS 없이 바로 읽을 수 있는 정적 HTML과 사이트맵을 만든다.

  regions/{code}/index.html   지역별 실거래가 랜딩 페이지 (83개 지역)
  regions/index.html          지역별 실거래가 전체 목록(허브)
  about.html                  서비스 소개 · 데이터 출처 · 산정 기준 · 개인정보/광고 고지
  sitemap.xml                 메인 / + 허브 + 83개 지역 + about

실행:  python3 generate_seo_pages.py
- 파일만 로컬에 쓴다. git commit/push, Netlify 배포는 하지 않는다.
- 문의 이메일은 환경변수 APT_CONTACT_EMAIL 로 넣을 수 있다(없으면 "준비 중" 문구).
- 모든 생성 HTML에 대해 개인 식별 문자열(계정명·이름 등)이 없는지 검사하고,
  있으면 아무 파일도 쓰지 않고 실패한다.
"""
from __future__ import annotations

import html
import json
import math
import os
import sys
from datetime import date, timedelta
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parent
INDEX_PATH = ROOT / "data" / "index.json"
REGIONS_DATA_DIR = ROOT / "data" / "regions"
OUT_REGIONS_DIR = ROOT / "regions"
ABOUT_PATH = ROOT / "about.html"
SITEMAP_PATH = ROOT / "sitemap.xml"

SITE_URL = "https://apt-today-kr.netlify.app"
SITE_NAME = "오늘의 실거래가"
SITE_TITLE = "오늘의 아파트 실거래가"
GA_ID = "G-BXW6E7RDVW"
OG_IMAGE = SITE_URL + "/og-image.png"
CONTACT_EMAIL = os.environ.get("APT_CONTACT_EMAIL", "").strip()

# 공개 HTML에 나오면 안 되는 개인 식별 문자열(계정명·이름·주소 등)
# 참고: '영흥숲'은 국토교통부 공개자료의 실제 단지명(영흥숲푸르지오파크비엔 등)이라
# 개인 특정 문자열로 보지 않고 검사 대상에서 뺀다(공개 데이터 그대로 표시).
BANNED_TOKENS = (
    "marulabs77",
    "박명훈",
    "lovejx",
    "mhoon",
    "109동",
    "1602호",
    "today-apt-mvp",
    "maru-calc",
    "github.io",
)


# --------------------------------------------------------------------------- #
# 공통 포맷 도우미
# --------------------------------------------------------------------------- #
def e(text) -> str:
    """HTML 이스케이프."""
    return html.escape(str(text), quote=True)


def won(manwon: float) -> str:
    """279000 -> '27억 9,000만 원' (fetch_molit.py와 같은 규칙)."""
    v = int(round(float(manwon)))
    eok, rest = divmod(v, 10000)
    if eok and rest:
        return f"{eok}억 {rest:,}만 원"
    if eok:
        return f"{eok}억 원"
    return f"{rest:,}만 원"


def won_short(manwon: float) -> str:
    """'17억 4,000만 원' -> '17억 4,000만' (카드·제목용)."""
    s = won(manwon)
    return s[:-2] if s.endswith(" 원") else s


def fmt_area(area: float) -> str:
    return f"{float(area):.2f}".rstrip("0").rstrip(".")


def fmt_floor(floor) -> str:
    if floor is None or floor == "":
        return "-"
    try:
        f = int(floor)
    except (TypeError, ValueError):
        return "-"
    if f < 0:
        return f"지하{abs(f)}층"
    if f == 0:
        return "-"
    return f"{f}층"


def area_bucket(area: float) -> int:
    """index.html(Math.floor)·fetch_molit.py와 같은 면적 버킷."""
    return int(math.floor(float(area)))


def month_label(ym: str) -> str:
    """'2026-12' -> '2026년 12월'."""
    y, m = ym.split("-")[:2]
    return f"{int(y)}년 {int(m)}월"


def period_label(dmin: str, dmax: str) -> str:
    """계약일 범위 라벨: '2026년 11월~12월' / '2026년 11월~2027년 1월'."""
    a, b = dmin[:7], dmax[:7]
    if a == b:
        return month_label(a)
    ya, yb = a[:4], b[:4]
    if ya == yb:
        return f"{month_label(a)}~{int(b[5:7])}월"
    return f"{month_label(a)}~{month_label(b)}"


def display_name(region: dict) -> str:
    """'송파구'(서울) -> '서울 송파구', '수원 영통구'(경기)는 그대로."""
    name = region["name"]
    if " " in name:
        return name
    return f"{region['city']} {name}"


CITY_FULL = {"서울": "서울특별시", "경기": "경기도", "인천": "인천광역시"}


def gen_stamp(generated_at: str) -> str:
    """'2027-01-01T09:13:22+09:00' -> '2027-01-01 09:13'."""
    s = (generated_at or "").replace("T", " ")
    return s[:16] if len(s) >= 16 else s


# --------------------------------------------------------------------------- #
# 스타일 (index.html과 같은 색 체계의 가벼운 독립 스타일)
# --------------------------------------------------------------------------- #
CSS = """
:root{--bg:#f4f6fb;--card:#fff;--ink:#0f172a;--ink2:#334155;--muted:#64748b;--line:#e2e8f0;--blue:#1d4ed8;--blue2:#2563eb;--blue-soft:#eff6ff;--blue-line:#bfdbfe;--up:#dc2626;--up-soft:#fef2f2;--up-line:#fecaca;--amber:#92400e;--amber-bg:#fffbeb;--amber-line:#fde68a;--radius:16px;--shadow:0 1px 2px rgba(15,23,42,.04),0 8px 24px rgba(15,23,42,.05)}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font-family:"Pretendard","Pretendard Variable",-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR","Malgun Gothic","Segoe UI",Roboto,sans-serif;font-size:15px;line-height:1.62;word-break:keep-all;overflow-wrap:anywhere}
a{color:var(--blue);text-decoration:none}
a:hover{text-decoration:underline}
.wrap{max-width:1060px;margin:0 auto;padding:0 16px}
.num{font-variant-numeric:tabular-nums;letter-spacing:-.01em}
.dim{color:var(--muted);font-size:12px}
.site-header{background:rgba(255,255,255,.94);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:20;backdrop-filter:blur(10px)}
.header-inner{display:flex;align-items:center;justify-content:space-between;gap:12px;height:58px}
.brand{display:flex;align-items:center;gap:9px;color:var(--ink);font-weight:800;font-size:17px;letter-spacing:-.02em}
.brand:hover{text-decoration:none}
.brand-logo{width:30px;height:30px;border-radius:9px;background:linear-gradient(145deg,#2563eb,#1e3a8a);color:#fff;display:grid;place-items:center;font-size:15px;font-weight:800;box-shadow:0 3px 8px rgba(37,99,235,.3)}
.nav{display:flex;gap:14px;font-size:13.5px;font-weight:700;flex-wrap:wrap;justify-content:flex-end}
.nav a{color:var(--ink2)}
.nav a:hover{color:var(--blue)}
.crumbs{font-size:12.5px;color:var(--muted);margin:18px 0 4px}
.crumbs a{color:var(--muted)}
.crumbs span[aria-hidden]{margin:0 5px}
h1{font-size:26px;line-height:1.32;letter-spacing:-.03em;margin:4px 0 6px}
h1 .badge{display:inline-block;vertical-align:middle;margin-left:8px;font-size:12px;font-weight:800;color:var(--blue);background:var(--blue-soft);border:1px solid var(--blue-line);border-radius:999px;padding:2px 9px;letter-spacing:0}
.lede{color:var(--ink2);font-size:14.5px;margin:8px 0}
.updated{font-size:12.5px;color:var(--muted);margin:0 0 12px}
.cta-row{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 4px}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:8px 16px;border:1px solid var(--line);border-radius:12px;background:var(--card);color:var(--ink2);font-size:14px;font-weight:800;line-height:1.3}
.btn:hover{text-decoration:none;border-color:var(--blue-line);color:var(--blue)}
.btn-primary{background:var(--blue);border-color:var(--blue);color:#fff;box-shadow:0 4px 12px rgba(29,78,216,.25)}
.btn-primary:hover{color:#fff;background:var(--blue2);border-color:var(--blue2)}
.metric-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:16px}
.metric{background:var(--card);border:1px solid var(--line);border-radius:14px;box-shadow:var(--shadow);padding:13px 14px}
.m-label{font-size:12.5px;font-weight:700;color:var(--muted)}
.m-value{font-size:20px;font-weight:800;letter-spacing:-.03em;margin-top:3px;line-height:1.3}
.m-value .unit{font-size:13px;font-weight:700;color:var(--ink2);margin-left:2px}
.m-sub{font-size:12px;color:var(--muted);margin-top:3px;line-height:1.45}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:16px;margin-top:16px}
.card h2{font-size:18px;letter-spacing:-.02em;margin:0 0 4px}
.card .sub{font-size:13px;color:var(--muted);margin:0 0 10px}
.tbl-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
table.tbl{width:100%;border-collapse:collapse;font-size:13.5px;min-width:620px}
table.tbl th,table.tbl td{padding:8px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap;vertical-align:middle}
table.tbl th{font-size:12px;color:var(--muted);font-weight:700;background:#f8fafc}
table.tbl td.r,table.tbl th.r{text-align:right}
table.tbl td.strong{font-weight:800}
table.tbl tr:last-child td{border-bottom:0}
table.tbl a.apt{font-weight:700}
.tag{display:inline-block;font-size:11px;font-weight:800;border-radius:6px;padding:1px 6px;margin-right:3px;border:1px solid transparent;line-height:1.5}
.tag-nh{color:var(--up);background:var(--up-soft);border-color:var(--up-line)}
.tag-direct{color:var(--amber);background:var(--amber-bg);border-color:var(--amber-line)}
.more{font-size:12px;color:var(--muted);margin:8px 0 0}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.chips a{font-size:13px;font-weight:700;color:var(--ink2);background:#f8fafc;border:1px solid var(--line);border-radius:999px;padding:5px 11px}
.chips a:hover{border-color:var(--blue2);color:var(--blue);background:var(--blue-soft);text-decoration:none}
.note-list{margin:6px 0 0;padding-left:18px;font-size:13.5px;color:var(--ink2)}
.note-list li{margin:5px 0}
.about h2{font-size:19px;letter-spacing:-.02em;margin:0 0 8px}
.about h3{font-size:15px;margin:14px 0 4px}
.about p{margin:6px 0;color:var(--ink2);font-size:14px}
.about ol,.about ul{padding-left:20px;color:var(--ink2);font-size:14px;margin:6px 0}
.about li{margin:4px 0}
.fact-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:10px}
.fact{background:#f8fafc;border:1px solid var(--line);border-radius:12px;padding:10px 12px}
.fact b{display:block;font-size:18px;letter-spacing:-.02em}
.fact span{font-size:12px;color:var(--muted)}
.site-footer{margin:28px 0 0;padding:20px 0 28px;background:#fff;border-top:1px solid var(--line);color:var(--muted);font-size:13px}
.foot-grid{display:grid;grid-template-columns:1.4fr 1fr;gap:20px}
.site-footer h4{font-size:13px;color:var(--ink);margin:0 0 6px}
.site-footer p{margin:0 0 8px}
.foot-bottom{margin-top:8px;padding-top:12px;border-top:1px solid var(--line);display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}
@media(max-width:720px){.metric-grid{grid-template-columns:1fr 1fr}.m-value{font-size:17px}.fact-grid{grid-template-columns:1fr 1fr}.foot-grid{grid-template-columns:1fr}h1{font-size:22px}}
@media(max-width:560px){.nav{font-size:12.5px;gap:10px}.brand>span:last-child{font-size:15px}}
""".strip()


GA_SNIPPET = """<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id=$ga_id"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){dataLayer.push(arguments);}
  gtag('js', new Date());
  gtag('config', '$ga_id');
</script>"""


def ga_html() -> str:
    return Template(GA_SNIPPET).substitute(ga_id=GA_ID)


def header_html(depth: str) -> str:
    return (
        '<header class="site-header"><div class="wrap header-inner">'
        f'<a class="brand" href="{depth}" aria-label="오늘의 아파트 실거래가 홈"><span class="brand-logo">집</span><span>오늘의 실거래가</span></a>'
        f'<nav class="nav" aria-label="주요 메뉴"><a href="{depth}">홈</a><a href="{depth}regions/">지역별 실거래가</a><a href="{depth}about.html">서비스 소개</a></nav>'
        '</div></header>'
    )


def footer_html(depth: str, year: int) -> str:
    return (
        '<footer class="site-footer"><div class="wrap">'
        '<div class="foot-grid">'
        '<div><h4>데이터 안내</h4>'
        '<p>이 사이트의 거래 정보는 국토교통부 매매·전월세 실거래가 공개자료(공공데이터포털)를 정리한 것입니다. "오늘의 실거래가"는 오늘 계약된 거래가 아니라 최근에 계약·공개된 거래이며, 신고 지연·정정·해제에 따라 실제와 다를 수 있습니다. 전세가율은 최근 3개월 순수 전세(월세 0원) 평균가를 같은 단지·유사 전용면적 매매가와 비교해 계산한 참고 수치입니다.</p>'
        '<p>본 서비스는 정보 제공 목적의 참고 자료이며 투자 권유가 아닙니다. 거래·대출·세금 등 중요한 결정은 전문가와 상담하시기 바랍니다.</p></div>'
        '<div><h4>바로가기</h4>'
        f'<p><a href="{depth}">오늘의 실거래가 홈</a><br><a href="{depth}regions/">지역별 실거래가 전체 보기</a><br><a href="{depth}about.html">서비스 소개·데이터 출처·산정 기준</a></p>'
        '<h4>공식 출처</h4>'
        '<p><a href="https://rt.molit.go.kr" target="_blank" rel="noopener">국토교통부 실거래가 공개시스템</a><br>'
        '<a href="https://www.data.go.kr/data/15126468/openapi.do" target="_blank" rel="noopener">공공데이터포털 — 아파트 매매 실거래가 상세 자료</a><br>'
        '<a href="https://www.data.go.kr/data/15126474/openapi.do" target="_blank" rel="noopener">공공데이터포털 — 아파트 전월세 실거래가 자료</a></p></div>'
        '</div>'
        f'<div class="foot-bottom"><span>© {year} 오늘의 실거래가</span><span>공공데이터 기반 참고 자료 · 투자 권유 아님</span></div>'
        '</div></footer>'
    )


PAGE_SHELL = Template(
    """<!doctype html>
<html lang="ko">
<head>
$ga
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>$title</title>
<meta name="description" content="$desc">
<meta name="robots" content="index,follow">
<link rel="canonical" href="$canonical">
<meta name="theme-color" content="#1d4ed8">
<meta property="og:type" content="website">
<meta property="og:site_name" content="$site_title">
<meta property="og:locale" content="ko_KR">
<meta property="og:title" content="$og_title">
<meta property="og:description" content="$desc">
<meta property="og:url" content="$canonical">
<meta property="og:image" content="$og_image">
<meta property="og:image:type" content="image/png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="$og_title">
<meta name="twitter:description" content="$desc">
<meta name="twitter:image" content="$og_image">
<style>
$css
</style>
<script type="application/ld+json">$jsonld</script>
</head>
<body>
$header
<main class="wrap">
$main
</main>
$footer
</body>
</html>
"""
)


def jsonld_safe(obj) -> str:
    """application/ld+json 안에 넣을 JSON 문자열('</' 이스케이프)."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def breadcrumb_ld(names_items) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": name, "item": url}
            for i, (name, url) in enumerate(names_items)
        ],
    }


# --------------------------------------------------------------------------- #
# 데이터 집계 (fetch_molit.compute_region_stats와 같은 규칙)
# --------------------------------------------------------------------------- #
def build_model(region: dict, payload: dict, as_of_iso: str, daily_date: str, window_days: int) -> dict:
    """지역 하나의 정적 페이지용 집계 모델."""
    apts = payload.get("apartments") or []
    as_of = date.fromisoformat(as_of_iso)
    cut = (as_of - timedelta(days=window_days)).isoformat()

    deals = []  # 각 항목: {"apt": apt, "deal": d, "bucket": int, "new_high": bool, "drop": bool}
    for ap in apts:
        by_bucket = {}
        for d in ap.get("deals") or []:
            b = area_bucket(d["area"])
            by_bucket.setdefault(b, []).append(d)
        for b, lst in by_bucket.items():
            lst.sort(key=lambda d: (d["date"], d["price"]))
            high = max(d["price"] for d in lst)
            run_high = None
            for d in lst:
                is_nh = run_high is not None and d["price"] > run_high
                run_high = d["price"] if run_high is None else max(run_high, d["price"])
                deals.append({
                    "apt": ap,
                    "deal": d,
                    "bucket": b,
                    "new_high": is_nh,
                    "drop": d["price"] <= high * 0.9 + 1e-9,
                })

    total = len(deals)
    prices = [it["deal"]["price"] for it in deals]
    recent = [it for it in deals if it["deal"]["date"] >= cut]
    daily = [it for it in deals if daily_date and it["deal"].get("fs") == daily_date and it["deal"]["date"] >= cut]
    matched = [it for it in deals if it["deal"].get("jeonseRate") is not None]
    rates = [float(it["deal"]["jeonseRate"]) for it in matched]
    dates = [it["deal"]["date"] for it in deals]

    model = {
        "region": region,
        "display": display_name(region),
        "total": total,
        "complexes": len(apts),
        "complexes_with_deals": len({it["apt"]["id"] for it in deals}),
        "avg": (sum(prices) / total) if total else None,
        "median": (sorted(prices)[total // 2] if total % 2 else round((sorted(prices)[total // 2 - 1] + sorted(prices)[total // 2]) / 2)) if total else None,
        "min_price": min(prices) if prices else None,
        "max_price": max(prices) if prices else None,
        "recent_n": len(recent),
        "new_high_n": sum(1 for it in recent if it["new_high"]),
        "drop_n": sum(1 for it in recent if it["drop"]),
        "daily_n": len(daily),
        "daily_new_high_n": sum(1 for it in daily if it["new_high"]),
        "jeonse_matched": len(matched),
        "jeonse_rate": round(sum(rates) / len(rates), 1) if rates else None,
        "date_min": min(dates) if dates else None,
        "date_max": max(dates) if dates else None,
        "cut_date": cut,
        "as_of": as_of_iso,
        "daily_date": daily_date,
    }
    model["period"] = period_label(model["date_min"], model["date_max"]) if dates else None
    model["latest_month"] = month_label(model["date_max"][:7]) if dates else None

    if deals:
        top = sorted(deals, key=lambda it: (it["deal"]["price"], it["deal"]["date"], it["deal"].get("floor") or 0), reverse=True)
        model["top_price"] = top[:20]
        model["max_deal"] = top[0]
        model["latest"] = sorted(deals, key=lambda it: (it["deal"]["date"], it["deal"]["price"]), reverse=True)[:10]
        model["daily_deals"] = sorted(daily, key=lambda it: (it["deal"]["price"], it["deal"]["date"]), reverse=True)
    else:
        model["top_price"] = []
        model["max_deal"] = None
        model["latest"] = []
        model["daily_deals"] = []

    # 단지별 요약(거래량 상위 15)
    comp = {}
    for it in deals:
        ap = it["apt"]
        c = comp.setdefault(ap["id"], {"apt": ap, "n": 0, "sum": 0, "latest": None})
        c["n"] += 1
        c["sum"] += it["deal"]["price"]
        if c["latest"] is None or (it["deal"]["date"], it["deal"]["price"]) > (c["latest"]["date"], c["latest"]["price"]):
            c["latest"] = it["deal"]
    comp_list = sorted(comp.values(), key=lambda c: (-c["n"], c["apt"]["name"]))[:15]
    for c in comp_list:
        c["avg"] = c["sum"] / c["n"]
    model["top_complexes"] = comp_list

    # 면적대별 요약(건수 상위 10)
    buckets = {}
    for it in deals:
        b = it["bucket"]
        g = buckets.setdefault(b, {"bucket": b, "n": 0, "sum": 0, "min": None, "max": None, "rates": [], "apts": set()})
        d = it["deal"]
        g["n"] += 1
        g["sum"] += d["price"]
        g["min"] = d["price"] if g["min"] is None else min(g["min"], d["price"])
        g["max"] = d["price"] if g["max"] is None else max(g["max"], d["price"])
        if d.get("jeonseRate") is not None:
            g["rates"].append(float(d["jeonseRate"]))
        g["apts"].add(it["apt"]["id"])
    bucket_list = sorted(buckets.values(), key=lambda g: (-g["n"], g["bucket"]))
    for g in bucket_list:
        g["avg"] = g["sum"] / g["n"]
        g["rate"] = round(sum(g["rates"]) / len(g["rates"]), 1) if g["rates"] else None
    model["bucket_count"] = len(bucket_list)
    model["buckets"] = bucket_list[:10]
    return model


# --------------------------------------------------------------------------- #
# HTML 조각
# --------------------------------------------------------------------------- #
def metric_card(label: str, value_html: str, unit: str, sub_html: str) -> str:
    unit_html = f'<span class="unit">{e(unit)}</span>' if unit else ""
    return (
        f'<div class="metric"><div class="m-label">{e(label)}</div>'
        f'<div class="m-value num">{value_html}{unit_html}</div>'
        f'<div class="m-sub">{sub_html}</div></div>'
    )


def deal_rows(items, depth: str) -> str:
    rows = []
    for it in items:
        ap = it["apt"]
        d = it["deal"]
        tags = []
        if it.get("new_high"):
            tags.append('<span class="tag tag-nh">신고가</span>')
        if d.get("dealingGbn") == "직거래":
            tags.append('<span class="tag tag-direct">직거래</span>')
        kind = "".join(tags) if tags else '<span class="dim">중개</span>'
        rate = d.get("jeonseRate")
        rate_txt = f"{float(rate):.1f}%" if rate is not None else "-"
        href = f'{depth}#apt/{e(ap["id"])}?area={it["bucket"]}'
        rows.append(
            "<tr>"
            f'<td class="num">{e(d["date"])}</td>'
            f'<td><a class="apt" href="{href}">{e(ap["name"])}</a></td>'
            f'<td class="num r">{fmt_area(d["area"])}</td>'
            f'<td class="r">{e(fmt_floor(d.get("floor")))}</td>'
            f'<td class="num strong r">{e(won(d["price"]))}</td>'
            f'<td class="num r">{rate_txt}</td>'
            f'<td>{kind}</td>'
            "</tr>"
        )
    return "\n".join(rows)


DEAL_HEAD = (
    '<thead><tr><th scope="col">계약일</th><th scope="col">단지명</th>'
    '<th scope="col" class="r">전용면적(㎡)</th><th scope="col" class="r">층</th>'
    '<th scope="col" class="r">거래금액</th><th scope="col" class="r">전세가율</th>'
    '<th scope="col">구분</th></tr></thead>'
)


def deal_table(items, depth: str) -> str:
    return f'<div class="tbl-wrap"><table class="tbl">{DEAL_HEAD}<tbody>\n{deal_rows(items, depth)}\n</tbody></table></div>'


def complex_table(model: dict, depth: str) -> str:
    rows = []
    for c in model["top_complexes"]:
        ap = c["apt"]
        latest = c["latest"]
        rate = ap.get("jeonseRate")
        if rate is not None:
            rb = ap.get("jeonseRateBucket")
            rate_txt = f'{float(rate):.1f}%' + (f' <span class="dim">({e(rb)}㎡)</span>' if rb else "")
        else:
            rate_txt = "-"
        href = f'{depth}#apt/{e(ap["id"])}' + (f'?area={ap["jeonseRateBucket"]}' if ap.get("jeonseRateBucket") else "")
        rows.append(
            "<tr>"
            f'<td><a class="apt" href="{href}">{e(ap["name"])}</a></td>'
            f'<td>{e(ap.get("dong") or "-")}</td>'
            f'<td class="r">{e(ap.get("buildYear") or "-")}</td>'
            f'<td class="num r strong">{c["n"]}건</td>'
            f'<td class="num">{e(latest["date"])}</td>'
            f'<td class="num r strong">{e(won(latest["price"]))}</td>'
            f'<td class="num r">{e(won(c["avg"]))}</td>'
            f'<td class="num r">{rate_txt}</td>'
            "</tr>"
        )
    head = (
        '<thead><tr><th scope="col">단지명</th><th scope="col">동</th><th scope="col" class="r">준공</th>'
        '<th scope="col" class="r">거래 건수</th><th scope="col">최근 계약일</th>'
        '<th scope="col" class="r">최근 거래가</th><th scope="col" class="r">평균 거래가</th>'
        '<th scope="col" class="r">전세가율</th></tr></thead>'
    )
    return f'<div class="tbl-wrap"><table class="tbl">{head}<tbody>\n' + "\n".join(rows) + "\n</tbody></table></div>"


def bucket_table(model: dict) -> str:
    rows = []
    for g in model["buckets"]:
        rate_txt = f'{g["rate"]:.1f}%' if g["rate"] is not None else "-"
        rows.append(
            "<tr>"
            f'<td class="strong">{g["bucket"]}㎡대</td>'
            f'<td class="num r">{g["n"]}건</td>'
            f'<td class="num r">{e(won(g["avg"]))}</td>'
            f'<td class="num r">{e(won(g["min"]))}</td>'
            f'<td class="num r">{e(won(g["max"]))}</td>'
            f'<td class="num r">{rate_txt}</td>'
            f'<td class="num r">{len(g["apts"])}곳</td>'
            "</tr>"
        )
    head = (
        '<thead><tr><th scope="col">면적대</th><th scope="col" class="r">거래 건수</th>'
        '<th scope="col" class="r">평균 거래가</th><th scope="col" class="r">최저</th>'
        '<th scope="col" class="r">최고</th><th scope="col" class="r">평균 전세가율</th>'
        '<th scope="col" class="r">단지 수</th></tr></thead>'
    )
    return f'<div class="tbl-wrap"><table class="tbl">{head}<tbody>\n' + "\n".join(rows) + "\n</tbody></table></div>"


def standard_note_list(model: dict, meta: dict) -> str:
    """산정 기준·출처·면책 공통 목록(지역 페이지·about 공용 문구)."""
    window = int(meta.get("recentWindowDays") or 45)
    if model["date_min"] and model["date_max"]:
        period_txt = f'최근 3개월 수집분(계약일 {e(model["date_min"])} ~ {e(model["date_max"])}, {e(model["period"])})'
    else:
        period_txt = '최근 3개월 수집분(이 지역에 공개된 거래 없음)'
    return (
        '<ul class="note-list">'
        f'<li><b>데이터 출처</b>: 국토교통부 아파트 매매·전월세 실거래가 공개자료(공공데이터포털). 원본은 <a href="https://rt.molit.go.kr" target="_blank" rel="noopener">국토교통부 실거래가 공개시스템</a>에서 확인할 수 있습니다.</li>'
        f'<li><b>수집 기간</b>: {period_txt}입니다. 국토교통부 공개자료는 계약일 기준이며 신고 지연·정정·해제에 따라 실제와 다를 수 있습니다.</li>'
        f'<li><b>기준일</b>: {e(model["as_of"])} · 데이터 생성 {e(gen_stamp(meta.get("generatedAt", "")))} (KST). 매일 오전 9시·저녁 6시 30분경 자동 갱신됩니다.</li>'
        f'<li><b>최근 {window}일 거래</b>: 기준일로부터 {window}일 이내(계약일 {e(model["cut_date"])} 이후) 거래입니다.</li>'
        '<li><b>신고가</b>: 같은 단지·같은 면적대(㎡ 버킷)의 이전 최고가를 경신한 거래입니다.</li>'
        '<li><b>급락</b>: 같은 단지·면적대 최고가 대비 10% 이상 낮은 가격의 거래입니다.</li>'
        '<li><b>전세가율</b>: 최근 3개월 순수 전세(월세 0원) 평균가를 같은 단지·유사 전용면적(±2㎡) 매매가와 비교한 참고 수치입니다. 전세 표본이 적은 단지에서는 값이 크게 흔들릴 수 있습니다.</li>'
        '<li><b>평균·중위 거래가</b>: 이 페이지에 포함된 전체 매매 거래(중개+직거래) 기준입니다.</li>'
        '<li><b>면책 고지</b>: 본 페이지는 정보 제공 목적의 참고 자료이며 투자 권유가 아닙니다. 거래·대출·세금 등 중요한 결정 전에는 원본 공개자료와 전문가 상담을 확인하시기 바랍니다.</li>'
        '</ul>'
    )


# --------------------------------------------------------------------------- #
# 지역 페이지
# --------------------------------------------------------------------------- #
def render_region(model: dict, all_regions: list, meta: dict, stats_from_index: dict | None) -> str:
    r = model["region"]
    code = r["code"]
    disp = model["display"]
    depth = "../../"
    canonical = f"{SITE_URL}/regions/{code}/"
    year = int(model["as_of"][:4]) if model["as_of"] else 2026

    # --- 검색 메타 ---
    if model["total"] > 0:
        title = f"{disp} 아파트 실거래가 {model['latest_month']} — 평균 {won_short(model['avg'])}·전세가율 {model['jeonse_rate']}%"
        top_name = model["max_deal"]["apt"]["name"]
        desc = (
            f"{disp} 아파트 매매 실거래 {model['total']:,}건({model['period']} 계약분)을 단지·면적별로 정리했습니다. "
            f"평균 거래가 {won_short(model['avg'])}, 최고가 {won_short(model['max_price'])}({top_name}), 평균 전세가율 {model['jeonse_rate']}%. "
            f"{model['as_of']} 새 공개 {model['daily_n']}건. 거래 TOP 20과 단지별 요약을 바로 확인하세요."
        )
    else:
        title = f"{disp} 아파트 실거래가 — 최근 3개월 거래 없음"
        desc = (
            f"{disp}은(는) 최근 3개월 수집분에서 공개된 아파트 매매 실거래가 없습니다. "
            f"기준일 {model['as_of']} · 국토교통부 실거래가 공개자료 기반. 거래가 확인되면 이 페이지는 자동으로 갱신됩니다."
        )

    crumbs = (
        '<nav class="crumbs" aria-label="현재 위치">'
        f'<a href="{depth}">홈</a><span aria-hidden="true">›</span>'
        f'<a href="{depth}regions/">지역별 실거래가</a><span aria-hidden="true">›</span>'
        f'<span>{e(disp)}</span></nav>'
    )
    h1 = f'<h1>{e(disp)} 아파트 실거래가<span class="badge">{e(CITY_FULL.get(r["city"], r["city"]))}</span></h1>'

    if model["total"] > 0:
        lede = (
            f'<p class="lede">{e(disp)}의 아파트 매매 실거래는 최근 3개월 수집분(계약일 {e(model["date_min"])} ~ {e(model["date_max"])})에서 '
            f'{model["total"]:,}건({model["complexes"]}개 단지)이 확인됐습니다. 평균 거래가는 {e(won(model["avg"]))}, 중위 거래가는 {e(won(model["median"]))}, '
            f'최고가는 {e(won(model["max_price"]))}({e(model["max_deal"]["apt"]["name"])} {fmt_area(model["max_deal"]["deal"]["area"])}㎡, {e(model["max_deal"]["deal"]["date"])})입니다. '
            f'전세가율을 계산할 수 있는 {model["jeonse_matched"]}건의 평균 전세가율은 {model["jeonse_rate"]}%입니다. '
            + (
                f'기준일 {e(model["daily_date"])}에는 {model["daily_n"]}건이 새로 공개됐고 그중 {model["daily_new_high_n"]}건이 신고가를 경신했습니다.</p>'
                if model["daily_n"] > 0
                else f'기준일 {e(model["daily_date"])}에는 새로 공개된 거래가 없었습니다.</p>'
            )
        )
        updated = (
            f'<p class="updated">기준일 {e(model["as_of"])} · 데이터 생성 {e(gen_stamp(meta.get("generatedAt", "")))} (KST) · '
            f'최근 {int(meta.get("recentWindowDays") or 45)}일 거래 {model["recent_n"]:,}건(신고가 {model["new_high_n"]} · 급락 {model["drop_n"]})</p>'
        )
    else:
        lede = (
            f'<p class="lede">최근 3개월 수집분에서 {e(disp)}의 아파트 매매 실거래는 확인되지 않았습니다. '
            f'국토교통부 실거래가 공개자료에 새 거래가 공개되면 이 페이지와 오늘의 실거래가 화면에 자동으로 반영됩니다.</p>'
        )
        updated = f'<p class="updated">기준일 {e(model["as_of"])} · 데이터 생성 {e(gen_stamp(meta.get("generatedAt", "")))} (KST)</p>'

    cta = (
        '<div class="cta-row">'
        f'<a class="btn btn-primary" href="{depth}#/?regions={code}">인터랙티브 필터로 전체 보기 →</a>'
        f'<a class="btn" href="{depth}regions/">지역별 실거래가 전체 목록</a>'
        f'<a class="btn" href="{depth}about.html">산정 기준·데이터 출처</a>'
        '</div>'
    )

    parts = [crumbs, h1, lede, updated, cta]

    # --- 요약 지표 카드 6개 ---
    if model["total"] > 0:
        cards = []
        cards.append(metric_card(
            "매매 거래 건수", f'{model["total"]:,}', "건",
            f'{model["complexes"]}개 단지 · 계약일 {e(model["date_min"])}~{e(model["date_max"][5:])}'
        ))
        cards.append(metric_card(
            "평균 거래가", e(won(model["avg"])), "",
            f'중위 {e(won(model["median"]))} · 최저 {e(won(model["min_price"]))}'
        ))
        md = model["max_deal"]
        cards.append(metric_card(
            "최고 거래가", e(won(model["max_price"])), "",
            f'{e(md["apt"]["name"])} {fmt_area(md["deal"]["area"])}㎡ · {e(md["deal"]["date"])}'
        ))
        cards.append(metric_card(
            "평균 전세가율", f'{model["jeonse_rate"]:.1f}', "%",
            f'전세가율 산출 거래 {model["jeonse_matched"]:,}건 기준'
        ))
        cards.append(metric_card(
            f'최근 {int(meta.get("recentWindowDays") or 45)}일 거래', f'{model["recent_n"]:,}', "건",
            f'이 중 신고가 {model["new_high_n"]}건 · 급락 {model["drop_n"]}건'
        ))
        cards.append(metric_card(
            "기준일 공개", f'{model["daily_n"]:,}', "건",
            f'{e(model["daily_date"])} 공개 · 신고가 {model["daily_new_high_n"]}건'
        ))
        parts.append('<div class="metric-grid" aria-label="지역 요약 통계">' + "".join(cards) + "</div>")

        # --- 대표 거래 TOP 20 ---
        parts.append(
            '<section class="card" id="top-deals"><h2>대표 거래 TOP 20</h2>'
            f'<p class="sub">{e(disp)} 최근 3개월 수집분 전체 {model["total"]:,}건 중 거래금액이 높은 순서입니다. '
            '단지명을 누르면 오늘의 실거래가의 단지 상세 화면이 열립니다. 금액은 억·만 원 단위, 면적은 전용면적(㎡) 기준입니다.</p>'
            + deal_table(model["top_price"], depth)
            + '</section>'
        )

        # --- 최근 계약 10건 ---
        parts.append(
            '<section class="card" id="latest-deals"><h2>최근 계약 10건</h2>'
            '<p class="sub">계약일이 최신인 순서입니다. 거래금액이 높은 순서는 위의 대표 거래 표를 참고하세요.</p>'
            + deal_table(model["latest"], depth)
            + '</section>'
        )

        # --- 기준일 공개 거래 ---
        if model["daily_n"] > 0:
            shown = model["daily_deals"][:15]
            more = ""
            if model["daily_n"] > len(shown):
                more = f'<p class="more">상위 {len(shown)}건만 표시했습니다. 전체 {model["daily_n"]}건은 <a href="{depth}#/?regions={code}">인터랙티브 화면</a>에서 확인하세요.</p>'
                scope = f'전체 {model["daily_n"]}건 중 거래금액 상위 {len(shown)}건입니다.'
            else:
                scope = f'전체 {model["daily_n"]}건을 거래금액 높은 순으로 정렬했습니다.'
            parts.append(
                f'<section class="card" id="daily-deals"><h2>{e(model["daily_date"])} 새로 공개된 거래</h2>'
                f'<p class="sub">기준일 {e(model["daily_date"])} 수집 때 처음 확인된 거래 {model["daily_n"]}건(신고가 {model["daily_new_high_n"]}건)입니다. {scope}</p>'
                + deal_table(shown, depth) + more
                + '</section>'
            )

        # --- 단지별 요약 ---
        parts.append(
            '<section class="card" id="complexes"><h2>단지별 거래 요약 — 거래량 상위 15개 단지</h2>'
            f'<p class="sub">{e(disp)}에서 최근 3개월 수집분 거래 건수가 많은 단지 순서입니다. 전세가율은 단지 대표 면적대(괄호) 기준입니다.</p>'
            + complex_table(model, depth)
            + '</section>'
        )

        # --- 면적대별 요약 ---
        if model["buckets"]:
            bmore = ""
            if model["bucket_count"] > len(model["buckets"]):
                bmore = f'<p class="more">거래 건수 상위 {len(model["buckets"])}개 면적대만 표시했습니다(전체 {model["bucket_count"]}개 면적대).</p>'
            parts.append(
                '<section class="card" id="areas"><h2>면적대별 거래 요약</h2>'
                '<p class="sub">전용면적을 ㎡ 단위 버킷(예: 84㎡대 = 84.0~84.99㎡)으로 묶어 계산했습니다.</p>'
                + bucket_table(model) + bmore
                + '</section>'
            )
    else:
        parts.append(
            '<section class="card"><h2>이 지역 데이터 안내</h2>'
            f'<p class="sub">{e(disp)}은 최근 3개월 수집분에 공개된 아파트 매매 거래가 없습니다. '
            '아래 기준으로 국토교통부 공개자료를 매일 정리하고 있으며, 새 거래가 공개되면 이 페이지가 자동으로 다시 생성됩니다.</p>'
            '</section>'
        )

    # --- 산정 기준·출처·면책 ---
    parts.append(
        '<section class="card" id="basis"><h2>산정 기준 · 데이터 출처 · 면책 고지</h2>'
        + standard_note_list(model, meta)
        + f'<p class="more"><a href="{depth}about.html">서비스 소개와 전체 산정 기준 보기 →</a></p>'
        + '</section>'
    )

    # --- 같은 시·도 다른 지역 ---
    same_city = [x for x in all_regions if x["city"] == r["city"] and x["code"] != code]
    chips = "".join(f'<a href="../{x["code"]}/">{e(x["name"])}</a>' for x in same_city)
    parts.append(
        f'<section class="card" id="nearby"><h2>{e(r["city"])} 다른 지역 실거래가</h2>'
        f'<p class="sub">{e(r["city"])} {len(same_city) + 1}개 지역 중 나머지 {len(same_city)}개 지역입니다.</p>'
        f'<div class="chips">{chips}</div>'
        f'<p class="more"><a href="{depth}regions/">수도권 83개 지역 전체 목록 보기 →</a></p>'
        '</section>'
    )

    jsonld = breadcrumb_ld([
        (SITE_TITLE, SITE_URL + "/"),
        ("지역별 실거래가", SITE_URL + "/regions/"),
        (disp, canonical),
    ])

    return PAGE_SHELL.substitute(
        ga=ga_html(),
        title=e(title),
        desc=e(desc),
        canonical=canonical,
        site_title=e(SITE_TITLE),
        og_title=e(title),
        og_image=OG_IMAGE,
        css=CSS,
        jsonld=jsonld_safe(jsonld),
        header=header_html(depth),
        main="\n".join(parts),
        footer=footer_html(depth, year),
    )


# --------------------------------------------------------------------------- #
# 지역 허브 페이지 (/regions/)
# --------------------------------------------------------------------------- #
def render_hub(models: list, meta: dict, totals: dict) -> str:
    depth = "../"
    canonical = SITE_URL + "/regions/"
    year = int(meta["asOfDate"][:4]) if meta.get("asOfDate") else 2026
    n_regions = len(models)
    title = f"지역별 아파트 실거래가 — 수도권 {n_regions}개 지역 | {SITE_NAME}"
    desc = (
        f"서울 25개 구, 경기 47개 시·군·구, 인천 11개 구·군 아파트 매매 실거래가를 지역별로 정리한 목록입니다. "
        f"지역별 최근 3개월 거래 건수·평균 전세가율·신고가를 한눈에 보고 지역 페이지로 이동하세요. 기준일 {meta.get('asOfDate')}."
    )
    parts = [
        '<nav class="crumbs" aria-label="현재 위치">'
        f'<a href="{depth}">홈</a><span aria-hidden="true">›</span><span>지역별 실거래가</span></nav>',
        '<h1>지역별 아파트 실거래가<span class="badge">수도권 83개 지역</span></h1>',
        f'<p class="lede">수도권 {n_regions}개 지역(서울 25 · 경기 47 · 인천 11)의 아파트 매매·전세 실거래를 지역별 페이지로 정리했습니다. '
        f'기준일 {e(meta.get("asOfDate", ""))} · 최근 3개월 수집분 매매 {int(totals.get("deals", 0)):,}건 · 단지 {int(totals.get("complexes", 0)):,}곳.</p>',
        f'<p class="updated">데이터 생성 {e(gen_stamp(meta.get("generatedAt", "")))} (KST) · 매일 오전 9시·저녁 6시 30분경 자동 갱신</p>',
        '<div class="cta-row">'
        f'<a class="btn btn-primary" href="{depth}#/?city=all">인터랙티브 필터로 전체 보기 →</a>'
        f'<a class="btn" href="{depth}about.html">서비스 소개·산정 기준</a></div>',
    ]
    for city, city_label in (("서울", "서울특별시"), ("경기", "경기도"), ("인천", "인천광역시")):
        rows = []
        city_models = [m for m in models if m["region"]["city"] == city]
        for m in city_models:
            r = m["region"]
            if m["total"] > 0:
                avg_txt = won(m["avg"])
                rate_txt = f'{m["jeonse_rate"]:.1f}%'
            else:
                avg_txt = "-"
                rate_txt = "-"
            rows.append(
                "<tr>"
                f'<td><a class="apt" href="{r["code"]}/">{e(m["display"])}</a></td>'
                f'<td class="num r">{m["complexes"]}</td>'
                f'<td class="num r strong">{m["total"]:,}건</td>'
                f'<td class="num r">{avg_txt}</td>'
                f'<td class="num r">{rate_txt}</td>'
                f'<td class="num r">{m["new_high_n"]}건</td>'
                f'<td class="num r">{m["daily_n"]}건</td>'
                "</tr>"
            )
        head = (
            '<thead><tr><th scope="col">지역</th><th scope="col" class="r">단지 수</th>'
            '<th scope="col" class="r">매매 거래</th><th scope="col" class="r">평균 거래가</th>'
            '<th scope="col" class="r">평균 전세가율</th><th scope="col" class="r">최근 신고가</th>'
            f'<th scope="col" class="r">{e(meta.get("dailyDate", "기준일"))} 공개</th></tr></thead>'
        )
        parts.append(
            f'<section class="card" id="city-{city}"><h2>{city_label} — {len(city_models)}개 지역</h2>'
            '<p class="sub">지역 이름을 누르면 해당 지역의 실거래가 요약과 거래 목록 페이지로 이동합니다.</p>'
            f'<div class="tbl-wrap"><table class="tbl">{head}<tbody>\n' + "\n".join(rows) + "\n</tbody></table></div></section>"
        )
    parts.append(
        '<section class="card"><h2>이 목록의 기준</h2>'
        '<ul class="note-list">'
        '<li><b>매매 거래</b>: 최근 3개월 수집분(국토교통부 실거래가 공개자료)의 매매 계약 건수입니다. 계약일 기준입니다.</li>'
        '<li><b>평균 전세가율</b>: 최근 3개월 순수 전세(월세 0원) 평균가를 같은 단지·유사 전용면적 매매가와 비교한 값의 평균입니다.</li>'
        '<li><b>최근 신고가</b>: 같은 단지·면적대의 이전 최고가를 경신한 거래 수입니다(기준일 기준 최근 45일 거래 중).</li>'
        f'<li><b>기준일 공개</b>: 기준일({e(meta.get("dailyDate", ""))}) 수집 때 처음 확인된 거래 수입니다.</li>'
        f'<li>본 목록은 참고용 정보이며 투자 권유가 아닙니다. <a href="{depth}about.html">자세한 산정 기준과 데이터 출처</a></li>'
        '</ul></section>'
    )
    jsonld = breadcrumb_ld([
        (SITE_TITLE, SITE_URL + "/"),
        ("지역별 실거래가", canonical),
    ])
    return PAGE_SHELL.substitute(
        ga=ga_html(),
        title=e(title),
        desc=e(desc),
        canonical=canonical,
        site_title=e(SITE_TITLE),
        og_title=e(title),
        og_image=OG_IMAGE,
        css=CSS,
        jsonld=jsonld_safe(jsonld),
        header=header_html(depth),
        main="\n".join(parts),
        footer=footer_html(depth, year),
    )


# --------------------------------------------------------------------------- #
# 서비스 소개 (about.html)
# --------------------------------------------------------------------------- #
def render_about(meta: dict, totals: dict) -> str:
    depth = "./"
    canonical = SITE_URL + "/about.html"
    year = int(meta["asOfDate"][:4]) if meta.get("asOfDate") else 2026
    n_regions = int(totals.get("regions", 83))
    title = f"서비스 소개 · 데이터 출처 · 산정 기준 | {SITE_TITLE}"
    desc = (
        "오늘의 아파트 실거래가가 어떤 데이터를 어떻게 정리하는지 안내합니다. 국토교통부 실거래가 공개자료 출처, "
        "매일 갱신 주기, 면적·전세가율·신고가·급락 산정 기준, 이용 가이드, 개인정보·쿠키·광고 고지, 면책 사항을 확인하세요."
    )
    if CONTACT_EMAIL:
        contact_block = (
            f'<p>이메일: <a href="mailto:{e(CONTACT_EMAIL)}">{e(CONTACT_EMAIL)}</a></p>'
            '<p>서비스 이용 중 불편한 점이나 데이터 오류를 발견하셨다면 위 이메일로 알려 주세요. 오류 신고 시 지역명·단지명·계약일을 함께 적어 주시면 확인이 빠릅니다.</p>'
        )
    else:
        contact_block = (
            '<p>운영자 문의 이메일은 공개용 주소를 준비 중입니다. 문의 창구가 마련되면 이 페이지에 안내합니다.</p>'
            '<p>그동안 데이터 오류를 발견하셨다면 국토교통부 실거래가 공개시스템(rt.molit.go.kr)의 원본 공개자료와 대조해 확인하시기 바랍니다. 지역명·단지명·계약일을 함께 적어 두시면 확인이 빠릅니다.</p>'
        )
    parts = [
        '<nav class="crumbs" aria-label="현재 위치">'
        f'<a href="{depth}">홈</a><span aria-hidden="true">›</span><span>서비스 소개</span></nav>',
        '<h1>오늘의 아파트 실거래가 서비스 소개</h1>',
        f'<p class="updated">기준일 {e(meta.get("asOfDate", ""))} · 데이터 생성 {e(gen_stamp(meta.get("generatedAt", "")))} (KST)</p>',

        '<section class="card about" id="intro"><h2>어떤 서비스인가요</h2>'
        '<p>오늘의 아파트 실거래가는 공공데이터포털에서 제공하는 국토교통부 아파트 매매·전월세 실거래가 공개자료를 매일 자동으로 정리해 보여 주는 무료 조회 서비스입니다. '
        f'수도권 {n_regions}개 지역(서울 25개 구, 경기 47개 시·군·구, 인천 11개 구·군)의 아파트 실거래를 지역별·면적별·단지별로 살펴볼 수 있습니다. '
        '회원가입과 로그인이 필요 없으며, 누구나 같은 화면을 무료로 볼 수 있습니다.</p>'
        '<p>거래 정보는 국토교통부가 공개한 신고 자료를 그대로 정리한 것이며, 일부는 계산해 보기 쉽게 요약한 참고 수치(평균가·중위가·전세가율·신고가·급락)입니다.</p>'
        '<div class="fact-grid">'
        f'<div class="fact"><b>{n_regions}개</b><span>수도권 지역 페이지</span></div>'
        f'<div class="fact"><b>{int(totals.get("complexes", 0)):,}곳</b><span>수집 단지 수</span></div>'
        f'<div class="fact"><b>{int(totals.get("deals", 0)):,}건</b><span>최근 3개월 매매 거래</span></div>'
        f'<div class="fact"><b>{int(totals.get("dailyDeals", 0)):,}건</b><span>{e(meta.get("dailyDate", ""))} 새 공개</span></div>'
        '</div></section>',

        '<section class="card about" id="features"><h2>무엇을 볼 수 있나요</h2>'
        '<ul>'
        '<li><b>지역별 실거래가 페이지</b> — 83개 지역마다 최근 3개월 거래 요약, 평균·중위·최고 거래가, 평균 전세가율, 대표 거래 TOP 20, 최근 계약, 단지별·면적대별 요약을 표로 정리한 정적 페이지입니다.</li>'
        '<li><b>오늘의 실거래가 화면</b> — 지역·면적을 여러 개 골라 바로 필터링하고, 최근 계약순·거래금액 높은순·상승률순으로 정렬하거나 단지명·동 이름으로 검색할 수 있습니다.</li>'
        '<li><b>오늘의 신고가</b> — 같은 단지·면적대의 이전 최고가를 경신한 거래만 모아 볼 수 있습니다.</li>'
        '<li><b>단지별 묶어보기</b> — 같은 단지의 거래를 하나로 묶어 거래 흐름과 면적별 최근 거래를 볼 수 있습니다.</li>'
        '<li><b>전세가율</b> — 매매가 대비 전세 평균가 수준을 단지·면적대별로 참고할 수 있습니다.</li>'
        '<li><b>관심 단지 즐겨찾기</b> — 별표(☆)를 누르면 이 브라우저에만 저장되어 다음 방문 때 관심 단지만 모아 볼 수 있습니다.</li>'
        '<li><b>공유용 요약 복사</b> — 단톡방·메신저에 붙여 넣을 요약 문구를 복사할 수 있고, 주소를 공유하면 선택한 지역·단지 화면이 그대로 열립니다.</li>'
        '</ul></section>',

        '<section class="card about" id="guide"><h2>이용 가이드</h2>'
        '<ol>'
        '<li>홈에서 시·도 구분(전체 · 서울 · 경기 · 인천)과 지역(다중 선택 가능)을 고릅니다.</li>'
        '<li>면적을 고릅니다. 기본으로는 24평형 이상 주요 면적대가 보이고, 소형 평수는 “소형 평수 더보기”에서 선택할 수 있습니다.</li>'
        '<li>목록은 “최근 계약순” 외에 “거래금액 높은순”, “직전 대비 상승률순”으로 정렬할 수 있고, 검색창에 단지명·동 이름을 입력해 찾을 수 있습니다.</li>'
        '<li>상단의 “🔥 오늘의 신고가만 보기”를 누르면 신고가를 경신한 거래만 추려집니다.</li>'
        '<li>“📋 거래별 보기”와 “🏢 단지별 묶어보기”로 보기 방식을 바꿀 수 있습니다. 단지 이름을 누르면 단지 상세 화면이 열립니다.</li>'
        '<li>☆ 를 누르면 관심 단지로 저장되고 “★ 관심 아파트만 보기”로 모아 볼 수 있습니다. 관심 단지는 서버가 아닌 사용 중인 브라우저에만 저장됩니다.</li>'
        '<li>지역별 정적 페이지(예: /regions/11710/)의 “인터랙티브 필터로 전체 보기” 버튼을 누르면 그 지역이 선택된 홈 화면으로 이동합니다.</li>'
        '</ol></section>',

        '<section class="card about" id="source"><h2>데이터 출처와 갱신</h2>'
        '<ul>'
        '<li><b>매매 실거래</b>: 국토교통부 “아파트 매매 실거래가 상세 자료” — <a href="https://www.data.go.kr/data/15126468/openapi.do" target="_blank" rel="noopener">공공데이터포털</a></li>'
        '<li><b>전월세 실거래</b>: 국토교통부 “아파트 전월세 실거래가 자료” — <a href="https://www.data.go.kr/data/15126474/openapi.do" target="_blank" rel="noopener">공공데이터포털</a></li>'
        '<li><b>원본 확인</b>: <a href="https://rt.molit.go.kr" target="_blank" rel="noopener">국토교통부 실거래가 공개시스템</a> — 중요한 판단 전에는 이 원본에서 최신 공개 내역을 확인하시기 바랍니다.</li>'
        '<li><b>갱신 주기</b>: 매일 오전 9시경과 저녁 6시 30분경, 두 번 자동으로 수집·정리합니다. 직전 수집에 없던 거래가 새로 나타나면 그 수집일을 “기준일 공개일”로 보고 “오늘 공개” 거래로 셉니다.</li>'
        f'<li><b>현재 기준일</b>: {e(meta.get("asOfDate", ""))} · 데이터 생성 {e(gen_stamp(meta.get("generatedAt", "")))} (KST)</li>'
        '</ul></section>',

        '<section class="card about" id="basis"><h2>산정 기준</h2>'
        '<ul class="note-list">'
        '<li><b>수집 기간(최근 3개월)</b>: 실행월을 포함한 최근 3개월 공개분을 수집합니다. 계약일이 수집 기간 안에 있는 거래만 표시하며, 이 사이트의 데이터는 계약일 기준입니다.</li>'
        '<li><b>신고 지연·정정·해제</b>: 실거래가는 계약 후 신고까지 시차가 있고, 이후 정정·해제될 수 있습니다. 같은 계약이 중복 신고된 경우 중복을 제거해 정리하지만 원본과 차이가 있을 수 있습니다.</li>'
        f'<li><b>최근 45일 거래</b>: 기준일로부터 45일 이내 계약일을 가진 거래입니다. “최근 45일” 수치는 이 범위의 거래를 셉니다.</li>'
        '<li><b>신고가</b>: 같은 단지·같은 면적대(전용면적을 ㎡ 단위로 내림한 버킷, 예: 84.97㎡ → 84㎡대)의 이전 최고가를 경신한 거래입니다.</li>'
        '<li><b>급락</b>: 같은 단지·면적대의 최고가 대비 10% 이상 낮은 가격으로 거래된 경우입니다.</li>'
        '<li><b>전세가율</b>: 최근 3개월 순수 전세(월세 0원) 평균가 ÷ 같은 단지·유사 전용면적(±2㎡) 매매가. 전세 표본이 적은 단지는 값이 크게 흔들릴 수 있어 참고용입니다. 월세가 있는 전세는 제외합니다.</li>'
        '<li><b>평균·중위 거래가</b>: 해당 지역·수집 기간의 전체 매매 거래(중개거래 + 직거래)를 기준으로 계산합니다. 거래 건수가 적은 지역은 평균이 몇 건에 크게 좌우될 수 있습니다.</li>'
        '<li><b>면적대</b>: 전용면적(㎡)을 1㎡ 단위 구간(59㎡대, 84㎡대 등)으로 묶어 계산합니다.</li>'
        '</ul></section>',

        '<section class="card about" id="privacy"><h2>개인정보 · 쿠키 · 광고</h2>'
        '<ul class="note-list">'
        '<li><b>수집하는 개인정보</b>: 회원가입·로그인이 없으며, 이름·이메일·전화번호 등 이용자를 직접 식별하는 정보를 수집하지 않습니다.</li>'
        '<li><b>관심 단지(즐겨찾기)</b>: 사용 중인 브라우저의 로컬 저장소(localStorage)에만 저장되며 서버로 전송·보관하지 않습니다. 브라우저 기록을 지우면 함께 사라집니다.</li>'
        '<li><b>방문 통계</b>: 페이지 이용 현황을 파악하기 위해 Google Analytics(GA4)를 사용합니다. 이 과정에서 접속 기록·페이지 조회·대략적인 지역 등이 쿠키를 통해 익명으로 집계될 수 있습니다.</li>'
        '<li><b>광고</b>: 이 사이트에는 Google AdSense 등 제3자 광고가 게재될 수 있습니다. Google을 포함한 제3자 광고 사업자는 쿠키를 사용해 이용자의 이전 방문 기록을 기반으로 광고를 게재할 수 있습니다. '
        'Google의 광고 쿠키 사용을 중지하려면 <a href="https://adssettings.google.com" target="_blank" rel="noopener">Google 광고 설정</a>에서 설정할 수 있으며, 자세한 내용은 <a href="https://policies.google.com/technologies/partner-sites" target="_blank" rel="noopener">Google의 파트너 사이트 데이터 사용 안내</a>를 참고하세요.</li>'
        '<li><b>로컬 저장 항목</b>: 마지막으로 선택한 지역·면적과 관심 단지 목록이 브라우저에 저장됩니다.</li>'
        '</ul></section>',

        '<section class="card about" id="disclaimer"><h2>면책 고지</h2>'
        '<p>이 서비스의 모든 정보는 국토교통부 공개자료를 정리한 참고 자료이며, 투자 권유나 법률·세무·대출 상담이 아닙니다. '
        '데이터의 정확성·완전성·최신성을 보장하지 않으며, 신고 지연·정정·해제 등으로 원본과 차이가 있을 수 있습니다. '
        '매매·대출·세금 등 중요한 결정은 반드시 국토교통부 실거래가 공개시스템의 원본과 전문가 상담을 확인하시기 바랍니다. '
        '이 서비스 이용으로 발생한 손실에 대해 운영자는 책임을 지지 않습니다.</p>'
        '<p>거래 정보의 저작권은 원 데이터를 제공한 국토교통부 및 공공데이터포털에 있으며, 이 사이트는 이를 정리·요약해 보여 줍니다.</p>'
        '</section>',

        '<section class="card about" id="contact"><h2>문의</h2>'
        + contact_block +
        '</section>',
    ]
    jsonld = breadcrumb_ld([
        (SITE_TITLE, SITE_URL + "/"),
        ("서비스 소개", canonical),
    ])
    return PAGE_SHELL.substitute(
        ga=ga_html(),
        title=e(title),
        desc=e(desc),
        canonical=canonical,
        site_title=e(SITE_TITLE),
        og_title=e(title),
        og_image=OG_IMAGE,
        css=CSS,
        jsonld=jsonld_safe(jsonld),
        header=header_html(depth),
        main="\n".join(parts),
        footer=footer_html(depth, year),
    )


# --------------------------------------------------------------------------- #
# sitemap.xml
# --------------------------------------------------------------------------- #
def build_sitemap(as_of: str, codes: list) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]

    def add(loc, changefreq, priority):
        lines.extend([
            "  <url>",
            f"    <loc>{loc}</loc>",
            f"    <lastmod>{as_of}</lastmod>",
            f"    <changefreq>{changefreq}</changefreq>",
            f"    <priority>{priority}</priority>",
            "  </url>",
        ])

    add(SITE_URL + "/", "daily", "1.0")
    add(SITE_URL + "/regions/", "daily", "0.8")
    for code in codes:
        add(f"{SITE_URL}/regions/{code}/", "daily", "0.7")
    add(SITE_URL + "/about.html", "monthly", "0.3")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    if not INDEX_PATH.is_file():
        print(f"missing: {INDEX_PATH}", file=sys.stderr)
        return 1
    idx = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    meta = idx["meta"]
    totals = idx.get("totals") or {}
    regions = idx["regions"]
    as_of = meta["asOfDate"]
    daily_date = meta.get("dailyDate") or as_of
    window_days = int(meta.get("recentWindowDays") or 45)

    outputs = {}  # rel path (str) -> html text
    models = []
    warnings = []
    for reg in regions:
        code = reg["code"]
        fpath = REGIONS_DATA_DIR / f"{code}.json"
        if not fpath.is_file():
            print(f"missing region data: {fpath}", file=sys.stderr)
            return 1
        payload = json.loads(fpath.read_text(encoding="utf-8"))
        m = build_model(reg, payload, as_of, daily_date, window_days)
        # data/index.json 요약 통계와 교차 검증(문자열 표기 차이만 무시하고 값이 같아야 함)
        st = reg.get("stats") or {}
        checks = {
            "deals": (m["total"], st.get("deals")),
            "complexes": (m["complexes"], st.get("complexes")),
            "recentDeals": (m["recent_n"], st.get("recentDeals")),
            "newHigh": (m["new_high_n"], st.get("newHigh")),
            "drop": (m["drop_n"], st.get("drop")),
            "dailyDeals": (m["daily_n"], st.get("dailyDeals")),
            "dailyNewHigh": (m["daily_new_high_n"], st.get("dailyNewHigh")),
            "jeonseDeals": (m["jeonse_matched"], st.get("jeonseDeals")),
        }
        if st:
            for k, (mine, theirs) in checks.items():
                if theirs is not None and mine != theirs:
                    warnings.append(f"{code} {k}: computed={mine} index={theirs}")
            if st.get("avgJeonseRate") is not None and m["jeonse_rate"] is not None and abs(float(st["avgJeonseRate"]) - m["jeonse_rate"]) > 0.051:
                warnings.append(f"{code} avgJeonseRate: computed={m['jeonse_rate']} index={st['avgJeonseRate']}")
        models.append(m)
        html_text = render_region(m, regions, meta, st)
        outputs[f"regions/{code}/index.html"] = html_text

    outputs["regions/index.html"] = render_hub(models, meta, totals)
    outputs["about.html"] = render_about(meta, totals)
    sitemap = build_sitemap(as_of, [r["code"] for r in regions])

    # 개인 식별 문자열 검사(사이트맵 포함)
    all_texts = list(outputs.items()) + [("sitemap.xml", sitemap)]
    banned_hits = []
    for path, text in all_texts:
        low = text.lower()
        for tok in BANNED_TOKENS:
            if tok.lower() in low:
                banned_hits.append((path, tok))
    if banned_hits:
        for path, tok in banned_hits[:30]:
            print(f"BANNED token {tok!r} in {path}", file=sys.stderr)
        print(f"aborted: {len(banned_hits)} banned token hits — nothing written", file=sys.stderr)
        return 1

    # 쓰기
    OUT_REGIONS_DIR.mkdir(parents=True, exist_ok=True)
    for rel, text in outputs.items():
        p = ROOT / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    SITEMAP_PATH.write_text(sitemap, encoding="utf-8")

    n_region_pages = len(regions)
    url_count = sitemap.count("<url>")
    total_bytes = sum(len(t.encode("utf-8")) for t in outputs.values()) + len(sitemap.encode("utf-8"))
    print(f"generated: {len(outputs)} html + sitemap.xml ({total_bytes/1024:.0f} KB)")
    print(f"  region pages: {n_region_pages}  hub: regions/index.html  about: about.html")
    print(f"  sitemap urls: {url_count}")
    print(f"  asOf: {as_of}  dailyDate: {daily_date}  windowDays: {window_days}")
    if warnings:
        print(f"warnings ({len(warnings)}):")
        for w in warnings[:20]:
            print("  - " + w)
    else:
        print("index.json stats cross-check: all matched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
