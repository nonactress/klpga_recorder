# KLPGA 라이브 스코어보드 / 리더보드 크롤링 설계 문서

> 목적: KLPGA 공식 사이트(klpga.co.kr)에서 **한 라운드 진행 중** 스코어보드·리더보드 변화를
> 실시간으로 수집하여, 야구의 `text_broadcast` 데이터처럼 골프 마스터링(하이라이트 생성)의
> 입력으로 쓸 수 있는지 확인하고, 이를 바탕으로 크롤링 스크립트를 만들 수 있게 정리한 핸드오프 문서.
>
> 조사일: 2026-07-03 (대상 대회 `gameCode=2026070003`, 2R 진행 중 실측)

---

## 1. 요약 (TL;DR)

- KLPGA 리더보드는 **인증 불필요**(API 키 없음)한 공개 JSON/HTML 엔드포인트로 구동된다.
- 두 가지 계층의 데이터를 얻을 수 있다.
  1. **리더보드 프래그먼트** — 전체 선수의 순위/합계타수/오늘타수/진행홀(thru).
  2. **샷 트래커 JSON** — 선수·홀 단위 **샷 하나하나**의 비거리·남은거리·라이 상태·샷영상 유무.
- 백엔드 데이터는 **약 30초 주기의 배치**로 갱신된다. (사이트 자체 UI는 300초마다 새로고침 →
  실제 원본 데이터는 사이트가 사용자에게 보여주는 것보다 약 10배 신선함.)
- 야구 text_broadcast보다 **오히려 정보가 풍부**하다. 크롤러로 충분히 실현 가능.
- 권장 폴링 주기: **15초** (30초 배치 주기보다 촘촘하되 5초처럼 과다수집은 아님).

---

## 2. 데이터 소스 (엔드포인트)

Base URL: `https://klpga.co.kr`
대회 식별자: `gameCode` (예: `2026070003`), 라운드: `round` (예: `2`)

모든 요청에 아래 헤더 권장:
- `User-Agent`: 일반 브라우저 UA 문자열
- `X-Requested-With: XMLHttpRequest`

### 2.1 리더보드 프래그먼트 (전체 선수)
```
POST /load/leaderboard/roundLeaderboard
body: gameCode=<code>&round=<round>
→ HTML 프래그먼트 (약 2.2MB), 선수당 <details> 행 264개
```
각 `<details>` 행의 data-attribute (파싱 신뢰도 높음):

| attr | 예시 | 의미 |
|---|---|---|
| `_playerCode` | `9652` | 선수 ID |
| `_playerName` | `이세희` | 선수명 |
| `_round` | `2` | 라운드 |
| `_hole` | `13` | **진행 홀(thru)** — 정수. 가장 신뢰할 수 있는 진행도 신호 |
| `_groupNo` | `1` | 조 번호 |
| `_level` | `FU` | 상태 코드(정규투어=FU 등) |
| `_ballModelText` | `Pro V1` | 사용 볼 모델 |

행의 화면 텍스트에서 추가로 얻는 값(정규식 파싱): 순위(T1 등), 합계타수(예 `-9`),
진행홀 표시(`13H*`, `F`, `12:25*`=티오프 대기 티타임), 오늘타수(예 `-3`), 라운드별 그로스 타수.

> `_hole`(정수)과 화면의 진행홀 표시(`13H*`/`F`/`12:25*`)는 별개다.
> 진행도 판정은 **`_hole` 정수**를, 상태(대기/종료 여부)는 표시 문자열을 사용하는 것을 권장.

### 2.2 샷 트래커 (선수·홀 단위, 순수 JSON) — 핵심 데이터
```
POST /ajax/leaderboard/getShotTracker
body: gameCode=<code>&round=<round>&hole=<hole>&playerCode=<code>
→ application/json (viewName="json_view")
```
응답 주요 필드:
- `holeInfo`: `{hole, stdScore(=par), yds, meter, avgScore, rank(홀 난이도 순위), count}`
- `shotTrackerList[]`: 샷 하나당 객체(아래 3.2 참조)

### 2.3 기타 (필요 시)
- `POST /ajax/leaderboard/getGroupShotTracker` — 조 단위 샷 트래커
- `POST /load/leaderboard/playerDetail` — 선수 상세(홀별 스코어카드 HTML)
- `POST /load/leaderboard/playerStats` — 선수 통계
- `POST /load/shotVideo` — 샷 영상 (`shotVideoYN=Y`인 샷의 영상 연결점)
- `POST /ajax/leaderboard/getExtraShotTracker` — 연장전 샷 트래커

---

## 3. 데이터 모델

