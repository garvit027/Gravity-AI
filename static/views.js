/**
 * Gravity AI — shared render helpers and core views.
 * Loaded before app.js. Every renderer reads live state from window.G.
 */

const H = {
  esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  },
  attr(value) { return H.esc(value); },
  money(amount, currency = 'INR') {
    const n = Number(amount || 0);
    try {
      return new Intl.NumberFormat('en-IN', {
        style: 'currency', currency: currency || 'INR',
        maximumFractionDigits: n % 1 === 0 ? 0 : 2,
      }).format(n);
    } catch (_) {
      return `${currency || 'INR'} ${n.toFixed(2)}`;
    }
  },
  date(iso, withTime = true) {
    if (!iso) return 'No date';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    const opts = withTime
      ? { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }
      : { weekday: 'short', day: 'numeric', month: 'short' };
    return d.toLocaleString(undefined, opts);
  },
  dateInput(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  },
  ago(iso) {
    if (!iso) return '';
    const d = new Date(iso.endsWith('Z') ? iso : iso + 'Z');
    const seconds = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
    if (seconds < 45) return 'just now';
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
    if (seconds < 604800) return `${Math.floor(seconds / 86400)}d ago`;
    return H.date(iso, false);
  },
  initials(name) {
    return String(name || 'G').trim().split(/\s+/).slice(0, 2).map((p) => p[0]).join('').toUpperCase() || 'G';
  },
  dot(ok) { return `<span class="dot ${ok ? 'live' : ''}"></span>`; },
  tag(text, tone = '') { return `<span class="tag ${tone}">${H.esc(text)}</span>`; },
};

const TOOL_LABELS = {
  log_expense: 'Expense logged',
  create_task: 'Reminder created',
  update_task: 'Task updated',
  create_ticket: 'Grievance filed',
  update_ticket: 'Grievance updated',
  draft_email: 'Email drafted',
  send_email: 'Email',
  save_note: 'Note saved',
  search_notes: 'Knowledge search',
  create_calendar_event: 'Calendar event',
  list_calendar_events: 'Calendar read',
  create_sheet: 'Sheet created',
  read_sheet: 'Sheet read',
  append_to_sheet: 'Sheet appended',
  search_gmail: 'Gmail search',
  read_gmail: 'Gmail read',
  create_doc: 'Doc created',
  append_to_doc: 'Doc appended',
  read_doc: 'Doc read',
  search_drive: 'Drive search',
  play_youtube: 'YouTube',
  list_data: 'Records read',
  export_expenses: 'Expense export',
  open_app: 'App opened',
  open_url: 'URL opened',
  control_mouse: 'Mouse control',
  type_text: 'Keyboard typing',
  press_key: 'Key press',
  take_screenshot: 'Screenshot',
  read_clipboard: 'Clipboard read',
  write_clipboard: 'Clipboard written',
  notify: 'Notification',
  run_shortcut: 'Shortcut run',
  system_status: 'System status',
  remember: 'Memory saved',
  forget_memory: 'Memory forgotten',
  list_memories: 'Memory read',
  read_screen: 'Screen read',
  click_text: 'Clicked on screen',
  check_reminders: 'Reminders delivered',
};

function actionCard(action) {
  const ok = action.ok;
  const setup = action.needs_setup || action.status === 'permission_required';
  const cls = setup ? 'setup' : ok ? '' : 'fail';
  const label = TOOL_LABELS[action.tool] || (action.tool || 'Action').replace(/_/g, ' ');
  const tone = setup ? 'amber' : ok ? 'green' : 'red';
  const status = setup ? 'Needs setup' : ok ? 'Done' : 'Failed';
  const data = action.data && typeof action.data === 'object' ? JSON.stringify(action.data, null, 2) : '';
  return `
    <div class="action-card ${cls}">
      <div class="action-head">
        <b>${H.esc(label)}</b>
        ${H.tag(status, tone)}
      </div>
      <p>${H.esc(action.message || 'No result message returned.')}</p>
      ${data ? `<details><summary>What changed</summary><pre>${H.esc(data)}</pre></details>` : ''}
    </div>`;
}

