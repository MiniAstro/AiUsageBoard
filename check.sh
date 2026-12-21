#!/bin/bash
set -eu
/usr/bin/python3 -m unittest
mkdir -p .build
xcrun swiftc -parse-as-library Sources/Board.swift Sources/Forecast.swift Sources/Currency.swift Sources/Names.swift Sources/Checks.swift -o .build/check
.build/check
session=$(mktemp -d .build/relaunch.XXXXXX)
.build/check save "$session"
.build/check reload "$session"
./build.sh
base=.build/menu/UsageBoard.app/Contents
test "$(plutil -extract LSUIElement raw "$base/Info.plist")" = true
test ! -d "$base/PlugIns"
if otool -L "$base/MacOS/UsageBoard" | grep -q WidgetKit; then exit 1; fi
if codesign -d --entitlements - .build/menu/UsageBoard.app 2>/dev/null | grep -q com.apple.security.application-groups; then exit 1; fi
