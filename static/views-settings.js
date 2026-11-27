/**
 * Gravity AI — settings, provider configuration, onboarding.
 */

const PROVIDERS = [
  ['local', 'Local rules engine', 'No account. Honest deterministic commands, clearly not an LLM.'],
  ['chatgpt', 'ChatGPT account', 'Sign in with your ChatGPT Plus or Pro account. No API key.'],
  ['gemini_oauth', 'Gemini via Google account', 'Google Cloud OAuth. No API key.'],
  ['claude_vertex', 'Claude via Google Cloud', 'Claude on Vertex AI. No API key.'],
  ['ollama', 'Ollama (local)', 'Private models on this Mac. No cloud account.'],
];

const OAUTH_PROVIDERS = ['chatgpt', 'gemini_oauth', 'claude_vertex'];

function googleClientConfigured() {
  const client = (G.connections && G.connections.google_client)
    || (G.settings && G.settings.google_client)
    || {};
  return client.configured === true;
}

/** Google-account providers need an OAuth client; hide them when there is none. */
function availableProviders() {
  const google = googleClientConfigured();
  return PROVIDERS.filter(([id]) => google || !['gemini_oauth', 'claude_vertex'].includes(id));
}

function providerOptions(selected) {
  return availableProviders()
    .map(([id, label]) => `<option value="${id}" ${selected === id ? 'selected' : ''}>${H.esc(label)}</option>`)
    .join('');
}

function secretState(has) {
  return has ? `<span class="key-state">stored in Keychain</span>` : `<span class="key-state" style="color:var(--muted-2)">not set</span>`;
}

function connectionState(id) {
  return (G.connections && G.connections.connections && G.connections.connections[id]) || {};
}

function redirectUris() {
  return (G.connections && G.connections.redirect_uris) || {};
}

function connectionBadge(conn) {
  if (conn && conn.connected) return H.tag(conn.email ? `connected · ${conn.email}` : 'connected', 'green');
  if (conn && conn.configured === false) return H.tag('Google client needed', 'amber');
  return H.tag('not connected', 'amber');
}

function connectionRow(id, title, description, note = '') {
  const conn = connectionState(id);
  const connected = conn.connected === true;
  const configured = conn.configured !== false;
  const google = id === 'google_workspace';
  const connectLabel = connected ? 'Reconnect' : (google ? 'Connect Google' : 'Connect');
  return `<div class="conn-row">
    <div class="conn-row-main">
      <div><b>${H.esc(title)}</b><small>${H.esc(description)}</small>
        ${note ? `<small class="conn-note">${H.esc(note)}</small>` : ''}
      </div>
    </div>
    <div class="conn-row-side">
      ${connectionBadge(conn)}
      <div class="actions-row">
        <button class="btn ${google && !connected ? 'primary' : 'ghost'} small"
          data-act="connectConnection" data-provider="${H.attr(id)}"
          ${configured ? '' : 'disabled title="OAuth credentials are not configured on this installation"'}>
          ${connectLabel}</button>
        ${connected && google ? `<button class="btn ghost small" data-act="testGmail">Send test email</button>` : ''}
        ${connected ? `<button class="btn ghost small" data-act="testConnection" data-provider="${H.attr(id)}">Test</button>
        <button class="btn ghost small" data-act="disconnectConnection" data-provider="${H.attr(id)}">Disconnect</button>` : ''}
      </div>
    </div>
  </div>`;
}

function googleClientBlock(client) {
  const configured = client.configured === true;
  const managed = client.managed === true;
  if (!configured) return '';
  const source = client.source === 'credentials_json'
    ? 'an OAuth client JSON file'
    : managed ? 'environment variables' : 'saved settings';
  const envFile = client.env_file || '~/Library/Application Support/Gravity AI/.env';
  return `<div class="conn-note-block oauth-ready">
    <b>Google OAuth is configured on this installation</b>
    <span>Using ${H.esc(source)}. The client secret stays in <span class="mono">${H.esc(envFile)}</span> and is never sent to this page. Click <b>Connect Google</b> above to finish sign-in and enable Gmail sending.</span>
    <button class="btn ghost small" data-act="openOAuthEnv">Open credentials file</button>
  </div>`;
}

