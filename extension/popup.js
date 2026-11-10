const $ = (selector) => document.querySelector(selector);

async function refresh() {
  const stored = await chrome.storage.local.get([
    'baseUrl', 'token', 'lastAction', 'lastResult', 'lastError',
  ]);
  const dot = $('#dot');
  const state = $('#state');
  if (!stored.token) {
    dot.classList.remove('live');
    state.textContent = 'No token yet — open settings.';
  } else {
    try {
      const response = await fetch(`${(stored.baseUrl || 'http://127.0.0.1:8765').replace(/\/+$/, '')}/api/bridge/hello`, {
        headers: { 'X-Gravity-Bridge': stored.token },
      });
      const data = await response.json();
      if (data.ok) {
        dot.classList.add('live');
        state.textContent = `Connected as ${data.user}`;
      } else {
        dot.classList.remove('live');
        state.textContent = data.message || 'Not connected';
      }
    } catch (error) {
      dot.classList.remove('live');
      state.textContent = 'Gravity is not running';
    }
  }
  $('#last').textContent = stored.lastAction ? `Last action: ${stored.lastAction}` : '';
  if (stored.lastResult) $('#result').textContent = JSON.stringify(stored.lastResult, null, 2);
  if (stored.lastError) $('#result').textContent = stored.lastError;
}

$('#options').addEventListener('click', () => chrome.runtime.openOptionsPage());
refresh();
