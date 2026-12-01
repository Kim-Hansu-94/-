"""리포트 작성용 1차 자료 수집 (종목 하나, 수동/푸시 실행 전용).

SMIC 리포트 방식(상향식 P×Q 추정 + 멀티플 밸류에이션)에 필요한 원자료를 모은다.
작업 컨테이너는 DART 키가 없어 여기(GitHub Actions)서만 돈다.

저장소가 공개라 **로그에 키·URL을 절대 찍지 않는다** — requests 예외 메시지에는
쿼리스트링(crtfc_key)이 들어 있으므로 예외는 타입과 상태 코드만 남긴다.

판정하지 않고 본 값을 그대로 저장한다(CLAUDE.md 보고 규칙). 응답이 왔다와
맞는 값이다는 다르므로, 네이버 52주 고가는 일봉에서 직접 다시 잰 값과 나란히 둔다.

실행: python -m src.report_collect [종목코드]   (기본 000660)
결과: pipeline/report_data/<종목코드>/*
"""

from __future__ import annotations

import ast
import datetime as dt
import io
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from src.dart_fundamentals import _BASE as DART_BASE
from src.dart_fundamentals import _load_corp_codes
from src.naver_api import HEADERS as NAVER_HEADERS

PAUSE = 0.6
OUT_ROOT = Path(__file__).resolve().parent.parent / "report_data"
REPORT_CODES = {"11013": "1분기", "11012": "반기", "11014": "3분기", "11011": "사업보고서"}


def _err(exc: Exception) -> str:
    """예외를 키가 안 새는 한 줄로. requests의 str(exc)에는 URL이 들어 있다."""
    resp = getattr(exc, "response", None)
    status = f" status={resp.status_code}" if resp is not None else ""
    return f"{type(exc).__name__}{status}"


def _save(out: Path, name: str, data) -> None:
    path = out / name
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  저장 {name} ({path.stat().st_size:,}B)")


def collect_naver(code: str, out: Path) -> None:
    print("\n[1] 네이버 — 종목 스냅샷")
    resp = requests.get(f"https://m.stock.naver.com/api/stock/{code}/integration",
                        headers=NAVER_HEADERS, timeout=20)
    print(f"  status={resp.status_code} chars={len(resp.text)}")
    resp.raise_for_status()
    d = resp.json()
    keep = {k: d.get(k) for k in ("stockName", "itemCode", "totalInfos", "consensusInfo",
                                  "researches", "industryCode", "industryCompareInfo",
                                  "irScheduleInfo", "description")}
    _save(out, "naver_snapshot.json", keep)
    time.sleep(PAUSE)

    # 52주 고가·저가가 전일 종가와 어긋나 보였다 → 일봉에서 직접 다시 잰다.
    end = dt.date.today()
    start = end - dt.timedelta(days=400)
    url = ("https://api.finance.naver.com/siseJson.naver"
           f"?symbol={code}&requestType=1&startTime={start:%Y%m%d}&endTime={end:%Y%m%d}&timeframe=day")
    r = requests.get(url, headers=NAVER_HEADERS, timeout=20)
    print(f"  siseJson status={r.status_code} chars={len(r.text)}")
    r.raise_for_status()
    rows = ast.literal_eval(re.sub(r"\s+", "", r.text))
    head, bars = rows[0], rows[1:]
    print(f"  일봉 {len(bars)}봉 {bars[0][0]}~{bars[-1][0]} 열={head}")
    cutoff = (end - dt.timedelta(days=365)).strftime("%Y%m%d")
    last52 = [b for b in bars if b[0] >= cutoff]
    hi = max(last52, key=lambda b: b[2])
    lo = min(last52, key=lambda b: b[3])
    summary = {
        "bars": len(bars), "first": bars[0][0], "last": bars[-1][0],
        "last_close": bars[-1][4],
        "high_52w_recomputed": {"date": hi[0], "high": hi[2], "close": hi[4]},
        "low_52w_recomputed": {"date": lo[0], "low": lo[3], "close": lo[4]},
        "naver_totalInfos_52w": {x["code"]: x["value"] for x in d.get("totalInfos", [])
                                 if x.get("code") in ("highPriceOf52Weeks", "lowPriceOf52Weeks",
                                                      "lastClosePrice")},
    }
    print("  52주 재계산:", json.dumps(summary, ensure_ascii=False))
    _save(out, "price_check.json", summary)
    _save(out, "daily_bars.json", {"columns": head, "bars": bars})
    time.sleep(PAUSE)


def _dart_get(path: str, key: str, **params) -> dict:
    resp = requests.get(f"{DART_BASE}/{path}", params={"crtfc_key": key, **params}, timeout=30)
    resp.raise_for_status()
    return resp.json()