### 3.1 리더보드 행 (파싱 후 정규화 예시)
```json
{
  "playerCode": "9652",
  "playerName": "이세희",
  "rank": "T1",
  "thruHole": 13,            // _hole (정수)
  "thruDisplay": "13H*",     // 화면 표시 (F / 13H* / 12:25* 등)
  "today": "-3",
  "total": "-9",
  "rounds": ["66", "69"],    // R1, R2 ... 그로스
  "groupNo": "1",
  "level": "FU"
}
```

### 3.2 shotTrackerList 항목 (전체 키 — 14개)
| key | 예시 | 의미 |
|---|---|---|
| `gameCode` | `2026070003` | 대회 ID |
| `round` | `2` | 라운드 |
| `hole` | `18` | 홀 번호 |
| `playerCode` | `9652` | 선수 ID |
| `shot` | `1` | 홀 내 샷 순번 |
| `pp_state` | `1` | 샷 후 볼 위치의 라이/결과 상태 (아래 표) |
| `pp_distanceLen` | `249.7` | **이 샷의 비거리**(m) |
| `pp_distance` | `47.4` | 이 샷 후 **홀까지 남은 거리**(m) |
| `pp_altitude` | `3.1` | 샷의 고저차(m, 음수 가능) |
| `pp_x` / `pp_y` | `56` / `39` | 홀(페어웨이) 다이어그램상 볼 좌표 |
| `pp_greenx` / `pp_greeny` | `78` / `221` | 확대된 그린 다이어그램상 볼 좌표 |
| `shotVideoYN` | `N` | 샷 영상 존재 여부(`Y`/`N`) → `/load/shotVideo` 연결점 |

`pp_state` 관측값(디코드 표는 미완성, **한 라운드 전체 수집 후 확정 필요**):
- `1` = 티/페어웨이
- `3` = 그린 온
- `5`, `8` = 기타 라이(러프/벙커 등으로 추정)
- `10` = 홀 아웃(컵인)

> 검증된 정합성: 샷 N+1의 `pp_distanceLen` ≈ 샷 N의 `pp_distance`.
> 즉 두 거리 필드가 서로 일치하므로 한쪽이 비어도 재구성 가능.

### 3.3 스코어(버디/보기 등) 유도
- 이 페이로드에는 **홀별 결과 타입(버디/보기)이 명시된 필드가 없다.**
- `shotTrackerList` 길이(=타수) vs `holeInfo.stdScore`(par)로 유도:
  `타수 - par` → `-2`이글, `-1`버디, `0`파, `+1`보기, `+2`더블보기 ...
  (퍼팅 수 등 세부는 `pp_state` 전이로 근사)

---

## 4. 업데이트 주기 (실측 결과)

- 2026-07-03 2R 진행 중, 5초 폴러로 6분간 관측.
- 리더보드 변경이 **12:44:01 → 12:44:34 → 12:45:01** 처럼 **약 30초 간격**으로 발생.
- 한 폴에서 **서로 무관한 다수 선수의 진행홀이 동시에** 바뀜 → 이벤트 스트리밍이 아니라
  **약 30초 주기의 배치 갱신**임을 의미.
- 샷 트래커도 유사하게 ~30~40초 단위로 샷이 추가됨.
- 사이트 UI 자체 새로고침은 `autoSec=300`(5분).

**결론 / 권장:**
- 폴링 주기 **15초** 권장. (30초 배치보다 촘촘 → 갱신 놓치지 않음, 5초는 약 6배 과다수집)
- 리더보드 프래그먼트는 2.2MB로 무겁다. 매 폴마다 전량 재수집보다,
  진행 감지는 리더보드로 하되 샷 상세는 **작은 getShotTracker JSON**으로 보완하는 편이 효율적.

---

## 5. 출력 포맷 (JSONL)

파일: `klpga_<gameCode>_R<round>_<날짜>.jsonl`
**한 줄 = `[타임스탬프, 크롤결과]` 튜플(2-요소 배열).** 파일 전체는 이 튜플들의 나열.

```jsonl
["2026-07-03T12:44:01+09:00", { ...크롤결과... }]
["2026-07-03T12:44:16+09:00", { ...크롤결과... }]
```

- **타임스탬프**: 크롤 시점의 벽시계(로컬, KST, ISO-8601, 오프셋 포함). 원본 데이터에는
  절대 시각이 없으므로 수집기가 찍는 벽시계가 유일한 시간축이다 (야구 recorder와 동일 원칙).
