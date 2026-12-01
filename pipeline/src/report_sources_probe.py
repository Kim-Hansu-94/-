"""리포트 작성용 1차 자료 소스 진단 (수동/푸시 실행 전용).

질문은 두 개다.
  1) 어닝콜 발언·IR 자료를 네이버에서 구할 수 있는가 (국내 005930, 미국 AAPL)
  2) 그게 안 되면 공시(DART 공정공시·IR 개최 공시, SEC 8-K Item 2.02 첨부)로 대신할 수 있는가

작업 컨테이너는 네이버·DART가 막혀 있어 여기(GitHub Actions)서만 확인된다
(kr_market_extras_probe.py와 같은 이유). **판정하지 않고 본 것을 그대로 찍는다** —
상태 코드·글자 수·키 목록·키워드가 걸린 문맥을 인용해야 "응답이 왔다"와
"원하는 자료가 있다"를 구분할 수 있다(CLAUDE.md 보고 규칙).

SEC는 요청자에 연락처가 든 User-Agent를 요구한다(없으면 www.sec.gov가 403
"Undeclared Automated Tool"). 값은 저장소 변수 SEC_USER_AGENT에서 읽고,
**저장소가 공개라 로그에 값을 절대 찍지 않는다**(설정 여부만 찍는다).
"""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import time
import zipfile

import requests
from bs4 import BeautifulSoup

from src.dart_fundamentals import _BASE as DART_BASE
from src.dart_fundamentals import _load_corp_codes
from src.naver_api import HEADERS as NAVER_HEADERS

KR_CODE = "005930"  # 삼성전자
US_TICKER = "AAPL"
US_NAVER_CODE = "AAPL.O"
APPLE_CIK = "0000320193"

KEYWORDS = (
    "IR", "기업설명회", "컨퍼런스콜", "컨콜", "실적발표", "잠정",
    "Earnings", "earnings call", "Conference Call", "conference call",
    "transcript", "Transcript", "webcast",
)

PAUSE = 1.0  # 천천히 두드릴 것 (CLAUDE.md 알려진 이슈 (e))


def _hits(text: str, limit: int = 3) -> list[str]:
    """키워드별 등장 횟수와 앞뒤 문맥 몇 개를 돌려준다."""
    out = []
    for kw in KEYWORDS:
        idx = [m.start() for m in re.finditer(re.escape(kw), text)]
        if not idx:
            continue
        ctx = []
        for i in idx[:limit]:
            snippet = text[max(0, i - 40): i + len(kw) + 40].replace("\n", " ")
            ctx.append(snippet.strip())
        out.append(f"    '{kw}' {len(idx)}회: " + " | ".join(ctx))
    return out


def _probe_url(label: str, url: str, *, headers: dict, encoding: str | None = None) -> str | None:
    print(f"\n[{label}] {url}")
    try:
        resp = requests.get(url, headers=headers, timeout=20)
    except Exception as exc:  # noqa: BLE001 — 진단이라 사유만 남기고 계속
        print(f"  요청 실패: {type(exc).__name__}: {exc}")
        return None
    if encoding:
        resp.encoding = encoding
    text = resp.text or ""
    ctype = resp.headers.get("content-type", "")
    print(f"  status={resp.status_code} chars={len(text)} content-type={ctype}")
    if "json" in ctype:
        try:
            payload = resp.json()
            if isinstance(payload, dict):
                print(f"  최상위 키: {list(payload.keys())[:30]}")
            elif isinstance(payload, list):
                print(f"  리스트 길이 {len(payload)}; 첫 원소 키: "
                      f"{list(payload[0].keys())[:20] if payload and isinstance(payload[0], dict) else '-'}")
        except ValueError:
            print("  content-type은 json인데 파싱 실패")
    else:
        plain = BeautifulSoup(text, "html.parser").get_text(" ", strip=True) if "<" in text[:500] else text
        print(f"  본문 텍스트 앞 200자: {plain[:200]}")
        text = plain
    hits = _hits(text)
    print("  키워드: " + ("없음" if not hits else ""))
    for line in hits:
        print(line)
    time.sleep(PAUSE)
    return text


