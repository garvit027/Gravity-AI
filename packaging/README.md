# Gravity AI — packaging

This directory holds release packaging for the Gravity AI macOS app.

## Files

- `GravityAI.rb` — Homebrew cask definition. Fill in the DMG `sha256` and
  `appcast checkpoint` after each build.
- `notarize.sh` — Helper to submit the DMG to Apple notarytool and staple the
  ticket. Requires `GRAVITY_APPLE_ID`, `GRAVITY_APP_SPECIFIC_PASSWORD` and
  `TEAM_ID`. Apple Developer credentials are not configured in this repo, so
  the app ships as a **local-only** signed build and is not notarized.
- `appcast.xml` — Sparkle-compatible release feed. Update the download URL,
  version and byte length on each release.

## Signing & notarization

Gravity AI is signed with the local identity `Gravity AI Local Signing`. It is
not notarized because no Apple Developer credentials are configured. Users must
download and install each build themselves — Gravity never performs a silent
auto-update or claims one.

To build the app:

    ./native/build_app.sh

This produces `build/Gravity AI.app` and refreshes `static/GravityAI.dmg` and
`static/GravityAI.zip`.

## Update feed

`backend/updates.py` serves `/api/updates/manifest` and checks a user-configured
feed URL (`Settings → Browser bridge → Updates`). It compares versions and
returns a download link only; it never installs.
