#!/usr/bin/env bash
# Build the Gravity Android shell.
#
# This machine has no Android SDK, so the script refuses to pretend it built
# anything. Install the command-line tools once, then rerun it.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}}"

if ! command -v java >/dev/null 2>&1; then
  echo "Java is missing. Install a JDK 17+ (brew install --cask temurin)." >&2
  exit 1
fi

if [ ! -d "$SDK/platforms" ] || [ ! -d "$SDK/build-tools" ]; then
  cat >&2 <<EOF
Android SDK not found at: $SDK

Gravity will not fake an APK. Install the tools, then rerun this script:

  brew install --cask android-commandlinetools
  export ANDROID_HOME="\$HOME/Library/Android/sdk"
  sdkmanager --sdk_root="\$ANDROID_HOME" "platform-tools" "platforms;android-34" "build-tools;34.0.0"

Or open the android/ folder in Android Studio and press Run.
Until then the phone app works today at http://<your-mac-lan-ip>:8765/m in Chrome.
EOF
  exit 1
fi

if command -v gradle >/dev/null 2>&1; then
  GRADLE=gradle
elif [ -x "$ROOT/gradle/wrapper/gradle-wrapper" ] || [ -f "$ROOT/gradlew" ]; then
  GRADLE="$ROOT/gradlew"
else
  cat >&2 <<EOF
Gradle is not installed and this project has no wrapper yet.

  brew install gradle
  # or: cd android && gradle wrapper --gradle-version 8.7
EOF
  exit 1
fi

cd "$ROOT"
echo "Using SDK: $SDK"
ANDROID_HOME="$SDK" "$GRADLE" --no-daemon assembleDebug

APK="$ROOT/app/build/outputs/apk/debug/app-debug.apk"
if [ ! -f "$APK" ]; then
  echo "Gradle finished but no APK was produced." >&2
  exit 1
fi

mkdir -p "$ROOT/../build"
cp "$APK" "$ROOT/../build/GravityMobile.apk"
echo "Built: $(cd "$ROOT/.." && pwd)/build/GravityMobile.apk"
echo "Install with: adb install -r build/GravityMobile.apk"
