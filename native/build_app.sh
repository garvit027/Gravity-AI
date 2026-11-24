#!/bin/zsh
# Build Gravity AI.app and GravityAI.dmg for this Mac.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build"
APP="$BUILD/Gravity AI.app"
CONTENTS="$APP/Contents"
RES="$CONTENTS/Resources"
APPROOT="$RES/app"
PYTHON_BIN="${PYTHON_BIN:-}"

# macOS stores Accessibility / Screen Recording / Microphone grants against the
# signed app's designated requirement. An ad-hoc signature pins that requirement
# to the binary's CDHash, so every rebuild silently invalidates permissions the
# user already granted. A stable local identity keeps the requirement tied to
# this certificate instead, so "already granted" keeps showing up after rebuilds.
SIGN_NAME="Gravity AI Local Signing"
SIGN_DIR="${GRAVITY_SIGNING_DIR:-$HOME/Library/Application Support/Gravity AI Signing}"
SIGN_KC="$SIGN_DIR/gravity-signing.keychain-db"
SIGN_PW_FILE="$SIGN_DIR/keychain-password"
SIGN_CERT="$SIGN_DIR/cert.pem"
SIGN_KEY="$SIGN_DIR/key.pem"

create_signing_identity() {
  mkdir -p "$SIGN_DIR"
  chmod 700 "$SIGN_DIR"
  if [[ -e "$SIGN_KC" ]]; then
    security delete-keychain "$SIGN_KC" >/dev/null 2>&1 || rm -f "$SIGN_KC"
  fi
  local pw
  pw="$(openssl rand -hex 24)"
  printf '%s' "$pw" > "$SIGN_PW_FILE"
  chmod 600 "$SIGN_PW_FILE"

  cat > "$SIGN_DIR/openssl.cnf" <<'EOF'
[req]
distinguished_name = dn
x509_extensions = v3
prompt = no
[dn]
CN = Gravity AI Local Signing
[v3]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
EOF
  openssl req -x509 -newkey rsa:2048 -keyout "$SIGN_KEY" -out "$SIGN_CERT" \
    -days 3650 -nodes -config "$SIGN_DIR/openssl.cnf" >/dev/null 2>&1
  chmod 600 "$SIGN_KEY"

  local p12="$SIGN_DIR/identity.p12"
  if ! openssl pkcs12 -export -legacy -out "$p12" -inkey "$SIGN_KEY" -in "$SIGN_CERT" \
      -passout "pass:$pw" -name "$SIGN_NAME" >/dev/null 2>&1; then
    openssl pkcs12 -export -out "$p12" -inkey "$SIGN_KEY" -in "$SIGN_CERT" \
      -passout "pass:$pw" -name "$SIGN_NAME" >/dev/null 2>&1 || true
  fi

  security create-keychain -p "$pw" "$SIGN_KC" >/dev/null 2>&1 || true
  security set-keychain-settings -lut 21600 "$SIGN_KC" >/dev/null 2>&1 || true
  security unlock-keychain -p "$pw" "$SIGN_KC" >/dev/null 2>&1 || true
  security import "$p12" -k "$SIGN_KC" -P "$pw" \
    -T /usr/bin/codesign -T /usr/bin/security >/dev/null 2>&1 || true
  security set-key-partition-list -S apple-tool:,apple: -s -k "$pw" \
    "$SIGN_KC" >/dev/null 2>&1 || true
  rm -f "$p12"
}

sign_app() {
  local pw
  if [[ -f "$SIGN_KC" && -f "$SIGN_PW_FILE" ]]; then
    pw="$(cat "$SIGN_PW_FILE")"
    security unlock-keychain -p "$pw" "$SIGN_KC" >/dev/null 2>&1 || true
    if codesign --force --deep --sign "$SIGN_NAME" --keychain "$SIGN_KC" \
        --identifier ai.gravity.desktop "$APP" >/dev/null 2>&1; then
      echo "Signed with stable local identity ($SIGN_NAME)"
      return 0
    fi
    echo "Stable identity exists but could not sign; recreating it." >&2
    security delete-keychain "$SIGN_KC" >/dev/null 2>&1 || true
    rm -f "$SIGN_PW_FILE"
  fi

  if [[ ! -f "$SIGN_KC" || ! -f "$SIGN_PW_FILE" ]]; then
    echo "Creating a stable local code-signing identity"
    create_signing_identity
    pw="$(cat "$SIGN_PW_FILE")"
    security unlock-keychain -p "$pw" "$SIGN_KC" >/dev/null 2>&1 || true
    if codesign --force --deep --sign "$SIGN_NAME" --keychain "$SIGN_KC" \
        --identifier ai.gravity.desktop "$APP" >/dev/null 2>&1; then
      echo "Signed with stable local identity ($SIGN_NAME)"
      return 0
    fi
  fi

  echo "Warning: using an ad-hoc signature. macOS will invalidate existing grants on the next rebuild." >&2
  codesign --force --deep --sign - --identifier ai.gravity.desktop "$APP" >/dev/null 2>&1 || \
    codesign --force --sign - --identifier ai.gravity.desktop "$APP"
}

