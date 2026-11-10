# Gravity for Android

This is a thin native shell around the Gravity app served by your own Mac. It adds
only what a WebView cannot provide: a saved server address and the phone's native
speech recognizer. Pairing, commands, activity, approvals, screenshots and
lid-closed controls all come from the Mac.

## Today (no SDK needed)

The app already runs on Android Chrome:

1. On the Mac, open **Phone** and press **Show pairing code**.
2. On the phone, open the shown address, e.g. `http://192.168.29.118:8765/m`.
3. Enter the 6-character code once.

Chrome can add it to the home screen. Full standalone installation requires HTTPS
or localhost, so over plain LAN HTTP it runs in a browser tab.

## Build the APK

```bash
brew install --cask android-commandlinetools
export ANDROID_HOME="$HOME/Library/Android/sdk"
sdkmanager --sdk_root="$ANDROID_HOME" \
  "platform-tools" "platforms;android-34" "build-tools;34.0.0"
brew install gradle          # or open this folder in Android Studio
./android/build_apk.sh
adb install -r build/GravityMobile.apk
```

The build script refuses to produce a fake artifact: if the SDK or Gradle is
missing it prints the exact install commands and exits non-zero.

Toolchain notes: AGP 8.5.2, Java 17, minSdk 26, targetSdk 34. Prefer JDK 17;
newer JDKs can work with a newer Gradle version.

## What the shell does

- Prompts for the server URL on first launch and remembers it.
- Enables JavaScript, DOM storage and cleartext HTTP for LAN pairing.
- Exposes `window.AndroidMic.startVoice()` through a `SpeechRecognizer`, then calls
  `window.gravitySpeechResult(text)` / `window.gravitySpeechError(message)`.
- Grants WebRTC audio capture requests so future voice features keep working.
- Back button navigates inside the app before exiting.

Nothing is simulated: if the Mac is unreachable the app says so, and queued
commands are deduplicated by request id on the Mac before they run.