def probe_naver() -> None:
    print("=" * 70)
    print("1. 네이버 — 어닝콜·IR 자료가 있는가")
    print("=" * 70)
    kr = [
        ("KR 통합", f"https://m.stock.naver.com/api/stock/{KR_CODE}/integration", None),
        ("KR 증권사 리포트 목록",
         f"https://finance.naver.com/research/company_list.naver?searchType=itemCode&itemCode={KR_CODE}", "utf-8"),
        ("KR 공시 목록", f"https://finance.naver.com/item/news_notice.naver?code={KR_CODE}", "euc-kr"),
        ("KR WISEreport 기업개요",
         f"https://navercomp.wisereport.co.kr/v2/company/c1010001.aspx?cmp_cd={KR_CODE}", None),
    ]
    us = [
        ("US basic", f"https://api.stock.naver.com/stock/{US_NAVER_CODE}/basic", None),
        ("US integration", f"https://api.stock.naver.com/stock/{US_NAVER_CODE}/integration", None),
        ("US 뉴스", f"https://m.stock.naver.com/api/news/stock/{US_NAVER_CODE}?pageSize=10", None),
    ]
    for label, url, enc in kr + us:
        _probe_url(label, url, headers=NAVER_HEADERS, encoding=enc)
    _dump_naver_fields()
    _dump_research_rows()


def _show(label: str, value, limit: int = 700) -> None:
    text = json.dumps(value, ensure_ascii=False)
    print(f"  {label} ({len(text)}자): {text[:limit]}")


def _dump_naver_fields() -> None:
    print("\n-- 네이버 응답 안의 IR·리포트 관련 필드 원문 --")
    kr = requests.get(f"https://m.stock.naver.com/api/stock/{KR_CODE}/integration",
                      headers=NAVER_HEADERS, timeout=20).json()
    for key in ("irScheduleInfo", "researches", "shareholdersMeetingInfo"):
        _show(f"KR {key}", kr.get(key))
    time.sleep(PAUSE)
    us = requests.get(f"https://api.stock.naver.com/stock/{US_NAVER_CODE}/integration",
                      headers=NAVER_HEADERS, timeout=20).json()
    for key in ("reports", "summaries", "corporateOverview"):
        _show(f"US {key}", us.get(key))
    time.sleep(PAUSE)


def _dump_research_rows() -> None:
    print("\n-- 네이버 증권사 리포트 목록 (삼성전자) 첫 5행 --")
    resp = requests.get(
        f"https://finance.naver.com/research/company_list.naver?searchType=itemCode&itemCode={KR_CODE}",
        headers=NAVER_HEADERS, timeout=20)
    soup = BeautifulSoup(resp.content, "html.parser")
    rows = [tr for tr in soup.select("table.type_1 tr") if tr.select("td")]
    print(f"  표 행 {len(rows)}개")
    shown = 0
    for tr in rows:
        cells = [td.get_text(" ", strip=True) for td in tr.select("td")]
        links = [a.get("href") for a in tr.select("a") if a.get("href")]
        if len(cells) < 3:
            continue
        print(f"  {cells} links={links[:3]}")
        shown += 1
        if shown >= 5:
            break
    time.sleep(PAUSE)