function messageHTML(message, index) {
  const isUser = message.role === 'user';
  const who = isUser ? 'You' : 'Gravity';
  const meta = isUser
    ? ''
    : `<div class="msg-meta">
         <span>${H.esc(message.provider_label || (message.mode === 'local' ? 'Local rules engine' : 'Gravity AI'))}</span>
         <span>·</span><span>${H.esc(message.at ? new Date(message.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '')}</span>
       </div>`;
  const tools = (message.actions || []).length
    ? `<div class="msg-tools">${message.actions.map((a) => `<span class="msg-tool">${H.esc(a.tool)}</span>`).join('')}</div>`
    : '';
  const actions = (message.actions || []).length
    ? `<div class="msg-actions">${message.actions.map(actionCard).join('')}</div>`
    : '';
  const notice = message.notice ? `<p class="msg-notice">${H.esc(message.notice)}</p>` : '';
  const failed = !isUser && (message.actions || []).some((a) => !a.ok);
  const retry = failed
    ? `<button class="btn ghost small" data-act="retryLast">Try that again</button>`
    : '';
  const speak = !isUser
    ? `<button class="speak-mini" data-act="speakMessage" data-index="${index}">
         <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 5 6 9H2v6h4l5 4V5Z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/></svg>
         Replay voice
       </button>`
    : '';
  return `
    <div class="msg ${isUser ? 'user' : 'assistant'}">
      <div class="msg-avatar">${isUser ? H.esc(H.initials(G.user && G.user.name)) : 'G'}</div>
      <div class="msg-body">
        ${meta}
        <div class="msg-text">${H.esc(message.text || '')}</div>
        ${tools}${actions}${notice}
        ${retry}${speak}
      </div>
    </div>`;
}

function conversationHTML() {
  const messages = G.messages || [];
  if (!messages.length) {
    return `
      <div class="msg assistant">
        <div class="msg-avatar">G</div>
        <div class="msg-body">
          <div class="msg-meta"><span>Gravity AI</span><span>·</span><span>Ready</span></div>
          <div class="msg-text">I'm listening. Ask me to log an expense, set a reminder, file a grievance, draft mail, or control your Mac. Nothing here is simulated — every result comes from a real tool call.</div>
        </div>
      </div>`;
  }
  return messages.map(messageHTML).join('');
}

function statCard(label, value, note) {
  return `<div class="stat"><label>${H.esc(label)}</label><b>${value}</b><small>${H.esc(note)}</small></div>`;
}

function providerTruth() {
  const p = G.provider || {};
  if (!p.provider || p.provider === 'local') {
    return `<span><span class="dot"></span> Local rules engine — connect an account in Settings for open-ended reasoning.</span>`;
  }
  const ready = p.ready ? 'connected' : 'not ready';
  return `<span><span class="dot ${p.ready ? 'live' : ''}"></span> ${H.esc(p.label)} · ${H.esc(p.model || 'default model')} · ${ready}</span>`;
}

const Views = {};

function readinessCard() {
  const r = G.readiness || null;
  if (!r) {
    return `<section class="card panel readiness">
      <div class="panel-head"><div><h3 class="panel-title">Action readiness</h3>
      <p class="panel-sub">Checking Gmail, browser control, reminders and memory.</p></div>
      <button class="btn ghost small" data-act="refreshReadiness">Refresh</button></div>
    </section>`;
  }
  const perms = r.permissions || {};
  const browser = r.browser || {};
  const reminders = r.reminders || {};
  const emailPath = r.google_connected ? 'Gmail API (OAuth)' : r.smtp_configured ? 'SMTP' : 'Signed-in browser';
  const chips = [
    ['Gmail send', emailPath, r.google_connected || r.smtp_configured || (perms.accessibility && perms.automation)],
    ['Browser control', browser.browser || 'Chrome', perms.accessibility && perms.automation],
    ['Screen reading', perms.screen_recording ? 'Vision OCR ready' : 'Screen Recording needed', perms.screen_recording],
    ['Reminders', reminders.fired_total ? `${reminders.fired_total} delivered` : 'Background daemon running', true],
    ['Knowledge', r.provider && r.provider.provider !== 'local' ? (r.provider.label || 'LLM connected') : 'Local rules engine', r.provider && r.provider.ready !== false],
  ];
  return `<section class="card panel readiness">
    <div class="panel-head">
      <div><h3 class="panel-title">Action readiness</h3>
      <p class="panel-sub">What Gravity can really do right now, based on live checks — not demo data.</p></div>
      <button class="btn ghost small" data-act="refreshReadiness">Refresh</button>
    </div>
    <div class="readiness-grid">
      ${chips.map(([label, detail, ok]) => `
        <div class="readiness-item">
          ${H.dot(!!ok)}
          <div><b>${H.esc(label)}</b><small>${H.esc(detail)}</small></div>
        </div>`).join('')}
    </div>
  </section>`;
}