if [[ -z "$PYTHON_BIN" ]]; then
  for candidate in \
    /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3 \
    "$(command -v python3 2>/dev/null || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then PYTHON_BIN="$candidate"; break; fi
  done
fi
if [[ -z "$PYTHON_BIN" || ! -x "$PYTHON_BIN" ]]; then
  echo "No usable python3 found. Set PYTHON_BIN." >&2
  exit 1
fi
echo "Python: $PYTHON_BIN"

echo "Cleaning build/"
rm -rf "$APP" "$BUILD/GravityAI.app" "$BUILD/dmg-stage" "$BUILD/GravityAI.dmg" "$BUILD/GravityAI.zip" "$BUILD/AppIcon.icns"
mkdir -p "$CONTENTS/MacOS" "$APPROOT" "$BUILD"

echo "Compiling native shell"
swiftc -O "$ROOT/native/GravityAI.swift" \
  -o "$CONTENTS/MacOS/GravityAI" \
  -framework Cocoa -framework WebKit -framework Speech \
  -framework AVFoundation -framework ApplicationServices \
  -framework Carbon -framework UserNotifications -framework ServiceManagement

cp "$ROOT/native/Info.plist" "$CONTENTS/Info.plist"

echo "Generating icon"
"$PYTHON_BIN" "$ROOT/native/make_icon.py" "$BUILD/AppIcon.icns"
cp "$BUILD/AppIcon.icns" "$RES/AppIcon.icns"

echo "Bundling app sources"
rsync -a --exclude '__pycache__' --exclude '*.pyc' \
  "$ROOT/server.py" "$ROOT/backend" "$APPROOT/"
rsync -a --exclude 'GravityAI.dmg' --exclude 'GravityAI.zip' \
  "$ROOT/static" "$APPROOT/"
cp "$ROOT/requirements.txt" "$APPROOT/requirements.txt"
cp "$ROOT/README.md" "$APPROOT/README.md" 2>/dev/null || true

echo "Compiling native computer-use helper"
CONTROLLER_SRC="$APPROOT/backend/macos_controller.c"
CONTROLLER_BIN="$APPROOT/backend/macos_controller"
clang -O2 -Wall "$CONTROLLER_SRC" -o "$CONTROLLER_BIN" \
  -framework ApplicationServices -framework CoreGraphics -framework AppKit
chmod +x "$CONTROLLER_BIN"

echo "Compiling screen reader (Vision OCR)"
OCR_SRC="$APPROOT/backend/ocr_helper.m"
OCR_BIN="$APPROOT/backend/ocr_helper"
clang -O2 -fobjc-arc "$OCR_SRC" -o "$OCR_BIN" \
  -framework Foundation -framework AppKit -framework Vision
chmod +x "$OCR_BIN"
rm -rf "$APPROOT/backend/__pycache__"

echo "Creating bundled Python environment (this can take a minute)"
"$PYTHON_BIN" -m venv --copies "$RES/venv"
"$RES/venv/bin/python" -m pip install --disable-pip-version-check --quiet --upgrade pip
"$RES/venv/bin/pip" install --disable-pip-version-check --quiet -r "$ROOT/requirements.txt"

echo "Signing app"
sign_app

echo "Building DMG"
mkdir -p "$BUILD/dmg-stage"
cp -R "$APP" "$BUILD/dmg-stage/"
ln -s /Applications "$BUILD/dmg-stage/Applications"
hdiutil create -volname "Gravity AI" -srcfolder "$BUILD/dmg-stage" \
  -ov -format UDZO "$BUILD/GravityAI.dmg" >/dev/null
rm -rf "$BUILD/dmg-stage"

echo "Building ZIP"
ditto -c -k --sequesterRsrc --keepParent "$APP" "$BUILD/GravityAI.zip"

cp "$BUILD/GravityAI.dmg" "$ROOT/static/GravityAI.dmg"
cp "$BUILD/GravityAI.zip" "$ROOT/static/GravityAI.zip"

echo ""
echo "Built:"
echo "  $APP"
echo "  $BUILD/GravityAI.dmg"
echo "  $BUILD/GravityAI.zip"
du -sh "$APP" "$BUILD/GravityAI.dmg" "$BUILD/GravityAI.zip"
