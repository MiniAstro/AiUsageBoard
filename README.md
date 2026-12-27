# AiUsageBoard

**macOS menu bar app for tracking AI account quotas, reset times, and token usage (Claude, Codex, Gemini).**

## Download

**[⬇ Download the latest release](https://github.com/MiniAstro/AiUsageBoard/releases/latest)** (`AiUsageBoard-1.3.3.dmg`)

- **Requirements**: macOS 14 (Sonoma) or later, Python 3.9+ (`/usr/bin/python3` from Xcode Command Line Tools, or Homebrew `python3`)
- **Universal binary**: Apple Silicon (arm64) + Intel (x86_64)
- **Signed with a Developer ID and notarized by Apple** (stapled), so Gatekeeper opens it without warnings
- **Install**: open the DMG → drag `AiUsageBoard.app` into `Applications` → launch it. It lives in the menu bar (no Dock icon).
- Free and open source under the [MIT License](LICENSE).

## What's new in 1.3.3

- **Claude Fable 5.2, Opus 5.6 and Sonnet 5.6** now show their full model names and estimated costs, including cache reads and writes.
- See [Upgrading to 1.3.3](#upgrading-to-133) for known limitations.

### Changes in 1.3.2

- **All accounts visible at once**: the **요약** (Summary) tab lists every detected account without a fixed-height scroll box. The list scrolls only when it would not fit on your screen.
- **Popover height follows the content** when you expand or collapse a row, switch tabs, or dismiss a notice.
- **Notices about the salt file** (`hash-salt`): the app tells you when it had to create a new salt, when it repaired loose permissions to `0600`, and when the file is damaged or unsafe. See [If the salt file is lost or damaged](#if-the-salt-file-is-lost-or-damaged).

## Features

- **Remaining quota per account** with low (≤10%) / exhausted (0%) badges
- **Reset date & time** for every quota window
- **Pace tick, run-out forecast and forecast curve** for the 5-hour and weekly windows
- **Token cost estimate** for today and this month (USD ↔ KRW)
- **12-week heatmap** of daily token activity
- **Per-session tab** for the last 30 days of Claude Code / Codex / Gemini CLI sessions
- **Dark / Light / System theme** and AI brand color bars (Claude terracotta · Codex emerald · Gemini blue)

## Privacy

- **No telemetry, no accounts, no server of ours.** Everything is computed on your Mac, and the files the app writes stay under `~/Library/Application Support/UsageBoard` and `~/Library/Application Support/AiUsageBoard` (plus your theme choice in the app's standard macOS preferences file).
- **Read-only local logs**: token counts, models and quota fields are aggregated from `~/.claude/projects`, `~/.codex/sessions`, `~/.codex/archived_sessions` and `~/.gemini/tmp/*/chats`. Conversation text, prompts, code, plain e-mail addresses and OAuth tokens are never written to disk or logs.
- **Session list is sanitized**: only a cleaned-up project folder name (or the first 8 characters of a salted session hash) is shown, never user names or full `/Users/...` paths.
- **Network requests the app makes** (read-only, nothing else):
  - `https://api.anthropic.com/api/oauth/usage` — only if you are logged in to Claude Code; your existing token is read in memory only and never stored.
  - `https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist` and `:retrieveUserQuota` — only if you are logged in to Gemini CLI (`~/.gemini/oauth_creds.json`); token read in memory only.
  - `https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml` — public ECB exchange rates for USD ↔ KRW. No usage or account data is sent.
- **Codex**: if the `codex` CLI is installed, `codex app-server --stdio` is asked once per refresh for `account/rateLimits/read` over local stdio.
- **TeamAI (optional)**: only if the `teamai` CLI is installed, `teamai usage --json --redact full` is run once per refresh with e-mail addresses redacted; the app keeps only the remaining quota, reset and measurement times, the plan and a salted HMAC-SHA256 hash of each Claude account ID.

### Quota history

- **Where**: `~/Library/Application Support/AiUsageBoard/quota-history.json`, on this Mac only, readable only by your user account (`0600`). It is never sent anywhere.
- **What**: for each account, a hashed key (see below) plus timestamps, remaining percentages and reset times.
- **Retention**: entries older than 8 days are deleted from this file when the app refreshes, and at most 300 entries are kept per account. This also pauses while the salt file is unusable.
- **Other files with the same hashes**: `claude-slots.json`, `codex-slots.json`, `gemini-slots.json` and `display-codes.json` under `~/Library/Application Support/UsageBoard` keep these hashes so accounts stay in the same order with the same code. The 8-day deletion does not apply to them.
- **Copy for display**: the samples needed for the current charts (times and percentages, no account hashes) are also in `~/Library/Application Support/UsageBoard/Menu/summary.json`, which is overwritten at each successful refresh, except while saving is paused because of a problem with the salt file.
- **To erase the history**: quit the app and delete `quota-history.json` and `Menu/summary.json`. It starts again from empty.

### Account keys and salt

- **How keys are made**: HMAC-SHA256 of an account identifier (Claude account and organization IDs, Codex account ID, or the Google account ID for Gemini CLI) with a random 32-byte salt. For some Gemini logins, where the Google account ID is not available, the identifier is the e-mail address. If there is no account information at all, the Google Cloud project ID (Gemini) or a fixed placeholder is used. Gemini quota that comes from TeamAI uses the fixed key `gemini:models`.
- **Where the salt is**: `~/Library/Application Support/UsageBoard/hash-salt` (`0600`), created on first run. It is never sent anywhere. The app creates its data folders with `0700` permissions, so other user accounts on the Mac cannot open them.
- **What it protects against**: if only the files with the new salted keys leak, they cannot be used to check a guessed e-mail address. If the salt file is read together with them, that is still possible. Old unsalted keys are not protected this way: keys of accounts not seen since upgrading, and older backups, can still be checked without the salt if the Gemini login was identified by e-mail. The salt is in the same user account, and mostly in the same folder, as those files, so the keys are pseudonyms, not anonymous data.
- **Back up the whole folder**: if `hash-salt` is deleted or left out of a backup, your aliases, display codes, plan choices and history are disconnected from your accounts and cannot be reconnected without it. Keep `~/Library/Application Support/UsageBoard` together as one folder, along with `~/Library/Application Support/AiUsageBoard` for the history.
- **Upgrading from 1.3.0 or earlier**: each account's old unsalted SHA-256 key is replaced when the app refreshes and sees that account. Until then the old key stays in the files.

### If the salt file is lost or damaged

- **Lost**: a new salt is created and a notice appears at the top of the popover. Accounts get new display codes and start a new history. You can enter the same aliases again. The old history is not reconnected unless you put the original `hash-salt` back.
- **Loose permissions** (for example `0644`): repaired to `0600` automatically; aliases, codes and history continue.
- **Empty, damaged, a symbolic link, or unreadable**: the app stops saving history, aliases and plan choices for detected accounts, so existing data is not overwritten, and shows a notice. Display codes stay the same between refreshes while the app is running. If you have a backup, put the original `hash-salt` back and refresh: everything reconnects. If you delete the damaged file instead, the app creates a new salt, as in the "Lost" case.

### Upgrading to 1.3.3

- **Directly from 1.1.0**: an account from a standard macOS Claude Code login can lose its link to its alias and display code, and the notice about a new salt can appear with it. Enter the same alias again: click **계정 설정** (Account settings) at the bottom of the popover, choose the account, type the alias and click **별칭 저장** (Save alias).
- **From 1.3.0 or earlier**: if none of your existing accounts is visible at the first refresh, the notice about a new salt can appear although your data is unchanged. The accounts reconnect when they are visible again.
- **From 1.3.1 with the salt already lost**: the notice may not appear.

---

## 상세 안내 (한국어)

macOS 14 이상에서 **Claude Code · Codex · Gemini CLI 계정의 잔여 한도·초기화 예정 시각·토큰 환산액·최근 12주 활동 히트맵·작업 세션별 사용량**을 메뉴 막대에서 바로 확인하는 네이티브 유틸리티입니다. 별도의 외부 중계 도구 없이 단독 Claude Code · Codex · Gemini CLI만으로 어떤 Mac에서도 100% 독립 동작하며, 로컬에 `teamai` CLI가 설치된 환경에서는 TeamAI의 다중 Claude · Gemini 계정과 미등록 단독 계정을 중복 없이 자동으로 함께 표시합니다. [AI Token Monitor](https://github.com/soulduse/ai-token-monitor)의 기능 범위를 참고해 독립 구현했습니다.

## 주요 기능 (v1.3.3)

- **계정 목록 전체 펼침 표시 및 자동 크기 팝오버 (`요약` 탭)**:
  - 감지된 모든 계정 행을 고정 높이 스크롤 박스에 가두지 않고 **계정 수대로 전체 펼쳐 한눈에 표시**합니다. 계정 행 클릭으로 소진 예측 드로어를 펼치거나 접을 때, 상단 안내 배너 표시/닫기 및 `요약`/`세션별` 탭 전환 시에도 팝오버 높이가 콘텐츠에 맞춰 즉시 갱신됩니다.
  - 계정 수가 극단적으로 많거나 세로 해상도가 작은 화면에서 실제 화면 가용 높이를 초과할 때만 가용 최대 높이 안에서 안전하게 스크롤로 전환합니다.
- **소진 속도 · 적정 페이스 눈금 · 예상 소진 시각 시각화 (`요약` 탭)**:
  - **적정 페이스 눈금**: 5시간·주간 잔여 바 위에 현재 시각 기준 적정 잔여율 세로 눈금을 표시해 기준 페이스 대비 빠른 소진인지 여유 있는지 한눈에 파악할 수 있습니다.
  - **2단계 소진 속도·ETA 예측**: 로컬 스냅샷이 쌓이면 최근 관찰 창(5시간 구간은 최근 90분, 주간 구간은 최근 24시간 우선)의 **실시간 속도**로 예상 소진 시각(예: `오늘 14:20 소진 예상`, `42분 뒤 소진 예상`, `목 18:00 소진 예상`, `초기화까지 여유 (~38%)`)을 계산하고, 스냅샷이 부족한 동안에는 **구간 평균**으로 폴백합니다. 측정값이 없거나 오래됐거나 초기화 시각이 지난 상태에는 예측을 표시하지 않으며, 리셋 보정 점프(+15% 이상) 이전 기록은 계산에서 제외합니다.
  - **클릭 확장 소진 예측 곡선**: 계정 행을 클릭하면 바로 아래에 `5시간` | `주간` 전환형 번다운 차트 드로어가 열립니다(동시 1개 행). 적정 페이스 대각선, 지금까지의 실제 잔여 실선, 예상 소진 점선, 초기화 전 0% 도달 시 소진 공백 구간 음영을 다크/라이트 테마에 맞춰 선명하게 표시합니다.
  - **로컬 사용량 이력 저장**: `~/Library/Application Support/AiUsageBoard/quota-history.json`에 계정별 해시 키(`claude:<hmac-sha256>` 등)와 측정 시각·잔여율·초기화 시각을 원자적으로 기록합니다.
    - 이 Mac에만 `0600` 권한으로 저장하며 밖으로 보내지 않습니다.
    - 키는 계정 식별자를 기기별 무작위 소금(32바이트)과 함께 HMAC-SHA256으로 해시한 값입니다(Claude 계정·조직 ID, Codex 계정 ID, Gemini는 Google 계정 ID). Google 계정 ID를 얻을 수 없는 일부 Gemini 로그인은 이메일을 해시합니다. 계정 정보가 전혀 없으면 Google Cloud 프로젝트 ID(Gemini)나 고정된 값을 해시하고, TeamAI에서 받은 Gemini 한도는 고정 키 `gemini:models`를 씁니다.
    - 소금은 `~/Library/Application Support/UsageBoard/hash-salt`에 `0600` 권한으로 저장하며 밖으로 보내지 않습니다. 새 키가 든 파일만 새어 나가면 이메일을 추측해 맞춰 볼 수 없지만, 소금 파일까지 함께 읽히면 가능합니다. 업그레이드 후 아직 보이지 않은 계정의 예전 키와 이전 백업은 소금이 없으므로, 이메일로 식별한 Gemini 로그인이라면 소금 없이도 맞춰 볼 수 있습니다.
    - **백업**: `hash-salt`를 지우거나 백업에서 빠뜨리면 별칭·표시 코드·플랜 설정·이력이 계정과 끊기고, 이 파일 없이는 되살릴 수 없습니다. `~/Library/Application Support/UsageBoard` 폴더를 통째로 백업하고, 이력이 있는 `~/Library/Application Support/AiUsageBoard` 폴더도 함께 백업하세요.
    - **1.3.0 이하에서 업그레이드**: 처음 갱신할 때 보이는 계정의 순서·표시 코드·별칭과 최근 8일 이력을 새 키로 자동으로 옮깁니다. 그때 보이지 않은 계정은 다음에 보일 때 옮기며, 그전까지는 소금 없는 예전 키가 파일에 남습니다.
    - **소금 파일을 잃거나 깨졌을 때**: 파일이 없으면 새 소금을 만들고 팝오버 위쪽에 안내합니다. 이때 표시 코드가 바뀌고 이력이 새로 시작되며, 같은 별칭을 다시 입력할 수 있습니다. 원래 `hash-salt`를 되돌리지 않으면 옛 이력은 다시 연결되지 않습니다. 권한이 느슨하면 `0600`으로 자동 복구합니다. 파일이 비었거나 깨졌거나 심볼릭 링크이거나 읽을 수 없으면 기존 데이터를 덮어쓰지 않도록 이력·별칭·감지된 계정의 플랜 저장을 멈추고 안내합니다.
    - **1.3.3으로 업그레이드할 때 알려진 제한**: 1.1.0에서 바로 올리면 macOS의 표준 Claude Code 로그인 계정은 별칭·표시 코드가 분리될 수 있고, 새 소금 안내가 함께 뜰 수 있습니다. 팝오버 아래쪽 `계정 설정`에서 계정을 고르고 같은 별칭을 다시 입력하고 `별칭 저장`을 누르면 됩니다. 1.3.0 이하에서 올린 첫 갱신에 기존 계정이 하나도 보이지 않으면 데이터가 그대로여도 새 소금 안내가 뜰 수 있으며, 계정이 다시 보이면 이어집니다. 1.3.1에서 소금을 이미 잃은 채 올리면 안내가 뜨지 않을 수 있습니다.
    - 8일이 지난 기록은 앱이 갱신될 때 이 파일에서 삭제하고, 계정당 최대 300개까지만 보관합니다. 소금 파일 문제로 저장이 멈춘 동안에는 이 삭제도 멈춥니다.
    - 같은 해시가 `~/Library/Application Support/UsageBoard`의 `claude-slots.json`·`codex-slots.json`·`gemini-slots.json`·`display-codes.json`에도 있으며(계정 순서와 표시 코드 유지용), 이 파일들에는 8일 삭제가 적용되지 않습니다.
    - 현재 차트에 필요한 기록(시각·잔여율, 계정 해시 없음)은 `~/Library/Application Support/UsageBoard/Menu/summary.json`에도 들어가며, 갱신에 성공할 때마다 덮어씁니다(소금 파일 문제로 저장이 멈춘 동안은 제외). 이력을 지우려면 앱을 종료하고 `quota-history.json`과 이 파일을 삭제하세요.

- **3사 계정 잔여 한도 & 초기화 시각 (`요약` 탭)**:
  - **Claude (Anthropic)**: 로컬 Claude Code 자격 증명(`~/.claude/.credentials.json`, `CLAUDE_CONFIG_DIR` 또는 비차단·백오프 적용 macOS Keychain `"Claude Code-credentials"`)을 읽기 전용으로 감지해 Anthropic OAuth usage API에서 5시간·주간 잔여율과 초기화 예정 시각을 자동 표시합니다.
  - **Codex (OpenAI)**: 로컬 Codex CLI가 있으면 `codex app-server`(`account/rateLimits/read`)로 실시간 5시간·주간 잔여율·초기화 시각·플랜을 조회하며, 미설치/실패 시 로컬 세션 로그 관측(7일 lookback)으로 안전하게 폴백합니다. (TeamAI가 설치되어 있더라도 Codex는 항상 로컬 `codex` CLI/로그 기준으로만 수집합니다.)
  - **Gemini (Google)**: 로컬 Gemini CLI 자격 증명(`~/.gemini/oauth_creds.json`)을 읽기 전용으로 감지해 Google Code Assist 표준 엔드포인트(`loadCodeAssist` / `retrieveUserQuota`)에서 Gemini 계정 잔여율과 초기화 예정 시각을 자동 표시합니다(여러 모델 버킷이 반환되면 가장 보수적인 최저 잔여율 기준 표시).
  - **선택적 `teamai` CLI 자동 감지 (미설치 시 완전 독립 동작)**: 로컬에 `teamai` CLI가 설치되어 있으면 `teamai usage --json --redact full`을 짧은 타임아웃으로 1회 읽기 전용 조회해 등록된 모든 Claude 계정(개수 제한 없이 동적 표시)과 Gemini 한도를 자동으로 합산합니다.
    - **중복 제거 규칙**: TeamAI Claude 계정의 `accountUuid:organizationUuid` 기기별 HMAC-SHA256 해시와 단독 Claude Code OAuth 자격 증명의 계정/조직 해시를 대조해 이미 TeamAI에 포함된 계정은 제외하고, TeamAI에 등록되지 않은 별개 단독 Claude Code 계정은 함께 표시합니다. (계정 식별자가 없는 단독 토큰은 TeamAI Claude 계정이 있을 때 중복 방지를 위해 생략합니다.)
    - **Gemini 중복 방지**: TeamAI Gemini 응답에는 계정 식별자가 없으므로, TeamAI Gemini 한도가 있으면 중복 없이 TeamAI Gemini를 표시하고 없을 때 단독 Gemini CLI OAuth 한도를 표시합니다.
  - **0% 소진 상태 유지**: 잔여 한도가 `0%`(소진)이고 초기화 예정 시각이 아직 미래라면 마지막 관측 후 30분이 지나더라도 `오래됨`으로 가리지 않고 `소진` 배지 + `0%` + 초기화 예정 시각을 유지합니다. 초기화 시각이 지나면 `재측정 필요`로 전환됩니다.
  - **계정별 별칭·플랜 설정**: 감지된 Claude·Codex·Gemini 계정마다 기기별 HMAC-SHA256 키로 연결된 6자리 기본 코드와 로컬 별칭(1~8자)·플랜 표시를 자유롭게 지정할 수 있습니다.
- **작업 세션별 사용량 목록 (`세션별` 탭)**:
  - 팝오버 상단 `요약` | `세션별` 탭에서 최근 30일간 Claude Code · Codex · Gemini CLI 작업 세션별 토큰 수, 추정 환산액(`USD ↔ KRW` 연동), 주요 모델, 호출 수, 마지막 활동 시각을 **`전체` | `Claude` | `Codex` | `Gemini`** 4개 필터와 `최신순`/`비용순` 정렬로 확인할 수 있습니다(상위 50개 표시).
  - 프라이버시 보호를 위해 대화 원문, 이메일, 사용자명, 전체 경로(`/Users/...`)는 절대 저장하거나 표시하지 않고 정제된 프로젝트 이름(또는 기기별 소금을 쓴 8자리 세션 해시)만 표시합니다.
- **토큰 환산액 & 최근 12주 히트맵**:
  - 로컬 `~/.claude/projects`, `~/.codex/sessions`, `~/.codex/archived_sessions`, `~/.gemini/tmp/*/chats` 로그를 중복 제거해 오늘·이번 달 추정 환산액과 84일 일별 토큰 히트맵을 표시합니다.
  - `USD ↔ KRW` 전환은 [ECB 일별 공개 환율](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)만 조회하며, 사용량·계정 정보는 전송하지 않습니다.
- **UI & 테마**: `shadcn/ui` Zinc 라이트/다크/시스템 테마 전환과 AI 브랜드 대표 색 점·바(Claude 테라코타 · Codex 에메랄드 · Gemini 블루)를 제공합니다.

## 설치 (공증 DMG 배포판)

1. GitHub Releases에서 `AiUsageBoard-1.3.3.dmg`를 내려받아 엽니다.
2. `AiUsageBoard.app`을 `Applications` 폴더로 끌어다 놓습니다.
3. 실행하면 Dock 아이콘 없이 메뉴 막대에 아이콘과 오늘의 추정 토큰 환산액이 표시됩니다. 팝오버를 닫아도 10분마다 자동 갱신하고 절전 해제 시 다시 읽습니다.

> **요구 사항**: macOS 14.0+ (Apple Silicon 및 Intel Universal), Python 3.9 이상(Xcode Command Line Tools 또는 Homebrew `python3`).

## 소스 빌드 및 DMG 패키징

### 로컬 개발·검증

```sh
env -u MAC_PROFILE -u TEAM_ID SIGN_IDENTITY=- ./check.sh
Beta/test.sh
```

수집기 단독 실행 및 감사:

```sh
/usr/bin/python3 -I usage.py local
/usr/bin/python3 -I usage.py audit
```

### 범용 `AiUsageBoard.app` 및 DMG 빌드

```sh
# 임시 서명 드라이런 (Universal arm64 + x86_64 + DMG 구조/권한/프라이버시 자동 검증)
UNIVERSAL=1 APP_NAME=AiUsageBoard BUNDLE_ID=me.riyenas.AiUsageBoard APP_VERSION=1.3.3 APP_BUILD=7 SIGN_IDENTITY=- scripts/package-dmg.sh

# 공증용 빌드 (Developer ID Application + Hardened Runtime + Timestamp)
UNIVERSAL=1 APP_NAME=AiUsageBoard BUNDLE_ID=me.riyenas.AiUsageBoard APP_VERSION=1.3.3 APP_BUILD=7 \
  SIGN_IDENTITY="Developer ID Application: <TEAM>" scripts/package-dmg.sh
```

`scripts/package-dmg.sh`는 `AiUsageBoard.app` 안에 `usage.py`와 `AppIcon.icns`를 완전 포함해 자립형 범용 번들을 만들고, `UDZO` 압축 DMG 생성 후 읽기 전용 마운트로 번들 구조·권한·`Info.plist`·개인 경로 부재·독립 실행을 자동 검증합니다.

## 프라이버시 & 네트워크 요청 안내

- **로컬 처리 우선**: 로컬 로그에서 토큰 수·모델·한도·세션 메타데이터만 집계하며, 대화 원문·프롬프트·코드·이메일 원문·OAuth 토큰을 로그·스냅샷(`summary.json`)·사용량 이력(`quota-history.json`)·설정 파일·화면에 저장하거나 출력하지 않습니다. 계정 식별자는 기기별 무작위 소금을 쓴 HMAC-SHA256 해시로 저장하며, 일부 Gemini 로그인은 이메일을 해시한 값입니다. 새 키가 든 파일만 새어 나가면 이메일을 추측해 맞춰 볼 수 없지만, 소금 파일(`~/Library/Application Support/UsageBoard/hash-salt`)까지 함께 읽히면 가능합니다. 1.3.0 이하에서 만든 예전 키는 그 계정이 다시 보일 때까지 소금 없는 SHA-256으로 남습니다.
- **네트워크 요청 전체 목록 (읽기 전용)**:
  1. `https://api.anthropic.com/api/oauth/usage` — 로컬 Claude Code OAuth 자격 증명이 유효할 때만 메모리에서 토큰을 읽어 5시간·주간 한도만 조회합니다. 미로그인·만료·키체인 거부/타임아웃(30분 백오프)·오프라인 시 안전하게 건너뜁니다.
  2. `https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist` 및 `https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota` — 로컬 Gemini CLI OAuth 자격 증명(`~/.gemini/oauth_creds.json`)이 유효할 때만 메모리에서 토큰을 읽어 Gemini 잔여 한도·초기화 시각·플랜 등급만 조회합니다. 심볼릭 링크 차단·크기 제한·만료/NaN 방어를 적용하며, 미로그인·만료·오류 시 안전하게 건너뜁니다.
  3. `https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml` — USD/KRW 환산 표시를 위한 공개 환율 XML만 내려받습니다(계정·사용량 정보 미전송).
- **선택적 로컬 CLI 연동**:
  - **Codex CLI 로컬 IPC**: 로컬 `codex` CLI가 있으면 표준 입출력 `codex app-server --stdio`로 `account/rateLimits/read`를 한 번만 요청하며, 로그인·인증 정보 조회를 요청하지 않습니다.
  - **TeamAI CLI (선택 사항)**: 필수 의존이 아니며, 미설치 시 조용히 건너뛰고 단독 Claude · Codex · Gemini만으로 완전 동작합니다. 설치된 환경에서만 실행 파일 경로·권한을 검증한 뒤 `teamai usage --json --redact full`을 비차단 타임아웃으로 1회 실행합니다. 이메일은 가려진 상태로 받으며, 잔여 한도·초기화 시각·측정 시각·플랜과 Claude 계정 ID의 기기별 HMAC-SHA256 해시만 보관합니다.
- **중복 제거**:
  - Claude는 메시지 ID당 최신 기록 한 건만 집계합니다.
  - Codex는 세션과 누계 토큰 키로 `.codex/sessions`와 `.codex/archived_sessions` 복제본을 하나로 묶어 비용·토큰·세션 목록 모두 한 번만 집계합니다.
  - Gemini는 `~/.gemini/tmp/*/chats`의 `.json`·`.jsonl` 기록에서 메시지 ID 기준으로 중복을 제거해 집계합니다.

## 추정 단가 기준 (2026-12-27)

표준 API 토큰 100만 개당 USD 추정 기준이며 실제 청구액·구독료와 다릅니다. 미지원 모델은 토큰과 히트맵·세션 목록에 포함하되 환산액은 `단가 미지원`으로 표시하고 합계에서 제외합니다.

| 모델 | 일반 입력 | 출력 | 캐시 읽기 | 쓰기 단기 / 장기 |
|---|---:|---:|---:|---:|
| Claude Fable 5.2 | 8 | 40 | 0.20 | 10 / 16 |
| Claude Opus 5.6, 5.5 | 4 | 20 | 0.20 | 5 / 8 |
| Claude Sonnet 5.6, 5.5 | 2 | 10 | 0.10 | 2.5 / 4 |
| Claude Haiku 5.5 ≤100k | 0.10 | 0.50 | 0.01 | 0.125 / 0.20 |
| Claude Haiku 5.5 >100k | 0.50 | 2.50 | 0.05 | 0.625 / 1 |
| Claude Opus 5, 4.8 | 5 | 25 | 0.50 | 6.25 / 10 |
| Claude Sonnet 4.6 | 3 | 15 | 0.30 | 3.75 / 6 |
| GPT-6.3 Astra ≤272k | 8 | 40 | 0.40 | 10 / 20 |
| GPT-6.3 Astra >272k | 16 | 60 | 0.80 | 20 / 40 |
| Gemini 2.5 Pro ≤200k | 1.25 | 10 | 0.125 | — |
| Gemini 2.5 Pro >200k | 2.50 | 15 | 0.25 | — |
| Gemini 2.5 Flash | 0.30 | 2.50 | 0.03 | — |
| Gemini 2.5 Flash-Lite | 0.10 | 0.40 | 0.01 | — |
| Gemini 2.0 Flash | 0.10 | 0.40 | 0.025 | — |
| Gemini 2.0 Flash-Lite | 0.075 | 0.30 | — | — |

[Anthropic](https://platform.claude.com/docs/en/about-claude/pricing)의 캐시 쓰기는 5분/1시간별로 분리하고, [OpenAI](https://developers.openai.com/api/docs/pricing)의 일반 입력에서 캐시 읽기를 차감합니다. [Google Gemini](https://ai.google.dev/gemini-api/docs/pricing)의 생각(thoughts) 토큰은 출력 단가, 도구(tool) 프롬프트 토큰은 입력 단가로 계산합니다.