- **크롤결과** 스키마(예시):
```json
{
  "gameCode": "2026070003",
  "round": "2",
  "leaderboard": [ /* 3.1 정규화 행들의 배열 */ ],
  "shots": {
    "9652": {            // playerCode 별
      "hole": 18,
      "holeInfo": { "par": "4", "yds": "313", "avgScore": "3.795", "rank": 14 },
      "shotTrackerList": [ /* 3.2 항목들 */ ]
    }
  },
  "fetchMeta": { "lbBytes": 2194747, "lbOk": true, "errors": [] }
}
```

> 설계 원칙: **가공하지 말고 원본에 가깝게 저장**한다. 버디/보기 판정, 이벤트화, 하이라이트
> 선별은 후속(마스터링) 단계에서. 크롤러는 "그 시각 사이트가 무엇을 말하고 있었는가"의
> 충실한 기록에 집중.

두 가지 저장 전략 중 택1(또는 병행):
- **(A) 전체 스냅샷 매 폴 저장**: 단순·재현성 좋음. 파일 커짐(리더보드 264행 × 폴 수).
- **(B) 변경분만 저장(diff)**: 파일 작음. 대신 재구성 로직 필요. 초기엔 (A) 권장.

---

## 6. 크롤러 구현 가이드

### 6.1 기본 루프
1. (선택) 진행 중 대회의 `gameCode`·현재 `round` 확정 (§6.3).
2. 15초 주기로:
   - `roundLeaderboard` POST → 파싱하여 선수별 `_hole`/점수 정규화.
   - 직전 스냅샷과 비교하여 **진행홀이 오른 선수** 식별.
   - 그 선수(들)의 **완료된 홀**에 대해 `getShotTracker` 호출하여 샷 상세 확보.
     (진행 중인 홀도 원하면 계속 폴링해 샷이 쌓이는 과정을 기록 가능.)
   - `[now_kst_iso, crawl_result]` 한 줄을 JSONL append + flush.
3. 모든 선수 thru가 `F`가 되면(또는 지정 시각 경과) 종료.

### 6.2 견고성 (실측 이슈 반영)
- 관측 중 **`SSL: UNEXPECTED_EOF` + 약 4분 행(hang)** 발생. 파이썬 `urllib`의 `timeout=15`가
  해당 호출을 확실히 끊지 못함.
  → **요청별 하드 타임아웃 + 재시도(backoff)** 필수. `requests`(connect/read timeout 분리) 또는
    `httpx` 사용 권장, 실패 폴은 `errors`에 남기고 다음 폴로 진행(수집 중단 금지).
- 프로세스는 **대회·라운드당 1개**로 격리(야구 recorder와 동일 운영 방식).
- append-only + 라인별 flush로 중간 크래시에도 데이터 보존.
- 폴 간격은 처리시간 포함 고정(“매 15초 시작”)이 아니라 `sleep(interval)`로 단순화해도 무방.

### 6.3 미해결 / 후속 과제 (Open Items)
- **대회/라운드 자동 탐지**: `/ajax/main/getMainCalenderGameList` 를 시도했으나 추측한
  파라미터(year/month)로는 빈 결과. 파라미터 확정 필요. 임시로는 리더보드 랜딩
  (`/web/leaderboard/leaderboard`, gameCode 미지정 시 현재 대회로 리다이렉트)에서 gameCode 추출 가능.
- **`pp_state` 디코드 표 확정**: 한 라운드 전체를 수집해 상태값 전수 관측 후 라이/결과 매핑 확정.
- **샷 영상(`/load/shotVideo`)**: `shotVideoYN=Y` 샷의 실제 영상 URL 추출 경로 조사(하이라이트 소재).
- **홀별 결과 타입 유도 검증**: 타수-par 방식이 연장/기권/DQ 등 예외에서 어떻게 표기되는지 확인.

---

## 7. 참고 (조사에 사용한 실제 호출 예시)

```bash
UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

# 리더보드(2R)
curl -s "https://klpga.co.kr/load/leaderboard/roundLeaderboard" -X POST \
  --data "gameCode=2026070003&round=2" \
  -A "$UA" -H "X-Requested-With: XMLHttpRequest"

# 샷 트래커 (이세희 9652, 18번 홀)
curl -s "https://klpga.co.kr/ajax/leaderboard/getShotTracker" -X POST \
  --data "gameCode=2026070003&round=2&hole=18&playerCode=9652" \
  -A "$UA" -H "X-Requested-With: XMLHttpRequest"
```

> 참고 프로토타입 폴러(관측용, 정식 크롤러 아님): 이 조사 세션에서 사용한 5초 폴러 로직은
> §6.1 루프의 축약판이다. 정식 크롤러는 §5 JSONL 포맷 + §6.2 견고성을 반드시 반영할 것.
