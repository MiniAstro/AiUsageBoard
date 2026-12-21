# AiUsageBoard · Mac App Store v1.0 (macOS 14 이상)

**AiUsageBoard**는 macOS 메뉴 막대에서 **Claude Code**와 **Codex**의 로컬 사용량, 잔여 한도, 추정 토큰 환산액, 최근 12주 활동 히트맵을 한눈에 확인하는 샌드박스 기반 네이티브 메뉴 막대 앱입니다.

- **앱 번들 / 표시 이름**: `AiUsageBoard.app` (`CFBundleDisplayName` / `CFBundleName` / `CFBundleExecutable` = `AiUsageBoard`)
- **번들 ID**: `me.riyenas.UsageBoard`
- **최소 OS / 아키텍처**: macOS 14.0+ · Universal (`arm64` + `x86_64`)
- **테마 & UI**: `shadcn/ui` Zinc 라이트/다크/시스템 테마 전환, AI 브랜드 대표 색(Claude 테라코타 · Codex 에메랄드), 0% 소진 배지 및 초기화 시각 표시
- **데이터 격리**: App Sandbox 컨테이너 내 `Application Support/UsageBoardBeta`와 앱 자체 기본 설정만 사용하며, 외부 CLI나 Python을 실행하지 않습니다.

## 원클릭 폴더 연결 (Mac App Store Guideline 2.4.5(i) 준수)

첫 실행 시 외부 접근과 네트워크 조회는 모두 꺼져 있으며, 메인 팝오버에 시작 안내 카드가 표시됩니다. 앱은 홈 폴더 전체 권한을 요청하지 않고, 사용자가 명시적으로 선택한 **개별 로그 폴더만 읽기 전용**으로 연결합니다.

1. **Claude Code 연결**: 버튼을 누르면 `NSOpenPanel`이 숨김 폴더 표시 상태로 기본 경로(`.claude/projects`)를 바로 열어 주며, ‘열기’ 한 번으로 읽기 전용 security-scoped bookmark가 저장됩니다.
   - **최근 5시간**(자정 경계를 넘는 롤링 5시간 로컬 사용 합계)·오늘·이번 달 토큰 및 추정 환산액, 호출 수, 활성 모델 요약을 메인 상단과 12주 히트맵에 표시합니다.
2. **Codex 연결**: 버튼을 누르면 기본 경로(`.codex/sessions`)가 바로 열리며 ‘열기’ 한 번으로 연결됩니다. 필요 시 데이터 설정에서 보관 세션(`.codex/archived_sessions`)도 같은 방식으로 추가할 수 있습니다.
   - 5시간·주간 잔여 한도 바(부족 `<=10%`, 소진 `0%` 배지 및 초기화 예정 일시), 토큰·환산액, 12주 히트맵을 표시합니다.
   - 잔여 한도가 `0%`(소진)이고 초기화 예정 시각이 아직 미래라면, 마지막 로그 관측 후 30분이 지나더라도 `오래됨`으로 가리지 않고 `소진` 배지와 `0%`, 초기화 예정 시각을 유지합니다. 초기화 시각이 지나면 `재측정 필요`로 전환됩니다.
3. **작업 세션별 사용량 목록 (`요약` | `세션별` 탭)**:
   - 팝오버 상단 세그먼트 탭에서 `세션별`을 누르면 최근 30일 이내 상위 50개 Claude Code·Codex 작업 세션의 프로젝트별 토큰 수, 추정 환산액(`USD ↔ KRW` 연동), 주요 모델, 호출 수, 마지막 활동 시각을 확인할 수 있습니다.
   - `전체` / `Claude` / `Codex` 필터와 `최신순` / `비용순` 정렬을 지원하며, `.codex/sessions`와 `.codex/archived_sessions`에 중복 존재하는 세션도 한 번만 집계합니다.
   - 프라이버시 보호를 위해 대화 원문, 이메일, 사용자명, 전체 경로(`/Users/...`)는 절대 저장하거나 표시하지 않고 정제된 프로젝트 이름(또는 8자리 익명 세션 식별자)만 표시합니다.

### 보안·개인정보 보호 범위

- 모든 로컬 로그 수집은 사용자가 선택한 폴더 안의 일반 `.jsonl` 파일만 줄 단위로 읽기 전용 집계합니다.
- 기본 경로 탐색 시 상위·하위 단계의 심볼릭 링크와 순환 링크(`ELOOP`)를 차단하고 안전하게 상위 경로로 폴백합니다.
- 수집 과정에서 숨김 파일, 심볼릭 링크, 8 MiB 초과 줄은 건너뛰며, 원본 파일은 절대 수정하거나 삭제하지 않습니다. 연결을 해제해도 원본 로그는 그대로 남습니다.
- 일별 토큰은 최근 84일의 지원 기록만 포함합니다. 미지원 단가, 캐시 비용 불일치, 누계 모순은 금액에서 제외하며, 중복 세션 파일(`.codex/sessions`와 `.codex/archived_sessions` 중복 포함)은 한 번만 집계합니다.
- 플랜 설정에서 최근 30분 이내 측정된 Codex 계정의 플랜을 로컬에 직접 지정하거나 해제할 수 있습니다. 계정 식별이 불가능한 최신 한도는 `계정 미확인`으로 분리합니다.
- **선택적 환율 조회**: 기본값은 로컬 전용(네트워크 미사용, USD 표시)입니다. 사용자가 `USD → KRW` 전환을 누르거나 데이터 설정에서 `ECB 공개 환율 조회 허용`을 켤 때만 유럽중앙은행(ECB) 일별 공개 환율 XML을 요청합니다. 사용량이나 계정 정보는 절대 전송하지 않으며, 오프라인 시 저장된 환율 또는 USD를 유지합니다.

## 배포 전 검증

저장소 루트에서 아래 순서로 단위/통합 테스트, 로컬 호환 검사, 서명 없는 범용 Release 아카이브 및 번들 분리 검사를 실행합니다.

```bash
set -eo pipefail
Beta/test.sh
env -u MAC_PROFILE -u TEAM_ID SIGN_IDENTITY=- ./check.sh
archive=$(Beta/archive-check.sh | tail -1)
Beta/stage-check.sh "$archive"
```

- `Beta/Info.plist`: `ITSAppUsesNonExemptEncryption = false` (표준 HTTPS ECB 환율 선택 조회 + CryptoKit SHA256 로컬 해시만 사용).
- `Beta/UsageBoardBeta.entitlements`: `com.apple.security.app-sandbox`, `com.apple.security.files.user-selected.read-only`, `com.apple.security.files.bookmarks.app-scope`, `com.apple.security.network.client`.
- `Beta/PrivacyInfo.xcprivacy`: `UserDefaults(CA92.1)`, `FileTimestamp(3B52.1)` 선언, 수집 데이터 없음(`NSPrivacyCollectedDataTypes` 빈 배열), 추적 없음(`NSPrivacyTracking = false`).
