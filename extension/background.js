// Gravity AI Bridge — background service worker.
//
// It long-polls the local Gravity server for a DOM command, runs it in the
// right Chrome tab, and posts the real result back. Nothing is reported as
// done unless the page itself confirmed it.

const DEFAULT_BASE = 'http://127.0.0.1:8765';
const DISPATCH_DEADLINE = 32000;  // must stay under the server's bridge timeout
let polling = false;
let lastError = '';
let currentCommand = {};

async function settings() {
  const stored = await chrome.storage.local.get(['baseUrl', 'token']);
  return {
    baseUrl: (stored.baseUrl || DEFAULT_BASE).replace(/\/+$/, ''),
    token: stored.token || '',
  };
}

async function api(path, options = {}) {
  const { baseUrl, token } = await settings();
  if (!token) throw new Error('Open the Gravity Bridge options and paste your token.');
  const response = await fetch(baseUrl + path, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      'X-Gravity-Bridge': token,
      ...(options.headers || {}),
    },
  });
  if (!response.ok) throw new Error(`Gravity server returned HTTP ${response.status}`);
  return response.json();
}

function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

// Diagnostics: record the last dispatch stage so a stall is visible in
// chrome.storage.local instead of disappearing with a suspended worker.
function stage(name) {
  try { chrome.storage.local.set({ stage: name, stageAt: Date.now() }); } catch (error) { /* ignore */ }
  // Mirror the real stage to the Mac so the chat bubble can show live progress
  // ("opening Gmail", "composing", "confirming") instead of a frozen spinner.
  api('/api/bridge/progress', {
    method: 'POST',
    body: JSON.stringify({
      stage: name,
      command_id: currentCommand.id || '',
      action: currentCommand.action || '',
    }),
  }).catch(() => { /* diagnostics must never break a real action */ });
}

// Dedupe: if the server re-delivers a command (because a suspended worker lost
// the previous response), replay the stored result instead of running the
// action twice. This is what makes an email send at-most-once.
async function handledEntry(id) {
  const stored = await chrome.storage.local.get('handled');
  return (stored.handled || {})[id] || null;
}

async function handledResult(id) {
  const entry = await handledEntry(id);
  return entry && entry.result ? entry.result : null;
}

async function markPending(id) {
  const stored = await chrome.storage.local.get('handled');
  const handled = stored.handled || {};
  handled[id] = { pending: true, at: Date.now() };
  await chrome.storage.local.set({ handled });
}

const PENDING_STALE_MS = 12000;

async function clearPending(id) {
  const stored = await chrome.storage.local.get('handled');
  const handled = stored.handled || {};
  delete handled[id];
  await chrome.storage.local.set({ handled });
}

async function rememberHandled(id, result) {
  const stored = await chrome.storage.local.get('handled');
  const handled = stored.handled || {};
  handled[id] = { result, at: Date.now() };
  const entries = Object.entries(handled)
    .filter(([, value]) => Date.now() - (value.at || 0) < 600000)
    .sort((a, b) => (b[1].at || 0) - (a[1].at || 0))
    .slice(0, 30);
  await chrome.storage.local.set({ handled: Object.fromEntries(entries) });
}

// MV3 service workers can be suspended while we wait on a slow page load,
// which would lose the command mid-dispatch. Pinging a chrome API keeps the
// worker alive while the bridge is polling.
let keepAliveTimer = null;
function startKeepAlive() {
  if (keepAliveTimer) return;
  keepAliveTimer = setInterval(() => {
    try { chrome.runtime.getPlatformInfo(() => void chrome.runtime.lastError); } catch (error) { /* ignore */ }
  }, 18000);
}
function stopKeepAlive() {
  if (keepAliveTimer) { clearInterval(keepAliveTimer); keepAliveTimer = null; }
}

