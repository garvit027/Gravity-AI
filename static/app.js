/**
 * Gravity AI — client core: auth, API, navigation, voice in/out, boot.
 */

const G = {
  token: localStorage.getItem('gravity.token') || '',
  user: null,
  provider: null,
  settings: null,
  connections: null,
  permissions: {},
  computer: {},
  dashboard: null,
  messages: [],
  busy: false,
  listening: false,
  speaking: false,
  speakOn: localStorage.getItem('gravity.speak') !== 'off',
  continuous: localStorage.getItem('gravity.continuous') === 'on',
  wakeWord: localStorage.getItem('gravity.wakeWord') !== 'off',
  micBlocked: false,
  listenTimer: null,
  activeTab: 'command',
  data: { expenses: [], tasks: [], tickets: [], emails: [], notes: [], events: [], activity: [], memories: [] },
  serverVoices: [],
  browserVoices: [],
  micPermission: null,
  screenshotAt: 0,
  progress: { events: [], plan: null, confirmation: null, screen_watch: null },
  progressSource: null,
  progressTimer: null,
  screenResult: {},
  recognition: null,
  recorder: null,
  chunks: [],
  stream: null,
  onboardedOpen: false,
};
window.G = G;

const nativeHandler = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.gravity;
G.nativeBridge = !!nativeHandler;

function postNative(payload) {
  try { nativeHandler.postMessage(payload); } catch (_) { /* bridge closed */ }
}

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

function toast(message, kind = '') {
  const stack = $('#toasts');
  if (!stack) return;
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.innerHTML = `<span class="dot ${kind === 'ok' ? 'live' : ''}"></span><span>${H.esc(message)}</span>`;
  stack.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transform = 'translateY(6px)'; }, 4200);
  setTimeout(() => el.remove(), 4700);
}

/* ------------------------------- HTTP ------------------------------- */

async function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  if (G.token) opts.headers.Authorization = `Bearer ${G.token}`;
  if (opts.body && typeof opts.body !== 'string' && !(opts.body instanceof FormData)) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch(`/api${path}`, opts);
  const type = res.headers.get('content-type') || '';
  let payload = null;
  if (type.includes('application/json')) payload = await res.json();
  else payload = await res.text();
  if (!res.ok) {
    if (res.status === 401 && path !== '/auth/login' && path !== '/auth/register') {
      clearSession();
      showAuth('Your session expired. Sign in again.');
    }
    const message = payload && payload.detail ? payload.detail : (typeof payload === 'string' && payload) || `Request failed (${res.status})`;
    throw new Error(message);
  }
  return payload;
}

/* ------------------------------ Session ------------------------------ */

function storeSession(result) {
  G.token = result.token;
  G.user = result.user;
  localStorage.setItem('gravity.token', result.token);
  return showApp();
}

function clearSession() {
  stopProgressStream();
  G.token = '';
  G.user = null;
  G.messages = [];
  G.progress = { events: [], plan: null, confirmation: null, screen_watch: null };
  localStorage.removeItem('gravity.token');
}

function showAuth(message = '') {
  $('#mainScreen').classList.add('hidden');
  $('#authScreen').classList.remove('hidden');
  $('#userMenu').classList.add('hidden');
  if (message) {
    const err = $('#loginError');
    if (err) err.textContent = message;
  }
}

async function showApp() {
  $('#authScreen').classList.add('hidden');
  $('#mainScreen').classList.remove('hidden');
  if (G.user) {
    $('#userName').textContent = G.user.name || 'Account';
    $('#userAvatar').textContent = H.initials(G.user.name);
    $('#menuName').textContent = G.user.name || 'Account';
    $('#menuEmail').textContent = G.user.email || '';
  }
  await Promise.allSettled([loadSettings(), loadPermissions(), loadDashboard(), loadConnections(), loadReadiness()]);
  startProgressStream();
  updateChrome();
  if (G.user && !G.user.onboarded) openOnboarding();
  await switchTab('command', false);
}

/* ------------------------------- Chrome ------------------------------- */