function connectionsSection() {
  const client = (G.connections && G.connections.google_client)
    || (G.settings && G.settings.google_client)
    || {};
  const googleConfigured = client.configured === true;
  const uris = redirectUris();
  const uriRows = Object.entries(uris);
  const chatgptRow = connectionRow('chatgpt', 'ChatGPT',
    'ChatGPT Plus or Pro plan usage through the Responses API',
    'Official “Sign in with ChatGPT” flow for local apps. First sign-in registers this Mac.');
  const googleRows = googleConfigured ? `
    ${connectionRow('google_workspace', 'Google Workspace',
      'Gmail send, drafts and search · Sheets · Docs · Drive search · Calendar',
      'One click signs in to the Google OAuth client configured for this installation.')}
    ${connectionRow('google_cloud', 'Google Cloud (Gemini + Vertex)',
      'Gemini through the Generative Language API and Claude through Vertex AI',
      'Needs a Google Cloud project with billing enabled and the APIs turned on.')}
  ` : '';
  const googleSetup = googleConfigured ? `
    <form id="googleClientForm">
      <div class="form-grid">
        <label class="field"><span>Google Cloud project ID ${client.project_source && client.project_source !== 'settings'
          ? `<small class="muted">(set by credentials file)</small>` : ''}</span>
          <input name="google_cloud_project" value="${H.attr(client.project || '')}"
            ${client.project_source && client.project_source !== 'settings' ? 'readonly' : ''}
            placeholder="my-gravity-project"></label>
        <label class="field"><span>Default spreadsheet ID <small class="muted">(optional)</small></span>
          <input name="google_sheet_id" value="${H.attr(client.sheet_id || '')}" placeholder="1AbC…"></label>
        <label class="field"><span>Vertex region</span>
          <input name="vertex_region" value="${H.attr((G.settings && G.settings.values && G.settings.values.vertex_region) || 'global')}" placeholder="global"></label>
      </div>
      <p class="fineprint" style="margin:2px 0 14px">Create the OAuth client as a <b>Web application</b> in Google Cloud Console → APIs &amp; Services → Credentials, then put its ID and secret in the credentials file. Google will show an “unverified app” warning until you publish the consent screen; that is expected for a personal OAuth client.</p>
      <div class="settings-foot">
        <div class="actions-row" style="display:flex;gap:8px">
          <button class="btn primary" type="submit">Save Google settings</button>
          <button class="btn ghost" type="button" data-act="refreshConnections">Refresh status</button>
        </div>
        <span class="fineprint" id="connectionOut"></span>
      </div>
    </form>

    <div class="redirect-block">
      <b>Authorized redirect URIs</b>
      <p>Add these exactly. They include the local port Gravity is running on right now, so add a new URI if the port changes.</p>
      ${uriRows.length ? uriRows.map(([id, uri]) => `
        <div class="redirect-row">
          <span class="mono">${H.esc(uri)}</span>
          <button class="btn ghost small" data-act="copyText" data-copy="${H.attr(uri)}">Copy</button>
        </div>`).join('') : `<p class="fineprint">Start the Gravity server to see the redirect URIs for this port.</p>`}
    </div>

    <div class="conn-note-block">
      <b>What to enable in Google Cloud</b>
      <span>Enable Gmail, Google Sheets, Google Docs, Google Drive and Google Calendar APIs for Workspace. For Gemini and Claude on Vertex, enable the Generative Language API and Vertex AI API, and attach billing to the project. Gravity never asks for a Google API key in this flow.</span>
    </div>
  ` : `
    <div class="conn-note-block">
      <b>Gmail, Docs and Sheets need no Google OAuth</b>
      <span>Gravity opens the real Gmail, Docs or Sheets page in the browser you are already signed into, fills it in, and verifies a send from Gmail’s own window. Nothing to configure here.</span>
    </div>
  `;
  return `
    <section class="card settings-section" id="connections">
      <div class="settings-head">
        <div class="settings-icon">⚯</div>
        <div><h3>Accounts &amp; connections</h3><p>Gmail, Docs and Sheets use your signed-in browser. ChatGPT signs in directly. Tokens never touch SQLite or this page.</p></div>
      </div>
      <div class="settings-body">
        ${googleClientBlock(client)}
        <div class="conn-list">
          ${googleRows}
          ${chatgptRow}
        </div>

        ${googleSetup}

        <div class="conn-note-block">
          <b>Anthropic account sign-in</b>
          <span>Anthropic does not allow third-party apps to use a Claude.ai subscription through OAuth. ${googleConfigured
            ? 'Use <b>Claude via Google Cloud</b> above (Vertex AI, Google billing).'
            : 'Gravity does not offer a Claude subscription sign-in and no longer accepts an Anthropic API key for reasoning.'}</span>
        </div>

        <div class="conn-note-block">
          <b>ChatGPT requirements</b>
          <span>Use an eligible ChatGPT Plus or Pro account. The plan-use scope must be granted on the consent screen; if it is missing, Gravity says so instead of pretending the connection works. Responses are requested with <span class="mono">store: false</span>.</span>
        </div>
      </div>
    </section>`;
}