// Google bounces an un-signed-in profile to these hosts. Waiting for a full
// load there is pointless and slow, so callers stop as soon as they see one.
const AUTH_REDIRECT = /accounts\.google\.com|workspace\.google\.com/;
function isAuthRedirect(url) { return AUTH_REDIRECT.test(url || ''); }

function waitForTab(tabId, predicate, timeout = 30000) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const timer = setTimeout(async () => {
      if (settled) return;
      settled = true;
      chrome.tabs.onUpdated.removeListener(listener);
      try {
        const tab = await chrome.tabs.get(tabId);
        resolve(tab);
      } catch (error) { reject(error); }
    }, timeout);
    async function listener(id, info, tab) {
      if (id !== tabId) return;
      if (predicate(tab, info)) {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(listener);
        resolve(tab);
      }
    }
    chrome.tabs.onUpdated.addListener(listener);
    chrome.tabs.get(tabId).then((tab) => {
      if (predicate(tab, { status: tab.status })) {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(listener);
        resolve(tab);
      }
    }).catch(() => {});
  });
}

async function findTab(patterns) {
  const tabs = await chrome.tabs.query({});
  const matching = tabs.filter((tab) => tab.url && patterns.some((p) => tab.url.includes(p)));
  return matching.sort((a, b) => (b.lastAccessed || 0) - (a.lastAccessed || 0))[0] || null;
}

async function focusTab(tabId) {
  try {
    const tab = await chrome.tabs.get(tabId);
    await chrome.windows.update(tab.windowId, { focused: true });
    await chrome.tabs.update(tabId, { active: true });
  } catch (error) { /* the tab may live in a different profile window */ }
}

async function send(tabId, action, payload) {
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  const currentUrl = (tab && tab.url) || '';
  if (isAuthRedirect(currentUrl)) {
    return {
      ok: false,
      status: 'not_signed_in',
      needs_sign_in: true,
      message: 'Chrome is not signed into this Google app, so Gravity did not touch the page. '
        + 'Sign into Google in this Chrome profile, then try again.',
    };
  }
  try {
    return await chrome.tabs.sendMessage(tabId, { type: 'gravity.action', action, payload });
  } catch (error) {
    await chrome.scripting.executeScript({ target: { tabId }, files: ['content/gravity.js'] });
    await sleep(250);
    return chrome.tabs.sendMessage(tabId, { type: 'gravity.action', action, payload });
  }
}

async function navigate(tabId, url, match, timeout = 10000) {
  stage('navigate:start');
  await chrome.tabs.update(tabId, { url });
  await waitForTab(tabId, (tab) => Boolean(tab.url
    && (match.test(tab.url) || tab.status === 'complete' || isAuthRedirect(tab.url))), timeout);
  // Google apps paint after the load event; give the app shell a moment, but
  // never spend that moment if the profile was bounced to a sign-in page.
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (!isAuthRedirect(tab && tab.url)) await sleep(700);
  stage('navigate:done');
}

async function ensureTab(patterns, createUrl) {
  stage('ensureTab:start');
  const existing = await findTab(patterns);
  if (existing) { stage('ensureTab:existing'); return existing.id; }
  const created = await chrome.tabs.create({ url: createUrl, active: false });
  stage('ensureTab:created');
  await waitForTab(created.id, (tab) => tab.status === 'complete' || isAuthRedirect(tab.url), 12000);
  stage('ensureTab:loaded');
  const tab = await chrome.tabs.get(created.id).catch(() => null);
  if (!isAuthRedirect(tab && tab.url)) await sleep(700);
  return created.id;
}

