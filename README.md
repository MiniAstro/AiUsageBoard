# AiUsageBoard

**macOS menu bar app for tracking AI account quotas, reset times, and token usage (Claude, Codex, Gemini).**

## Download

**[⬇ Download the latest release](https://github.com/MiniAstro/AiUsageBoard/releases/latest)** (`AiUsageBoard-1.2.0.dmg`)

- **Requirements**: macOS 14 (Sonoma) or later, Python 3.9+ (`/usr/bin/python3` from Xcode Command Line Tools, or Homebrew `python3`)
- **Universal binary**: Apple Silicon (arm64) + Intel (x86_64)
- **Signed with a Developer ID and notarized by Apple** (stapled), so Gatekeeper opens it without warnings
- **Install**: open the DMG → drag `AiUsageBoard.app` into `Applications` → launch it. It lives in the menu bar (no Dock icon).
- Free and open source under the [MIT License](LICENSE).

## What's new in 1.2.0

- **Standalone Claude, Codex and Gemini still work on their own**: any Mac with only the official Claude Code, Codex CLI and Gemini CLI logins keeps working exactly as before. Nothing new is required.
- **Optional TeamAI auto-aggregation**: if the `teamai` CLI is installed, the app runs `teamai usage --json --redact full` once (short, non-blocking timeout, read-only) and adds every Claude account and the Gemini quota it reports. If `teamai` is not installed, it is silently skipped.
- **Duplicate removal**: Claude accounts are matched by a SHA-256 hash of `accountUuid:organizationUuid`, so a standalone Claude Code login that is already in TeamAI is shown once, while separate standalone accounts are still listed. Gemini shows the TeamAI quota when present, otherwise the standalone Gemini CLI quota. Codex is always read from the local `codex` CLI / logs only.
- **Better Claude account identity**: when the stored credentials lack account IDs, the `oauthAccount` identifiers in `~/.claude.json` (or the matching `CLAUDE_CONFIG_DIR/.claude.json`) are used as a fallback, giving stable per-account codes and reliable deduplication.

## Features

- **Remaining quota per account** with low (≤10%) / exhausted (0%) badges
- **Reset date & time** for every quota window
- **Token cost estimate** for today and this month (USD ↔ KRW)
- **12-week heatmap** of daily token activity
- **Per-session tab** for the last 30 days of Claude Code / Codex / Gemini CLI sessions
- **Dark / Light / System theme** and AI brand color bars (Claude terracotta · Codex emerald · Gemini blue)

## Privacy

- **No telemetry, no accounts, no server of ours.** Everything is computed on your Mac and stored only under `~/Library/Application Support/UsageBoard`.
- **Read-only local logs**: token counts, models and quota fields are aggregated from `~/.claude/projects`, `~/.codex/sessions`, `~/.codex/archived_sessions` and `~/.gemini/tmp/*/chats`. Conversation text, prompts, code, e-mail addresses and OAuth tokens are never written to disk or logs.
- **Session list is sanitized**: only a cleaned-up project folder name (or an 8-character anonymous hash) is shown, never user names or full `/Users/...` paths.
- **Network requests the app makes** (read-only, nothing else):
  - `https://api.anthropic.com/api/oauth/usage` — only if you are logged in to Claude Code; your existing token is read in memory only and never stored.
  - `https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist` and `:retrieveUserQuota` — only if you are logged in to Gemini CLI (`~/.gemini/oauth_creds.json`); token read in memory only.
  - `https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml` — public ECB exchange rates for USD ↔ KRW. No usage or account data is sent.
- **Codex**: if the `codex` CLI is installed, `codex app-server --stdio` is asked once for `account/rateLimits/read` over local stdio.
- **TeamAI (optional)**: only if the `teamai` CLI is installed, `teamai usage --json --redact full` is run once locally; only hashed account identifiers and remaining quota are read, never raw e-mail addresses.

---

## 상세 안내 (한국어)

macOS 14 이상에서 **Claude Code · Codex · Gemini CLI 계정의 잔여 한도·초기화 예정 시각·토큰 환산액·최근 12주 활동 히트맵·작업 세션별 사용량**을 메뉴 막대에서 바로 확인하는 네이티브 유틸리티입니다. 별도의 외부 중계 도구 없이 단독 Claude Code · Codex · Gemini CLI만으로 어떤 Mac에서도 100% 독립 동작하며, 로컬에 `teamai` CLI가 설치된 환경에서는 TeamAI의 다중 Claude · Gemini 계정과 미등록 단독 계정을 중복 없이 자동으로 함께 표시합니다. [AI Token Monitor](https://github.com/soulduse/ai-token-monitor)의 기능 범위를 참고해 독립 구현했습니다.

## 주요 기능 (v1.2.0)

- **3사 계정 잔여 한도 & 초기화 시각 (`요약` 탭)**:
  - **Claude (Anthropic)**: 로컬 Claude Code 자격 증명(`~/.claude/.credentials.json`, `CLAUDE_CONFIG_DIR` 또는 비차단·백오프 적용 macOS Keychain `"Claude Code-credentials"`)을 읽기 전용으로 감지해 Anthropic OAuth usage API에서 5시간·주간 잔여율과 초기화 예정 시각을 자동 표시합니다.
  - **Codex (OpenAI)**: 로컬 Codex CLI가 있으면 `codex app-server`(`account/rateLimits/read`)로 실시간 5시간·주간 잔여율·초기화 시각·플랜을 조회하며, 미설치/실패 시 로컬 세션 로그 관측(7일 lookback)으로 안전하게 폴백합니다. (TeamAI가 설치되어 있더라도 Codex는 항상 로컬 `codex` CLI/로그 기준으로만 수집합니다.)
  - **Gemini (Google)**: 로컬 Gemini CLI 자격 증명(`~/.gemini/oauth_creds.json`)을 읽기 전용으로 감지해 Google Code Assist 표준 엔드포인트(`loadCodeAssist` / `retrieveUserQuota`)에서 Gemini 계정 잔여율과 초기화 예정 시각을 자동 표시합니다(여러 모델 버킷이 반환되면 가장 보수적인 최저 잔여율 기준 표시).
  - **선택적 `teamai` CLI 자동 감지 (미설치 시 완전 독립 동작)**: 로컬에 `teamai` CLI가 설치되어 있으면 `teamai usage --json --redact full`을 짧은 타임아웃으로 1회 읽기 전용 조회해 등록된 모든 Claude 계정(개수 제한 없이 동적 표시)과 Gemini 한도를 자동으로 합산합니다.
    - **중복 제거 규칙**: TeamAI Claude 계정의 `accountUuid:organizationUuid` SHA-256 해시와 단독 Claude Code OAuth 자격 증명의 계정/조직 해시를 대조해 이미 TeamAI에 포함된 계정은 제외하고, TeamAI에 등록되지 않은 별개 단독 Claude Code 계정은 함께 표시합니다. (계정 식별자가 없는 익명 단독 토큰은 TeamAI Claude 계정이 있을 때 중복 방지를 위해 생략합니다.)
    - **Gemini 중복 방지**: TeamAI Gemini 응답에는 계정 식별자가 없으므로, TeamAI Gemini 한도가 있으면 중복 없이 TeamAI Gemini를 표시하고 없을 때 단독 Gemini CLI OAuth 한도를 표시합니다.
  - **0% 소진 상태 유지**: 잔여 한도가 `0%`(소진)이고 초기화 예정 시각이 아직 미래라면 마지막 관측 후 30분이 지나더라도 `오래됨`으로 가리지 않고 `소진` 배지 + `0%` + 초기화 예정 시각을 유지합니다. 초기화 시각이 지나면 `재측정 필요`로 전환됩니다.
  - **계정별 별칭·플랜 설정**: 감지된 Claude·Codex·Gemini 계정마다 안정적인 해시 기반 6자리 기본 코드와 로컬 별칭(1~8자)·플랜 표시를 자유롭게 지정할 수 있습니다.
- **작업 세션별 사용량 목록 (`세션별` 탭)**:
  - 팝오버 상단 `요약` | `세션별` 탭에서 최근 30일간 Claude Code · Codex · Gemini CLI 작업 세션별 토큰 수, 추정 환산액(`USD ↔ KRW` 연동), 주요 모델, 호출 수, 마지막 활동 시각을 **`전체` | `Claude` | `Codex` | `Gemini`** 4개 필터와 `최신순`/`비용순` 정렬로 확인할 수 있습니다(상위 50개 표시).
  - 프라이버시 보호를 위해 대화 원문, 이메일, 사용자명, 전체 경로(`/Users/...`)는 절대 저장하거나 표시하지 않고 정제된 프로젝트 이름(또는 8자리 익명 세션 식별자)만 표시합니다.
- **토큰 환산액 & 최근 12주 히트맵**:
  - 로컬 `~/.claude/projects`, `~/.codex/sessions`, `~/.codex/archived_sessions`, `~/.gemini/tmp/*/chats` 로그를 중복 제거해 오늘·이번 달 추정 환산액과 84일 일별 토큰 히트맵을 표시합니다.
  - `USD ↔ KRW` 전환은 [ECB 일별 공개 환율](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)만 조회하며, 사용량·계정 정보는 전송하지 않습니다.
- **UI & 테마**: `shadcn/ui` Zinc 라이트/다크/시스템 테마 전환과 AI 브랜드 대표 색 점·바(Claude 테라코타 · Codex 에메랄드 · Gemini 블루)를 제공합니다.

## 설치 (공증 DMG 배포판)

1. GitHub Releases에서 `AiUsageBoard-1.2.0.dmg`를 내려받아 엽니다.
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
UNIVERSAL=1 APP_NAME=AiUsageBoard BUNDLE_ID=me.riyenas.AiUsageBoard APP_VERSION=1.2.0 APP_BUILD=3 SIGN_IDENTITY=- scripts/package-dmg.sh

# 공증용 빌드 (Developer ID Application + Hardened Runtime + Timestamp)
UNIVERSAL=1 APP_NAME=AiUsageBoard BUNDLE_ID=me.riyenas.AiUsageBoard APP_VERSION=1.2.0 APP_BUILD=3 \
  SIGN_IDENTITY="Developer ID Application: <TEAM>" scripts/package-dmg.sh
```

`scripts/package-dmg.sh`는 `AiUsageBoard.app` 안에 `usage.py`와 `AppIcon.icns`를 완전 포함해 자립형 범용 번들을 만들고, `UDZO` 압축 DMG 생성 후 읽기 전용 마운트로 번들 구조·권한·`Info.plist`·개인 경로 부재·독립 실행을 자동 검증합니다.

## 프라이버시 & 네트워크 요청 안내

- **로컬 처리 우선**: 로컬 로그에서 토큰 수·모델·한도·세션 메타데이터만 집계하며, 대화 원문·프롬프트·코드·이메일·OAuth 토큰을 로그·스냅샷(`summary.json`)·설정 파일·화면에 절대 저장하거나 출력하지 않습니다.
- **네트워크 요청 전체 목록 (읽기 전용)**:
  1. `https://api.anthropic.com/api/oauth/usage` — 로컬 Claude Code OAuth 자격 증명이 유효할 때만 메모리에서 토큰을 읽어 5시간·주간 한도만 조회합니다. 미로그인·만료·키체인 거부/타임아웃(30분 백오프)·오프라인 시 안전하게 건너뜁니다.
  2. `https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist` 및 `https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota` — 로컬 Gemini CLI OAuth 자격 증명(`~/.gemini/oauth_creds.json`)이 유효할 때만 메모리에서 토큰을 읽어 Gemini 잔여 한도·초기화 시각·플랜 등급만 조회합니다. 심볼릭 링크 차단·크기 제한·만료/NaN 방어를 적용하며, 미로그인·만료·오류 시 안전하게 건너뜁니다.
  3. `https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml` — USD/KRW 환산 표시를 위한 공개 환율 XML만 내려받습니다(계정·사용량 정보 미전송).
- **선택적 로컬 CLI 연동**:
  - **Codex CLI 로컬 IPC**: 로컬 `codex` CLI가 있으면 표준 입출력 `codex app-server --stdio`로 `account/rateLimits/read`를 한 번만 요청하며, 로그인·인증 정보 조회를 요청하지 않습니다.
  - **TeamAI CLI (선택 사항)**: 필수 의존이 아니며, 미설치 시 조용히 건너뛰고 단독 Claude · Codex · Gemini만으로 완전 동작합니다. 설치된 환경에서만 실행 파일 경로·권한을 검증한 뒤 `teamai usage --json --redact full`을 비차단 타임아웃으로 1회 실행해 이메일 원문 없이 해시된 식별자와 잔여 한도만 읽습니다.
- **중복 제거**:
  - Claude는 메시지 ID당 최신 기록 한 건만 집계합니다.
  - Codex는 세션과 누계 토큰 키로 `.codex/sessions`와 `.codex/archived_sessions` 복제본을 하나로 묶어 비용·토큰·세션 목록 모두 한 번만 집계합니다.
  - Gemini는 `~/.gemini/tmp/*/chats`의 `.json`·`.jsonl` 기록에서 메시지 ID 기준으로 중복을 제거해 집계합니다.

## 추정 단가 기준 (2026-12-22)

표준 API 토큰 100만 개당 USD 추정 기준이며 실제 청구액·구독료와 다릅니다. 미지원 모델은 토큰과 히트맵·세션 목록에 포함하되 환산액은 `단가 미지원`으로 표시하고 합계에서 제외합니다.

| 모델 | 일반 입력 | 출력 | 캐시 읽기 | 쓰기 단기 / 장기 |
|---|---:|---:|---:|---:|
| Claude Opus 5.5 | 4 | 20 | 0.20 | 5 / 8 |
| Claude Sonnet 5.5 | 2 | 10 | 0.10 | 2.5 / 4 |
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
