#!/usr/bin/env python3
"""갈아타기 갭 매칭(#gap) 탭용 경량 요약 data/gap-summary.json 생성.

- 입력: data/index.json + data/regions/*.json (수도권 83개 지역)
- 범위: 기준일(asOfDate) 기준 최근 91일(약 3개월) 매매 거래
- 묶음: 단지(aptSeq) x 면적밴드, 거래 3건 이상만
- 값: 3개월 중위가(median) 메인, 평균가(avg) 보조, 거래건수(n), 대표 면적버킷(bucket=floor(area) 최빈값)
- 표준 라이브러리만 사용, 같은 입력이면 같은 출력(멱등).

사용: python3 build_gap_summary.py
"""
import datetime
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
REGIONS_DIR = os.path.join(DATA_DIR, "regions")
INDEX_PATH = os.path.join(DATA_DIR, "index.json")
OUT_PATH = os.path.join(DATA_DIR, "gap-summary.json")

WINDOW_DAYS = 91          # 기존 index.html cut3m(기준일 -91일)과 동일
MIN_GROUPS = 3            # 단지x밴드 그룹 최소 거래 건수

# 면적 밴드 (전용면적 ㎡). 경계는 '이하' 기준으로 위에서부터 차례로 판정.
BANDS = [
    {"key": "small", "label": "소형", "max": 55, "over85": False},
    {"key": "59", "label": "59㎡", "max": 66, "over85": False},
    {"key": "74", "label": "74㎡", "max": 79, "over85": False},
    {"key": "84", "label": "84㎡", "max": 89, "over85": False},
    {"key": "101", "label": "101㎡", "max": 105, "over85": True},
    {"key": "114", "label": "114㎡", "max": 135, "over85": True},
    {"key": "136", "label": "136㎡+", "max": None, "over85": True},
]
BAND_ORDER = {b["key"]: i for i, b in enumerate(BANDS)}


def band_of(area):
    for b in BANDS:
        if b["max"] is None or area <= b["max"]:
            return b["key"]
    return "136"


def round_half_up(x):
    """양수 반올림(사사오입). Python round()의 짝수 반올림과 다르게 전통 반올림."""
    return int(x + 0.5)


def median_int(values):
    v = sorted(values)
    n = len(v)
    if n % 2 == 1:
        return round_half_up(v[n // 2])
    return round_half_up((v[n // 2 - 1] + v[n // 2]) / 2.0)


def avg_int(values):
    return round_half_up(sum(values) / float(len(values)))


def build():
    with open(INDEX_PATH, "r", encoding="utf-8") as f:
        index = json.load(f)
    meta = index.get("meta", {})
    as_of = meta.get("asOfDate")
    if not as_of:
        sys.exit("data/index.json 에 meta.asOfDate 가 없습니다")
    as_of_d = datetime.date.fromisoformat(as_of)
    cut = (as_of_d - datetime.timedelta(days=WINDOW_DAYS)).isoformat()

    regions_meta = {}
    for r in index.get("regions", []):
        regions_meta[r["code"]] = {"name": r.get("name", ""), "short": r.get("short", ""), "city": r.get("city", "")}

    # (aptSeq, band) -> {"name", "dong", "region", "prices": [], "areas": {}}
    groups = {}
    files = sorted(glob.glob(os.path.join(REGIONS_DIR, "*.json")))
    for fp in files:
        with open(fp, "r", encoding="utf-8") as f:
            reg = json.load(f)
        reg_code = (reg.get("region") or {}).get("code", "") or os.path.splitext(os.path.basename(fp))[0]
        for apt in reg.get("apartments", []):
            apt_id = str(apt.get("aptSeq") or apt.get("id") or "")
            if not apt_id:
                continue
            name = apt.get("name", "")
            dong = apt.get("dong", "")
            region = apt.get("region") or reg_code
            for d in apt.get("deals", []):
                if d.get("canceled"):
                    continue
                date = d.get("date", "")
                if not date or date < cut or date > as_of:
                    continue
                try:
                    price = float(d.get("price"))
                    area = float(d.get("area"))
                except (TypeError, ValueError):
                    continue
                if price <= 0 or area <= 0:
                    continue
                band = band_of(area)
                key = (apt_id, band)
                g = groups.get(key)
                if g is None:
                    g = groups[key] = {"id": apt_id, "name": name, "dong": dong, "region": region,
                                       "band": band, "prices": [], "areas": {}}
                g["prices"].append(price)
                fl = int(area)  # index.html prepareApt: bucket = Math.floor(area)
                g["areas"][fl] = g["areas"].get(fl, 0) + 1

    items = []
    for g in groups.values():
        n = len(g["prices"])
        if n < MIN_GROUPS:
            continue
        # 대표 면적버킷: 최빈값(동률이면 작은 면적)
        bucket = sorted(g["areas"].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        items.append({
            "id": g["id"],
            "name": g["name"],
            "dong": g["dong"],
            "region": g["region"],
            "band": g["band"],
            "median": median_int(g["prices"]),
            "avg": avg_int(g["prices"]),
            "n": n,
            "bucket": bucket,
        })

    items.sort(key=lambda it: (it["region"], it["name"], BAND_ORDER[it["band"]], it["id"]))

    out = {
        "schemaVersion": 1,
        "asOfDate": as_of,
        "windowDays": WINDOW_DAYS,
        "windowLabel": "최근 3개월 (%s ~ %s)" % (cut.replace("-", "."), as_of.replace("-", ".")),
        "minGroups": MIN_GROUPS,
        "totalGroups": len(items),
        "totalDeals": sum(it["n"] for it in items),
        "bands": [{"key": b["key"], "label": b["label"], "max": b["max"], "over85": b["over85"]} for b in BANDS],
        "regions": regions_meta,
        "items": items,
    }
    return out


def main():
    out = build()
    tmp = OUT_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    os.replace(tmp, OUT_PATH)
    size = os.path.getsize(OUT_PATH)
    import gzip
    with open(OUT_PATH, "rb") as f:
        gz = len(gzip.compress(f.read(), 9))
    print("wrote %s" % OUT_PATH)
    print("asOfDate=%s %s" % (out["asOfDate"], out["windowLabel"]))
    print("totalGroups=%d totalDeals=%d raw=%d bytes gzip=%d bytes" % (out["totalGroups"], out["totalDeals"], size, gz))


if __name__ == "__main__":
    main()
