/**
 * Gravity AI — UI actions, forms, settings saves, onboarding flow.
 * Loaded after app.js. Entry points: handleAction(), handleSubmit().
 */

function fieldValue(form, name) {
  const el = form.elements[name];
  return el ? String(el.value || '').trim() : '';
}

function setNote(selector, text, kind = '') {
  const el = $(selector);
  if (!el) return;
  el.textContent = text;
  el.style.color = kind === 'err' ? 'var(--red)' : kind === 'ok' ? 'var(--green)' : 'var(--muted-2)';
}

async function refreshTab(tab) {
  await loadTab(tab);
  await loadDashboard();
  renderView();
  updateChrome();
}

async function refreshConnections() {
  try { G.connections = await api('/connections'); } catch (_) { /* surfaced in Settings */ }
  try { await loadSettings(); } catch (_) { /* surfaced in Settings */ }
  renderView();
  updateChrome();
}

function openExternalUrl(url) {
  if (!url) return;
  if (G.nativeBridge) postNative({ action: 'openExternal', url });
  else window.open(url, '_blank', 'noopener');
}

async function runScreenRequest(path, body = {}) {
  try {
    G.screenResult = await api(path, { method: 'POST', body });
  } catch (err) {
    G.screenResult = { ok: false, message: err.message || `Could not call ${path}.` };
  }
  if (G.activeTab === 'screen') renderView();
  return G.screenResult || {};
}

let hotkeyRecorder = null;

function hotkeyKeyName(event) {
  const code = event.code || '';
  if (/^Key[A-Z]$/.test(code)) return code.slice(3).toLowerCase();
  if (/^Digit[0-9]$/.test(code)) return code.slice(5);
  if (/^F([1-9]|1[0-2])$/.test(code)) return code.toLowerCase();
  const named = {
    Space: 'space', Enter: 'return', NumpadEnter: 'return', Tab: 'tab',
    Escape: 'esc', Backspace: 'delete', ArrowLeft: 'left', ArrowRight: 'right',
    ArrowUp: 'up', ArrowDown: 'down',
  };
  if (named[code]) return named[code];
  return event.key && event.key.length === 1 ? event.key.toLowerCase() : '';
}

/** Capture a real key sequence, then save it. Auto-stops after 3 seconds. */
function startHotkeyRecorder(button) {
  if (hotkeyRecorder) return;
  const input = document.querySelector('#voiceInputForm [name="global_hotkey"]');
  const status = $('#hotkeyRecordStatus');
  if (!input) return;

  const previous = input.value || 'cmd+shift+space';
  const originalLabel = button.textContent;
  let pendingSpec = '';
  let finalSpec = previous;
  let done = false;
  let timeout = null;
  let finalizeTimer = null;

  button.textContent = 'Recording…';
  if (status) status.innerHTML = '<b>Recording…</b> press your shortcut (Cmd, Ctrl, Alt or Shift plus one key). Stops automatically in 3 seconds.';
  if (G.nativeBridge) postNative({ action: 'suspendHotkey' });

  const cleanup = () => {
    clearTimeout(timeout);
    clearTimeout(finalizeTimer);
    document.removeEventListener('keydown', onKeyDown, true);
    document.removeEventListener('keyup', onKeyUp, true);
    button.textContent = originalLabel;
    hotkeyRecorder = null;
    if (G.nativeBridge) postNative({ action: 'resumeHotkey', spec: finalSpec });
  };

  const finish = (spec, cancelled = false) => {
    if (done) return;
    done = true;
    if (!cancelled && spec) {
      finalSpec = spec;
      input.value = spec;
      if (status) status.innerHTML = `<b>Saved shortcut:</b> <span class="mono">${H.esc(spec)}</span>. Press it to listen.`;
      toast(`Shortcut saved: ${spec}`, 'ok');
      api('/settings', { method: 'PUT', body: { values: { global_hotkey: spec } } })
        .then((result) => { G.settings = result; })
        .catch((err) => toast(`Shortcut saved in this window but not on the server: ${err.message}`, 'err'));
    } else if (status) {
      status.textContent = cancelled ? 'Recording cancelled.' : 'No shortcut recorded. Click Record shortcut and press your keys.';
    }
    cleanup();
  };

  const onKeyDown = (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
    event.stopPropagation();
    if (event.key === 'Escape') { finish('', true); return; }
    if (event.repeat) return;
    const key = hotkeyKeyName(event);
    if (!key) return; // modifier key on its own
    const mods = [];
    if (event.metaKey) mods.push('cmd');
    if (event.ctrlKey) mods.push('ctrl');
    if (event.altKey) mods.push('alt');
    if (event.shiftKey) mods.push('shift');
    if (!mods.length) {
      pendingSpec = '';
      if (status) status.textContent = 'Add Cmd, Ctrl, Alt or Shift as well — plain keys are refused.';
      return;
    }
    pendingSpec = [...mods, key].join('+');
    if (status) status.textContent = `Got ${pendingSpec} — release to confirm.`;
    clearTimeout(finalizeTimer);
    finalizeTimer = setTimeout(() => finish(pendingSpec), 200);
  };

  const onKeyUp = (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
    event.stopPropagation();
    if (pendingSpec && !finalizeTimer) {
      finalizeTimer = setTimeout(() => finish(pendingSpec), 200);
    }
  };

  hotkeyRecorder = true;
  document.addEventListener('keydown', onKeyDown, true);
  document.addEventListener('keyup', onKeyUp, true);
  timeout = setTimeout(() => finish(pendingSpec, !pendingSpec), 3000);
}

