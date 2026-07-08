#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
녹화한 JSONL을 KLPGA 사이트 리더보드 화면처럼 표로 출력하는 대조(cross-check) 뷰어.

klpga.co.kr 리더보드 페이지와 나란히 놓고 눈으로 비교하는 용도.

사용 예:
  # 마지막 폴(가장 최근 스냅샷)을 표로
  python view_leaderboard.py klpga_2026070003_R2_20260708.jsonl

  # N번째 폴(1-base) 보기
  python view_leaderboard.py out.jsonl --poll 3

  # 상위 20명만
  python view_leaderboard.py out.jsonl --top 20

  # 특정 선수 검색 (이름 부분일치)
  python view_leaderboard.py out.jsonl --name 문정민

  # 파일에 몇 개의 폴이 기록됐는지
  python view_leaderboard.py out.jsonl --list
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional, Tuple


def read_polls(path: str) -> List[Tuple[str, Dict[str, Any]]]:
    """JSONL 각 줄 -> (timestamp, crawlResult) 리스트."""
    polls: List[Tuple[str, Dict[str, Any]]] = []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                ts, res = json.loads(line)
                polls.append((ts, res))
            except Exception as e:  # 손상 줄은 건너뛰고 알림
                sys.stderr.write(f"[skip] line {lineno}: {type(e).__name__}: {e}\n")
    return polls


def fmt_par(v: Optional[str]) -> str:
    """언더파 표기: '-10'->'-10', '0'->'E', None->'-'."""
    if v is None:
        return "-"
    if v in ("0", "+0", "-0"):
        return "E"
    return v


def print_table(rows: List[Dict[str, Any]], top: Optional[int], name: Optional[str]) -> None:
    if name:
        rows = [r for r in rows if name in (r.get("playerName") or "")]
    if top:
        rows = rows[:top]

    header = f"{'순위':>4} {'선수':<12} {'토탈':>5} {'Thru':>6} {'투데이':>6} {'타수':>5}  R1 R2 R3 R4"
    print(header)
    print("-" * len(header))
    for r in rows:
        rs = r.get("roundScores") or {}
        rounds = " ".join((rs.get(k) or "--").rjust(2) for k in ("R1", "R2", "R3", "R4"))
        started = r.get("started")
        thru = r.get("thruDisplay") or (str(r.get("thruHole")) if r.get("thruHole") is not None else "-")
        if not started:
            thru = "티오프전"
        name_disp = (r.get("playerName") or "?")
        # 한글 폭 보정(대략): 한글 2칸 취급
        pad = 12 - sum(2 if ord(c) > 0x2E80 else 1 for c in name_disp)
        name_cell = name_disp + " " * max(0, pad)
        print(
            f"{(r.get('rank') or '-'):>4} {name_cell} "
            f"{fmt_par(r.get('totalUnderPar')):>5} {thru:>6} "
            f"{fmt_par(r.get('todayUnderPar')):>6} {(r.get('score') or '-'):>5}  {rounds}"
        )


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="KLPGA 녹화 JSONL 리더보드 대조 뷰어")
    p.add_argument("jsonl", help="녹화된 .jsonl 경로")
    p.add_argument("--poll", type=int, default=None,
                   help="볼 폴 번호(1-base). 기본: 마지막 폴")
    p.add_argument("--top", type=int, default=None, help="상위 N명만 표시")
    p.add_argument("--name", default=None, help="선수 이름 부분일치 필터")
    p.add_argument("--list", action="store_true",
                   help="파일 내 폴 개수/타임스탬프 목록만 출력")
    args = p.parse_args(argv)

    polls = read_polls(args.jsonl)
    if not polls:
        print("기록된 폴이 없음.")
        return 1

    if args.list:
        print(f"총 {len(polls)} 폴:")
        for i, (ts, res) in enumerate(polls, 1):
            n = len(res.get("leaderboard") or [])
            ok = (res.get("fetchMeta") or {}).get("lbOk")
            print(f"  #{i:>3}  {ts}  players={n}  ok={ok}")
        return 0

    idx = (args.poll - 1) if args.poll else (len(polls) - 1)
    if idx < 0 or idx >= len(polls):
        print(f"폴 번호 범위 오류: 1..{len(polls)}")
        return 1

    ts, res = polls[idx]
    lb = res.get("leaderboard") or []
    print(f"[폴 #{idx + 1}/{len(polls)}]  수집시각(KST): {ts}")
    print(f"  대회 gameCode={res.get('gameCode')}  round={res.get('round')}  선수={len(lb)}명")
    print(f"  대조 URL: https://klpga.co.kr  (해당 대회 리더보드 페이지)\n")
    print_table(lb, args.top, args.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