function updateChrome() {
  const p = G.provider || { provider: 'local', label: 'Local engine' };
  const chip = $('#providerChip');
  if (chip) {
    chip.textContent = p.provider === 'local' ? 'Local engine' : (p.label || p.provider);
    chip.title = `${p.label || 'Provider'}${p.model ? ` · ${p.model}` : ''}${p.ready ? '' : ' · key needed'}`;
  }
  const perm = G.permissions || {};
  const native = perm.native_app === true;
  const keys = native
    ? ['accessibility', 'screen_recording', 'full_disk_access', 'automation',
       'microphone', 'speech_recognition', 'notifications']
    : ['accessibility', 'screen_recording', 'full_disk_access', 'automation', 'microphone'];
  const grantedKeys = keys.filter((key) => (
    key === 'microphone' && !native ? G.micPermission === true : perm[key] === true
  ));
  const total = keys.length;
  const granted = grantedKeys.length;
  const missing = keys.filter((key) => !grantedKeys.includes(key));
  const labels = {
    accessibility: 'Accessibility', screen_recording: 'Screen Recording',
    full_disk_access: 'Full Disk Access', automation: 'Automation',
    microphone: 'Microphone', speech_recognition: 'Speech Recognition',
    notifications: 'Notifications',
  };
  const permChip = $('#permissionChip');
  if (permChip) {
    permChip.textContent = granted === total ? 'Mac ready' : `Permissions ${granted}/${total}`;
    const owner = native
      ? `macOS controls these for ${perm.app_name || 'Gravity AI'}`
      : `macOS controls these for ${perm.app_name || 'your terminal'} (web mode)`;
    permChip.title = missing.length
      ? `${owner} · missing: ${missing.map((key) => labels[key]).join(', ')}`
      : `${owner} · all granted`;
  }
  const badge = $('#permBadge');
  if (badge) badge.style.display = granted === total ? 'none' : '';
  const conns = (G.connections && G.connections.connections) || {};
  const accountKeys = ['google_workspace', 'google_cloud', 'chatgpt'];
  const accountCount = accountKeys.filter((key) => conns[key] && conns[key].connected).length;
  const accountChip = $('#connectionsChip');
  if (accountChip) {
    accountChip.textContent = accountCount ? `Accounts ${accountCount}/${accountKeys.length}` : 'Connect accounts';
    const connected = accountKeys.filter((key) => conns[key] && conns[key].connected);
    accountChip.title = connected.length
      ? `Connected: ${connected.map((key) => conns[key].label || key).join(', ')}`
      : 'Connect Google Workspace, Google Cloud and ChatGPT in Settings';
  }
  const counts = (G.dashboard && G.dashboard.counts) || {};
  const setBadge = (id, value) => {
    const el = document.getElementById(id);
    if (el) { el.textContent = String(value || 0); el.style.display = Number(value) ? '' : 'none'; }
  };
  setBadge('expBadge', counts.expenses_count);
  setBadge('taskBadge', counts.tasks_pending);
  setBadge('ticketBadge', counts.tickets_open);
  setBadge('memoryBadge', counts.memories_count);
  const clock = $('#clock');
  if (clock) clock.textContent = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

async function loadDashboard() {
  try { G.dashboard = await api('/dashboard'); } catch (_) { /* surfaced on command view */ }
}

async function loadReadiness() {
  try { G.readiness = await api('/system/readiness'); }
  catch (_) { G.readiness = null; }
}

async function loadPermissions() {
  try {
    G.permissions = await api('/permissions');
    if (G.permissions.native_app && typeof G.permissions.microphone === 'boolean') {
      G.micPermission = G.permissions.microphone;
    }
  } catch (_) { G.permissions = {}; }
}

async function loadConnections() {
  try {
    G.connections = await api('/connections');
  } catch (_) { G.connections = null; }
}

/** Called by the native shell whenever TCC state changes, including while the
 *  user is toggling switches in System Settings. */
function applyNativePermissions(snapshot) {
  if (!snapshot || typeof snapshot !== 'object') return;
  G.permissions = { ...(G.permissions || {}), ...snapshot, native_app: true };
  if (typeof snapshot.microphone === 'boolean') G.micPermission = snapshot.microphone;
  updateChrome();
  const editing = document.activeElement
    && ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName);
  if (G.activeTab === 'computer' || (G.activeTab === 'settings' && !editing)) {
    renderView();
  }
  if (G.onboardedOpen) renderOnboarding();
}

async function refreshNativePermissions() {
  if (!G.nativeBridge) return;
  postNative({ action: 'getPermissions' });
  await loadPermissions();
}

