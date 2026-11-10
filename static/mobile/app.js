// Gravity mobile — talks only to your own Mac. No account password is stored:
// the phone keeps a device token that can be revoked from either side.

const $ = (id) => document.getElementById(id);
const store = {
  get token() { return localStorage.getItem('gravity.device') || ''; },
  set token(value) { value ? localStorage.setItem('gravity.device', value) : localStorage.removeItem('gravity.device'); },
  get base() { return (localStorage.getItem('gravity.base') || location.origin).replace(/\/+$/, ''); },
  set base(value) { localStorage.setItem('gravity.base', value.replace(/\/+$/, '')); },
  get name() { return localStorage.getItem('gravity.name') || ''; },
  set name(value) { localStorage.setItem('gravity.name', value); },
  get speak() { return localStorage.getItem('gravity.speak') || 'on'; },
  set speak(value) { localStorage.setItem('gravity.speak', value); },
  get outbox() {
    try { return JSON.parse(localStorage.getItem('gravity.outbox') || '[]'); }
    catch (error) { return []; }
  },
  set outbox(items) {
    items && items.length
      ? localStorage.setItem('gravity.outbox', JSON.stringify(items.slice(-25)))
      : localStorage.removeItem('gravity.outbox');
  },
};

let statusTimer = null;

// ---------------------------------------------------------------- networking
async function api(path, options = {}, auth = true) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  if (auth && store.token) headers['X-Gravity-Device'] = store.token;
  const response = await fetch(store.base + path, { ...options, headers });
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch (error) { body = { detail: text }; }
  if (!response.ok) {
    const message = (body && (body.detail || body.message)) || `Request failed (${response.status})`;
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return body;
}

// ---------------------------------------------------------------- screens
function show(screen) {
  document.querySelectorAll('.screen').forEach((el) => el.classList.toggle('active', el.id === `screen-${screen}`));
  document.querySelectorAll('.tabs button').forEach((el) => el.classList.toggle('active', el.dataset.screen === screen));
  if (screen === 'activity') refreshActivity();
  if (screen === 'mac') refreshStatus();
}

document.querySelectorAll('.tabs button').forEach((button) => {
  button.addEventListener('click', () => show(button.dataset.screen));
});

// ---------------------------------------------------------------- pairing
$('pair-url').value = store.base;
$('pair-name').value = store.name || '';