function permissionAppLine() {
  const p = G.permissions || {};
  if (p.native_app_starting) {
    return `<div class="perm-context">
      <span class="dot"></span>
      <div><b>Starting Gravity AI and checking macOS permissions…</b>
      <small>The signed app reports its own TCC state as soon as the engine is ready.</small></div>
    </div>`;
  }
  if (p.native_app) {
    return `<div class="perm-context">
      <span class="dot ${p.accessibility && p.screen_recording ? 'live' : ''}"></span>
      <div>
        <b>macOS lists this app as “${H.esc(p.app_name || 'Gravity AI')}”</b>
        <small>${H.esc(p.app_path || '/Applications/Gravity AI.app')} · ${H.esc(p.bundle_id || 'ai.gravity.desktop')}</small>
      </div>
    </div>`;
  }
  return `<div class="perm-context web">
    <span class="dot"></span>
    <div>
      <b>Running in the browser — macOS lists “${H.esc(p.app_name || 'your terminal')}”, not Gravity AI</b>
      <small>Accessibility and Screen Recording belong to the process that launched the server. Install the Mac app to see a clean “Gravity AI” entry in System Settings.</small>
    </div>
  </div>`;
}

function permissionRows() {
  const p = G.permissions || {};
  const mic = p.native_app ? p.microphone === true : G.micPermission === true;
  const items = [
    ['accessibility', 'Accessibility', p.accessibility, 'Move the pointer, click, drag and type into other apps.'],
    ['screen', 'Screen Recording', p.screen_recording, 'Capture real screenshots. macOS may ask you to quit and reopen Gravity after granting.'],
    ['full_disk', 'Full Disk Access', p.full_disk_access, 'Read files you explicitly point Gravity at. macOS has no prompt for this one — add Gravity AI manually.'],
    ['automation', 'Automation', p.automation, 'Control System Events, Safari and the apps you ask Gravity to drive.'],
    ['microphone', 'Microphone', mic, 'Hear your voice. Speech recognition is requested at the same time.'],
  ];
  if (p.native_app) {
    items.push(['speech_recognition', 'Speech Recognition', p.speech_recognition,
      'Turn your spoken command into text on this Mac.']);
    items.push(['dictation', 'Siri & Dictation', p.dictation_enabled === true,
      'The macOS speech engine behind ⌘⇧Space and hands-free commands. One click turns it on.']);
  }
  return items.map(([pane, label, ok, desc]) => {
    const button = pane === 'dictation'
      ? `<button class="btn ${ok ? 'ghost' : 'primary'} small" data-act="enableDictation">${ok ? 'Check again' : 'Enable voice input'}</button>`
      : pane === 'microphone'
        ? `<button class="btn ghost small" data-act="requestMic">${ok ? 'Test mic' : 'Grant'}</button>`
        : `<button class="btn ghost small" data-act="openPermission" data-pane="${pane}">${ok ? 'Open settings' : 'Grant'}</button>`;
    return `
    <div class="perm-row">
      <div class="perm-row-main">
        ${H.dot(!!ok)}
        <div><b>${H.esc(label)}</b><small>${H.esc(desc)}</small></div>
      </div>
      <div class="perm-row-actions">
        ${pane === 'full_disk' ? `<button class="btn ghost small" data-act="revealApp">Show in Finder</button>` : ''}
        ${button}
      </div>
    </div>`;
  }).join('');
}

function permissionGrantHint() {
  const p = G.permissions || {};
  if (!p.native_app || p.native_app_starting) return '';
  const keys = ['accessibility', 'screen_recording', 'full_disk_access', 'automation',
    'microphone', 'speech_recognition'];
  if (keys.every((key) => p[key] === true)) return '';
  return `<div class="perm-note">
    <b>System Settings shows a switch on, but Gravity shows it off?</b>
    <span>macOS binds each grant to a specific signed build. Turn that switch <b>off and on again</b>, then quit and reopen Gravity. Screen Recording only takes effect after a restart. If the switch will not stick, use <b>Fix stale grants</b>.</span>
    <button class="btn ghost small" data-act="resetPermissions">Fix stale grants</button>
  </div>`;
}