async function loadSettings() {
  try {
    G.settings = await api('/settings');
    G.provider = G.settings.provider;
    const values = G.settings.values || {};
    $('.download')?.classList.toggle('hidden', false);
    if (values.voice_out === 'off') G.speakOn = false;
  } catch (err) {
    toast(err.message, 'err');
  }
}

/* ----------------------------- Navigation ----------------------------- */

async function switchTab(tab, fetch = true) {
  if (!Views[tab]) return;
  G.activeTab = tab;
  $$('.nav-item').forEach((el) => el.classList.toggle('active', el.dataset.tab === tab));
  $('#sidebar').classList.remove('open');
  $('#sidebarScrim').classList.add('hidden');
  $('#userMenu').classList.add('hidden');
  const view = $('#view');
  if (fetch) {
    view.innerHTML = `<div class="empty"><div class="empty-orb"></div><b>Loading ${H.esc(tab)}</b><p>Talking to the local Gravity engine…</p></div>`;
    try { await loadTab(tab); }
    catch (err) { view.innerHTML = `<div class="empty"><div class="empty-orb"></div><b>Could not load this page</b><p>${H.esc(err.message)}</p></div>`; return; }
  }
  renderView();
  updateChrome();
}

async function loadTab(tab) {
  if (tab === 'command') {
    const d = await api('/dashboard');
    G.dashboard = d;
    G.provider = d.provider;
    G.permissions = d.permissions || G.permissions;
    await loadReadiness();
  } else if (tab === 'expenses') {
    G.data.expenses = (await api('/expenses')).items || [];
    await loadDashboard();
  } else if (tab === 'tasks') {
    const [tasks, events] = await Promise.all([api('/tasks'), api('/events')]);
    G.data.tasks = tasks.items || [];
    G.data.events = events.items || [];
    await loadDashboard();
  } else if (tab === 'tickets') {
    G.data.tickets = (await api('/tickets')).items || [];
    await loadDashboard();
  } else if (tab === 'mail') {
    G.data.emails = (await api('/emails')).items || [];
  } else if (tab === 'notes') {
    G.data.notes = (await api('/notes')).items || [];
    await loadDashboard();
  } else if (tab === 'memory') {
    G.data.memories = (await api('/memories')).items || [];
    await loadDashboard();
  } else if (tab === 'automations') {
    const [data, undoRows] = await Promise.all([api('/routines'), api('/undo')]);
    const x = expansionData();
    x.routines = data.routines || [];
    x.routineRuns = data.runs || [];
    x.approvals = data.approvals || [];
    x.scheduler = data.scheduler || {};
    x.undo = undoRows.items || [];
    await loadDashboard();
  } else if (tab === 'integrations') {
    const [data, settings] = await Promise.all([api('/integrations'), api('/settings')]);
    const x = expansionData();
    x.integrations = data;
    G.settings = settings;
  } else if (tab === 'bridge') {
    const [bridgeInfo, mcpInfo, settings, vaultInfo] = await Promise.all([
      api('/bridge/status'), api('/mcp/status'), api('/settings'), api('/vault/status'),
    ]);
    const x = expansionData();
    x.bridge = bridgeInfo;
    x.bridgeToken = (bridgeInfo.setup || {}).token || '';
    x.mcp = mcpInfo;
    x.vault = vaultInfo;
    G.settings = settings;
  } else if (tab === 'companion') {
    const [companionInfo, settings] = await Promise.all([api('/companion'), api('/settings')]);
    const x = expansionData();
    x.companion = companionInfo;
    x.companionScheduler = { last_error: companionInfo.last_error || '' };
    G.settings = settings;
  } else if (tab === 'phone') {
    const [phoneInfo, keepawakeInfo] = await Promise.all([
      api('/mobile/devices'), api('/keepawake'),
    ]);
    const x = expansionData();
    x.phone = { ...phoneInfo, keepawake: keepawakeInfo };
  } else if (tab === 'screen') {
    const watch = await api('/screen/watch');
    const x = expansionData();
    x.screen = { watch };
  } else if (tab === 'activity') {
    G.data.activity = (await api('/activity')).items || [];
  } else if (tab === 'computer') {
    const [status, permissions] = await Promise.all([api('/computer/status'), api('/permissions')]);
    G.computer = status || {};
    G.permissions = permissions || status.permissions || {};
    G.provider = G.provider || (await api('/settings')).provider;
    probeMic();
  } else if (tab === 'settings') {
    const [settings, voices, permissions] = await Promise.all([
      api('/settings'), api('/voice/voices').catch(() => ({ voices: [] })), api('/permissions'),
    ]);
    G.settings = settings;
    G.provider = settings.provider;
    G.serverVoices = voices.voices || [];
    G.permissions = permissions;
    await loadConnections();
    loadBrowserVoices();
  }
}

