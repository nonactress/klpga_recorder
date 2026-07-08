#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
KLPGA 라이브 스코어보드/리더보드 녹화기 (MVP recorder)
=====================================================

설계 문서: KLPGA_라이브_크롤링_설계.md 기반.

핵심 원칙 (설계 §5):
  - "그 시각 사이트가 무엇을 말하고 있었는가"를 충실히 기록한다.
  - 가공/판정(버디·보기, 이벤트화, 하이라이트 선별)은 후속 마스터링 단계로 미룬다.
  - 원본에 가깝게 저장. 크롤러는 녹화기이지 분석기가 아니다.

출력 (설계 §5):
  파일: klpga_<gameCode>_R<round>_<날짜>.jsonl
  한 줄 = [KST_ISO_타임스탬프, 크롤결과]  (2-요소 배열)

사용 예:
  pip install requests beautifulsoup4
  python klpga_live_recorder.py --game-code 2026070003 --round 2
  python klpga_live_recorder.py --game-code 2026070003 --round 2 --interval 15 --once

의존성:
  - requests        (connect/read 타임아웃 분리, 재시도)
  - beautifulsoup4  (2.2MB 리더보드 HTML 프래그먼트 파싱)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

import requests

try:
    from bs4 import BeautifulSoup
except ImportError:
    sys.stderr.write(
        "[치명적] beautifulsoup4가 필요합니다.  pip install beautifulsoup4\n"
    )
    raise

# --------------------------------------------------------------------------- #
# 상수 / 설정
# --------------------------------------------------------------------------- #

BASE_URL = "https://klpga.co.kr"
EP_LEADERBOARD = "/load/leaderboard/roundLeaderboard"
EP_SHOT_TRACKER = "/ajax/leaderboard/getShotTracker"

# 설계 §2: 모든 요청 권장 헤더
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "X-Requested-With": "XMLHttpRequest",
}

KST = timezone(timedelta(hours=9))

# 설계 §4: 원본은 ~30초 배치. 15초 폴링 권장.
DEFAULT_INTERVAL = 15

# 설계 §6.2: 요청별 하드 타임아웃 + 재시도(backoff) 필수.
#   (connect_timeout, read_timeout) 을 분리한다. SSL UNEXPECTED_EOF/hang 대비.
CONNECT_TIMEOUT = 8.0
READ_TIMEOUT = 12.0
MAX_RETRIES = 3
BACKOFF_BASE = 1.5  # 초; 재시도 간 지수 백오프


def now_kst_iso() -> str:
    """수집 시점의 벽시계(KST, ISO-8601, 오프셋 포함). 유일한 시간축(설계 §5)."""
    return datetime.now(KST).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# 견고한 HTTP 클라이언트 (설계 §6.2)
# --------------------------------------------------------------------------- #

class HttpClient:
    """
    connect/read 타임아웃 분리 + 재시도(backoff)를 갖춘 얇은 POST 래퍼.
    실패해도 예외를 삼키고 (None, error_str)을 돌려주어 폴 루프가 멈추지 않게 한다.
    """

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)

    def post(self, path: str, data: Dict[str, str]) -> Tuple[Optional[requests.Response], Optional[str]]:
        url = BASE_URL + path
        last_err: Optional[str] = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resp = self.session.post(
                    url,
                    data=data,
                    timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                )
                resp.raise_for_status()
                return resp, None
            except requests.RequestException as e:
                last_err = f"{type(e).__name__}: {e}"
                if attempt < MAX_RETRIES:
                    time.sleep(BACKOFF_BASE ** attempt)
        return None, last_err


# --------------------------------------------------------------------------- #
# 리더보드 파서 (설계 §2.1 / §3.1)
# --------------------------------------------------------------------------- #

# 진행 표시(F/13H*/12:25*) 유도용 정규식 (data-attribute로 안 나오는 값 보완용)
RE_THRU_DISPLAY = re.compile(r"(F\b|\d{1,2}H\*?|\d{1,2}:\d{2}\*?)")

# "시작 전" 센티널 값. data-totunderpar/data-todayunderpar가 999면 아직 티오프 전.
NOT_STARTED_SENTINEL = "999"


