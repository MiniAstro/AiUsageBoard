#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
base="${STAGE_DIR:-${TMPDIR:-/tmp}/aiusageboard-stage}"
mkdir -p "$base"
stage=$(mktemp -d "$base/coexist.XXXXXX")
mkdir "$stage/Applications"
localApp="$stage/Applications/UsageBoard.app"
betaApp="$stage/Applications/AiUsageBoard.app"
ditto .build/menu/UsageBoard.app "$localApp"
ditto "$1/Products/Applications/AiUsageBoard.app" "$betaApp"
test "$(plutil -extract CFBundleIdentifier raw "$localApp/Contents/Info.plist")" = local.personal.UsageBoard
test "$(plutil -extract CFBundleIdentifier raw "$betaApp/Contents/Info.plist")" = me.riyenas.UsageBoard
test "$(plutil -extract CFBundleName raw "$betaApp/Contents/Info.plist")" = AiUsageBoard
test "$(plutil -extract CFBundleExecutable raw "$betaApp/Contents/Info.plist")" = AiUsageBoard
strings "$betaApp/Contents/MacOS/AiUsageBoard" | grep -F UsageBoardBeta >/dev/null
strings "$localApp/Contents/MacOS/UsageBoard" | grep -F UsageBoard/Menu >/dev/null
echo "$stage"