function progressLiveHTML() {
  const p = G.progress || {};
  const events = p.events || [];
  const plan = p.plan || {};
  const steps = plan.steps || [];
  const confirmation = p.confirmation;
  const watch = p.screen_watch || {};
  const recent = events.slice(-7).reverse();
  const tone = (status) => status === 'done' || status === 'success' ? 'green'
    : status === 'error' ? 'red' : status === 'waiting' ? 'amber' : 'blue';
  const planHTML = steps.length ? `
    <div class="plan-track">
      ${steps.map((s) => `
        <div class="plan-step ${H.attr(s.status)}">
          <span class="plan-index">${Number(s.index) || 1}</span>
          <div><b>${H.esc(s.label)}</b><small>${H.esc(s.tool || 'tool')} · ${H.esc(s.status)}</small></div>
          ${s.destructive ? H.tag('asks first', 'amber') : ''}
        </div>`).join('')}
    </div>` : '';
  const confirmHTML = confirmation ? `
    <div class="confirm-card">
      <div class="confirm-mark">!</div>
      <div class="confirm-copy">
        <b>Waiting for your OK</b>
        <p>${H.esc(confirmation.summary || confirmation.tool || 'An action')}. Nothing has been sent or changed yet.</p>
      </div>
      <div class="confirm-buttons">
        <button class="btn primary small" data-act="confirmAction" data-approve="true">Confirm</button>
        <button class="btn ghost small" data-act="confirmAction" data-approve="false">Cancel</button>
      </div>
    </div>` : '';
  const watchHTML = watch.running ? `
    <div class="progress-line running"><span class="tag blue">screen</span>
      <b>${H.esc((watch.session || {}).mode || 'watch')} is live</b>
      <span>${H.esc((watch.session || {}).changes || 0)} change(s) seen</span></div>` : '';
  const eventsHTML = recent.length ? recent.map((e) => `
    <div class="progress-line ${H.attr(e.status)}">
      <span class="progress-time">${H.esc(e.ts)}</span>
      ${H.tag(e.kind, tone(e.status))}
      <b>${H.esc(e.label)}</b>
      ${e.detail ? `<span>${H.esc(e.detail)}</span>` : ''}
      ${e.step && e.total ? `<span class="progress-count">${Number(e.step)}/${Number(e.total)}</span>` : ''}
    </div>`).join('') : `<p class="fineprint">No tools have run yet in this session. Ask Gravity to do something and each real step appears here.</p>`;
  return `${planHTML}${confirmHTML}${watchHTML}${eventsHTML}`;
}

function progressPanelHTML() {
  const pending = !!(G.progress && G.progress.confirmation);
  return `
    <section class="card panel" id="progressPanel">
      <div class="panel-head">
        <div><h3 class="panel-title">What Gravity is doing</h3>
        <p class="panel-sub">Live steps from the real tool layer, bridge and screen watch. Nothing here is a prediction.</p></div>
        <span class="chip ${pending ? 'warn' : ''}" id="progressBadge">${pending ? 'Needs your OK' : 'Idle'}</span>
      </div>
      <div id="progressLive">${progressLiveHTML()}</div>
    </section>`;
}

