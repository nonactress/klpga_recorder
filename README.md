# klpga_live_recorder.py

KLPGA 라이브 스코어보드/리더보드 녹화기 (MVP recorder).

설계 문서: [`KLPGA_라이브_크롤링_설계.md`](./KLPGA_라이브_크롤링_설계.md)

## 핵심 원칙

- "그 시각 사이트가 무엇을 말하고 있었는가"를 충실히 기록. 가공/판정(버디·보기, 이벤트화, 하이라이트 선별)은 후속 마스터링 단계로 미룸.
- 원본에 가깝게 저장. 크롤러는 녹화기이지 분석기가 아님.
- 어떤 예외에도 폴 루프를 멈추지 않음 (에러는 로그로 남기고 계속).

## 설치

아래 명령은 모두 `klpga_recorder/` 폴더 안에서 실행.

```bash
cd klpga_recorder
python -m venv venv
./venv/Scripts/pip install -r requirements.txt   # Windows
# source venv/bin/activate && pip install -r requirements.txt  # macOS/Linux
```

## 사용법

```bash
./venv/Scripts/python klpga_live_recorder.py --game-code 2026070003 --round 2
./venv/Scripts/python klpga_live_recorder.py --game-code 2026070003 --round 2 --interval 15 --once
```

### CLI 옵션

| 옵션 | 필수 | 기본값 | 설명 |
|---|---|---|---|
| `--game-code` | O | - | 대회 식별자 (예: `2026070003`) |
| `--round` | O | - | 라운드 (예: `2`) |
| `--interval` | X | `15` | 폴링 주기(초) |
| `--out` | X | 자동 생성 | 출력 JSONL 경로 |
| `--no-shots` | X | off | 샷 트래커 수집 없이 리더보드만 기록 |
| `--once` | X | off | 한 번만 폴하고 종료 (테스트용) |
| `--max-polls` | X | 무제한 | 최대 폴 횟수 제한 |

## 출력

파일명: `klpga_<gameCode>_R<round>_<날짜>.jsonl` (지정 안 하면 KST 기준 날짜로 자동 생성)

한 줄 = `[KST_ISO_타임스탬프, 크롤결과]` 2-요소 배열. Append-only, 매 폴마다 flush.

`크롤결과` 구조:

```json
{
  "gameCode": "2026070003",
  "round": "2",
  "leaderboard": [ { "playerCode": "...", "playerName": "...", "thruHole": 12, "thruDisplay": "12H*", "totalUnderPar": "-3", "todayUnderPar": "-2", "rank": "1", "score": "...", "roundScores": {"R1": "...", "R2": "...", "R3": null, "R4": null}, "started": true, "...": "..." } ],
  "shots": { "<playerCode>": [ { "hole": 12, "raw": { "...getShotTracker 원본 JSON..." } } ] },
  "fetchMeta": { "lbBytes": 12345, "lbOk": true, "errors": [] }
}
```

- `leaderboard`: `roundLeaderboard` HTML 프래그먼트를 파싱한 행 배열. `thruHole`(정수)이 가장 신뢰할 진행도 신호. `started=false`면 아직 티오프 전(`data-totunderpar=999` 센티널).
- `shots`: 직전 폴 대비 `thruHole`이 오른 선수에 대해서만 `getShotTracker` 원본 JSON을 수집(가공 없음). `--no-shots`로 끌 수 있음.
- `fetchMeta.errors`: 요청/파싱 실패 로그. 실패해도 폴 루프는 계속됨.

## 종료 조건

1. `--once` 지정 시 1회 폴 후 종료
2. `--max-polls` 도달
3. 전 선수 진행 표시가 `F`(종료)로 확인되면 자동 종료
4. `Ctrl+C` 인터럽트 (지금까지 기록은 보존됨, exit code 130)

## 견고성

- HTTP 요청: connect/read 타임아웃 분리(`8s`/`12s`) + 지수 백오프 재시도(최대 3회)
- 파싱 실패, 네트워크 실패, 알 수 없는 예외 모두 삼키고 에러만 기록 → 폴 루프 지속
- 리더보드 HTML의 즐겨찾기(my-leaderboard) 중복 행은 `playerCode` 기준 중복 제거

## 의존성

- `requests`
- `beautifulsoup4`