function renderView() {
  const view = $('#view');
  const renderer = Views[G.activeTab];
  if (!renderer) return;
  view.innerHTML = renderer();
  if (G.activeTab === 'command') {
    const convo = $('#conversation');
    if (convo) convo.scrollTop = convo.scrollHeight;
  }
}

/* ---------------------------- Live progress ---------------------------- */

async function refreshProgress() {
  try {
    G.progress = await api('/progress');
    updateProgressUI();
  } catch (_) { /* the stream will retry; never break a command over diagnostics */ }
}

function updateProgressUI() {
  const live = $('#progressLive');
  if (live && typeof progressLiveHTML === 'function') live.innerHTML = progressLiveHTML();
  const badge = $('#progressBadge');
  if (badge) {
    const pending = !!(G.progress && G.progress.confirmation);
    badge.textContent = pending ? 'Needs your OK' : ((G.progress && G.progress.events || []).some((e) => e.status === 'running') ? 'Working' : 'Idle');
    badge.classList.toggle('warn', pending);
  }
}

function startProgressStream() {
  if (!G.user || !G.token || G.progressSource || typeof EventSource === 'undefined') return;
  try {
    const source = new EventSource(`/api/progress/stream?token=${encodeURIComponent(G.token)}`);
    source.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data && data.id) {
          G.progress.events = (G.progress.events || []).filter((e) => e.id !== data.id);
          G.progress.events.push(data);
          G.progress.events = G.progress.events.slice(-40);
          updateProgressUI();
        }
      } catch (_) { /* ignore malformed diagnostic frames */ }
      refreshProgress();
    };
    G.progressSource = source;
  } catch (_) { startProgressPoll(); }
}

function startProgressPoll() {
  if (G.progressTimer) return;
  refreshProgress();
  G.progressTimer = setInterval(refreshProgress, 1800);
}

function stopProgressStream() {
  if (G.progressSource) { try { G.progressSource.close(); } catch (_) { /* noop */ } }
  G.progressSource = null;
  if (G.progressTimer) clearInterval(G.progressTimer);
  G.progressTimer = null;
}

/* ------------------------------- Voice ------------------------------- */

function loadBrowserVoices() {
  if (!('speechSynthesis' in window)) return;
  G.browserVoices = speechSynthesis.getVoices() || [];
}

/* Hands-free mode: wake word, barge-in and automatic re-listening. */
const WAKE_PATTERNS = [
  /^(?:hey|hi|ok|okay|yo)\s+gravity[,.!?\s]+/i,
  /^gravity[,.!?\s]+/i,
];

function stripWakeWord(text) {
  const raw = String(text || '').trim();
  for (const pattern of WAKE_PATTERNS) {
    if (pattern.test(raw)) return { text: raw.replace(pattern, '').trim(), wake: true };
  }
  return { text: raw, wake: false };
}

function spokenEcho(text) {
  const heard = String(text || '').toLowerCase().replace(/[^a-z0-9 ]+/g, ' ').replace(/\s+/g, ' ').trim();
  const spoken = String(G.spokenText || '').toLowerCase().replace(/[^a-z0-9 ]+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!heard || !spoken) return false;
  if (spoken.startsWith(heard.slice(0, Math.min(28, heard.length)))) return true;
  const tail = heard.split(' ').slice(-5).join(' ');
  return tail.length > 8 && spoken.includes(tail);
}

function stopSpeakingNow() {
  if ('speechSynthesis' in window) speechSynthesis.cancel();
  const audio = $('#serverAudio');
  if (audio) { try { audio.pause(); audio.currentTime = 0; } catch (_) { /* noop */ } }
  if (G.nativeBridge) postNative({ action: 'stopSpeaking' });
  setSpeaking(false);
}