Views.command = function commandView() {
  const d = G.dashboard || {};
  const counts = d.counts || {};
  const quick = [
    'Spent 250 rupees on lunch and remind me to submit the form on Friday',
    'How much did I spend this month?',
    'File a grievance about the broken wifi in the hostel',
    'Draft an email to my professor about the deadline',
  ];
  const wave = Array.from({ length: 22 }, () => '<i></i>').join('');
  return `
  <div class="command-wrap">
    <section class="card command-hero">
      <p class="eyebrow">Command center</p>
      <h1>Say it. <em>Gravity does it.</em></h1>
      <p class="page-sub">Voice in, real action, voice out. Powered by ${G.provider && G.provider.provider !== 'local' ? H.esc(G.provider.label) : 'a local rules engine you can upgrade to any LLM'}.</p>

      <div class="voice-row">
        <button class="voice-orb ${G.listening ? 'listening' : ''}" data-act="talk" aria-label="${G.listening ? 'Stop listening' : 'Start listening'}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v1a7 7 0 0 1-14 0v-1M12 18v4M8 22h8"/></svg>
        </button>
        <div class="voice-copy">
          <div class="voice-status" id="voiceStatus">${G.listening ? 'Listening…' : 'Tap to speak'} <span>· or type below</span></div>
          <div class="wave ${G.listening ? 'active' : ''}" id="wave">${wave}</div>
        </div>
        <button class="speak-toggle" data-act="toggleSpeak" aria-pressed="${G.speakOn}">
          <span class="switch ${G.speakOn ? 'on' : ''}"></span>
          <span>Speak replies</span>
        </button>
      </div>

      <div class="voice-modes">
        <button class="mode-chip ${G.continuous ? 'on' : ''}" data-act="toggleContinuous" aria-pressed="${G.continuous}">
          <span class="mode-dot ${G.continuous ? 'on' : ''}"></span>
          Hands-free ${G.continuous ? 'on' : 'off'}
        </button>
        <button class="mode-chip ${G.wakeWord ? 'on' : ''}" data-act="toggleWakeWord" aria-pressed="${G.wakeWord}" ${G.continuous ? '' : 'disabled'}>
          Wake word ${G.wakeWord ? '“Hey Gravity”' : 'off'}
        </button>
        ${G.speaking ? `<button class="mode-chip danger" data-act="stopSpeaking">Stop speaking</button>` : ''}
        <span class="mode-hint">${G.continuous
          ? (G.wakeWord ? 'Listening for “Hey Gravity”. Speak over a reply to interrupt it.' : 'Listening continuously. Speak over a reply to interrupt it.')
          : 'Turn on hands-free to keep the mic open and interrupt replies by speaking.'}</span>
      </div>

      <form class="command-input" id="commandForm">
        <div class="input-shell">
          <input id="commandInput" name="text" type="text" autocomplete="off" placeholder="Tell Gravity what to do…" ${G.busy ? 'disabled' : ''}>
          <button class="mic-btn ${G.listening ? 'listening' : ''}" type="button" data-act="talk" aria-label="Voice input">
            <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3Z"/><path d="M18 11a6 6 0 0 1-12 0M12 17v4"/></svg>
          </button>
          <button class="send-btn" type="submit" aria-label="Send command" ${G.busy ? 'disabled' : ''}>
            <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M5 12h14M13 6l6 6-6 6"/></svg>
          </button>
        </div>
      </form>

      <div class="quick-grid">
        ${quick.map((q) => `<button class="quick" data-act="quick" data-text="${H.attr(q)}">${H.esc(q)}</button>`).join('')}
      </div>

      <div class="hero-foot">
        ${providerTruth()}
        <span>${G.listening ? 'Microphone live' : '⌥ Space to talk'} · every action is audited</span>
      </div>
    </section>

    <div class="stats-grid">
      ${statCard('Spent', H.money(counts.expenses_total || 0), `${counts.expenses_count || 0} expense${counts.expenses_count === 1 ? '' : 's'} logged`)}
      ${statCard('Tasks open', counts.tasks_pending || 0, 'pending reminders')}
      ${statCard('Grievances', counts.tickets_open || 0, 'still open')}
      ${statCard('Memory', counts.memories_count || 0, 'durable facts')}
    </div>

    ${readinessCard()}
    ${progressPanelHTML()}

    <section class="card panel">
      <div class="panel-head">
        <div>
          <h3 class="panel-title">Conversation</h3>
          <p class="panel-sub">The transcript and the exact tools that ran.</p>
        </div>
        <button class="btn ghost small" data-act="clearChat">Clear view</button>
      </div>
      <div class="conversation" id="conversation">
        ${conversationHTML()}
        ${G.busy ? `<div class="msg assistant"><div class="msg-avatar">G</div><div class="msg-body"><div class="thinking">Gravity is working <i></i><i></i><i></i></div></div></div>` : ''}
      </div>
    </section>
  </div>`;
};