def _attr(el, name: str) -> Optional[str]:
    # 주의: html.parser 는 속성명을 소문자화한다(_playerCode -> _playercode).
    # 따라서 원래 이름과 소문자 이름 둘 다 시도한다.
    v = el.get(name)
    if v is None:
        v = el.get(name.lower())
    if v is None:
        return None
    v = v.strip()
    return v or None


def parse_leaderboard(html: str) -> List[Dict[str, Any]]:
    """
    roundLeaderboard HTML 프래그먼트 -> 정규화 행 배열(설계 §3.1).

    실측 DOM 구조(설계 문서 가정과 다름, 2026-07-08 확인):
      <li class="table-drop" data-rank data-name data-totunderpar data-inghole
          data-todayunderpar data-score data-round1score..4score data-updown>
        <details><summary>
          <div id="btnDetail" _gameCode _playerCode _playerName _playerEngName
               _groupNo _playerImg _round _hole _level _ballModelText>
        </summary></details>
      </li>
    순위/점수는 data-attribute로 이미 구조화되어 있어 화면 텍스트 정규식 파싱이 불필요하다.
    단, 즐겨찾기(my-leaderboard, 숨김) 섹션에 동일 선수 행이 한 번 더 중복 렌더링되므로
    playerCode 기준으로 중복 제거한다.
    """
    soup = BeautifulSoup(html, "html.parser")
    rows: List[Dict[str, Any]] = []
    seen_codes: set = set()

    for li in soup.find_all("li", class_="table-drop"):
        # "즐겨찾기"(my-leaderboard) 섹션 행은 data-totunderpar 등이 갱신되지 않는
        # 플레이스홀더 값(0)을 담고 있어 스킵한다. 실데이터는 id 없는 메인 리스트 행에 있다.
        li_id = li.get("id") or ""
        if li_id.startswith("favoritItem"):
            continue

        detail_div = li.find(id="btnDetail")
        if detail_div is None:
            continue

        player_code = _attr(detail_div, "_playerCode")
        if not player_code or player_code in seen_codes:
            continue
        seen_codes.add(player_code)

        hole_raw = _attr(detail_div, "_hole")
        try:
            thru_hole = int(hole_raw) if hole_raw is not None else None
        except ValueError:
            thru_hole = None

        text = li.get_text(" ", strip=True)
        thru_display = None
        m = RE_THRU_DISPLAY.search(text)
        if m:
            thru_display = m.group(1)

        tot_under_par = _attr(li, "data-totunderpar")
        today_under_par = _attr(li, "data-todayunderpar")
        started = tot_under_par is not None and tot_under_par != NOT_STARTED_SENTINEL

        row: Dict[str, Any] = {
            "playerCode": player_code,
            "playerName": _attr(detail_div, "_playerName"),
            "playerEngName": _attr(detail_div, "_playerEngName"),
            "round": _attr(detail_div, "_round"),
            "thruHole": thru_hole,          # _hole 정수 = 가장 신뢰할 진행도 신호(설계 §2.1)
            "thruDisplay": thru_display,    # 화면 표시(F / 13H* / 12:25*)
            "groupNo": _attr(detail_div, "_groupNo"),
            "level": _attr(detail_div, "_level"),
            "ballModelText": _attr(detail_div, "_ballModelText"),
            "started": started,             # False면 아직 티오프 전 (totunderpar=999 센티널)
            "rank": _attr(li, "data-rank"),
            "totalUnderPar": tot_under_par if started else None,
            "todayUnderPar": today_under_par if started else None,
            "score": _attr(li, "data-score"),
            "roundScores": {
                "R1": _attr(li, "data-round1score"),
                "R2": _attr(li, "data-round2score"),
                "R3": _attr(li, "data-round3score"),
                "R4": _attr(li, "data-round4score"),
            },
            "updown": _attr(li, "data-updown"),
            "rawText": text,
        }
        rows.append(row)

    return rows


# --------------------------------------------------------------------------- #
# 샷 트래커 (설계 §2.2 / §3.2)
# --------------------------------------------------------------------------- #