async function runGmail(command) {
  const payload = command.payload || {};
  const gmailPatterns = ['mail.google.com'];
  const tabId = await ensureTab(gmailPatterns, 'https://mail.google.com/mail/u/0/#inbox');
  await focusTab(tabId);

  if (command.action === 'gmail.search') {
    const query = payload.query || '';
    await navigate(tabId, `https://mail.google.com/mail/u/0/#search/${encodeURIComponent(query)}`, /mail\.google\.com/);
    return send(tabId, 'gmail.list', { limit: payload.limit || 10 });
  }
  if (command.action === 'gmail.read') {
    const id = payload.thread_id || payload.id || '';
    if (!id) {
      await navigate(tabId, 'https://mail.google.com/mail/u/0/#inbox', /mail\.google\.com/);
      return send(tabId, 'gmail.open_index', { index: payload.index || 0 });
    }
    await navigate(tabId, `https://mail.google.com/mail/u/0/#all/${encodeURIComponent(id)}`, /mail\.google\.com/);
    return send(tabId, 'gmail.thread', {});
  }
  if (command.action === 'gmail.inbox') {
    await navigate(tabId, 'https://mail.google.com/mail/u/0/#inbox', /mail\.google\.com/);
    return send(tabId, 'gmail.list', { limit: payload.limit || 10 });
  }
  if (command.action === 'gmail.send' || command.action === 'gmail.draft') {
    const params = new URLSearchParams({
      view: 'cm', fs: '1',
      to: payload.to || '', su: payload.subject || '', body: payload.body || '',
    });
    if (payload.cc) params.set('cc', payload.cc);
    if (payload.bcc) params.set('bcc', payload.bcc);
    const compose = await chrome.tabs.create({
      url: `https://mail.google.com/mail/u/0/?${params.toString()}`,
      active: true,
    });
    await waitForTab(compose.id, (tab) => Boolean(tab.url
      && (/mail\.google\.com/.test(tab.url) || isAuthRedirect(tab.url))
      && (tab.status === 'complete' || isAuthRedirect(tab.url))), 12000);
    await sleep(1400);
    return send(compose.id, 'gmail.compose', {
      ...payload,
      send: command.action === 'gmail.send',
    });
  }
  if (command.action === 'gmail.reply') {
    const id = payload.thread_id || payload.id || '';
    const thread = id
      ? `https://mail.google.com/mail/u/0/#all/${encodeURIComponent(id)}`
      : 'https://mail.google.com/mail/u/0/#inbox';
    await navigate(tabId, thread, /mail\.google\.com/);
    return send(tabId, 'gmail.reply', payload);
  }
  return { ok: false, status: 'unsupported', message: `Unknown Gmail action: ${command.action}` };
}