Views.computer = function computerView() {
  const p = G.permissions || {};
  const status = G.computer || {};
  const mic = p.native_app ? p.microphone === true : G.micPermission === true;
  const cards = [
    ['accessibility', 'Accessibility', p.accessibility, 'Required to move the pointer, click and type into other apps.', 'accessibility'],
    ['screen', 'Screen Recording', p.screen_recording, 'Required to capture real screenshots. macOS may need Gravity relaunched after granting.', 'screen'],
    ['full_disk', 'Full Disk Access', p.full_disk_access, 'Lets Gravity read files you explicitly point it at. There is no macOS prompt; add Gravity AI manually.', 'full_disk'],
    ['automation', 'Automation', p.automation, 'Lets Gravity ask System Events about the frontmost app and drive other apps.', 'automation'],
    ['microphone', 'Microphone', mic, p.native_app
      ? 'Native speech recognition hears your command on this Mac.'
      : 'Used by your browser to capture speech for transcription.', 'microphone'],
    ['notifications', 'Notifications', p.notifications === true, 'Allows Gravity to post real macOS notifications.', 'notifications'],
  ];
  if (p.native_app) {
    cards.splice(5, 0, ['speech_recognition', 'Speech Recognition', p.speech_recognition,
      'Turns your spoken command into text on this Mac.', 'speech_recognition']);
  }
  const permCard = ([key, title, ok, desc, pane]) => `
    <div class="perm-card">
      <div class="perm-top"><b>${H.esc(title)}</b>${H.dot(!!ok)}</div>
      <p>${H.esc(desc)}</p>
      <div class="actions-row">
        <button class="btn ghost small" data-act="openPermission" data-pane="${pane}">${ok ? 'Open settings' : 'Grant permission'}</button>
        ${key === 'full_disk' ? `<button class="btn ghost small" data-act="revealApp">Show in Finder</button>` : ''}
        ${key === 'microphone' ? `<button class="btn ghost small" data-act="requestMic">Test mic</button>` : ''}
      </div>
    </div>`;
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Computer use</p>
        <h1 class="page-title">Real hands on your Mac</h1>
        <p class="page-sub">Pointer, clicks, typing, screenshots, apps and notifications. macOS will refuse anything you have not granted — Gravity will tell you exactly what is missing.</p>
      </div>
      <button class="btn ghost" data-act="refreshPermissions">Refresh status</button>
    </div>

    ${permissionAppLine()}
    ${permissionGrantHint()}

    <div class="warn-note">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3 2 21h20L12 3Z"/><path d="M12 9v5M12 18h.01"/></svg>
      <span>These controls act on your actual screen. Gravity never pretends a blocked action succeeded. Permissions are checked before every action.</span>
    </div>

    <div class="permission-grid" style="margin-top:18px">${cards.map(permCard).join('')}</div>

    <div class="screen-panel">
      <div class="screen-preview">
        ${G.screenshotAt
          ? `<img id="screenImage" src="/api/computer/screenshot?t=${G.screenshotAt}" alt="Latest desktop screenshot">`
          : `<div class="placeholder">
               <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/></svg>
               <div>No screenshot yet.</div>
               <div style="margin-top:4px">Grant Screen Recording, then capture.</div>
             </div>`}
      </div>
      <div class="card panel controls-panel">
        <div class="panel-head"><div><h3 class="panel-title">Screen</h3><p class="panel-sub">${status.screen ? `${status.screen.width || '?'} × ${status.screen.height || '?'} display` : 'Display size unavailable'}</p></div></div>
        <button class="btn primary wide" data-act="screenshot">Capture screen</button>
        <div class="control-block" style="margin-top:12px">
          <h4>Frontmost app</h4>
          <div class="row-main"><b>${H.esc((status.active_window && (status.active_window.app_name || status.active_window.app)) || 'Unknown')}</b><small>${H.esc((status.active_window && status.active_window.window_title) || 'No window title reported')}</small></div>
        </div>
        <div class="control-block" style="margin-top:10px">
          <h4>Pointer</h4>
          <div class="row-amount" id="pointerReadout">${status.mouse ? `x ${Math.round(status.mouse.x)} · y ${Math.round(status.mouse.y)}` : 'Position unavailable'}</div>
        </div>
      </div>
    </div>

    <div class="view-grid">
      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">Pointer &amp; keyboard</h3><p class="panel-sub">Coordinates are in screen points, origin top-left.</p></div></div>
        <div class="form-grid">
          <label class="field"><span>X</span><input id="mouseX" type="number" value="${status.mouse ? Math.round(status.mouse.x) : 500}"></label>
          <label class="field"><span>Y</span><input id="mouseY" type="number" value="${status.mouse ? Math.round(status.mouse.y) : 400}"></label>
        </div>
        <div class="actions-row" style="display:flex;gap:7px;flex-wrap:wrap;margin-top:12px">
          <button class="btn ghost small" data-act="moveMouse">Move pointer</button>
          <button class="btn ghost small" data-act="clickMouse" data-button="left" data-clicks="1">Left click</button>
          <button class="btn ghost small" data-act="clickMouse" data-button="right" data-clicks="1">Right click</button>
          <button class="btn ghost small" data-act="clickMouse" data-button="left" data-clicks="2">Double click</button>
        </div>
        <div class="form-grid" style="margin-top:14px">
          <label class="field span-2"><span>Type this text into the active app</span><textarea id="typeText" rows="3" placeholder="Hello from Gravity"></textarea></label>
          <label class="field"><span>Key or shortcut</span><input id="keyName" placeholder="return, tab, cmd+space"></label>
          <div class="field"><span>&nbsp;</span><button class="btn ghost" data-act="pressKey">Press key</button></div>
        </div>
        <div class="actions-row" style="display:flex;gap:7px;flex-wrap:wrap;margin-top:12px">
          <button class="btn primary small" data-act="typeText">Type text</button>
          <button class="btn ghost small" data-act="scroll" data-amount="-5">Scroll up</button>
          <button class="btn ghost small" data-act="scroll" data-amount="5">Scroll down</button>
        </div>
      </section>

      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">Apps &amp; clipboard</h3><p class="panel-sub">Real macOS actions through AppleScript and pbcopy.</p></div></div>
        <label class="field"><span>Open application</span><div class="secret-row"><input id="openAppName" placeholder="Notes"><button class="btn ghost small" data-act="openApp">Open</button></div></label>
        <label class="field"><span>Open URL</span><div class="secret-row"><input id="openUrl" placeholder="https://example.com"><button class="btn ghost small" data-act="openUrl">Go</button></div></label>
        <label class="field"><span>Clipboard</span><div class="secret-row"><input id="clipboardText" placeholder="Text to copy"><button class="btn ghost small" data-act="clipboardWrite">Copy</button></div></label>
        <div class="actions-row" style="display:flex;gap:7px;flex-wrap:wrap;margin-top:4px">
          <button class="btn ghost small" data-act="clipboardRead">Read clipboard</button>
          <button class="btn ghost small" data-act="notify">Send notification</button>
        </div>
        <p class="fineprint" id="clipboardOut" style="margin-top:10px"></p>
      </section>
    </div>`;
};

Views.conversation = conversationHTML;