$('pair-go').addEventListener('click', async () => {
  $('pair-err').textContent = '';
  const base = ($('pair-url').value || '').trim();
  const code = ($('pair-code').value || '').trim().toUpperCase();
  const name = ($('pair-name').value || 'Phone').trim();
  if (!/^https?:\/\//.test(base)) { $('pair-err').textContent = 'Enter the full address, e.g. http://192.168.1.20:8765'; return; }
  if (code.length < 5) { $('pair-err').textContent = 'Enter the 6-character code from your Mac.'; return; }
  store.base = base;
  $('pair-go').disabled = true;
  $('pair-go').textContent = 'Pairing…';
  try {
    const result = await api('/api/mobile/pair', {
      method: 'POST',
      body: JSON.stringify({ code, device_name: name, platform: 'android' }),
    }, false);
    store.token = result.token;
    store.name = name;
    afterPair(result.user);
  } catch (error) {
    $('pair-err').textContent = error.message;
  } finally {
    $('pair-go').disabled = false;
    $('pair-go').textContent = 'Pair this phone';
  }
});

function afterPair(user) {
  $('who').textContent = user ? `${user.name || 'You'}` : '—';
  $('server').textContent = store.base;
  show('talk');
  startStatus();
}

$('unpair').addEventListener('click', () => {
  store.token = '';
  store.outbox = [];
  stopStatus();
  show('pair');
});

$('speak-toggle').checked = store.speak !== 'off';
$('speak-toggle').addEventListener('change', (event) => {
  store.speak = event.target.checked ? 'on' : 'off';
  if (!event.target.checked && 'speechSynthesis' in window) speechSynthesis.cancel();
});

$('open-desktop').addEventListener('click', (event) => {
  event.preventDefault();
  location.href = store.base + '/';
});

// ---------------------------------------------------------------- talking
function speaksAloud() {
  return store.speak === 'on' && 'speechSynthesis' in window;
}

function speak(text) {
  if (!text || !speaksAloud()) return;
  const clean = String(text).replace(/[*_`#>]/g, ' ').replace(/\s+/g, ' ').slice(0, 600);
  try {
    speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(clean);
    utterance.lang = navigator.language || 'en-US';
    utterance.rate = 1.02;
    speechSynthesis.speak(utterance);
  } catch (error) { /* speech is optional */ }
}

function addBubble(text, mine) {
  const el = document.createElement('div');
  el.className = `bubble${mine ? ' me' : ''}`;
  el.textContent = text;
  $('log').appendChild(el);
  el.scrollIntoView({ behavior: 'smooth', block: 'end' });
  return el;
}

function newRequestId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

async function sendCommand(text, existingId) {
  text = (text || '').trim();
  if (!text) return;
  addBubble(text, true);
  $('text').value = '';
  const bubble = addBubble('Working on it…', false);
  const requestId = existingId || newRequestId();
  try {
    const result = await api('/api/mobile/command', {
      method: 'POST',
      body: JSON.stringify({ text, request_id: requestId }),
    });
    bubble.textContent = result.reply || result.speech || 'Done.';
    speak(result.reply || result.speech || '');
    const meta = document.createElement('div');
    meta.className = 'meta';
    const actions = Array.isArray(result.actions) ? result.actions : [];
    const okCount = actions.filter((action) => action.result && action.result.ok).length;
    const failed = actions.filter((action) => action.result && action.result.ok === false);
    const tag = document.createElement('span');
    tag.className = `tag ${failed.length ? 'warn' : okCount ? 'ok' : ''}`;
    tag.textContent = failed.length ? `${failed.length} did not run` : okCount ? `${okCount} action${okCount > 1 ? 's' : ''} done` : 'answer';
    meta.appendChild(tag);
    meta.appendChild(document.createTextNode(result.provider_label || ''));
    bubble.appendChild(meta);
    if (actions.length) {
      const list = document.createElement('div');
      list.className = 'actions';
      actions.forEach((action) => {
        const row = document.createElement('div');
        const status = (action.result && action.result.status) || (action.result && action.result.ok ? 'ok' : 'info');
        row.textContent = `• ${action.tool || action.name || 'action'} — ${status}`;
        list.appendChild(row);
      });
      bubble.appendChild(list);
    }
    refreshStatus();
  } catch (error) {
    if (!error.status) {
      // The request never got an answer. Keep it so it can be retried safely:
      // the server deduplicates by request id, so a retry cannot run twice.
      const items = store.outbox;
      if (!items.some((item) => item.id === requestId)) {
        items.push({ id: requestId, text, at: Date.now() });
        store.outbox = items;
      }
      bubble.textContent = 'Your Mac is not reachable right now. This command is queued here and will run when it reconnects.';
      const tag = document.createElement('div');
      tag.className = 'meta';
      tag.innerHTML = '<span class="tag warn">queued</span>';
      bubble.appendChild(tag);
      $('queue-count').textContent = String(store.outbox.length);
      return;
    }
    bubble.textContent = error.message;
    const tag = document.createElement('div');
    tag.className = 'meta';
    tag.innerHTML = '<span class="tag bad">failed</span>';
    bubble.appendChild(tag);
  }
}

let flushingOutbox = false;
async function flushOutbox() {
  if (flushingOutbox) return;
  const items = store.outbox;
  if (!items.length) return;
  flushingOutbox = true;
  try {
    for (const item of items) {
      store.outbox = store.outbox.filter((queued) => queued.id !== item.id);
      await sendCommand(item.text, item.id);
    }
  } finally {
    flushingOutbox = false;
    const count = $('queue-count');
    if (count) count.textContent = String(store.outbox.length);
  }
}

$('composer').addEventListener('submit', (event) => {
  event.preventDefault();
  sendCommand($('text').value);
});

// Voice input (Android Chrome). Falls back to the keyboard when unavailable.
let recognition = null;
let listening = false;
const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

// The bundled Android WebView shell exposes a native recognizer here, because
// WebView does not implement the Web Speech API.
function nativeMic() { return window.AndroidMic && typeof window.AndroidMic.startVoice === 'function'; }

function voiceAvailable() { return Boolean(SpeechRecognition) || nativeMic(); }

window.gravitySpeechResult = (text) => {
  stopUi();
  $('mic-label').textContent = 'Hold to talk';
  const spoken = String(text || '').trim();
  if (spoken) sendCommand(spoken);
};

window.gravitySpeechError = (message) => {
  stopUi();
  $('mic-label').textContent = 'Hold to talk';
  addBubble(message || 'Voice input failed. Type the command instead.', false);
};

function startListening() {
  if (!voiceAvailable() || listening) return;
  if ('speechSynthesis' in window) speechSynthesis.cancel();
  if (nativeMic()) {
    listening = true;
    $('mic').classList.add('live');
    $('mic-label').textContent = 'Listening…';
    try { window.AndroidMic.startVoice(); }
    catch (error) { window.gravitySpeechError('Voice input is unavailable on this phone.'); }
    return;
  }
  recognition = new SpeechRecognition();
  recognition.lang = navigator.language || 'en-US';
  recognition.interimResults = true;
  recognition.continuous = false;
  let finalText = '';
  listening = true;
  $('mic').classList.add('live');
  $('mic-label').textContent = 'Listening…';
  recognition.onresult = (event) => {
    let text = '';
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      text += event.results[i][0].transcript;
    }
    if (event.results[event.results.length - 1].isFinal) finalText = text;
    $('mic-label').textContent = text.trim() || 'Listening…';
  };
  recognition.onerror = () => { stopUi(); $('mic-label').textContent = 'Hold to talk'; };
  recognition.onend = () => {
    const spoken = finalText.trim();
    stopUi();
    $('mic-label').textContent = 'Hold to talk';
    if (spoken) sendCommand(spoken);
  };
  recognition.start();
}

function stopUi() {
  listening = false;
  $('mic').classList.remove('live');
}

$('mic').addEventListener('click', () => {
  if (!voiceAvailable()) {
    addBubble('Voice input is not available in this browser. Type the command instead.', false);
    $('text').focus();
    return;
  }
  if (listening) { try { recognition.stop(); } catch (error) { /* ignore */ } return; }
  startListening();
});

// ---------------------------------------------------------------- status
async function refreshStatus() {
  if (!store.token) return;
  try {
    const status = await api('/api/mobile/status');
    $('version-pill').textContent = `v${status.version}`;
    $('conn-dot').className = `dot ${status.bridge && status.bridge.connected ? 'on' : 'off'}`;
    $('bridge-state').textContent = status.bridge && status.bridge.connected ? 'connected' : 'not connected';
    const power = status.keepawake.power || {};
    $('battery').textContent = power.percent ? `${power.percent}%` : '—';
    $('power').textContent = power.source + (power.charging ? ' · charging' : '');
    $('lid-note').textContent = status.keepawake.note;
    $('lid-disabled').textContent = status.keepawake.sleep_disabled ? 'yes' : 'no';
    const remaining = status.keepawake.armed_remaining_seconds || 0;
    $('lid-remaining').textContent = remaining ? `${Math.round(remaining / 60)} min` : 'not armed';
    $('who').textContent = status.user && status.user.name ? status.user.name : '—';
    $('server').textContent = store.base;
    $('queue-count').textContent = String(store.outbox.length);
    renderApprovals(status.approvals_pending);
    flushOutbox();
  } catch (error) {
    $('conn-dot').className = 'dot off';
    if (error.status === 401) { store.token = ''; show('pair'); }
  }
}

function renderApprovals() {
  // Filled by refreshActivity; kept separate so status can be cheap.
}

async function refreshActivity() {
  if (!store.token) return;
  try {
    const status = await api('/api/mobile/status');
    const feed = $('feed');
    feed.innerHTML = '';
    (status.recent || []).forEach((entry) => {
      const li = document.createElement('li');
      const when = document.createElement('div');
      when.className = 'when';
      when.textContent = `${entry.created_at || ''} · ${entry.source || 'app'}`;
      const line = document.createElement('div');
      const state = entry.status === 'success' ? 'ok' : entry.status === 'error' ? 'bad' : 'warn';
      line.innerHTML = `<span class="tag ${state}">${entry.status || 'info'}</span>`;
      line.appendChild(document.createTextNode(entry.transcript || entry.intent || entry.tool || 'action'));
      li.appendChild(when);
      li.appendChild(line);
      feed.appendChild(li);
    });
    if (!feed.children.length) feed.innerHTML = '<li class="muted">Nothing yet.</li>';

    const approvals = await api('/api/mobile/approvals');
    const list = $('approvals');
    list.innerHTML = '';
    (approvals.items || []).forEach((item) => {
      const li = document.createElement('li');
      const title = document.createElement('div');
      title.textContent = item.summary || item.action || 'Needs your approval';
      li.appendChild(title);
      const btns = document.createElement('div');
      btns.className = 'btns';
      const yes = document.createElement('button');
      yes.className = 'primary';
      yes.textContent = 'Approve';
      yes.onclick = () => decide(item.id, true);
      const no = document.createElement('button');
      no.className = 'ghost';
      no.textContent = 'Deny';
      no.onclick = () => decide(item.id, false);
      btns.append(yes, no);
      li.appendChild(btns);
      list.appendChild(li);
    });
    if (!list.children.length) list.innerHTML = '<li class="muted">Nothing waiting.</li>';
  } catch (error) {
    $('feed').innerHTML = `<li class="muted">${error.message}</li>`;
  }
}

async function decide(id, approve) {
  try {
    await api(`/api/mobile/approvals/${id}`, { method: 'POST', body: JSON.stringify({ approve }) });
    refreshActivity();
    refreshStatus();
  } catch (error) {
    alert(error.message);
  }
}

$('refresh-activity').addEventListener('click', refreshActivity);

// ---------------------------------------------------------------- Mac actions
$('lid-arm').addEventListener('click', async () => {
  $('lid-arm').disabled = true;
  $('lid-note').textContent = 'Waiting for macOS approval…';
  try {
    const result = await api('/api/mobile/keepawake', { method: 'POST', body: JSON.stringify({ minutes: 120 }) });
    $('lid-note').textContent = result.message;
  } catch (error) {
    $('lid-note').textContent = error.message;
  } finally {
    $('lid-arm').disabled = false;
    refreshStatus();
  }
});

$('lid-off').addEventListener('click', async () => {
  try {
    const result = await api('/api/mobile/keepawake', { method: 'DELETE' });
    $('lid-note').textContent = result.message;
  } catch (error) {
    $('lid-note').textContent = error.message;
  }
  refreshStatus();
});

$('peek').addEventListener('click', async () => {
  $('peek').disabled = true;
  try {
    const response = await fetch(store.base + '/api/mobile/screenshot', {
      headers: { 'X-Gravity-Device': store.token },
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.message || body.detail || 'Screenshot failed');
    }
    const blob = await response.blob();
    const img = $('peek-img');
    img.src = URL.createObjectURL(blob);
    img.hidden = false;
  } catch (error) {
    alert(error.message);
  } finally {
    $('peek').disabled = false;
  }
});

// ---------------------------------------------------------------- boot
function startStatus() {
  stopStatus();
  refreshStatus();
  statusTimer = setInterval(refreshStatus, 15000);
}
function stopStatus() {
  if (statusTimer) { clearInterval(statusTimer); statusTimer = null; }
}

async function boot() {
  if (!store.token) { show('pair'); return; }
  try {
    const session = await api('/api/mobile/session');
    afterPair(session.user);
  } catch (error) {
    if (error.status === 401) { store.token = ''; show('pair'); return; }
    afterPair(null);
  }
}

boot();

if ('serviceWorker' in navigator && location.protocol === 'https:') {
  navigator.serviceWorker.register('/static/mobile/sw.js').catch(() => {});
}
