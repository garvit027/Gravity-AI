const $ = (selector) => document.querySelector(selector);

async function load() {
  const stored = await chrome.storage.local.get(['baseUrl', 'token']);
  $('#baseUrl').value = stored.baseUrl || 'http://127.0.0.1:8765';
  $('#token').value = stored.token || '';
}

async function test(baseUrl, token) {
  const response = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/bridge/hello`, {
    headers: { 'X-Gravity-Bridge': token },
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

$('#save').addEventListener('click', async () => {
  const baseUrl = $('#baseUrl').value.trim() || 'http://127.0.0.1:8765';
  const token = $('#token').value.trim();
  const status = $('#status');
  status.className = 'status';
  status.textContent = 'Testing…';
  try {
    const data = await test(baseUrl, token);
    await chrome.storage.local.set({ baseUrl, token });
    status.className = 'status ok';
    status.textContent = `Connected to Gravity for ${data.user || 'this account'}.\nCapabilities: ${(data.capabilities || []).length}`;
    chrome.runtime.sendMessage({ type: 'gravity.pollNow' });
  } catch (error) {
    status.className = 'status bad';
    status.textContent = `Could not connect: ${error.message}\nStart Gravity, then copy the token from Settings → Browser bridge.`;
  }
});

load();