def collect_dart(code: str, out: Path, key: str) -> None:
    print("\n[2] DART — 재무·공시·사업보고서")
    corp = _load_corp_codes(key).get(code)
    print(f"  corp_code={corp}")
    if not corp:
        return
    this_year = dt.date.today().year

    fin: dict = {}
    for year in range(this_year - 3, this_year + 1):
        for rc, label in REPORT_CODES.items():
            try:
                body = _dart_get("fnlttSinglAcnt.json", key, corp_code=corp,
                                 bsns_year=str(year), reprt_code=rc)
            except Exception as exc:  # noqa: BLE001
                print(f"  {year} {label}: 실패 {_err(exc)}")
                continue
            status = body.get("status")
            rows = [r for r in (body.get("list") or []) if r.get("fs_div") == "CFS"]
            print(f"  {year} {label}: status={status} CFS행={len(rows)}")
            if rows:
                fin[f"{year}_{rc}_{label}"] = [
                    {k: r.get(k) for k in ("account_nm", "thstrm_amount", "thstrm_add_amount",
                                          "frmtrm_amount", "frmtrm_add_amount", "thstrm_nm",
                                          "thstrm_dt", "bfefrmtrm_amount", "sj_nm")} for r in rows]
            time.sleep(PAUSE)
    _save(out, "dart_financials.json", fin)

    end = dt.date.today()
    bgn = (end - dt.timedelta(days=548)).strftime("%Y%m%d")
    listing: dict = {}
    for ty, label in (("A", "정기공시"), ("I", "거래소공시")):
        body = _dart_get("list.json", key, corp_code=corp, pblntf_ty=ty, bgn_de=bgn,
                         end_de=end.strftime("%Y%m%d"), page_count=100)
        rows = body.get("list") or []
        print(f"  공시 {label}: status={body.get('status')} total={body.get('total_count')} 이번 페이지={len(rows)}")
        listing[ty] = [{k: r.get(k) for k in ("rcept_dt", "report_nm", "rcept_no")} for r in rows]
        time.sleep(PAUSE)
    _save(out, "dart_disclosures.json", listing)

    # 잠정실적·IR 개최 공시 본문 — 분기 실적 수치와 IR 자료 위치가 여기 있을 수 있다.
    for kind in ("잠정", "기업설명회"):
        for r in [r for r in listing.get("I", []) if kind in r["report_nm"]][:2]:
            try:
                d = requests.get(f"{DART_BASE}/document.xml",
                                 params={"crtfc_key": key, "rcept_no": r["rcept_no"]}, timeout=60)
                d.raise_for_status()
                with zipfile.ZipFile(io.BytesIO(d.content)) as zf:
                    raw = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in zf.namelist())
                body = re.sub(r"\s+", " ", BeautifulSoup(raw, "html.parser").get_text(" "))
                print(f"  {r['rcept_dt']} {r['report_nm'].strip()}: {len(body):,}자")
                print(f"    앞 600자: {body[:600]}")
                _save(out, f"disclosure_{r['rcept_dt']}_{r['rcept_no']}.txt", body)
            except Exception as exc:  # noqa: BLE001
                print(f"  {r['rcept_no']} 본문 실패: {_err(exc)}")
            time.sleep(PAUSE)

    annual = next((r for r in listing.get("A", []) if "사업보고서" in r["report_nm"]
                   and "정정" not in r["report_nm"]), None)
    print(f"  최신 사업보고서: {annual}")
    if not annual:
        return
    doc = requests.get(f"{DART_BASE}/document.xml",
                       params={"crtfc_key": key, "rcept_no": annual["rcept_no"]}, timeout=60)
    print(f"  document.xml status={doc.status_code} bytes={len(doc.content):,}")
    doc.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(doc.content)) as zf:
        names = zf.namelist()
        print(f"  zip 파일 {names}")
        # 사업보고서 본문이 파일 여럿에 나뉘어 있다(첫 파일은 표지·감사보고서 쪽이었다) → 전부 이어 붙인다.
        raw = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in names)
    text = re.sub(r"[ \t]+", " ", BeautifulSoup(raw, "html.parser").get_text("\n"))
    text = re.sub(r"\n\s*\n+", "\n", text)
    print(f"  본문 {len(text):,}자")
    # 'II. 사업의 내용' ~ 'III. 재무에 관한 사항' (목차 줄이 아니라 본문 시작을 잡으려고 마지막 후보 사용)
    starts = [m.start() for m in re.finditer(r"II\.\s*사업의\s*내용", text)]
    ends = [m.start() for m in re.finditer(r"III\.\s*재무에\s*관한\s*사항", text)]
    print(f"  사업의 내용 시작 후보 {len(starts)}개, 끝 후보 {len(ends)}개")
    # 목차에도 같은 제목이 있고 본문 뒤쪽에도 같은 문구가 나온다 → (시작, 그 뒤 첫 끝) 쌍 중 가장 긴 구간이 본문이다.
    pairs = [(s, next((e for e in ends if e > s), None)) for s in starts]
    pairs = [(s, e) for s, e in pairs if e]
    if pairs:
        s, e = max(pairs, key=lambda p: p[1] - p[0])
        print(f"  사업의 내용 구간 {s:,}~{e:,} ({e - s:,}자)")
        _save(out, "business_section.txt", text[s:e])
        return
    _save(out, "business_report_full.txt", text)


def main() -> None:
    code = sys.argv[1] if len(sys.argv) > 1 else "000660"
    out = OUT_ROOT / code
    out.mkdir(parents=True, exist_ok=True)
    print(f"종목코드 {code} → {out}")
    for label, fn in (("naver", lambda: collect_naver(code, out)),
                      ("dart", lambda: collect_dart(code, out, os.environ["DART_API_KEY"])
                       if os.environ.get("DART_API_KEY") else print("\n[2] DART_API_KEY 미설정 — 건너뜀"))):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 — 한 소스가 죽어도 나머지는 본다
            print(f"\n!! {label} 실패: {_err(exc)}")


if __name__ == "__main__":
    main()