function bargeIn(heard) {
  if (!G.speaking || !String(heard || '').trim()) return;
  if (spokenEcho(heard)) return;
  stopSpeakingNow();
}

function scheduleNextListen(delay = 450) {
  if (!G.continuous || G.busy || G.micBlocked || !G.user) return;
  if (G.listenTimer) clearTimeout(G.listenTimer);
  G.listenTimer = setTimeout(() => {
    G.listenTimer = null;
    if (G.continuous && !G.busy && !G.speaking && !G.listening) startListening();
  }, delay);
}

function initRecognition() {
  if (G.nativeBridge) {
    G.nativeSpeech = true;
    return;
  }
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return;
  const recognition = new SR();
  recognition.lang = navigator.language || 'en-US';
  recognition.interimResults = true;
  recognition.continuous = G.continuous;
  recognition.maxAlternatives = 1;
  recognition.onstart = () => {
    G.listening = true;
    G.micPermission = true;
    G.micBlocked = false;
    renderView();
  };
  recognition.onresult = (event) => {
    let interim = '';
    let final = '';
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const text = event.results[i][0].transcript;
      if (event.results[i].isFinal) final += text;
      else interim += text;
    }
    if (interim || final) bargeIn(final || interim);
    const status = $('#voiceStatus');
    if (status) status.innerHTML = `${H.esc(final || interim || 'Listening…')} <span>· keep speaking</span>`;
    const input = $('#commandInput');
    if (input) input.value = final || interim;
    if (final.trim()) {
      let heard = final.trim();
      if (G.continuous) {
        const parsed = stripWakeWord(heard);
        if (G.wakeWord && !parsed.wake) {
          if (status) status.innerHTML = `Hands-free · say “Hey Gravity” to give a command`;
          recognition.stop();
          return;
        }
        heard = parsed.text;
        if (!heard) { recognition.stop(); return; }
      }
      if (!G.continuous) recognition.stop();
      sendCommand(heard, 'voice');
    }
  };
  recognition.onerror = (event) => {
    G.listening = false;
    if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
      G.micPermission = false;
      G.micBlocked = true;
      G.continuous = false;
      localStorage.setItem('gravity.continuous', 'off');
      toast('Microphone permission was blocked. Allow it in your browser settings.', 'err');
    } else if (event.error === 'no-speech') {
      if (!G.continuous) toast('I did not hear anything. Try again.');
    } else if (event.error !== 'aborted') {
      toast(`Voice input error: ${event.error}`, 'err');
    }
    renderView();
  };
  recognition.onend = () => {
    G.listening = false;
    renderView();
    if (G.continuous && !G.busy && !G.speaking) scheduleNextListen(350);
  };
  G.recognition = recognition;
}

async function probeMic() {
  if (!navigator.permissions || !navigator.permissions.query) return;
  try {
    const result = await navigator.permissions.query({ name: 'microphone' });
    G.micPermission = result.state === 'granted';
  } catch (_) { /* browser cannot report it */ }
}

async function startListening() {
  if (G.listening || G.busy) return;
  if (G.nativeBridge) {
    G.listening = true;
    G.micPermission = true;
    renderView();
    postNative({ action: 'startListening' });
    return;
  }
  if (G.recognition) {
    try { G.recognition.start(); } catch (_) { /* already running */ }
    return;
  }
  await startRecorder();
}

async function startRecorder() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    toast('This browser cannot record audio. Use Safari or Chrome for voice input.', 'err');
    return;
  }
  try {
    G.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    G.micPermission = true;
    const mime = window.MediaRecorder && MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '';
    G.recorder = new MediaRecorder(G.stream, mime ? { mimeType: mime } : undefined);
    G.chunks = [];
    G.recorder.ondataavailable = (event) => { if (event.data.size) G.chunks.push(event.data); };
    G.recorder.onstop = async () => {
      G.stream.getTracks().forEach((track) => track.stop());
      const blob = new Blob(G.chunks, { type: G.recorder.mimeType || 'audio/webm' });
      await transcribeBlob(blob);
    };
    G.recorder.start();
    G.listening = true;
    renderView();
  } catch (err) {
    G.micPermission = false;
    toast(`Microphone unavailable: ${err.message}`, 'err');
    renderView();
  }
}

