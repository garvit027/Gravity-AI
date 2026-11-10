#!/usr/bin/env bash
#
# packaging/notarize.sh
#
# Gravity AI is signed with a local identity and is NOT notarized because Apple
# Developer credentials are not configured in this environment. This script is a
# placeholder helper: when credentials become available, fill in the variables
# below and run it to submit the DMG to Apple for notarization and staple the
# ticket. It never installs or updates anything silently.
#
# Usage:
#   GRAVITY_APPLE_ID="you@example.com" \
#   GRAVITY_APP_SPECIFIC_PASSWORD="xxxx-xxxx-xxxx-xxxx" \
#   TEAM_ID="XXXXXXXXXX" \
#   ./packaging/notarize.sh build/GravityAI.dmg

set -euo pipefail

DMG="${1:?Usage: $0 <path-to-dmg>}"
APPLE_ID="${GRAVITY_APPLE_ID:?Set GRAVITY_APPLE_ID}"
APP_SPECIFIC_PASSWORD="${GRAVITY_APP_SPECIFIC_PASSWORD:?Set GRAVITY_APP_SPECIFIC_PASSWORD}"
TEAM_ID="${TEAM_ID:?Set TEAM_ID}"

if ! command -v xcrun >/dev/null 2>&1; then
  echo "xcrun not found: install Xcode Command Line Tools." >&2
  exit 1
fi

if [ ! -f "$DMG" ]; then
  echo "DMG not found: $DMG" >&2
  exit 1
fi

echo "==> Submitting $DMG for notarization..."
xcrun notarytool submit "$DMG" \
  --apple-id "$APPLE_ID" \
  --team-id "$TEAM_ID" \
  --password "$APP_SPECIFIC_PASSWORD" \
  --wait

echo "==> Stapling the notarization ticket..."
xcrun stapler staple "$DMG"

echo "==> Done. $DMG is notarized and stapled."