async function handleAction(action, el) {
  try {
    switch (action) {
      case 'logout': {
        try { await api('/auth/logout', { method: 'POST' }); } catch (_) { /* already gone */ }
        clearSession();
        showAuth();
        return;
      }
      case 'quick': {
        await sendCommand(el.dataset.text || '', 'text');
        return;
      }
      case 'talk': {
        if (G.listening) stopListening();
        else await startListening();
        return;
      }
      case 'confirmAction': {
        const approve = el.dataset.approve === 'true';
        await sendCommand(approve ? 'Confirm' : 'Cancel', 'ui');
        await refreshProgress();
        return;
      }
      case 'toggleSpeak': {
        G.speakOn = !G.speakOn;
        localStorage.setItem('gravity.speak', G.speakOn ? 'on' : 'off');
        if (!G.speakOn) {
          if ('speechSynthesis' in window) speechSynthesis.cancel();
          const audio = $('#serverAudio');
          if (audio) audio.pause();
        }
        try {
          const result = await api('/settings', { method: 'PUT', body: { values: { voice_out: G.speakOn ? 'on' : 'off' } } });
          G.settings = result;
          G.provider = result.provider;
        } catch (_) { /* still remembered locally */ }
        renderView();
        updateChrome();
        return;
      }
      case 'speakMessage': {
        const message = G.messages[Number(el.dataset.index)];
        if (message) speak(message.text);
        return;
      }
      case 'clearChat': {
        G.messages = [];
        renderView();
        return;
      }
      case 'retryLast': {
        const lastUser = [...G.messages].reverse().find((m) => m.role === 'user');
        if (lastUser) await sendCommand(lastUser.text, 'text');
        return;
      }
      case 'toggleContinuous': {
        G.continuous = !G.continuous;
        localStorage.setItem('gravity.continuous', G.continuous ? 'on' : 'off');
        try {
          G.settings = await api('/settings', { method: 'PUT', body: { values: { always_listening: G.continuous ? 'on' : 'off' } } });
        } catch (_) { /* browser-only mode still honours the local toggle */ }
        if (G.nativeBridge) postNative({ action: 'setHandsFree', enabled: G.continuous });
        if (G.recognition) {
          try { G.recognition.stop(); } catch (_) { /* noop */ }
          G.recognition.continuous = G.continuous;
        }
        if (G.continuous) {
          toast('Hands-free on. Say “Hey Gravity” to give a command.');
          await startListening();
        } else {
          stopListening();
          toast('Hands-free off. Tap the mic when you want to talk.');
        }
        renderView();
        updateChrome();
        return;
      }
      case 'toggleWakeWord': {
        G.wakeWord = !G.wakeWord;
        localStorage.setItem('gravity.wakeWord', G.wakeWord ? 'on' : 'off');
        try {
          G.settings = await api('/settings', { method: 'PUT', body: { values: { wake_word_enabled: G.wakeWord ? 'on' : 'off' } } });
        } catch (_) { /* browser-only mode still honours the local toggle */ }
        if (G.nativeBridge) postNative({ action: 'setWakeWord', enabled: G.wakeWord });
        toast(G.wakeWord ? 'Wake word on — say “Hey Gravity”.' : 'Wake word off — every phrase counts.');
        renderView();
        return;
      }
      case 'stopSpeaking': {
        stopSpeakingNow();
        renderView();
        return;
      }
      case 'refreshReadiness': {
        await loadReadiness();
        renderView();
        return;
      }
      case 'screenInvoice': {
        const result = await runScreenRequest('/screen/invoice');
        toast(result.ok ? (result.message || 'Total read') : (result.message || 'No total found'), result.ok ? 'ok' : 'err');
        return;
      }
      case 'screenTranslate': {
        const result = await runScreenRequest('/screen/translate', {
          target_language: ($('#screenLanguage')?.value || 'Hindi').trim(),
        });
        toast(result.ok ? 'Screen translated' : (result.message || 'Translation unavailable'), result.ok ? 'ok' : 'err');
        return;
      }
      case 'screenDescribe': {
        const result = await runScreenRequest('/screen/vision', {
          prompt: ($('#screenVisionPrompt')?.value || '').trim(),
        });
        toast(result.ok ? 'Screen described' : (result.message || 'Vision unavailable'), result.ok ? 'ok' : 'err');
        return;
      }
      case 'screenChanged': {
        const result = await runScreenRequest('/screen/changes');
        toast(result.ok ? (result.message || 'Screen checked') : (result.message || 'Could not read screen'), result.ok ? 'ok' : 'err');
        return;
      }
      case 'screenNote': {
        const result = await runScreenRequest('/screen/note');
        toast(result.ok ? 'Screen saved as a note' : (result.message || 'Could not save'), result.ok ? 'ok' : 'err');
        return;
      }
      case 'screenExpense': {
        const result = await runScreenRequest('/command', {
          text: 'log this invoice', source: 'ui',
        });
        G.screenResult = { message: result.reply || result.spoken_response || '', actions: result.actions };
        if (G.activeTab === 'screen') renderView();
        toast(result.reply ? 'Invoice handled' : 'Could not read the invoice', result.actions?.some((a) => a.ok) ? 'ok' : 'err');
        return;
      }
      case 'screenWatchStart': {
        const result = await api('/screen/watch', { method: 'POST', body: {
          action: 'start',
          mode: $('#screenMode')?.value || 'translate',
          language: ($('#screenLiveLanguage')?.value || 'hi').trim(),
          interval: Number($('#screenInterval')?.value || 5),
          prompt: ($('#screenVisionPrompt')?.value || '').trim(),
        } });
        toast(result.message || (result.ok ? 'Screen watch started' : 'Could not start'), result.ok ? 'ok' : 'err');
        await refreshTab('screen');
        await refreshProgress();
        return;
      }
      case 'screenWatchStop': {
        const result = await api('/screen/watch', { method: 'POST', body: { action: 'stop' } });
        toast(result.message || 'Screen watch stopped', result.ok ? 'ok' : 'err');
        await refreshTab('screen');
        await refreshProgress();
        return;
      }
      case 'screenWatchRefresh': {
        await refreshTab('screen');
        await refreshProgress();
        return;
      }
      case 'deleteMemory': {
        await api(`/memories/${el.dataset.id}`, { method: 'DELETE' });
        toast('Forgotten');
        await loadDashboard();
        await refreshTab('memory');
        return;
      }
      case 'clearMemories': {
        if (!confirm('Forget every saved memory for this account?')) return;
        const result = await api('/memories', { method: 'DELETE' });
        toast(`${result.deleted || 0} memories removed`);
        await loadDashboard();
        await refreshTab('memory');
        return;
      }
      case 'connectConnection': {
        const provider = el.dataset.provider || '';
        if (!provider) throw new Error('Unknown account connection.');
        // Open the window before the request so Safari and Chrome treat it as
        // part of the click instead of blocking it as a popup.
        const popup = G.nativeBridge ? null : window.open('about:blank', '_blank');
        const result = await api(`/connections/${provider}/start`, { method: 'POST' });
        if (G.nativeBridge) {
          postNative({ action: 'openExternal', url: result.auth_url });
        } else if (popup) {
          popup.location.replace(result.auth_url);
        } else {
          window.open(result.auth_url, '_blank', 'noopener');
        }
        toast(`Finish the ${result.label || provider} sign-in in your browser. Gravity updates the status when you return.`, 'ok');
        setTimeout(() => { if (G.activeTab === 'settings') refreshConnections(); }, 8000);
        return;
      }
      case 'testConnection': {
        const provider = el.dataset.provider || '';
        if (!provider) throw new Error('Unknown account connection.');
        const result = await api(`/connections/${provider}/test`, { method: 'POST' });
        toast(result.message || (result.ok ? 'Connection works' : 'Connection test failed'), result.ok ? 'ok' : 'err');
        await refreshConnections();
        return;
      }
      case 'disconnectConnection': {
        const provider = el.dataset.provider || '';
        if (!provider) throw new Error('Unknown account connection.');
        if (!confirm('Disconnect this account? Gravity will delete the stored OAuth tokens for it on this Mac.')) return;
        const result = await api(`/connections/${provider}`, { method: 'DELETE' });
        toast(result.message || 'Account disconnected');
        await refreshConnections();
        return;
      }
      case 'refreshConnections': {
        await refreshConnections();
        toast('Connection status refreshed');
        return;
      }
      case 'copyText': {
        const text = el.dataset.copy || '';
        if (!text) return;
        try {
          await navigator.clipboard.writeText(text);
          toast('Copied to clipboard', 'ok');
        } catch (_) {
          window.prompt('Copy this value:', text);
        }
        return;
      }
      case 'loadModels': {
        const select = $('#providerSelect');
        const provider = select?.value || '';
        const modelInput = document.querySelector('#providerForm input[name="model"]');
        const current = (G.provider && G.provider.provider) || '';
        if (provider && provider !== current) {
          const saved = await api('/settings', { method: 'PUT', body: {
            values: { provider, model: modelInput?.value?.trim() || '' },
          } });
          G.settings = saved;
          G.provider = saved.provider;
        }
        const result = await api('/settings/models');
        const models = result.models || [];
        const list = $('#modelOptions');
        if (list) {
          list.innerHTML = models.map((m) => `<option value="${H.attr(m.id)}">${H.esc(m.label || m.id)}</option>`).join('');
        }
        if (modelInput && !modelInput.value && models[0]) modelInput.value = models[0].id;
        toast(result.message || (models.length ? `${models.length} model(s) loaded — pick one from the list` : `No models returned for ${provider}`), models.length ? 'ok' : 'err');
        return;
      }
      case 'refreshPermissions': {
        if (G.nativeBridge) postNative({ action: 'getPermissions' });
        await loadPermissions();
        if (G.activeTab === 'computer') await loadTab('computer');
        renderView();
        updateChrome();
        toast('Permission status refreshed');
        return;
      }
      case 'resetPermissions': {
        if (!G.nativeBridge) {
          toast('Install the Mac app to reset Gravity AI permission grants.', 'err');
          return;
        }
        postNative({ action: 'resetPermissions' });
        toast('Resetting stale Accessibility and Screen Recording grants. Approve both macOS prompts, then reopen Gravity AI.');
        setTimeout(loadPermissions, 1500);
        return;
      }
      case 'openPermission': {
        const pane = el.dataset.pane || 'accessibility';
        if (G.nativeBridge) {
          postNative({ action: 'requestPermission', pane });
          const label = pane.replace('_', ' ');
          toast(pane === 'full_disk'
            ? 'Opened Full Disk Access. Drag Gravity AI from Finder into the list.'
            : `macOS is asking about ${label} for ${(G.permissions && G.permissions.app_name) || 'Gravity AI'}`);
          setTimeout(loadPermissions, 1200);
          setTimeout(() => { loadPermissions().then(renderView); }, 3200);
          return;
        }
        const result = await api(`/permissions/open/${pane}`, { method: 'POST' });
        toast(result.message || `Opened ${pane.replace('_', ' ')} settings`);
        await loadPermissions();
        return;
      }
      case 'revealApp': {
        if (G.nativeBridge) {
          postNative({ action: 'revealApp' });
          toast('Showing Gravity AI in Finder. Drag it into the Full Disk Access list.');
        } else {
          toast('Install the Mac app to get a Gravity AI entry in System Settings.', 'err');
        }
        return;
      }
      case 'applyHotkey': {
        const input = document.querySelector('#voiceInputForm [name="global_hotkey"]');
        const spec = input ? input.value.trim() : '';
        try {
          const result = await api('/settings', { method: 'PUT', body: { values: { global_hotkey: spec } } });
          G.settings = result;
          if (G.nativeBridge) postNative({ action: 'setHotkey', spec: result.values.global_hotkey });
          toast(`Shortcut applied: ${result.values.global_hotkey}`, 'ok');
        } catch (err) {
          toast(`Shortcut not applied: ${err.message}`, 'err');
        }
        return;
      }
      case 'enableDictation': {
        if (!G.nativeBridge) {
          toast('Install the Mac app to enable voice input with one click.', 'err');
          return;
        }
        postNative({ action: 'enableDictation' });
        toast('Turning on Siri & Dictation and asking macOS for voice access…');
        setTimeout(() => { loadPermissions().then(renderView); }, 1600);
        return;
      }
      case 'requestMic': {
        if (G.nativeBridge) {
          postNative({ action: 'requestPermission', pane: 'microphone' });
          toast('macOS is asking for microphone and speech recognition access.');
          setTimeout(() => { loadPermissions().then(renderView); }, 1500);
          return;
        }
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
          throw new Error('This browser cannot access the microphone.');
        }
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        stream.getTracks().forEach((track) => track.stop());
        G.micPermission = true;
        toast('Microphone works on this Mac', 'ok');
        renderView();
        return;
      }
      case 'screenshot': {
        const result = await api('/computer/screenshot', { method: 'POST' });
        if (!result.ok) {
          toast(result.message || 'Screenshot failed', 'err');
          return;
        }
        G.screenshotAt = Date.now();
        toast('Screenshot captured from the real screen', 'ok');
        if (G.activeTab === 'computer') { await loadTab('computer'); renderView(); }
        return;
      }
      case 'moveMouse': {
        const x = Number($('#mouseX')?.value || 0);
        const y = Number($('#mouseY')?.value || 0);
        const result = await api('/computer/mouse', { method: 'POST', body: { x, y, clicks: 0 } });
        toast(result.message || 'Pointer moved', result.ok ? 'ok' : 'err');
        return;
      }
      case 'clickMouse': {
        const x = Number($('#mouseX')?.value || 0);
        const y = Number($('#mouseY')?.value || 0);
        const result = await api('/computer/mouse', {
          method: 'POST',
          body: { x, y, button: el.dataset.button || 'left', clicks: Number(el.dataset.clicks || 1) },
        });
        toast(result.message || 'Click sent', result.ok ? 'ok' : 'err');
        return;
      }
      case 'typeText': {
        const text = $('#typeText')?.value || '';
        if (!text) throw new Error('Type some text first.');
        const result = await api('/computer/type', { method: 'POST', body: { text } });
        toast(result.message || 'Typed', result.ok ? 'ok' : 'err');
        return;
      }
      case 'pressKey': {
        const key = $('#keyName')?.value || '';
        if (!key) throw new Error('Enter a key, for example return or cmd+space.');
        const result = await api('/computer/key', { method: 'POST', body: { key } });
        toast(result.message || 'Key sent', result.ok ? 'ok' : 'err');
        return;
      }
      case 'scroll': {
        const result = await api('/computer/scroll', { method: 'POST', body: { amount: Number(el.dataset.amount || 5) } });
        toast(result.message || 'Scrolled', result.ok ? 'ok' : 'err');
        return;
      }
      case 'openApp': {
        const name = $('#openAppName')?.value || '';
        if (!name) throw new Error('Enter an app name.');
        const result = await api('/computer/open', { method: 'POST', body: { app_name: name } });
        toast(result.message || `Opened ${name}`, result.ok ? 'ok' : 'err');
        return;
      }
      case 'openUrl': {
        const url = $('#openUrl')?.value || '';
        if (!url) throw new Error('Enter a URL.');
        const result = await api('/computer/url', { method: 'POST', body: { url } });
        toast(result.message || 'Opened URL', result.ok ? 'ok' : 'err');
        return;
      }
      case 'clipboardWrite': {
        const text = $('#clipboardText')?.value || '';
        const result = await api('/computer/clipboard', { method: 'POST', body: { action: 'write', text } });
        toast(result.message || 'Copied', result.ok ? 'ok' : 'err');
        return;
      }
      case 'clipboardRead': {
        const result = await api('/computer/clipboard', { method: 'POST', body: { action: 'read' } });
        const text = (result.data && result.data.text) || '';
        const out = $('#clipboardOut');
        if (out) out.textContent = text ? `Clipboard: ${text.slice(0, 1000)}` : 'Clipboard is empty.';
        toast(result.message || 'Clipboard read', result.ok ? 'ok' : 'err');
        return;
      }
      case 'notify': {
        const result = await api('/computer/notify', { method: 'POST', body: { title: 'Gravity AI', message: 'Gravity is connected to this Mac.' } });
        toast(result.message || 'Notification sent', result.ok ? 'ok' : 'err');
        return;
      }
      case 'deleteExpense': {
        if (!confirm('Delete this expense? This cannot be undone.')) return;
        await api(`/expenses/${el.dataset.id}`, { method: 'DELETE' });
        toast('Expense deleted');
        await refreshTab('expenses');
        return;
      }
      case 'deleteTask': {
        if (!confirm('Delete this reminder?')) return;
        await api(`/tasks/${el.dataset.id}`, { method: 'DELETE' });
        toast('Reminder deleted');
        await refreshTab('tasks');
        return;
      }
      case 'toggleTask': {
        await api(`/tasks/${el.dataset.id}`, { method: 'PATCH' });
        await refreshTab('tasks');
        return;
      }
      case 'resolveTicket':
      case 'reopenTicket': {
        const status = action === 'resolveTicket' ? 'resolved' : 'open';
        await api(`/tickets/${el.dataset.id}`, { method: 'PATCH', body: { status } });
        toast(status === 'resolved' ? 'Grievance resolved' : 'Grievance reopened');
        await refreshTab('tickets');
        return;
      }
      case 'deleteTicket': {
        if (!confirm('Delete this grievance?')) return;
        await api(`/tickets/${el.dataset.id}`, { method: 'DELETE' });
        toast('Grievance deleted');
        await refreshTab('tickets');
        return;
      }
      case 'resendEmail': {
        const result = await api(`/emails/${el.dataset.id}/send`, { method: 'POST' });
        toast(result.message || 'Send attempted', result.ok ? 'ok' : 'err');
        await refreshTab('mail');
        return;
      }
      case 'deleteEmail': {
        if (!confirm('Delete this message?')) return;
        await api(`/emails/${el.dataset.id}`, { method: 'DELETE' });
        toast('Message deleted');
        await refreshTab('mail');
        return;
      }
      case 'deleteNote': {
        if (!confirm('Delete this note? The Markdown file will be removed too.')) return;
        await api(`/notes/${el.dataset.id}`, { method: 'DELETE' });
        toast('Note deleted');
        await refreshTab('notes');
        return;
      }
      case 'openEvent': {
        const result = await api(`/events/${el.dataset.id}/open`, { method: 'POST' });
        toast(result.message || 'Opened in Calendar', result.ok ? 'ok' : 'err');
        return;
      }
      case 'testProvider': {
        setNote('#providerTestOut', 'Testing…');
        const result = await api('/settings/test/provider', { method: 'POST' });
        setNote('#providerTestOut', result.message || (result.ok ? 'Connected' : 'Failed'), result.ok ? 'ok' : 'err');
        toast(result.message || 'Provider test finished', result.ok ? 'ok' : 'err');
        return;
      }
      case 'testEmail': {
        setNote('#emailTestOut', 'Sending…');
        const result = await api('/settings/test/email', { method: 'POST' });
        setNote('#emailTestOut', result.message || 'Test finished', result.ok ? 'ok' : 'err');
        toast(result.message || 'Email test finished', result.ok ? 'ok' : 'err');
        return;
      }
      case 'testVoice': {
        setNote('#voiceTestOut', 'Speaking…');
        speak('Gravity is ready. This is the voice you selected.');
        setTimeout(() => setNote('#voiceTestOut', 'Played on this Mac'), 900);
        return;
      }
      case 'deleteAccount': {
        const password = $('#deletePassword')?.value || '';
        if (!password) throw new Error('Enter your password to confirm.');
        if (!confirm('This permanently deletes your account and every record. Continue?')) return;
        await api('/auth/account', { method: 'DELETE', body: { password } });
        clearSession();
        showAuth('Your account was deleted.');
        return;
      }
      case 'skipOnboarding': {
        await api('/auth/profile', { method: 'PATCH', body: { onboarded: true } });
        G.user = { ...(G.user || {}), onboarded: true };
        closeOnboarding();
        return;
      }
      case 'onboardBack': {
        Onboarding.step = Math.max(0, Onboarding.step - 1);
        renderOnboarding();
        return;
      }
      case 'onboardNext':
        await onboardingNext();
        return;
      case 'onboardProvider': {
        Onboarding.provider = el.dataset.provider || 'local';
        renderOnboarding();
        return;
      }
      case 'onboardVoiceEngine': {
        Onboarding.voiceEngine = el.dataset.engine || 'browser';
        renderOnboarding();
        return;
      }
      case 'onboardTestVoice': {
        Onboarding.voice = $('#onboardVoice')?.value || '';
        if (Onboarding.voiceEngine === 'server') {
          const values = { voice: Onboarding.voice, voice_rate: 180 };
          try {
            const res = await fetch('/api/voice/speak', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${G.token}` },
              body: JSON.stringify({ text: 'Gravity is ready. This is the server voice.', voice: values.voice, rate: 180 }),
            });
            if (!res.ok) throw new Error(`Server voice returned ${res.status}`);
            const blob = await res.blob();
            const audio = $('#serverAudio');
            audio.src = URL.createObjectURL(blob);
            await audio.play();
          } catch (err) {
            toast(`Server voice failed: ${err.message}. Trying the browser voice.`, 'err');
            speakBrowser('Gravity is ready.');
          }
        } else {
          speakBrowser('Gravity is ready. This is the browser voice.');
        }
        return;
      }
      default:
        if (typeof handleExpansionAction === 'function' && await handleExpansionAction(action, el)) return;
        return;
    }
  } catch (err) {
    toast(err.message || 'That action failed', 'err');
  }
}

async function onboardingNext() {
  if (Onboarding.step === 0) {
    Onboarding.model = $('#onboardModel')?.value?.trim() || '';
    Onboarding.step = 1;
    renderOnboarding();
    return;
  }
  if (Onboarding.step === 1) {
    Onboarding.voice = $('#onboardVoice')?.value || '';
    Onboarding.step = 2;
    renderOnboarding();
    return;
  }
  await finishOnboarding();
}

async function finishOnboarding() {
  const values = {
    provider: Onboarding.provider,
    model: Onboarding.model || '',
    voice_engine: Onboarding.voiceEngine,
    voice: Onboarding.voice || '',
    voice_out: G.speakOn ? 'on' : 'off',
  };
  const result = await api('/settings', { method: 'PUT', body: { values } });
  G.settings = result;
  G.provider = result.provider;
  await api('/auth/profile', { method: 'PATCH', body: { onboarded: true } });
  G.user = { ...(G.user || {}), onboarded: true };
  closeOnboarding();
  toast('Gravity is set up. Say something.', 'ok');
  updateChrome();
  await switchTab('command', false);
}

/* ------------------------------- Forms ------------------------------- */

async function handleSubmit(event) {
  const form = event.target;
  if (!form || !form.id) return;
  event.preventDefault();
  const submitter = event.submitter;
  try {
    switch (form.id) {
      case 'loginForm': {
        const result = await api('/auth/login', {
          method: 'POST',
          body: { email: fieldValue(form, 'email'), password: fieldValue(form, 'password') },
        });
        $('#loginError').textContent = '';
        await storeSession(result);
        toast(`Welcome back, ${result.user.name.split(' ')[0]}`, 'ok');
        return;
      }
      case 'registerForm': {
        const result = await api('/auth/register', {
          method: 'POST',
          body: { name: fieldValue(form, 'name'), email: fieldValue(form, 'email'), password: fieldValue(form, 'password') },
        });
        $('#registerError').textContent = '';
        await storeSession(result);
        toast('Account created. Everything is scoped to you.', 'ok');
        return;
      }
      case 'commandForm': {
        const input = $('#commandInput');
        await sendCommand(input ? input.value : '', 'text');
        return;
      }
      case 'memoryForm': {
        const body = { content: fieldValue(form, 'content'), tags: fieldValue(form, 'tags') };
        const result = await api('/memories', { method: 'POST', body });
        toast(result.item ? 'Memory saved' : 'Memory saved', 'ok');
        form.reset();
        await loadDashboard();
        await refreshTab('memory');
        return;
      }
      case 'expenseForm': {
        const body = {
          title: fieldValue(form, 'title'),
          amount: Number(fieldValue(form, 'amount')),
          currency: fieldValue(form, 'currency') || 'INR',
          category: fieldValue(form, 'category') || 'General',
          payment_method: fieldValue(form, 'payment_method') || 'Card',
          notes: fieldValue(form, 'notes'),
        };
        const result = await api('/expenses', { method: 'POST', body });
        toast(result.message || 'Expense logged', 'ok');
        form.reset();
        await refreshTab('expenses');
        return;
      }
      case 'taskForm': {
        const body = {
          title: fieldValue(form, 'title'),
          due_at: fieldValue(form, 'due_at') || null,
          priority: fieldValue(form, 'priority') || 'medium',
          category: fieldValue(form, 'category') || 'General',
          notes: fieldValue(form, 'notes'),
        };
        const result = await api('/tasks', { method: 'POST', body });
        toast(result.message || 'Reminder created', 'ok');
        form.reset();
        await refreshTab('tasks');
        return;
      }
      case 'eventForm': {
        const body = {
          title: fieldValue(form, 'title'),
          starts_at: fieldValue(form, 'starts_at'),
          location: fieldValue(form, 'location'),
          notes: '',
        };
        const result = await api('/events', { method: 'POST', body });
        toast(result.message || 'Event created', 'ok');
        form.reset();
        await refreshTab('tasks');
        return;
      }
      case 'ticketForm': {
        const body = {
          title: fieldValue(form, 'title'),
          description: fieldValue(form, 'description'),
          department: fieldValue(form, 'department') || 'General Support',
          priority: fieldValue(form, 'priority') || 'medium',
        };
        const result = await api('/tickets', { method: 'POST', body });
        toast(result.message || 'Grievance filed', 'ok');
        form.reset();
        await refreshTab('tickets');
        return;
      }
      case 'mailForm': {
        const send = submitter && submitter.value === 'send';
        const body = {
          to: fieldValue(form, 'to'),
          subject: fieldValue(form, 'subject'),
          body: fieldValue(form, 'body'),
          send,
        };
        const result = await api('/emails', { method: 'POST', body });
        toast(result.message || (send ? 'Send attempted' : 'Draft saved'), result.ok ? 'ok' : 'err');
        form.reset();
        await refreshTab('mail');
        return;
      }
      case 'noteForm': {
        const body = {
          title: fieldValue(form, 'title'),
          content: fieldValue(form, 'content'),
          tags: fieldValue(form, 'tags'),
        };
        const result = await api('/notes', { method: 'POST', body });
        toast(result.message || 'Note saved', 'ok');
        form.reset();
        await refreshTab('notes');
        return;
      }
      case 'googleClientForm': {
        const values = {
          google_cloud_project: fieldValue(form, 'google_cloud_project'),
          google_sheet_id: fieldValue(form, 'google_sheet_id'),
          vertex_region: fieldValue(form, 'vertex_region') || 'global',
        };
        const result = await api('/settings', { method: 'PUT', body: { values, secrets: {} } });
        G.settings = result;
        G.provider = result.provider;
        await refreshConnections();
        toast('Google settings saved', 'ok');
        return;
      }
      case 'openOAuthEnv': {
        if (!G.nativeBridge) {
          toast('Open ~/Library/Application Support/Gravity AI/.env in your editor.', 'ok');
          return;
        }
        postNative({ action: 'openOAuthEnv' });
        return;
      }
      case 'testGmail': {
        toast('Sending a real test email through Gmail…');
        const result = await api('/settings/test/email', { method: 'POST' });
        toast(result.message || (result.ok ? 'Test email sent' : 'Test email failed'),
          result.ok && result.sent !== false ? 'ok' : 'err');
        await refreshConnections();
        return;
      }
      case 'providerForm': {
        const provider = fieldValue(form, 'provider') || 'local';
        const values = {
          provider,
          model: fieldValue(form, 'model'),
        };
        const result = await api('/settings', { method: 'PUT', body: { values } });
        G.settings = result;
        G.provider = result.provider;
        toast('Provider saved', 'ok');
        renderView();
        updateChrome();
        return;
      }
      case 'nativeForm': {
        const values = {
          menu_bar_mode: fieldValue(form, 'menu_bar_mode') || 'off',
          start_at_login: fieldValue(form, 'start_at_login') || 'off',
          always_listening: fieldValue(form, 'always_listening') || 'off',
          wake_word_enabled: fieldValue(form, 'wake_word_enabled') || 'on',
          destructive_confirmation: fieldValue(form, 'destructive_confirmation') || 'on',
        };
        const result = await api('/settings', { method: 'PUT', body: { values } });
        G.settings = result;
        G.provider = result.provider;
        if (G.nativeBridge) {
          postNative({ action: 'setWakeWord', enabled: values.wake_word_enabled === 'on' });
          postNative({ action: 'setHandsFree', enabled: values.always_listening === 'on' });
        }
        G.continuous = values.always_listening === 'on';
        G.wakeWord = values.wake_word_enabled === 'on';
        localStorage.setItem('gravity.continuous', G.continuous ? 'on' : 'off');
        localStorage.setItem('gravity.wakeWord', G.wakeWord ? 'on' : 'off');
        toast('Background settings saved', 'ok');
        renderView();
        return;
      }
      case 'voiceInputForm': {
        const values = {
          voice_input_mode: fieldValue(form, 'voice_input_mode') || 'account',
          transcription_provider: fieldValue(form, 'transcription_provider') || 'auto',
          transcription_model: fieldValue(form, 'transcription_model') || '',
          global_hotkey: fieldValue(form, 'global_hotkey') || 'cmd+shift+space',
        };
        const result = await api('/settings', { method: 'PUT', body: { values } });
        G.settings = result;
        G.provider = result.provider;
        if (G.nativeBridge) postNative({ action: 'setHotkey', spec: values.global_hotkey });
        const account = (G.connections && G.connections.connections) || {};
        const connected = account.chatgpt?.connected || account.gemini_oauth?.connected;
        const accountMode = values.voice_input_mode === 'account' || values.voice_input_mode === 'key';
        toast(accountMode
          ? (connected
            ? `Voice input saved. Press ${values.global_hotkey} or tap the mic.`
            : 'Voice input saved. Sign in with ChatGPT above first — no API key needed.')
          : 'Voice input will use Apple Dictation.', accountMode && !connected ? 'err' : 'ok');
        renderView();
        return;
      }
      case 'recordHotkey': {
        startHotkeyRecorder(el);
        return;
      }
      case 'voiceForm': {
        const values = {
          voice_engine: fieldValue(form, 'voice_engine') || 'browser',
          voice_rate: fieldValue(form, 'voice_rate') || '180',
          voice: fieldValue(form, 'voice'),
        };
        const result = await api('/settings', { method: 'PUT', body: { values } });
        G.settings = result;
        G.provider = result.provider;
        toast('Voice settings saved', 'ok');
        renderView();
        return;
      }
      case 'smtpForm': {
        const values = {
          email_from: fieldValue(form, 'email_from'),
          smtp_host: fieldValue(form, 'smtp_host'),
          smtp_port: fieldValue(form, 'smtp_port') || '587',
          smtp_security: fieldValue(form, 'smtp_security') || 'starttls',
          smtp_user: fieldValue(form, 'smtp_user'),
        };
        const secrets = {};
        const password = fieldValue(form, 'smtp_password');
        if (password) secrets.smtp_password = password;
        const result = await api('/settings', { method: 'PUT', body: { values, secrets } });
        G.settings = result;
        toast('Email settings saved', 'ok');
        renderView();
        return;
      }
      case 'dataForm': {
        const values = { sheet_webhook: fieldValue(form, 'sheet_webhook') };
        const secrets = {};
        const eleven = fieldValue(form, 'elevenlabs_api_key');
        if (eleven) secrets.elevenlabs_api_key = eleven;
        const result = await api('/settings', { method: 'PUT', body: { values, secrets } });
        G.settings = result;
        toast('Integrations saved', 'ok');
        renderView();
        return;
      }
      case 'profileForm': {
        const body = { name: fieldValue(form, 'name') };
        const password = fieldValue(form, 'password');
        if (password) {
          body.current_password = fieldValue(form, 'current_password');
          body.password = password;
        }
        const result = await api('/auth/profile', { method: 'PATCH', body });
        G.user = result.user;
        $('#userName').textContent = G.user.name;
        $('#userAvatar').textContent = H.initials(G.user.name);
        $('#menuName').textContent = G.user.name;
        toast('Account updated', 'ok');
        form.reset();
        return;
      }
      default:
        if (typeof handleExpansionSubmit === 'function' && await handleExpansionSubmit(form)) return;
        return;
    }
  } catch (err) {
    const target = {
      loginForm: '#loginError',
      registerForm: '#registerError',
    }[form.id];
    if (target && $(target)) $(target).textContent = err.message;
    else toast(err.message || 'That form could not be saved', 'err');
  }
}