function stopListening() {
  if (G.nativeBridge) {
    postNative({ action: 'stopListening' });
    G.listening = false;
    renderView();
    return;
  }
  if (G.recognition) {
    try { G.recognition.stop(); } catch (_) { /* noop */ }
  }
  if (G.recorder && G.recorder.state !== 'inactive') G.recorder.stop();
  G.listening = false;
  renderView();
}

async function transcribeBlob(blob) {
  G.listening = false;
  renderView();
  const form = new FormData();
  form.append('file', blob, blob.type.includes('mp4') ? 'speech.mp4' : 'speech.webm');
  toast('Transcribing with your configured provider…');
  try {
    const result = await api('/voice/transcribe', { method: 'POST', body: form });
    if (result.text) sendCommand(result.text, 'voice');
  } catch (err) {
    toast(`Transcription failed: ${err.message}`, 'err');
  }
}

function setSpeaking(value) {
  G.speaking = value;
  const orb = $('.voice-orb');
  if (orb) orb.classList.toggle('speaking', value);
  if (!value) scheduleNextListen();
}

function speak(text) {
  if (!text || !G.speakOn) return;
  const values = (G.settings && G.settings.values) || {};
  if (values.voice_out === 'off') return;
  G.spokenText = text;
  if (values.voice_engine === 'server') {
    speakServer(text).catch(() => speakBrowser(text));
    return;
  }
  speakBrowser(text);
}

function speakBrowser(text) {
  const values = (G.settings && G.settings.values) || {};
  if (G.nativeBridge) {
    setSpeaking(true);
    postNative({
      action: 'speak',
      text,
      voice: values.voice || '',
      rate: Number(values.voice_rate || 180),
    });
    return;
  }
  if (!('speechSynthesis' in window)) {
    speakServer(text).catch((err) => toast(`Voice output failed: ${err.message}`, 'err'));
    return;
  }
  speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  const wanted = (values.voice || '').trim();
  utterance.rate = Math.max(0.5, Math.min(2, Number(values.voice_rate || 180) / 180));
  utterance.pitch = 1;
  if (!G.browserVoices.length) loadBrowserVoices();
  const match = G.browserVoices.find((v) => v.name === wanted) || G.browserVoices.find((v) => /en[-_]/i.test(v.lang));
  if (match) utterance.voice = match;
  utterance.onstart = () => setSpeaking(true);
  utterance.onend = () => setSpeaking(false);
  utterance.onerror = () => setSpeaking(false);
  speechSynthesis.speak(utterance);
}