def fetch_shot_tracker(
    client: HttpClient,
    game_code: str,
    round_no: str,
    hole: int,
    player_code: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """getShotTracker JSON 호출. 원본 JSON을 가공 없이 그대로 반환."""
    resp, err = client.post(
        EP_SHOT_TRACKER,
        {
            "gameCode": game_code,
            "round": round_no,
            "hole": str(hole),
            "playerCode": player_code,
        },
    )
    if err or resp is None:
        return None, err
    try:
        return resp.json(), None
    except ValueError as e:
        return None, f"JSON decode error: {e}"


# --------------------------------------------------------------------------- #
# 진행 감지 (설계 §6.1)
# --------------------------------------------------------------------------- #

def detect_advanced_players(
    prev: Optional[Dict[str, int]],
    curr: Dict[str, int],
) -> List[Tuple[str, int]]:
    """
    직전 스냅샷 대비 진행홀(_hole)이 오른 선수 식별.
    반환: [(playerCode, 새로 완료된 홀 번호), ...]
    - 완료 홀 = 이전 thruHole+1 .. 현재 thruHole 범위. 보통 1홀이지만
      폴 간격 사이 2홀 이상 진행됐을 수 있어 범위로 처리.
    첫 폴(prev=None)에서는 완료 홀을 유도할 수 없으므로 빈 리스트를 반환.
    """
    advanced: List[Tuple[str, int]] = []
    if prev is None:
        return advanced
    for pc, cur_hole in curr.items():
        old_hole = prev.get(pc)
        if old_hole is None:
            continue
        if cur_hole > old_hole:
            for h in range(old_hole + 1, cur_hole + 1):
                advanced.append((pc, h))
    return advanced


# --------------------------------------------------------------------------- #
# 메인 루프 (설계 §6.1)
# --------------------------------------------------------------------------- #

def build_thru_map(leaderboard: List[Dict[str, Any]]) -> Dict[str, int]:
    """playerCode -> thruHole(정수) 매핑. thruHole 없는 선수는 제외."""
    m: Dict[str, int] = {}
    for row in leaderboard:
        pc = row.get("playerCode")
        th = row.get("thruHole")
        if pc and isinstance(th, int):
            m[pc] = th
    return m


def all_finished(leaderboard: List[Dict[str, Any]]) -> bool:
    """모든 선수의 진행 표시가 'F'(종료)인지. 리더보드가 비어있으면 False."""
    if not leaderboard:
        return False
    for row in leaderboard:
        disp = (row.get("thruDisplay") or "")
        if not disp.startswith("F"):
            return False
    return True


def poll_once(
    client: HttpClient,
    game_code: str,
    round_no: str,
    prev_thru: Optional[Dict[str, int]],
    poll_shots: bool,
) -> Tuple[Dict[str, Any], Dict[str, int]]:
    """
    한 번의 폴 수행 -> (크롤결과 dict, 이번 thru_map).
    크롤결과는 설계 §5 스키마를 따른다.
    """
    errors: List[str] = []

    # 1) 리더보드
    resp, err = client.post(
        EP_LEADERBOARD,
        {"gameCode": game_code, "round": round_no},
    )
    leaderboard: List[Dict[str, Any]] = []
    lb_bytes = 0
    lb_ok = False
    if err or resp is None:
        errors.append(f"leaderboard: {err}")
    else:
        lb_bytes = len(resp.content)
        try:
            leaderboard = parse_leaderboard(resp.text)
            lb_ok = True
        except Exception as e:  # 파싱 실패도 폴을 멈추지 않는다
            errors.append(f"leaderboard parse: {type(e).__name__}: {e}")

    curr_thru = build_thru_map(leaderboard)

    # 2) 진행홀이 오른 선수의 완료 홀에 대해 샷 상세 수집
    shots: Dict[str, Any] = {}
    if poll_shots and lb_ok:
        advanced = detect_advanced_players(prev_thru, curr_thru)
        for player_code, hole in advanced:
            data, serr = fetch_shot_tracker(
                client, game_code, round_no, hole, player_code
            )
            if serr:
                errors.append(f"shot[{player_code}@{hole}]: {serr}")
                continue
            if data is None:
                continue
            # 원본 JSON을 그대로 보존 (holeInfo, shotTrackerList 포함)
            shots.setdefault(player_code, [])
            entry = {"hole": hole, "raw": data}
            shots[player_code].append(entry)

    crawl_result = {
        "gameCode": game_code,
        "round": round_no,
        "leaderboard": leaderboard,
        "shots": shots,
        "fetchMeta": {
            "lbBytes": lb_bytes,
            "lbOk": lb_ok,
            "errors": errors,
        },
    }
    return crawl_result, curr_thru


def run(
    game_code: str,
    round_no: str,
    interval: int,
    out_path: str,
    poll_shots: bool,
    once: bool,
    max_polls: Optional[int],
) -> None:
    client = HttpClient()
    prev_thru: Optional[Dict[str, int]] = None
    poll_count = 0

    print(f"[시작] gameCode={game_code} round={round_no} interval={interval}s")
    print(f"[출력] {out_path}")

    # append-only + 라인별 flush (설계 §6.2): 중간 크래시에도 데이터 보존
    with open(out_path, "a", encoding="utf-8") as f:
        while True:
            poll_count += 1
            ts = now_kst_iso()
            try:
                result, curr_thru = poll_once(
                    client, game_code, round_no, prev_thru, poll_shots
                )
            except Exception as e:
                # 어떤 예외에도 수집을 중단하지 않는다(설계 §6.2)
                result = {
                    "gameCode": game_code,
                    "round": round_no,
                    "leaderboard": [],
                    "shots": {},
                    "fetchMeta": {"lbBytes": 0, "lbOk": False,
                                  "errors": [f"poll fatal: {type(e).__name__}: {e}"]},
                }
                curr_thru = prev_thru or {}

            # [타임스탬프, 크롤결과] 한 줄 JSONL append + flush
            line = json.dumps([ts, result], ensure_ascii=False)
            f.write(line + "\n")
            f.flush()

            meta = result["fetchMeta"]
            n_players = len(result["leaderboard"])
            n_shot_players = len(result["shots"])
            status = "OK" if meta["lbOk"] else "FAIL"
            print(
                f"[{ts}] poll#{poll_count} {status} "
                f"players={n_players} shots_players={n_shot_players} "
                f"lbBytes={meta['lbBytes']} errors={len(meta['errors'])}"
            )
            if meta["errors"]:
                for e in meta["errors"]:
                    print(f"    ! {e}")

            prev_thru = curr_thru

            # 종료 조건
            if once:
                break
            if max_polls is not None and poll_count >= max_polls:
                print(f"[종료] max_polls={max_polls} 도달")
                break
            if meta["lbOk"] and all_finished(result["leaderboard"]):
                print("[종료] 모든 선수 thru=F (라운드 종료 추정)")
                break

            time.sleep(interval)

    print(f"[완료] 총 {poll_count} 폴 기록 -> {out_path}")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def default_out_path(game_code: str, round_no: str) -> str:
    date_str = datetime.now(KST).strftime("%Y%m%d")
    return f"klpga_{game_code}_R{round_no}_{date_str}.jsonl"


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        description="KLPGA 라이브 리더보드/샷 트래커 녹화기 (MVP)"
    )
    p.add_argument("--game-code", required=True, help="대회 식별자 (예: 2026070003)")
    p.add_argument("--round", required=True, dest="round_no", help="라운드 (예: 2)")
    p.add_argument("--interval", type=int, default=DEFAULT_INTERVAL,
                   help=f"폴링 주기(초). 기본 {DEFAULT_INTERVAL}")
    p.add_argument("--out", default=None, help="출력 JSONL 경로 (기본: 자동 생성)")
    p.add_argument("--no-shots", action="store_true",
                   help="샷 트래커 수집 없이 리더보드만 기록")
    p.add_argument("--once", action="store_true", help="한 번만 폴하고 종료(테스트용)")
    p.add_argument("--max-polls", type=int, default=None, help="최대 폴 횟수 제한")
    args = p.parse_args(argv)

    out_path = args.out or default_out_path(args.game_code, args.round_no)

    try:
        run(
            game_code=args.game_code,
            round_no=args.round_no,
            interval=args.interval,
            out_path=out_path,
            poll_shots=not args.no_shots,
            once=args.once,
            max_polls=args.max_polls,
        )
    except KeyboardInterrupt:
        print("\n[중단] 사용자 인터럽트. 지금까지 기록은 저장됨.")
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