Views.settings = function settingsView() {
  const s = (G.settings && G.settings.values) || {};
  const secrets = (G.settings && G.settings.secrets) || {};
  const p = G.provider || {};
  const provider = p.provider || s.provider || 'local';
  const savedProvider = s.provider || provider;
  const serverVoices = G.serverVoices || [];
  const browserVoices = G.browserVoices || [];
  const isLocal = provider === 'local';
  const isOauth = OAUTH_PROVIDERS.includes(provider);
  const oauthConn = connectionState(
    provider === 'chatgpt' ? 'chatgpt' : (isOauth ? 'google_cloud' : '')
  );
  const legacyKey = ['openai', 'anthropic', 'gemini', 'groq', 'openrouter', 'openai_compatible']
    .includes(savedProvider);
  const switchedNote = p.auto_switched
    ? (legacyKey
      ? ` The saved ${H.esc(savedProvider)} API key is no longer used for reasoning${provider === 'local' ? '; connect an account below' : ''}.`
      : ` Saved provider ${H.esc(savedProvider)} is not active right now.`)
    : '';
  const bannerDetail = isLocal
    ? `The local rules engine is active. It performs real actions for known commands but is not an LLM. Connect an account for open-ended reasoning.${switchedNote}`
    : isOauth
      ? (oauthConn.connected
        ? `${H.esc(p.model || 'default model')} · connected as ${H.esc(oauthConn.email || 'your account')}${switchedNote}`
        : `${H.esc(p.label || provider)} · sign in under Accounts & connections below. No API key.${switchedNote}`)
      : `${H.esc(p.model || 'default model')} · local Ollama endpoint${switchedNote}`;
  const modelValue = p.auto_switched ? '' : (s.model || '');
  return `
  <div class="settings-wrap">
    <div class="page-head">
      <div>
        <p class="eyebrow">Settings</p>
        <h1 class="page-title">Make Gravity yours</h1>
        <p class="page-sub">OAuth tokens are written to the macOS Keychain. Everything else lives in a local SQLite database scoped to your account.</p>
      </div>
      <span class="chip">v3.2 · local-first</span>
    </div>

    <div class="provider-banner">
      <span class="dot ${p.ready ? 'live' : ''}"></span>
      <div>
        <b>${H.esc(p.label || 'Local rules engine')}</b>
        <p>${bannerDetail}</p>
      </div>
      <span class="tag ${p.ready ? 'green' : 'amber'}">${p.ready ? 'ready' : 'setup needed'}</span>
    </div>

    ${connectionsSection()}

    <section class="card settings-section">
      <div class="settings-head">
        <div class="settings-icon">✦</div>
        <div><h3>Reasoning provider</h3><p>Gravity uses a connected account, a local Ollama model, or the labelled rules engine.</p></div>
      </div>
      <div class="settings-body">
        <form id="providerForm">
          <div class="form-grid">
            <label class="field"><span>Provider</span><select name="provider" id="providerSelect">${providerOptions(provider)}</select></label>
            <label class="field"><span>Model</span><input name="model" list="modelOptions" value="${H.attr(modelValue)}" placeholder="${H.attr(p.model || 'Use provider default')}"></label>
            <datalist id="modelOptions"></datalist>
            <div class="field span-2 oauth-hint ${isOauth ? '' : 'hidden'}" id="oauthHintField"><span>Account connection</span>
              <p class="fineprint"><b id="oauthHintName">${H.esc(p.label || provider)}</b> signs in through <b>Accounts &amp; connections</b>. Pick the provider after connecting; there is no API key to paste.</p>
            </div>
          </div>
          <p class="fineprint" style="margin:2px 0 14px">Gravity does not accept LLM API keys. Connect ChatGPT or Google above, use a local Ollama model, or stay on the clearly labelled local engine. Existing stored keys are ignored for reasoning.</p>
          <div class="settings-foot">
            <div class="actions-row" style="display:flex;gap:8px">
              <button class="btn primary" type="submit">Save provider</button>
              <button class="btn ghost" type="button" data-act="testProvider">Test connection</button>
              <button class="btn ghost" type="button" data-act="loadModels">Load models</button>
            </div>
            <span class="fineprint" id="providerTestOut"></span>
          </div>
        </form>
      </div>
    </section>

    <section class="card settings-section">
      <div class="settings-head">
        <div class="settings-icon">◉</div>
        <div><h3>Voice in</h3><p>One signed-in account handles speech. No API keys, no Siri setup.</p></div>
      </div>
      <div class="settings-body">
        <form id="voiceInputForm">
          <div class="form-grid">
            <label class="field span-2"><span>Listening engine</span><select name="voice_input_mode">
              <option value="account" ${s.voice_input_mode === 'account' || s.voice_input_mode === 'key' ? 'selected' : ''}>My connected account — recommended, no Siri needed</option>
              <option value="apple" ${s.voice_input_mode !== 'account' && s.voice_input_mode !== 'key' ? 'selected' : ''}>Apple Dictation / Siri</option>
            </select></label>
            <label class="field"><span>Speech account</span><select name="transcription_provider">
              <option value="auto" ${!s.transcription_provider || ['auto', 'key', 'openai', 'gemini'].includes(s.transcription_provider) ? 'selected' : ''}>Auto — use whichever account is connected</option>
              <option value="chatgpt" ${s.transcription_provider === 'chatgpt' ? 'selected' : ''}>ChatGPT account</option>
              <option value="gemini_oauth" ${s.transcription_provider === 'gemini_oauth' ? 'selected' : ''}>Gemini account</option>
            </select></label>
            <label class="field"><span>Transcription model <small class="muted">(optional)</small></span><input name="transcription_model" value="${H.attr(s.transcription_model || '')}" placeholder="whisper-1"></label>
            <label class="field span-2"><span>Listening shortcut</span><input name="global_hotkey" value="${H.attr(s.global_hotkey || 'cmd+shift+space')}" placeholder="cmd+option+space"></label>
          </div>
          <div class="conn-row" style="margin:2px 0 10px">
            <div class="conn-row-main"><div><b>ChatGPT</b><small>Sign in once with your Plus or Pro account.</small></div></div>
            <div class="conn-row-side">${connectionBadge(connectionState('chatgpt'))}
              <button class="btn ghost small" type="button" data-act="connectConnection" data-provider="chatgpt">${connectionState('chatgpt').connected ? 'Reconnect' : 'Sign in'}</button>
            </div>
          </div>
          ${googleClientConfigured() ? `<div class="conn-row" style="margin:0 0 10px">
            <div class="conn-row-main"><div><b>Gemini</b><small>Optional second speech account.</small></div></div>
            <div class="conn-row-side">${connectionBadge(connectionState('gemini_oauth'))}
              <button class="btn ghost small" type="button" data-act="connectConnection" data-provider="gemini_oauth">${connectionState('gemini_oauth').connected ? 'Reconnect' : 'Sign in'}</button>
            </div>
          </div>` : ''}
          <p class="fineprint" id="hotkeyRecordStatus" style="margin:2px 0 10px">Click <b>Record shortcut</b>, then press your keys. Recording stops automatically after 3 seconds.</p>
          <p class="fineprint" style="margin:2px 0 14px">With “My connected account”, Gravity records a short clip locally, sends it through your signed-in account, and pastes the real transcript into the command box. A shortcut needs <b>cmd</b>, <b>ctrl</b>, <b>alt</b> or <b>shift</b> plus one key; plain Space is refused so typing is never hijacked.</p>
          <div class="settings-foot">
            <div class="actions-row" style="display:flex;gap:8px;flex-wrap:wrap">
              <button class="btn primary" type="submit">Save voice input</button>
              <button class="btn ghost" type="button" data-act="recordHotkey">Record shortcut</button>
              <button class="btn ghost" type="button" data-act="applyHotkey">Apply shortcut now</button>
            </div>
          </div>
        </form>
      </div>
    </section>

    <section class="card settings-section">
      <div class="settings-head">
        <div class="settings-icon">◍</div>
        <div><h3>Voice out</h3><p>Choose the built-in Mac voice or server-side speech synthesis.</p></div>
      </div>
      <div class="settings-body">
        <form id="voiceForm">
          <div class="form-grid">
            <label class="field"><span>Voice engine</span><select name="voice_engine">
              <option value="browser" ${s.voice_engine !== 'server' ? 'selected' : ''}>Browser / Mac system voice</option>
              <option value="server" ${s.voice_engine === 'server' ? 'selected' : ''}>Server voice (macOS say / ElevenLabs)</option>
            </select></label>
            <label class="field"><span>Speaking rate</span><input name="voice_rate" type="number" min="90" max="320" value="${H.attr(s.voice_rate || '180')}"></label>
            <label class="field span-2"><span>Mac voice ${s.voice ? `· ${H.esc(s.voice)}` : ''}</span><select name="voice">
              <option value="">System default</option>
              ${serverVoices.map((v) => `<option value="${H.attr(v.name)}" ${s.voice === v.name ? 'selected' : ''}>${H.esc(v.name)} — ${H.esc(v.locale)}</option>`).join('')}
            </select></label>
          </div>
          <p class="fineprint" style="margin:2px 0 14px">${browserVoices.length ? `${browserVoices.length} voices are available in this browser.` : 'Browser voices load on first use.'} Add an ElevenLabs key for premium server speech.</p>
          <div class="settings-foot">
            <div class="actions-row" style="display:flex;gap:8px">
              <button class="btn primary" type="submit">Save voice</button>
              <button class="btn ghost" type="button" data-act="testVoice">Speak a test</button>
              <button class="btn ghost" type="button" data-act="toggleSpeak"><span class="switch ${G.speakOn ? 'on' : ''}" style="margin-right:6px"></span> Realtime speech ${G.speakOn ? 'on' : 'off'}</button>
            </div>
            <span class="fineprint" id="voiceTestOut"></span>
          </div>
        </form>
      </div>
    </section>

    <section class="card settings-section">
      <div class="settings-head">
        <div class="settings-icon">◎</div>
        <div><h3>Background &amp; wake word</h3><p>Run with no window, start at login, and listen for “Hey Gravity” on this Mac.</p></div>
      </div>
      <div class="settings-body">
        <form id="nativeForm">
          <div class="form-grid">
            <label class="field"><span>Launch style</span><select name="menu_bar_mode">
              <option value="off" ${s.menu_bar_mode !== 'on' ? 'selected' : ''}>Background (menu bar only)</option>
              <option value="on" ${s.menu_bar_mode === 'on' ? 'selected' : ''}>Show window at launch</option>
            </select></label>
            <label class="field"><span>Start at login</span><select name="start_at_login">
              <option value="off" ${s.start_at_login !== 'on' ? 'selected' : ''}>Off</option>
              <option value="on" ${s.start_at_login === 'on' ? 'selected' : ''}>On</option>
            </select></label>
            <label class="field"><span>Hands-free microphone</span><select name="always_listening">
              <option value="off" ${s.always_listening !== 'on' ? 'selected' : ''}>Off — tap to talk</option>
              <option value="on" ${s.always_listening === 'on' ? 'selected' : ''}>On — keep listening</option>
            </select></label>
            <label class="field"><span>Wake word</span><select name="wake_word_enabled">
              <option value="on" ${s.wake_word_enabled !== 'off' ? 'selected' : ''}>Hey Gravity / OK Gravity</option>
              <option value="off" ${s.wake_word_enabled === 'off' ? 'selected' : ''}>Off — every phrase counts</option>
            </select></label>
            <label class="field span-2"><span>Outward action confirmation</span><select name="destructive_confirmation">
              <option value="on" ${s.destructive_confirmation !== 'off' ? 'selected' : ''}>On — ask before sending or creating</option>
              <option value="off" ${s.destructive_confirmation === 'off' ? 'selected' : ''}>Off — act immediately</option>
            </select></label>
          </div>
          <p class="fineprint" style="margin:2px 0 14px">macOS needs your approval once for start at login (System Settings → General → Login Items &amp; Extensions). Your listening shortcut and engine live under <b>Voice in</b> above.</p>
          <div class="settings-foot"><button class="btn primary" type="submit">Save background settings</button></div>
        </form>
      </div>
    </section>

    <section class="card settings-section">
      <div class="settings-head">
        <div class="settings-icon">✉</div>
        <div><h3>Email &amp; SMTP</h3><p>Gravity sends through your own mail server. Nothing leaves without it.</p></div>
      </div>
      <div class="settings-body">
        <form id="smtpForm">
          <div class="form-grid">
            <label class="field"><span>From address</span><input name="email_from" type="email" value="${H.attr(s.email_from || '')}" placeholder="you@example.com"></label>
            <label class="field"><span>SMTP host</span><input name="smtp_host" value="${H.attr(s.smtp_host || '')}" placeholder="smtp.gmail.com"></label>
            <label class="field"><span>Port</span><input name="smtp_port" type="number" value="${H.attr(s.smtp_port || '587')}"></label>
            <label class="field"><span>Security</span><select name="smtp_security">
              <option value="starttls" ${s.smtp_security === 'starttls' ? 'selected' : ''}>STARTTLS</option>
              <option value="ssl" ${s.smtp_security === 'ssl' ? 'selected' : ''}>SSL/TLS</option>
              <option value="none" ${s.smtp_security === 'none' ? 'selected' : ''}>None</option>
            </select></label>
            <label class="field"><span>Username</span><input name="smtp_user" value="${H.attr(s.smtp_user || '')}" placeholder="you@example.com"></label>
            <label class="field"><span>Password ${secretState(secrets.smtp_password)}</span><input name="smtp_password" type="password" autocomplete="off" placeholder="App password"></label>
          </div>
          <div class="settings-foot">
            <div class="actions-row" style="display:flex;gap:8px">
              <button class="btn primary" type="submit">Save email settings</button>
              <button class="btn ghost" type="button" data-act="testEmail">Send test email</button>
            </div>
            <span class="fineprint" id="emailTestOut"></span>
          </div>
        </form>
      </div>
    </section>

    <section class="card settings-section">
      <div class="settings-head">
        <div class="settings-icon">⛁</div>
        <div><h3>Data &amp; integrations</h3><p>Exports and private knowledge live in your own data folder.</p></div>
      </div>
      <div class="settings-body">
        <form id="dataForm">
          <label class="field"><span>Sheet webhook <small class="muted">(optional — Google Apps Script or Zapier URL)</small></span><input name="sheet_webhook" value="${H.attr(s.sheet_webhook || '')}" placeholder="https://script.google.com/macros/s/…"></label>
          <label class="field"><span>ElevenLabs API key ${secretState(secrets.elevenlabs_api_key)}</span><input name="elevenlabs_api_key" type="password" autocomplete="off" placeholder="Optional premium voice"></label>
          <div class="settings-foot">
            <div class="actions-row" style="display:flex;gap:8px">
              <button class="btn primary" type="submit">Save integrations</button>
              <a class="btn ghost" href="/api/export/expenses.csv">Expenses CSV</a>
              <a class="btn ghost" href="/api/export/all.json">Full JSON export</a>
            </div>
          </div>
        </form>
        <p class="fineprint" style="margin-top:14px">Data folder: <span class="mono">${H.esc((G.settings && G.settings.data_dir) || 'data/')}</span></p>
      </div>
    </section>

    <section class="card settings-section">
      <div class="settings-head">
        <div class="settings-icon">⌘</div>
        <div><h3>macOS permissions</h3><p>Grant once, then Gravity can act on your Mac.</p></div>
      </div>
      <div class="settings-body">
        ${permissionAppLine()}
        <div class="perm-list">${permissionRows()}</div>
        ${permissionGrantHint()}
        <div class="settings-foot">
          <button class="btn primary" data-act="enableDictation">Enable voice input</button>
          <button class="btn ghost" data-act="refreshPermissions">Refresh status</button>
          <button class="btn ghost" data-act="openPermission" data-pane="accessibility">Open System Settings</button>
        </div>
      </div>
    </section>

    <section class="card settings-section">
      <div class="settings-head">
        <div class="settings-icon">◉</div>
        <div><h3>Account</h3><p>${H.esc(G.user ? G.user.email : '')}</p></div>
      </div>
      <div class="settings-body">
        <form id="profileForm">
          <div class="form-grid">
            <label class="field"><span>Display name</span><input name="name" value="${H.attr(G.user ? G.user.name : '')}" required></label>
            <label class="field"><span>Current password <small class="muted">(only to change it)</small></span><input name="current_password" type="password" autocomplete="off"></label>
            <label class="field span-2"><span>New password</span><input name="password" type="password" autocomplete="new-password" minlength="8" placeholder="Leave blank to keep current"></label>
          </div>
          <div class="settings-foot">
            <button class="btn primary" type="submit">Save account</button>
            <button class="btn ghost" type="button" data-act="logout">Sign out</button>
          </div>
        </form>
      </div>
    </section>

    <section class="card settings-section danger-zone">
      <div class="settings-head">
        <div class="settings-icon">!</div>
        <div><h3>Delete account</h3><p>Permanently removes your records, notes, sessions and stored secrets.</p></div>
      </div>
      <div class="settings-body">
        <div class="inline-form">
          <label class="field"><span>Confirm with your password</span><input id="deletePassword" type="password" autocomplete="off"></label>
          <button class="btn danger" data-act="deleteAccount">Delete everything</button>
        </div>
      </div>
    </section>
  </div>`;
};