async function runGoogle(command) {
  const payload = command.payload || {};
  if (command.action.startsWith('docs.')) {
    const tabId = await ensureTab(['docs.google.com/document'], 'https://docs.new');
    await focusTab(tabId);
    if (command.action === 'docs.create') {
      if (!/docs\.google\.com\/document\/d\//.test((await chrome.tabs.get(tabId)).url || '')) {
        await navigate(tabId, 'https://docs.new', /docs\.google\.com\/document\/d\//, 18000);
      }
      return send(tabId, 'docs.create', payload);
    }
    if (payload.document_id) {
      await navigate(tabId, `https://docs.google.com/document/d/${payload.document_id}/edit`, /docs\.google\.com\/document\/d\//);
    }
    if (command.action === 'docs.read') return send(tabId, 'docs.read', payload);
    return send(tabId, 'docs.append', payload);
  }
  if (command.action.startsWith('sheets.')) {
    const tabId = await ensureTab(['sheets.google.com/spreadsheets'], 'https://sheets.new');
    await focusTab(tabId);
    if (command.action === 'sheets.create') {
      if (!/sheets\.google\.com\/spreadsheets\/d\//.test((await chrome.tabs.get(tabId)).url || '')) {
        await navigate(tabId, 'https://sheets.new', /sheets\.google\.com\/spreadsheets\/d\//, 18000);
      }
      return send(tabId, 'sheets.create', payload);
    }
    if (payload.spreadsheet_id) {
      await navigate(tabId, `https://sheets.google.com/spreadsheets/d/${payload.spreadsheet_id}/edit`, /sheets\.google\.com\/spreadsheets\/d\//);
    }
    return send(tabId, 'sheets.append', payload);
  }
  if (command.action.startsWith('calendar.')) {
    const tabId = await ensureTab(['calendar.google.com'], 'https://calendar.google.com/calendar/r');
    await focusTab(tabId);
    if (command.action === 'calendar.list') {
      await navigate(tabId, 'https://calendar.google.com/calendar/r/week', /calendar\.google\.com/);
      return send(tabId, 'calendar.list', payload);
    }
    const params = new URLSearchParams({
      action: 'TEMPLATE', text: payload.title || 'Event',
      dates: payload.dates || '', details: payload.details || '', location: payload.location || '',
    });
    await navigate(tabId, `https://calendar.google.com/calendar/render?${params.toString()}`, /calendar\.google\.com/);
    return send(tabId, 'calendar.create', payload);
  }
  if (command.action.startsWith('drive.')) {
    const tabId = await ensureTab(['drive.google.com'], 'https://drive.google.com/drive/my-drive');
    await focusTab(tabId);
    await navigate(tabId, `https://drive.google.com/drive/search?q=${encodeURIComponent(payload.query || '')}`, /drive\.google\.com/);
    return send(tabId, 'drive.search', payload);
  }
  return { ok: false, status: 'unsupported', message: `Unknown Google action: ${command.action}` };
}

async function runWhatsApp(command) {
  const payload = command.payload || {};
  const tabId = await ensureTab(['web.whatsapp.com'], 'https://web.whatsapp.com/');
  await focusTab(tabId);
  await sleep(1200);
  return send(tabId, 'whatsapp.send', payload);
}

async function dispatch(command) {
  if (!command || !command.action) return { ok: false, message: 'Empty bridge command.' };
  if (command.action.startsWith('gmail.')) return runGmail(command);
  if (command.action.startsWith('docs.') || command.action.startsWith('sheets.')
      || command.action.startsWith('calendar.') || command.action.startsWith('drive.')) {
    return runGoogle(command);
  }
  if (command.action.startsWith('whatsapp.')) return runWhatsApp(command);
  return { ok: false, status: 'unsupported', message: `Unknown bridge action: ${command.action}` };
}

async function handleCommand(command) {
  currentCommand = command || {};
  const entry = await handledEntry(command.id);
  if (entry && entry.result) {
    return replayResult(command, entry.result);
  }
  if (entry && entry.pending && Date.now() - (entry.at || 0) < PENDING_STALE_MS) {
    // A duplicate delivery arrived while the first copy is still running.
    stage('dispatch:already-running');
    return;
  }
  if (entry && entry.pending) {
    // The copy that marked this pending never finished (the worker was frozen).
    // It is safe to run again: no page action was reported as done.
    stage('dispatch:stale-retry');
    await clearPending(command.id);
  }
  await markPending(command.id);
  let result;
  stage('dispatch:start');
  try {
    // Hard cap so a slow page can never outlast the server's wait window:
    // after this we report honestly instead of leaving the caller hanging.
    result = await Promise.race([
      dispatch(command),
      sleep(DISPATCH_DEADLINE).then(() => ({
        ok: false,
        status: 'timeout',
        message: `The page did not respond within ${Math.round(DISPATCH_DEADLINE / 1000)} seconds, `
          + 'so Gravity did not claim the action worked.',
      })),
    ]);
    stage('dispatch:done');
  } catch (error) {
    result = { ok: false, status: 'error', message: String(error && error.message || error) };
    stage('dispatch:error');
  }
  await rememberHandled(command.id, result);
  return replayResult(command, result);
}

async function replayResult(command, result) {
  stage('dispatch:posting');
  let posted = false;
  try {
    await api('/api/bridge/result', {
      method: 'POST',
      body: JSON.stringify({ id: command.id, result }),
    });
    posted = true;
    stage('dispatch:posted');
  } catch (error) {
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: 'result', id: command.id, result }));
      posted = true;
      stage('dispatch:posted-ws');
    }
  }
  if (!posted) throw new Error('Could not deliver the result to Gravity.');
  await chrome.storage.local.set({ lastAction: command.action, lastResult: result });
}

