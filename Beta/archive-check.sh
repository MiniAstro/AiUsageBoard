#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .build/testflight
work=$(mktemp -d .build/testflight/check.XXXXXX)
archive="$PWD/$work/UsageBoardBeta.xcarchive"
xcodebuild -quiet -project UsageBoardBeta.xcodeproj -scheme UsageBoardBeta -configuration Release \
  -destination 'generic/platform=macOS' -derivedDataPath "$PWD/.build/testflight/Derived" \
  -archivePath "$archive" CODE_SIGNING_ALLOWED=NO archive
app="$archive/Products/Applications/AiUsageBoard.app"
test "$(plutil -extract CFBundleIdentifier raw "$app/Contents/Info.plist")" = me.riyenas.UsageBoard
test "$(plutil -extract CFBundleDisplayName raw "$app/Contents/Info.plist")" = AiUsageBoard
test "$(plutil -extract CFBundleName raw "$app/Contents/Info.plist")" = AiUsageBoard
test "$(plutil -extract CFBundleExecutable raw "$app/Contents/Info.plist")" = AiUsageBoard
if plutil -p "$app/Contents/Info.plist" | grep -q Beta; then exit 1; fi
test "$(plutil -extract LSUIElement raw "$app/Contents/Info.plist")" = true
test "$(plutil -extract ITSAppUsesNonExemptEncryption raw "$app/Contents/Info.plist")" = false
test "$(plutil -extract LSMinimumSystemVersion raw "$app/Contents/Info.plist")" = 14.0
if plutil -extract TFInternalTestingOnly raw "$app/Contents/Info.plist" >/dev/null 2>&1; then exit 1; fi
test -f "$app/Contents/Resources/AppIcon.icns"
plutil -lint "$app/Contents/Resources/PrivacyInfo.xcprivacy"
architectures=$(lipo -archs "$app/Contents/MacOS/AiUsageBoard")
[[ " $architectures " == *" arm64 "* && " $architectures " == *" x86_64 "* ]]
if find "$app" -type f | grep -E '\.(py|jsonl|log|env|pem|p12|mobileprovision)$'; then exit 1; fi
archive_pat='/usr/bin/python|local.personal.UsageBoard|UsageBoard/Menu|/\.codex/|/\.claude/|HomeDiscovery|TFInternalTestingOnly|beta\.scope\.home|beta\.scope\.team'
if strings "$app/Contents/MacOS/AiUsageBoard" | grep -iE "$archive_pat"; then exit 1; fi
if strings "$app/Contents/MacOS/AiUsageBoard" | grep -F -e "$HOME/"; then exit 1; fi
echo "$archive"
