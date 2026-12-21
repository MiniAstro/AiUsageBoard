#!/bin/bash
set -euo pipefail
umask 022
cd "$(dirname "$0")"

if [[ "${RELEASE_APP:-0}" == "1" ]]; then
  APP_NAME="${APP_NAME:-AiUsageBoard}"
  UNIVERSAL="${UNIVERSAL:-1}"
fi

app_name="${APP_NAME:-UsageBoard}"
out_dir="${OUT_DIR:-.build/menu}"
universal="${UNIVERSAL:-0}"
identity="${SIGN_IDENTITY:--}"

if [[ "$app_name" == "AiUsageBoard" ]]; then
  default_bundle_id="me.riyenas.AiUsageBoard"
  default_display_name="AiUsageBoard"
  default_version="1.0.0"
  default_build="1"
else
  default_bundle_id="local.personal.UsageBoard"
  default_display_name="AI 사용량"
  default_version="1.1"
  default_build="2"
fi

bundle_id="${BUNDLE_ID:-$default_bundle_id}"
display_name="${DISPLAY_NAME:-$default_display_name}"
app_version="${APP_VERSION:-$default_version}"
app_build="${APP_BUILD:-$default_build}"

app="$out_dir/$app_name.app"
base="$app/Contents"
extra=""
sign=()

if [[ -e "$base/PlugIns" || -e "$base/embedded.provisionprofile" ]]; then
  echo "Back up and move the previous $out_dir bundle before rebuilding" >&2
  exit 1
fi

mkdir -p "$base/MacOS" "$base/Resources"
cp usage.py "$base/Resources/usage.py"
chmod 644 "$base/Resources/usage.py"

# Build AppIcon.icns from Beta/Assets.xcassets/AppIcon.appiconset when available
iconset_src="Beta/Assets.xcassets/AppIcon.appiconset"
icon_plist=""
if [[ -d "$iconset_src" ]] && command -v iconutil >/dev/null 2>&1; then
  icon_tmp=$(mktemp -d "${TMPDIR:-/tmp}/aiusageboard-icon.XXXXXX")
  trap 'rm -rf "$icon_tmp"' EXIT
  iconset="$icon_tmp/AppIcon.iconset"
  mkdir -p "$iconset"
  cp "$iconset_src/icon-16-1.png"  "$iconset/icon_16x16.png"
  cp "$iconset_src/icon-16-2.png"  "$iconset/icon_16x16@2x.png"
  cp "$iconset_src/icon-32-1.png"  "$iconset/icon_32x32.png"
  cp "$iconset_src/icon-32-2.png"  "$iconset/icon_32x32@2x.png"
  cp "$iconset_src/icon-128-1.png" "$iconset/icon_128x128.png"
  cp "$iconset_src/icon-128-2.png" "$iconset/icon_128x128@2x.png"
  cp "$iconset_src/icon-256-1.png" "$iconset/icon_256x256.png"
  cp "$iconset_src/icon-256-2.png" "$iconset/icon_256x256@2x.png"
  cp "$iconset_src/icon-512-1.png" "$iconset/icon_512x512.png"
  cp "$iconset_src/icon-512-2.png" "$iconset/icon_512x512@2x.png"
  iconutil -c icns "$iconset" -o "$base/Resources/AppIcon.icns"
  chmod 644 "$base/Resources/AppIcon.icns"
  icon_plist="<key>CFBundleIconFile</key><string>AppIcon</string>"
fi

if [[ -n ${MAC_PROFILE:-} ]]; then
  if [[ $identity == - ]]; then
    echo "Ad hoc builds cannot use a protected Keychain profile" >&2
    exit 1
  fi
  group="${TEAM_ID:?set TEAM_ID}.$bundle_id"
  security cms -D -i "$MAC_PROFILE" | /usr/bin/python3 -I -c '
import datetime, plistlib, sys
profile = plistlib.loads(sys.stdin.buffer.read())
team, bid = sys.argv[1], sys.argv[2]
entitlements = profile["Entitlements"]
assert "OSX" in profile["Platform"]
assert profile["ExpirationDate"] > datetime.datetime.utcnow()
assert profile["TeamIdentifier"] == [team]
assert entitlements["com.apple.application-identifier"] == team+"."+bid
assert entitlements.get("get-task-allow") or entitlements.get("com.apple.security.get-task-allow")
' "$TEAM_ID" "$bundle_id"
  cp "$MAC_PROFILE" "$base/embedded.provisionprofile"
  extra="<key>AddressGroup</key><string>$group</string>"
  cat > "$out_dir/keys.plist" <<EOF
<plist version="1.0"><dict>
<key>com.apple.application-identifier</key><string>$group</string>
<key>com.apple.developer.team-identifier</key><string>$TEAM_ID</string>
<key>keychain-access-groups</key><array><string>$group</string></array>
</dict></plist>
EOF
  sign=(--entitlements "$out_dir/keys.plist")
elif [[ $identity != - ]]; then
  # Hardened Runtime + secure timestamp for Developer ID notarization
  sign=(--options runtime --timestamp)
  if [[ -n ${ENTITLEMENTS:-} ]]; then
    sign+=(--entitlements "$ENTITLEMENTS")
  fi
fi

cat > "$base/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>$app_name</string>
<key>CFBundleName</key><string>$app_name</string>
<key>CFBundleDisplayName</key><string>$display_name</string>
<key>CFBundleIdentifier</key><string>$bundle_id</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>$app_build</string>
<key>CFBundleShortVersionString</key><string>$app_version</string>
<key>LSApplicationCategoryType</key><string>public.app-category.utilities</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>LSUIElement</key><true/>
$icon_plist
$extra
</dict></plist>
EOF
chmod 644 "$base/Info.plist"

sources=(Sources/Board.swift Sources/Currency.swift Sources/Names.swift Sources/Accounts.swift Sources/App.swift)
if [[ "$universal" == "1" ]]; then
  bin_tmp=$(mktemp -d "${TMPDIR:-/tmp}/aiusageboard-bin.XXXXXX")
  trap 'rm -rf "${icon_tmp:-}" "$bin_tmp"' EXIT
  xcrun swiftc -O -target arm64-apple-macos14.0 -parse-as-library "${sources[@]}" -o "$bin_tmp/${app_name}-arm64"
  xcrun swiftc -O -target x86_64-apple-macos14.0 -parse-as-library "${sources[@]}" -o "$bin_tmp/${app_name}-x86_64"
  lipo -create "$bin_tmp/${app_name}-arm64" "$bin_tmp/${app_name}-x86_64" -output "$base/MacOS/$app_name"
  archs=$(lipo -archs "$base/MacOS/$app_name")
  [[ " $archs " == *" arm64 "* && " $archs " == *" x86_64 "* ]]
else
  xcrun swiftc -target "$(uname -m)-apple-macos14.0" -parse-as-library "${sources[@]}" -o "$base/MacOS/$app_name"
fi
chmod 755 "$base/MacOS/$app_name"
chmod -R go-w "$app"

codesign --force --sign "$identity" ${sign[@]+"${sign[@]}"} "$app"
codesign --verify --deep --strict "$app"
