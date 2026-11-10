cask 'gravity-ai' do
  version '3.2.0'
  sha256 '1ae9e58fb86dba79ef8c6ddce1e9d473068abcbfdd3e8972d29e3f0d9b00d0ef'

  url 'https://downloads.gravity.ai/GravityAI-3.2.0.dmg'
  appcast 'https://downloads.gravity.ai/appcast.xml',
          checkpoint: 'INSERT_APPCAST_CHECKPOINT_HERE'

  name 'Gravity AI'
  desc 'Voice-first macOS assistant with real browser, routine and integration actions'
  homepage 'https://gravity.ai/'

  depends_on macos: '>= :ventura'

  app 'Gravity AI.app'

  uninstall delete: '/Applications/Gravity AI.app'

  zap trash: [
    '~/Library/Application Support/Gravity AI',
    '~/Library/Caches/ai.gravity.desktop',
    '~/Library/Preferences/ai.gravity.desktop.plist',
  ]

  caveats <<~EOS
    Gravity AI is signed locally and is not notarized. On first launch you may
    need to right-click the app and choose Open, or allow it in
    System Settings > Privacy & Security.

    Gravity needs Accessibility and Screen Recording to control your Mac,
    and the Chrome extension needs to be loaded from the extension/ folder
    for Gmail, Docs, Sheets, Calendar, Drive and WhatsApp actions.

    The phone app is served by the Mac at http://<your-lan-ip>:8765/m.
    Pair it from Gravity > Phone. Lid-closed mode needs your Mac password once.
  EOS
end