// A WebSocket keeps the MV3 worker alive, so commands arrive at once instead
// of waiting for an alarm after Chrome suspends the worker.
let socket = null;
let socketReady = false;
let reconnectTimer = null;
let reconnectDelay = 1000;

async function connectSocket() {
  const { baseUrl, token } = await settings();
  if (!token) { scheduleReconnect(); return; }
  const url = `${baseUrl.replace(/^http/, 'ws')}/api/bridge/ws?token=${encodeURIComponent(token)}`;
  try {
    socket = new WebSocket(url);
  } catch (error) {
    socket = null;
    scheduleReconnect();
    return;
  }
  socket.onopen = () => { socketReady = true; reconnectDelay = 1000; stage('ws:open'); };
  socket.onmessage = (event) => { onSocketMessage(event); };
  socket.onclose = () => { socketReady = false; socket = null; stage('ws:closed'); scheduleReconnect(); };
  socket.onerror = () => { try { socket.close(); } catch (error) { /* ignore */ } };
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    if (!socket) connectSocket();
  }, reconnectDelay);
  reconnectDelay = Math.min(reconnectDelay * 2, 30000);
}

async function onSocketMessage(event) {
  let message;
  try { message = JSON.parse(event.data); } catch (error) { return; }
  stage('ws:message:' + String(message && message.type));
  if (lastError) {
    lastError = '';
    await chrome.storage.local.set({ lastError: '' });
  }
  if (message.type === 'ping') {
    try { socket.send(JSON.stringify({ type: 'pong' })); } catch (error) { /* ignore */ }
    return;
  }
  if (message.type === 'command' && message.command) {
    try {
      await handleCommand(message.command);
    } catch (error) {
      lastError = String(error && error.message || error);
      await chrome.storage.local.set({ lastError });
    }
  }
}

async function pollLoop() {
  if (polling) return;
  polling = true;
  chrome.storage.local.get('lastError').then((stored) => {
    if (stored.lastError) chrome.storage.local.set({ lastError: '' });
  });
  while (polling) {
    if (socketReady) { await sleep(2000); continue; }
    try {
      const response = await api('/api/bridge/poll', { method: 'GET' });
      if (lastError) {
        lastError = '';
        await chrome.storage.local.set({ lastError: '' });
      }
      if (response.command) {
        await handleCommand(response.command);
        continue;
      }
    } catch (error) {
      lastError = String(error && error.message || error);
      await chrome.storage.local.set({ lastError });
      await sleep(3000);
    }
  }
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create('gravity-poll', { periodInMinutes: 0.5 });
  pollLoop();
});
chrome.runtime.onStartup.addListener(() => pollLoop());
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === 'gravity-poll') pollLoop();
});

// The content script cannot read local files. The background can, because the
// extension holds host permission for the local Gravity server.
chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message && message.type === 'gravity.pollNow') {
    if (!socket) connectSocket();
    pollLoop();
    sendResponse({ ok: true });
    return false;
  }
  if (!message || message.type !== 'gravity.fetchFile') return false;
  (async () => {
    try {
      const { baseUrl, token } = await settings();
      if (!token) throw new Error('Bridge token missing.');
      const response = await fetch(
        `${baseUrl}/api/bridge/file?path=${encodeURIComponent(message.path || '')}`,
        { headers: { 'X-Gravity-Bridge': token } },
      );
      sendResponse(await response.json());
    } catch (error) {
      sendResponse({ ok: false, message: String(error && error.message || error) });
    }
  })();
  return true;
});

pollLoop();
connectSocket();
startKeepAlive();
stage('worker:start');