async function speakServer(text) {
  const values = (G.settings && G.settings.values) || {};
  const res = await fetch('/api/voice/speak', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${G.token}` },
    body: JSON.stringify({ text, voice: values.voice || '', rate: Number(values.voice_rate || 180) }),
  });
  if (!res.ok) throw new Error(`Server voice returned ${res.status}`);
  const blob = await res.blob();
  const audio = $('#serverAudio');
  audio.src = URL.createObjectURL(blob);
  audio.onplay = () => setSpeaking(true);
  audio.onended = () => setSpeaking(false);
  audio.onerror = () => setSpeaking(false);
  await audio.play();
}

/* ------------------------------ Commands ------------------------------ */

async function sendCommand(text, source = 'text') {
  const command = String(text || '').trim();
  if (!command || G.busy) return;
  if (G.listening) stopListening();
  const input = $('#commandInput');
  if (input) input.value = '';
  const history = G.messages.slice(-12)
    .filter((m) => m.role === 'user' || m.role === 'assistant')
    .map((m) => ({ role: m.role, content: m.text }));
  G.messages.push({ role: 'user', text: command });
  G.busy = true;
  if (G.activeTab !== 'command') { G.activeTab = 'command'; $$('.nav-item').forEach((el) => el.classList.toggle('active', el.dataset.tab === 'command')); }
  refreshProgress();
  renderView();
  try {
    const result = await api('/command', { method: 'POST', body: { text: command, history, source } });
    G.messages.push({
      role: 'assistant',
      text: result.reply || result.spoken_response || 'Done.',
      actions: result.actions || [],
      provider_label: result.provider_label,
      mode: result.mode,
      model: result.model,
      notice: result.notice || '',
      at: result.at,
    });
    G.provider = { ...(G.provider || {}), provider: result.provider, label: result.provider_label, model: result.model, ready: result.mode !== 'local' || result.provider === 'local' };
    if (result.plan) {
      G.progress.plan = result.plan;
      updateProgressUI();
    }
    await refreshProgress();
    if (result.spoken_response) speak(result.spoken_response);
    await loadDashboard();
    await loadReadiness();
    if (['expenses', 'tasks', 'tickets', 'mail', 'notes'].includes(G.activeTab) && G.activeTab !== 'command') {
      /* command view is active; other pages refresh when opened */
    }
  } catch (err) {
    G.messages.push({ role: 'assistant', text: `I could not finish that: ${err.message}`, actions: [], provider_label: 'Gravity AI' });
    toast(err.message, 'err');
  } finally {
    G.busy = false;
    updateChrome();
    if (G.activeTab === 'command') renderView();
    else switchTab(G.activeTab, false);
    if (!G.speaking) scheduleNextListen();
  }
}

/* ------------------------------ Onboarding ------------------------------ */

function openOnboarding() {
  G.onboardedOpen = true;
  Onboarding.step = 0;
  Onboarding.provider = (G.provider && G.provider.provider) || 'local';
  Onboarding.model = '';
  Onboarding.voiceEngine = (G.settings && G.settings.values.voice_engine) || 'browser';
  Onboarding.voice = (G.settings && G.settings.values.voice) || '';
  $('#onboarding').classList.remove('hidden');
  renderOnboarding();
}

function closeOnboarding() {
  G.onboardedOpen = false;
  $('#onboarding').classList.add('hidden');
}

function renderOnboarding() {
  const data = Views.onboarding();
  $('#onboardTitle').textContent = data.title;
  $('#onboardSub').textContent = data.sub;
  $('#onboardBody').innerHTML = data.body;
  $('#onboardBar').style.width = `${((Onboarding.step + 1) / 3) * 100}%`;
  $('#onboardBack').style.visibility = Onboarding.step === 0 ? 'hidden' : 'visible';
  $('#onboardNext').innerHTML = Onboarding.step === 2 ? 'Finish setup <span class="arrow">→</span>' : 'Continue <span class="arrow">→</span>';
}

/* -------------------------------- Boot -------------------------------- */

async function checkHealth() {
  const label = $('#serverStatus');
  try {
    const health = await api('/health');
    if (label) label.textContent = `Gravity engine v${health.version} · local`;
  } catch (err) {
    if (label) label.textContent = 'Gravity engine is not reachable. Start server.py.';
  }
}

function wireChrome() {
  window.GravityNative = {
    onTranscript(text, isFinal) {
      G.micPermission = true;
      G.listening = !isFinal;
      if (text && String(text).trim()) bargeIn(text);
      const status = $('#voiceStatus');
      if (status) status.innerHTML = `${H.esc(text || 'Listening…')} <span>· ${isFinal ? 'sending' : 'keep speaking'}</span>`;
      const input = $('#commandInput');
      if (input && !isFinal) input.value = text || '';
      if (isFinal) {
        let heard = String(text || '').trim();
        if (G.continuous) {
          const parsed = stripWakeWord(heard);
          if (G.wakeWord && !parsed.wake) {
            if (status) status.innerHTML = `Hands-free · say “Hey Gravity” to give a command`;
            G.listening = false;
            renderView();
            scheduleNextListen(250);
            return;
          }
          heard = parsed.text;
        }
        if (heard) sendCommand(heard, 'voice');
        else { renderView(); scheduleNextListen(250); }
      }
    },
    onError(message) {
      G.listening = false;
      toast(message || 'Native speech recognition could not start.', 'err');
      renderView();
    },
    onSpeakEnd() { setSpeaking(false); },
    onVoiceStatus(active, message) {
      G.listening = !!active;
      const status = $('#voiceStatus');
      if (status) status.innerHTML = `${H.esc(message || (active ? 'Listening…' : 'Ready'))} <span>· ${active ? 'tap to stop' : ''}</span>`;
      if (message && !active) toast(message, 'ok');
      renderView();
    },
    onVoiceSetup(ok, message) {
      toast(message || (ok ? 'Voice input is enabled.' : 'Voice input could not be enabled.'), ok ? 'ok' : 'err');
      loadPermissions().then(renderView).catch(() => renderView());
    },
    onPermissions(snapshot) { applyNativePermissions(snapshot); },
  };

  document.addEventListener('click', (event) => {
    const tabEl = event.target.closest('[data-tab]');
    if (tabEl) {
      event.preventDefault();
      if (!G.user) return;
      switchTab(tabEl.dataset.tab);
      return;
    }
    const actEl = event.target.closest('[data-act]');
    if (actEl) {
      event.preventDefault();
      handleAction(actEl.dataset.act, actEl, event);
      return;
    }
    if (!event.target.closest('#userMenu') && !event.target.closest('#userBtn')) {
      $('#userMenu').classList.add('hidden');
    }
  });

  document.addEventListener('submit', (event) => {
    if (event.target.closest('#onboarding')) return;
    handleSubmit(event);
  });

  document.addEventListener('change', (event) => {
    if (!event.target || event.target.id !== 'providerSelect') return;
    const provider = event.target.value;
    const oauth = typeof OAUTH_PROVIDERS !== 'undefined' && OAUTH_PROVIDERS.includes(provider);
    $('#oauthHintField')?.classList.toggle('hidden', !oauth);
    const name = $('#oauthHintName');
    if (name && oauth) {
      const row = (typeof PROVIDERS !== 'undefined' ? PROVIDERS : []).find(([id]) => id === provider);
      name.textContent = row ? row[1] : provider;
    }
  });

  $('#menuBtn')?.addEventListener('click', () => {
    $('#sidebar').classList.add('open');
    $('#sidebarScrim').classList.remove('hidden');
  });
  $('#sidebarScrim')?.addEventListener('click', () => {
    $('#sidebar').classList.remove('open');
    $('#sidebarScrim').classList.add('hidden');
  });
  $('#userBtn')?.addEventListener('click', (event) => {
    event.stopPropagation();
    $('#userMenu').classList.toggle('hidden');
  });

  $$('.auth-tab').forEach((tab) => tab.addEventListener('click', () => {
    $$('.auth-tab').forEach((t) => t.classList.toggle('active', t === tab));
    $('#loginForm').classList.toggle('hidden', tab.dataset.authTab !== 'login');
    $('#registerForm').classList.toggle('hidden', tab.dataset.authTab !== 'register');
    $('#loginError').textContent = '';
    $('#registerError').textContent = '';
  }));

  document.addEventListener('keydown', (event) => {
    if (event.altKey && event.code === 'Space' && G.user) {
      event.preventDefault();
      if (G.activeTab !== 'command') switchTab('command').then(() => startListening());
      else startListening();
    }
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k' && G.user) {
      event.preventDefault();
      if (G.activeTab !== 'command') switchTab('command').then(() => $('#commandInput')?.focus());
      else $('#commandInput')?.focus();
    }
    if (event.key === 'Escape') {
      $('#userMenu').classList.add('hidden');
      $('#sidebar').classList.remove('open');
      $('#sidebarScrim').classList.add('hidden');
      if (G.listening) stopListening();
    }
  });

  if ('speechSynthesis' in window) {
    loadBrowserVoices();
    speechSynthesis.onvoiceschanged = loadBrowserVoices;
  }
  initRecognition();
  probeMic();
  setInterval(updateChrome, 30000);

  const refreshWhenBack = async () => {
    if (!G.user) return;
    await Promise.allSettled([loadPermissions(), loadConnections(), loadSettings()]);
    updateChrome();
    const editing = document.activeElement
      && ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName);
    if (G.activeTab === 'computer' || (G.activeTab === 'settings' && !editing)) renderView();
  };
  window.addEventListener('focus', refreshWhenBack);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refreshWhenBack();
  });
  // Native pushes changes instantly; this poll covers the browser build where
  // macOS has no way to notify the page.
  setInterval(() => {
    if (G.user && G.activeTab === 'computer' && !G.nativeBridge) refreshWhenBack();
  }, 5000);
}

async function boot() {
  wireChrome();
  await checkHealth();
  if (!G.token) { showAuth(); return; }
  try {
    const me = await api('/auth/me');
    G.user = me.user;
    G.provider = me.provider;
    await showApp();
  } catch (_) {
    clearSession();
    showAuth();
  }
}

window.addEventListener('DOMContentLoaded', boot);
