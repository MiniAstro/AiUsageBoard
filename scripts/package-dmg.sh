#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

app_name="${APP_NAME:-AiUsageBoard}"
bundle_id="${BUNDLE_ID:-me.riyenas.AiUsageBoard}"
app_version="${APP_VERSION:-1.0.0}"
app_build="${APP_BUILD:-1}"
universal="${UNIVERSAL:-1}"
identity="${SIGN_IDENTITY:--}"
out_dir="${OUT_DIR:-.build/release}"
dmg_path="${DMG_PATH:-$out_dir/${app_name}-${app_version}.dmg}"

work=$(mktemp -d "${TMPDIR:-/tmp}/aiusageboard-dmg.XXXXXX")
work=$(cd "$work" && pwd -P)
chmod 700 "$work"
mnt="$work/mnt"
stage="$work/stage"
attached=0
mkdir -p "$mnt" "$stage" "$(dirname "$dmg_path")"

cleanup() {
  if [[ "$attached" == "1" ]] || mount | grep -Fq " on $mnt "; then
    hdiutil detach "$mnt" -quiet || hdiutil detach "$mnt" -force -quiet || true
    attached=0
  fi
  rm -rf "$work"
}
trap cleanup EXIT

if [[ -n ${APP_PATH:-} ]]; then
  built_app="$APP_PATH"
else
  OUT_DIR="$work/app" \
  APP_NAME="$app_name" \
  BUNDLE_ID="$bundle_id" \
  APP_VERSION="$app_version" \
  APP_BUILD="$app_build" \
  UNIVERSAL="$universal" \
  SIGN_IDENTITY="$identity" \
  ENTITLEMENTS="${ENTITLEMENTS:-}" \
  ./build.sh
  built_app="$work/app/$app_name.app"
fi

test -d "$built_app"

(
  umask 022
  ditto "$built_app" "$stage/$app_name.app"
  ln -s /Applications "$stage/Applications"
)

rm -f "$dmg_path"
hdiutil create \
  -volname "$app_name" \
  -srcfolder "$stage" \
  -ov \
  -format UDZO \
  -imagekey zlib-level=9 \
  "$dmg_path" >/dev/null

if [[ "$identity" != "-" ]]; then
  codesign --force --timestamp --sign "$identity" "$dmg_path"
  codesign --verify --verbose=2 "$dmg_path"
fi

# --- Verify mounted DMG structure, metadata, permissions, privacy & standalone execution ---
hdiutil attach -readonly -nobrowse -mountpoint "$mnt" "$dmg_path" >/dev/null
attached=1
mounted_app="$mnt/$app_name.app"
mounted_info="$mounted_app/Contents/Info.plist"
mounted_bin="$mounted_app/Contents/MacOS/$app_name"
mounted_py="$mounted_app/Contents/Resources/usage.py"

test -d "$mounted_app"
test -L "$mnt/Applications"
test "$(readlink "$mnt/Applications")" = "/Applications"
test "$(plutil -extract CFBundleDisplayName raw "$mounted_info")" = "$app_name"
test "$(plutil -extract CFBundleName raw "$mounted_info")" = "$app_name"
test "$(plutil -extract CFBundleExecutable raw "$mounted_info")" = "$app_name"
test "$(plutil -extract CFBundleIdentifier raw "$mounted_info")" = "$bundle_id"
test "$(plutil -extract CFBundleShortVersionString raw "$mounted_info")" = "$app_version"
test "$(plutil -extract CFBundleVersion raw "$mounted_info")" = "$app_build"
test "$(plutil -extract LSUIElement raw "$mounted_info")" = true
test "$(plutil -extract LSMinimumSystemVersion raw "$mounted_info")" = "14.0"
test -f "$mounted_app/Contents/Resources/AppIcon.icns"
test -f "$mounted_py"
test ! -d "$mounted_app/Contents/PlugIns"
test ! -e "$mounted_app/Contents/embedded.provisionprofile"

# Permissions check: world-readable, never group/world-writable
if find "$mounted_app" -perm +022 | grep -q .; then
  echo "Unexpected writable permissions inside DMG bundle" >&2
  exit 1
fi
test -x "$mounted_bin"
test -r "$mounted_py"

# Architecture check
if [[ "$universal" == "1" ]]; then
  archs=$(lipo -archs "$mounted_bin")
  [[ " $archs " == *" arm64 "* && " $archs " == *" x86_64 "* ]]
fi

# Privacy check: no builder home path or personal mail addresses in binary or bundled script
privacy_pattern='[A-Za-z0-9._%+-]+@(gmail|naver|icloud|me|hotmail|outlook)\.com'
if strings "$mounted_bin" | grep -E -e "$privacy_pattern" || strings "$mounted_bin" | grep -F -e "$HOME/"; then
  echo "Forbidden personal path/string found in binary" >&2
  exit 1
fi
if grep -E -e "$privacy_pattern" "$mounted_py" || grep -F -e "$HOME/" "$mounted_py"; then
  echo "Forbidden personal path/string found in bundled usage.py" >&2
  exit 1
fi

# Standalone execution check (outside repository with isolated HOME)
empty_home="$work/empty-home"
mkdir -p "$empty_home"
audit_out=$(cd /tmp && env HOME="$empty_home" /usr/bin/python3 -I "$mounted_py" audit)
test "$audit_out" = "{}"

codesign --verify --deep --strict "$mounted_app"

hdiutil detach "$mnt" -quiet
attached=0

echo "DMG verified: $dmg_path"
shasum -a 256 "$dmg_path"
if [[ "$identity" != "-" ]]; then
  cat <<EOF
Next (Release Engineer notarization):
  xcrun notarytool submit "$dmg_path" --keychain-profile "<NOTARY_PROFILE>" --wait
  xcrun stapler staple "$dmg_path"
  spctl --assess --type open --context context:primary-signature --verbose=2 "$dmg_path"
EOF
fi