/* ------------------------------ Onboarding ------------------------------ */

const Onboarding = {
  step: 0,
  provider: 'local',
  model: '',
  voiceEngine: 'browser',
  voice: '',

  titles: [
    ['Choose the brain', 'Gravity can reason with a connected account, a local Ollama model, or a clearly labelled rules engine.'],
    ['Give Gravity a voice', 'Pick how replies should be spoken back to you.'],
    ['Grant real permissions', 'Gravity will ask macOS for exactly what it needs. Nothing is assumed.'],
  ],

  body() {
    const [title, sub] = Onboarding.titles[this.step];
    let body = '';
    if (this.step === 0) {
      const isLocal = this.provider === 'local';
      const isAccount = OAUTH_PROVIDERS.includes(this.provider);
      body = `
        <div class="provider-choices">
          ${availableProviders().map(([id, label, desc]) => `
            <button class="provider-choice ${this.provider === id ? 'active' : ''}" data-act="onboardProvider" data-provider="${id}">
              <b>${H.esc(label)}</b><small>${H.esc(desc)}</small>
            </button>`).join('')}
        </div>
        ${isLocal ? `
          <p class="onboard-note">The local engine performs real actions for supported commands. It is not an LLM, so open-ended questions will get a simple answer. You can connect an account later in Settings.</p>
        ` : `
          <div class="form-grid" style="margin-top:14px">
            <label class="field span-2"><span>Model (optional)</span><input id="onboardModel" value="${H.attr(this.model)}" placeholder="Provider default"></label>
          </div>
          <p class="onboard-note">${isAccount
            ? 'No API key needed. After onboarding, sign in under <b>Settings → Accounts &amp; connections</b>. Gravity switches to the account automatically once it is connected.'
            : 'Ollama runs locally and needs no account. Make sure Ollama is running on this Mac before you ask Gravity to reason.'}</p>
        `}
        <p class="onboard-note">${title} · ${sub}</p>`;
    } else if (this.step === 1) {
      body = `
        <div class="provider-choices">
          <button class="provider-choice ${this.voiceEngine === 'browser' ? 'active' : ''}" data-act="onboardVoiceEngine" data-engine="browser">
            <b>Browser / Mac voice</b><small>Instant, private, no extra key. Uses the voices already on your Mac.</small>
          </button>
          <button class="provider-choice ${this.voiceEngine === 'server' ? 'active' : ''}" data-act="onboardVoiceEngine" data-engine="server">
            <b>Server voice</b><small>Real macOS <span class="mono">say</span> audio, or ElevenLabs if you add a key later.</small>
          </button>
        </div>
        <div class="voice-preview">
          <label class="field"><span>Mac voice</span><select id="onboardVoice">
            <option value="">System default</option>
            ${(G.serverVoices || []).map((v) => `<option value="${H.attr(v.name)}" ${this.voice === v.name ? 'selected' : ''}>${H.esc(v.name)} — ${H.esc(v.locale)}</option>`).join('')}
          </select></label>
          <button class="btn ghost" data-act="onboardTestVoice">Test voice</button>
        </div>
        <div class="onboard-list" style="margin-top:14px">
          <div class="onboard-perm">
            <div class="perm-main"><b>Speak replies automatically</b><small>Turn this off if you only want text.</small></div>
            <button class="switch ${G.speakOn ? 'on' : ''}" data-act="toggleSpeak" aria-label="Toggle speech"></button>
          </div>
        </div>
        <p class="onboard-note">Your browser may ask for microphone access the first time you tap the orb. That permission belongs to the browser, and Gravity will show you if it is blocked.</p>`;
    } else {
      const p = G.permissions || {};
      const mic = p.native_app ? p.microphone === true : G.micPermission === true;
      const items = [
        ['accessibility', 'Accessibility', p.accessibility, 'Move the pointer, click and type in other apps.'],
        ['screen', 'Screen Recording', p.screen_recording, 'Capture real screenshots when you ask.'],
        ['full_disk', 'Full Disk Access', p.full_disk_access, 'Read files you explicitly point Gravity at.'],
        ['automation', 'Automation', p.automation, 'Ask System Events about the frontmost app.'],
        ['microphone', 'Microphone', mic, 'Hear your voice in the browser.'],
      ];
      if (p.native_app) {
        items.push(['speech_recognition', 'Speech Recognition', p.speech_recognition,
          'Turn your spoken command into text on this Mac.']);
        items.push(['dictation', 'Siri & Dictation', p.dictation_enabled === true,
          'The macOS speech engine behind ⌘⇧Space. One click turns it on.']);
      }
      body = `
        ${permissionAppLine()}
        <div class="onboard-list">
          ${items.map(([pane, label, ok, desc]) => {
            const button = pane === 'dictation'
              ? `<button class="btn ${ok ? 'ghost' : 'primary'} small" data-act="enableDictation">${ok ? 'Granted' : 'Enable voice input'}</button>`
              : `<button class="btn ghost small" data-act="${pane === 'microphone' ? 'requestMic' : 'openPermission'}" ${pane !== 'microphone' ? `data-pane="${pane}"` : ''}>${ok ? 'Granted' : 'Grant'}</button>`;
            return `
            <div class="onboard-perm">
              ${H.dot(!!ok)}
              <div class="perm-main"><b>${H.esc(label)}</b><small>${H.esc(desc)}</small></div>
              ${button}
            </div>`;
          }).join('')}
        </div>
        ${permissionGrantHint()}
        <p class="onboard-note">macOS only allows these to be changed in System Settings. Gravity opens the correct pane and asks macOS directly, so the switch is attached to “${H.esc(p.app_name || 'Gravity AI')}”. You can finish onboarding now and grant permissions later — blocked actions will tell you what is missing.</p>`;
    }
    return { title, sub, body };
  },
};

Views.onboarding = function onboardingView() {
  const { title, sub, body } = Onboarding.body();
  return { title, sub, body };
};