def probe_dart() -> None:
    print("\n" + "=" * 70)
    print("2. DART — 삼성전자 최근 1년 거래소공시 중 IR·잠정실적 공시")
    print("=" * 70)
    key = os.environ.get("DART_API_KEY")
    if not key:
        print("DART_API_KEY 미설정 — 건너뜀")
        return
    corp = _load_corp_codes(key).get(KR_CODE)
    print(f"corp_code={corp}")
    if not corp:
        return
    end = dt.date.today()
    params = {
        "crtfc_key": key, "corp_code": corp, "pblntf_ty": "I",
        "bgn_de": (end - dt.timedelta(days=365)).strftime("%Y%m%d"),
        "end_de": end.strftime("%Y%m%d"), "page_count": 100,
    }
    resp = requests.get(f"{DART_BASE}/list.json", params=params, timeout=30)
    data = resp.json()
    rows = data.get("list") or []
    print(f"status={data.get('status')} message={data.get('message')} total={data.get('total_count')} 이번 페이지={len(rows)}")
    names = sorted({r.get("report_nm", "").strip() for r in rows})
    print(f"공시 제목 종류 {len(names)}개: {names[:40]}")
    ir_rows = [r for r in rows if re.search(r"설명회|IR|잠정|공정공시", r.get("report_nm", ""))]
    print(f"IR/잠정/공정공시 관련 {len(ir_rows)}건 (최신 10건):")
    for r in ir_rows[:10]:
        print(f"  {r.get('rcept_dt')} {r.get('report_nm')} rcept_no={r.get('rcept_no')}")
    for kind in ("기업설명회", "잠정"):
        row = next((r for r in ir_rows if kind in r.get("report_nm", "")), None)
        if not row:
            continue
        rcp = row.get("rcept_no")
        print(f"\n-- DART {row.get('report_nm').strip()} ({rcp}) 본문 --")
        doc = requests.get(f"{DART_BASE}/document.xml", params={"crtfc_key": key, "rcept_no": rcp}, timeout=30)
        print(f"  document.xml status={doc.status_code} bytes={len(doc.content)}")
        try:
            with zipfile.ZipFile(io.BytesIO(doc.content)) as zf:
                for name in zf.namelist():
                    raw = zf.read(name).decode("utf-8", errors="replace")
                    plain = re.sub(r"\s+", " ", BeautifulSoup(raw, "html.parser").get_text(" "))
                    print(f"  [{name}] {len(plain)}자: {plain[:900]}")
        except zipfile.BadZipFile:
            print(f"  zip 아님: {doc.text[:200]}")
        time.sleep(PAUSE)
        viewer = requests.get(f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}",
                              headers={"User-Agent": NAVER_HEADERS["User-Agent"]}, timeout=20)
        vs = BeautifulSoup(viewer.text, "html.parser")
        opts = [o.get_text(" ", strip=True) for o in vs.select("select option")]
        print(f"  뷰어 select 옵션(첨부 목록 후보): {opts[:20]}")
        time.sleep(PAUSE)


def probe_sec() -> None:
    print("\n" + "=" * 70)
    print("3. SEC — Apple 최근 실적 8-K(Item 2.02) 첨부가 보도자료인가")
    print("=" * 70)
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    print(f"SEC_USER_AGENT 설정 여부: {'설정됨' if ua else '미설정'} (값은 공개 로그라 찍지 않음)")
    if not ua:
        return
    headers = {"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}
    print(f"User-Agent 형태: 길이 {len(ua)}, '@' 포함={'@' in ua}, 공백 포함={' ' in ua}")
    sub = requests.get(f"https://data.sec.gov/submissions/CIK{APPLE_CIK}.json", headers=headers, timeout=30)
    print(f"submissions status={sub.status_code}")
    if sub.status_code != 200:
        body = re.sub(r"\s+", " ", BeautifulSoup(sub.text, "html.parser").get_text(" "))
        print(f"  본문 앞 400자: {body[:400]}")
        return
    recent = sub.json()["filings"]["recent"]
    target = None
    for i, form in enumerate(recent["form"]):
        if form == "8-K" and "2.02" in recent["items"][i]:
            target = (recent["accessionNumber"][i], recent["filingDate"][i], recent["items"][i])
            break
    print(f"최신 실적 8-K: {target}")
    if not target:
        return
    acc = target[0].replace("-", "")
    cik_int = str(int(APPLE_CIK))
    base = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc}"
    time.sleep(PAUSE)
    idx = requests.get(f"{base}/index.json", headers=headers, timeout=30)
    print(f"index.json status={idx.status_code} chars={len(idx.text)}")
    if idx.status_code != 200:
        print(f"  본문 앞 200자: {idx.text[:200]}")
        return
    items = idx.json()["directory"]["item"]
    for it in items:
        print(f"  파일: {it['name']} size={it.get('size')}")
    ex = [it["name"] for it in items if re.search(r"ex-?99", it["name"], re.I)]
    for name in ex[:2]:
        time.sleep(PAUSE)
        _probe_url(f"8-K 첨부 {name}", f"{base}/{name}", headers=headers)


def main() -> None:
    for step in (probe_naver, probe_dart, probe_sec):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 — 한 소스가 죽어도 나머지는 본다
            print(f"\n!! {step.__name__} 실패: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
