/**
 * Gravity AI — expansion views: Automations, Integrations, Browser bridge,
 * Remote companion. These render live server state and never invent results.
 */

function expansionData() {
  if (!G.expansion) {
    G.expansion = {
      routines: null, approvals: [], undo: [], integrations: null,
      bridge: null, mcp: null, updates: null, companion: null,
      phone: null, mcpToken: '', pairCode: '',
    };
  }
  return G.expansion;
}

function statusPill(ok, label) {
  return `<span class="chip"><span class="dot ${ok ? 'live' : ''}"></span> ${H.esc(label)}</span>`;
}

/* ----------------------------- Automations ----------------------------- */

Views.automations = function automationsView() {
  const x = expansionData();
  const routines = x.routines || [];
  const approvals = x.approvals || [];
  const undoRows = x.undo || [];
  const runs = (x.routineRuns || []);
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Automations</p>
        <h1 class="page-title">Work that repeats itself</h1>
        <p class="page-sub">Every step is a real Gravity tool. Scheduled routines wait for your approval unless you turn that off.</p>
      </div>
      <div class="actions-row" style="display:flex;gap:8px;flex-wrap:wrap">
        ${statusPill((x.scheduler || {}).running, (x.scheduler || {}).running ? 'Scheduler running' : 'Scheduler idle')}
        <button class="btn ghost small" data-act="undoLast">Undo last action</button>
      </div>
    </div>

    ${approvals.length ? `<section class="card panel" style="margin-bottom:16px;border-color:var(--amber)">
      <div class="panel-head"><div><h3 class="panel-title">Waiting for you</h3>
      <p class="panel-sub">Scheduled routines never fire unattended when approval is on.</p></div>
      <span class="chip">${approvals.length} pending</span></div>
      <div class="list">${approvals.map((a) => {
        const payload = a.payload || {};
        return `<div class="row-item">
          <div class="row-main">
            <b>${H.esc(payload.name || a.kind || 'Routine')}</b>
            <small>${(payload.steps || []).length} step(s) · requested ${H.ago(a.created_at)}</small>
          </div>
          <div class="row-side"><div class="row-actions">
            <button class="btn primary small" data-act="approveRoutine" data-id="${a.id}">Approve</button>
            <button class="btn ghost small" data-act="rejectRoutine" data-id="${a.id}">Reject</button>
          </div></div>
        </div>`;
      }).join('')}</div>
    </section>` : ''}

    <div class="view-grid wide-left">
      <section class="card list-panel">
        <div class="list-head"><h3>Routines</h3><span>${routines.length}</span></div>
        ${routines.length ? `<div class="list">${routines.map((r) => `
          <div class="row-item" style="align-items:flex-start">
            <div class="row-main">
              <b>${H.esc(r.name)}</b>
              <small>${H.esc(r.schedule_label || r.schedule || 'Manual only')} · next ${r.next_run ? H.date(r.next_run) : 'not scheduled'} · ${r.require_approval ? 'asks approval' : 'runs automatically'}</small>
              <div class="actions-row" style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
                ${(r.steps || []).map((s) => `<span class="tag">${H.esc(s.tool || 'step')}</span>`).join('')}
              </div>
            </div>
            <div class="row-side"><div class="row-actions">
              <button class="btn ghost small" data-act="runRoutine" data-id="${r.id}">Run</button>
              <button class="btn ghost small" data-act="dryRunRoutine" data-id="${r.id}">Check</button>
              <button class="icon-btn" data-act="deleteRoutine" data-id="${r.id}" aria-label="Delete routine">×</button>
            </div></div>
          </div>`).join('')}</div>` : emptyState('No routines yet', 'Describe a repeating workflow in the command bar, or build one here.')}
      </section>

      <div class="sticky-panel">
        <section class="card panel">
          <div class="panel-head"><div><h3 class="panel-title">New routine</h3><p class="panel-sub">Steps are real tool calls in order.</p></div></div>
          <form id="routineForm">
            <label class="field"><span>Name</span><input name="name" required placeholder="Morning briefing"></label>
            <label class="field"><span>Schedule</span><input name="schedule" placeholder="every weekday at 8:30am"></label>
            <label class="field"><span>Steps (JSON)</span><textarea name="steps" rows="7" required spellcheck="false" placeholder='[
  {"tool": "list_data", "args": {"kind": "tasks"}},
  {"tool": "check_reminders", "args": {}}
]'></textarea></label>
            <label class="field"><span>&nbsp;</span><label class="fineprint"><input type="checkbox" name="require_approval" checked> Ask me before a scheduled run</label></label>
            <button class="btn primary wide" type="submit">Create routine</button>
          </form>
        </section>
      </div>
    </div>

    <section class="card list-panel" style="margin-top:16px">
      <div class="list-head"><h3>Recent runs</h3><span>newest first</span></div>
      ${runs.length ? `<div class="list">${runs.map((run) => `
        <div class="row-item">
          <div class="row-main"><b>${H.esc(run.routine_name || `Routine ${run.routine_id || ''}`)}</b>
          <small>${H.esc(run.mode || 'manual')} · ${H.ago(run.created_at)}</small></div>
          <div class="row-side">${H.tag(run.status || 'run', run.status === 'success' ? 'ok' : '')}</div>
        </div>`).join('')}</div>` : emptyState('Nothing has run yet', 'Run a routine and its real step results will appear here.')}
    </section>

    <section class="card list-panel" style="margin-top:16px">
      <div class="list-head"><h3>Undo history</h3><span>${undoRows.length}</span></div>
      ${undoRows.length ? `<div class="list">${undoRows.map((u) => `
        <div class="row-item">
          <div class="row-main"><b>${H.esc(u.tool)}</b>
          <small>${H.ago(u.created_at)} · ${H.esc(u.status)}</small></div>
          <div class="row-side"><div class="row-actions">
            ${u.status === 'available' ? `<button class="btn ghost small" data-act="undoAction" data-id="${u.id}">Undo</button>` : ''}
          </div></div>
        </div>`).join('')}</div>` : emptyState('Nothing to undo', 'Reversible actions appear here after you take them.')}
    </section>
  </div>`;
};

/* ----------------------------- Integrations ----------------------------- */

const INTEGRATION_SECRETS = [
  ['slack_bot_token', 'Slack bot token'],
  ['slack_webhook_url', 'Slack webhook URL'],
  ['discord_webhook_url', 'Discord webhook URL'],
  ['telegram_bot_token', 'Telegram bot token'],
  ['notion_token', 'Notion integration token'],
  ['github_token', 'GitHub token'],
  ['jira_token', 'Jira API token'],
  ['linear_token', 'Linear API key'],
  ['spotify_client_id', 'Spotify client id'],
  ['spotify_client_secret', 'Spotify client secret'],
  ['spotify_refresh_token', 'Spotify refresh token'],
  ['spotify_access_token', 'Spotify access token'],
];

const INTEGRATION_CONFIG = [
  ['slack_default_channel', 'Slack default channel id'],
  ['telegram_default_chat', 'Telegram default chat id'],
  ['notion_parent_page', 'Notion parent page id'],
  ['github_repo', 'GitHub repo owner/name'],
  ['jira_base_url', 'Jira base URL'],
  ['jira_email', 'Jira email'],
  ['jira_project', 'Jira project key'],
  ['linear_team', 'Linear team id'],
  ['spotify_market', 'Spotify market'],
];

Views.integrations = function integrationsView() {
  const x = expansionData();
  const data = x.integrations || { services: [], usage: [] };
  const services = data.services || [];
  const usage = data.usage || [];
  const settings = (G.settings && G.settings.values) || {};
  const secrets = (G.settings && G.settings.secrets) || {};
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Integrations</p>
        <h1 class="page-title">Your other tools, really connected</h1>
        <p class="page-sub">Tokens are encrypted at rest on this Mac. A service without a token reports exactly what is missing instead of faking a result.</p>
      </div>
      <span class="chip">${services.filter((s) => s.configured).length}/${services.length} ready</span>
    </div>

    <div class="view-grid wide-left">
      <section class="card list-panel">
        <div class="list-head"><h3>Services</h3><span>live status</span></div>
        <div class="list">${services.map((service) => `
          <div class="row-item" style="align-items:flex-start">
            <div class="row-main">
              <b>${H.dot(service.configured)} ${H.esc(service.label)}</b>
              <small>${service.local ? 'Local macOS control' : service.bridge ? 'Signed-in browser bridge' : (service.configured ? 'Connected' : `Needs ${H.esc((service.secrets || []).join(', ') || 'setup')}`)}</small>
              <div class="actions-row" style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
                ${(service.actions || []).map((a) => `<span class="tag">${H.esc(a)}</span>`).join('')}
              </div>
            </div>
            <div class="row-side">${H.tag(service.configured ? 'ready' : 'needs setup', service.configured ? 'ok' : '')}</div>
          </div>`).join('')}</div>
      </section>

      <div class="sticky-panel">
        <section class="card panel">
          <div class="panel-head"><div><h3 class="panel-title">Try an integration</h3><p class="panel-sub">Calls the real API and returns its real answer.</p></div></div>
          <form id="integrationTestForm">
            <label class="field"><span>Service</span>
              <select name="service">${services.map((s) => `<option value="${H.attr(s.service)}">${H.esc(s.label)}</option>`).join('')}</select>
            </label>
            <label class="field"><span>Action</span><input name="action" placeholder="post_message" required></label>
            <label class="field"><span>Payload (JSON)</span><textarea name="payload" rows="5" spellcheck="false" placeholder='{"text": "Hello from Gravity"}'></textarea></label>
            <button class="btn primary wide" type="submit">Run integration</button>
          </form>
          <p class="fineprint" id="integrationOut" style="margin-top:10px"></p>
        </section>
      </div>
    </div>

    <section class="card panel" style="margin-top:16px">
      <div class="panel-head"><div><h3 class="panel-title">Credentials</h3><p class="panel-sub">Saved into the encrypted local store. Leave a field blank to keep the current value.</p></div></div>
      <form id="integrationSecretsForm">
        <div class="form-grid">
          ${INTEGRATION_SECRETS.map(([key, label]) => `
            <label class="field"><span>${H.esc(label)}${secrets[key] ? ' · saved' : ''}</span>
            <input name="secret_${key}" type="password" autocomplete="off" placeholder="${secrets[key] ? '•••••••• (saved)' : ''}"></label>`).join('')}
        </div>
        <div class="form-grid" style="margin-top:12px">
          ${INTEGRATION_CONFIG.map(([key, label]) => `
            <label class="field"><span>${H.esc(label)}</span>
            <input name="config_${key}" value="${H.attr(settings[key] || '')}"></label>`).join('')}
        </div>
        <button class="btn primary" type="submit" style="margin-top:12px">Save credentials</button>
      </form>
    </section>

    <section class="card list-panel" style="margin-top:16px">
      <div class="list-head"><h3>Recent integration calls</h3><span>${usage.length}</span></div>
      ${usage.length ? `<div class="list">${usage.map((row) => `
        <div class="row-item">
          <div class="row-main"><b>${H.esc(row.service)} · ${H.esc(row.action)}</b>
          <small>${H.ago(row.created_at)}</small></div>
          <div class="row-side">${H.tag(row.status, row.status === 'success' ? 'ok' : '')}</div>
        </div>`).join('')}</div>` : emptyState('No integration calls yet', 'Every call is recorded with its real result.')}
    </section>
  </div>`;
};

/* ----------------------------- Browser bridge ----------------------------- */

Views.bridge = function bridgeView() {
  const x = expansionData();
  const status = x.bridge || {};
  const mcpStatus = x.mcp || {};
  const updateInfo = x.updates || null;
  const settings = (G.settings && G.settings.values) || {};
  const setup = status.setup || {};
  const token = x.bridgeToken || (setup.token || '');
  const mcpToken = x.mcpToken || '';
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Browser bridge</p>
        <h1 class="page-title">The browser you are already signed into</h1>
        <p class="page-sub">The Gravity extension performs Gmail, Docs, Sheets, Calendar, Drive and WhatsApp actions inside Chrome. No Google OAuth required.</p>
      </div>
      ${statusPill(status.connected, status.connected ? 'Extension connected' : 'Extension not connected')}
    </div>

    <div class="view-grid">
      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">1 · Load the extension</h3><p class="panel-sub">Chrome or a Chromium browser.</p></div></div>
        <ol class="fineprint" style="line-height:1.8;padding-left:18px">
          ${(setup.steps || []).map((step) => `<li>${H.esc(step)}</li>`).join('')}
        </ol>
        <button class="btn ghost small" data-act="rotateBridgeToken">Rotate token</button>
      </section>

      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">2 · Paste the token</h3><p class="panel-sub">Only an authenticated Gravity user can read this.</p></div></div>
        <label class="field"><span>Server URL</span><input value="${H.attr(setup.base_url || 'http://127.0.0.1:8765')}" readonly></label>
        <label class="field"><span>Bridge token</span><div class="secret-row">
          <input value="${H.attr(token)}" readonly>
          <button class="btn ghost small" data-act="copyText" data-copy="${H.attr(token)}">Copy</button>
        </div></label>
        <div class="actions-row" style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
          <button class="btn ghost small" data-act="refreshBridge">Refresh status</button>
          <span class="fineprint">Last seen ${status.last_seen_seconds == null ? 'never' : `${status.last_seen_seconds}s ago`} · ${status.queued || 0} queued</span>
        </div>
      </section>
    </div>

    <section class="card panel" style="margin-top:16px">
      <div class="panel-head"><div><h3 class="panel-title">Local MCP server</h3>
      <p class="panel-sub">The same real tools, exposed to MCP clients on this Mac only. Token-authenticated.</p></div>
      ${statusPill(mcpStatus.configured, mcpStatus.configured ? `${mcpStatus.tools || 0} tools` : 'No token yet')}</div>
      <div class="form-grid">
        <label class="field"><span>Endpoint</span><input value="${H.attr(mcpStatus.url || 'http://127.0.0.1:8765/api/mcp')}" readonly></label>
        <label class="field"><span>Token</span><div class="secret-row">
          <input value="${H.attr(mcpToken || mcpStatus.token_preview || '')}" readonly>
          <button class="btn ghost small" data-act="revealMcpToken">${mcpToken ? 'Hide' : 'Reveal'}</button>
          <button class="btn ghost small" data-act="copyText" data-copy="${H.attr(mcpToken)}" ${mcpToken ? '' : 'disabled'}>Copy</button>
        </div></label>
      </div>
      <div class="actions-row" style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
        <button class="btn ghost small" data-act="rotateMcpToken">Rotate MCP token</button>
        <span class="fineprint">${(mcpStatus.plugins || []).length} plugin(s)${(mcpStatus.plugin_errors ? Object.keys(mcpStatus.plugin_errors).length : 0) ? ` · ${Object.keys(mcpStatus.plugin_errors).length} plugin error(s)` : ''}</span>
      </div>
    </section>

    <section class="card panel" style="margin-top:16px">
      <div class="panel-head"><div><h3 class="panel-title">Updates</h3>
      <p class="panel-sub">Gravity checks a feed you control and links you to the download. It never installs silently.</p></div>
      <button class="btn ghost small" data-act="checkUpdates">Check now</button></div>
      <form id="updateFeedForm">
        <label class="field"><span>Update feed URL</span><div class="secret-row">
          <input name="update_feed_url" value="${H.attr(settings.update_feed_url || '')}" placeholder="https://example.com/gravity/latest.json">
          <button class="btn ghost small" type="submit">Save</button>
        </div></label>
      </form>
      ${updateInfo ? `<div style="margin-top:12px">
        <p><b>${H.esc(updateInfo.message || '')}</b></p>
        <p class="fineprint">Current ${H.esc(updateInfo.current || '')}${updateInfo.latest ? ` · latest ${H.esc(updateInfo.latest)}` : ''} · ${H.esc(updateInfo.status || '')}</p>
        ${updateInfo.download_url ? `<button class="btn primary small" data-act="openUrl" data-url="${H.attr(updateInfo.download_url)}">Download ${H.esc(updateInfo.latest || 'update')}</button>` : ''}
        ${updateInfo.notes ? `<p class="fineprint">${H.esc(updateInfo.notes)}</p>` : ''}
      </div>` : ''}
      <p class="fineprint" style="margin-top:10px">This build is signed locally. Updates require you to download and install them.</p>
    </section>

    <section class="card panel" style="margin-top:16px">
      <div class="panel-head"><div><h3 class="panel-title">Encryption at rest</h3><p class="panel-sub">API keys, tokens and memory content are sealed with AES-256-GCM.</p></div>
      ${statusPill((x.vault || {}).enabled, (x.vault || {}).enabled ? 'Vault active' : 'Vault not configured')}</div>
      <p class="fineprint">Key source: ${H.esc((x.vault || {}).source || 'local key file')} · ${H.esc((x.vault || {}).algorithm || 'AES-256-GCM')}</p>
    </section>
  </div>`;
};

/* ----------------------------- Remote companion ----------------------------- */

Views.companion = function companionView() {
  const x = expansionData();
  const status = x.companion || {};
  const settings = (G.settings && G.settings.values) || {};
  const secrets = (G.settings && G.settings.secrets) || {};
  const links = status.links || [];
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Remote companion</p>
        <h1 class="page-title">Gravity in your pocket</h1>
        <p class="page-sub">Pair a Telegram chat once. Messages from that chat run the same real tools as your Mac; every other chat is refused.</p>
      </div>
      ${statusPill(status.configured, status.configured ? (status.running ? 'Bot polling' : 'Bot configured') : 'No bot token')}
    </div>

    <div class="view-grid">
      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">Bot token</h3><p class="panel-sub">Create a bot with @BotFather, then paste its token.</p></div></div>
        <form id="companionForm">
          <label class="field"><span>Telegram bot token${secrets.companion_telegram_token ? ' · saved' : ''}</span>
            <input name="companion_telegram_token" type="password" autocomplete="off" placeholder="${secrets.companion_telegram_token ? '•••••••• (saved)' : '123456:ABC…'}"></label>
          <label class="field"><span>&nbsp;</span><label class="fineprint"><input type="checkbox" name="companion_enabled" ${String(settings.companion_enabled || 'on') !== 'off' ? 'checked' : ''}> Enable the companion bot</label></label>
          <button class="btn primary wide" type="submit">Save bot</button>
        </form>
        ${status.bot && status.bot.username ? `<p class="fineprint" style="margin-top:10px">Connected as @${H.esc(status.bot.username)}</p>` : ''}
      </section>

      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">Pair a chat</h3><p class="panel-sub">The code is single-use and expires in 30 minutes.</p></div></div>
        <button class="btn primary" data-act="companionPair" ${status.configured ? '' : 'disabled'}>Generate pairing code</button>
        ${x.pairCode ? `<div style="margin-top:14px">
          <p style="font-size:26px;letter-spacing:4px;font-weight:700">${H.esc(x.pairCode)}</p>
          <p class="fineprint">Send <code>/pair ${H.esc(x.pairCode)}</code> to your bot in Telegram.</p>
        </div>` : ''}
        <div class="list" style="margin-top:14px">
          ${links.length ? links.map((link) => `
            <div class="row-item">
              <div class="row-main"><b>${H.esc(link.platform)} · ${H.esc(link.chat_id)}</b>
              <small>Linked ${H.ago(link.created_at)}</small></div>
              <div class="row-side"><button class="btn ghost small" data-act="companionUnlink">Unlink all</button></div>
            </div>`).join('') : '<p class="fineprint">No chat is linked yet.</p>'}
        </div>
      </section>
    </div>

    <section class="card panel" style="margin-top:16px">
      <div class="panel-head"><div><h3 class="panel-title">Send a message to your phone</h3><p class="panel-sub">Delivered through the Telegram Bot API to every linked chat.</p></div></div>
      <form id="companionNotifyForm">
        <label class="field"><span>Message</span><input name="text" required placeholder="Reminder: the demo starts in ten minutes"></label>
        <button class="btn primary" type="submit">Send</button>
      </form>
      <p class="fineprint" style="margin-top:10px">Bot last error: ${H.esc((x.companionScheduler || {}).last_error || 'none')}</p>
    </section>
  </div>`;
};

/* ----------------------------- Phone companion ----------------------------- */

Views.phone = function phoneView() {
  const x = expansionData();
  const phone = x.phone || {};
  const devices = phone.devices || [];
  const awake = phone.keepawake || {};
  const code = phone.pair_code || '';
  const remaining = phone.pair_expires_in || 0;
  const power = awake.power || {};
  const url = phone.url || `${location.origin}/m`;
  const armed = !!awake.lid_closed_ready;
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Phone</p>
        <h1 class="page-title">Your Mac, in your pocket</h1>
        <p class="page-sub">Pair your phone once. It gets its own revocable token — never your password — and every command runs the same real tools as this Mac.</p>
      </div>
      ${statusPill(devices.some((d) => !d.revoked), `${devices.filter((d) => !d.revoked).length} phone${devices.filter((d) => !d.revoked).length === 1 ? '' : 's'} paired`)}
    </div>

    <div class="view-grid">
      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">Pair this phone</h3><p class="panel-sub">Show a one-time code, then open the address below on your Android phone.</p></div></div>
        <button class="btn primary" data-act="phonePairCode">Show pairing code</button>
        ${code ? `<div style="margin:16px 0 4px">
          <p class="fineprint">Type this in the Gravity app on your phone</p>
          <p style="font-size:34px;letter-spacing:8px;font-weight:700;margin:6px 0">${H.esc(code)}</p>
          <p class="fineprint">Expires in ${Math.max(1, Math.round(remaining / 60))} min · single use</p>
        </div>` : ''}
        <div class="inline-form" style="margin-top:14px">
          <label class="field"><span>Open on your phone</span><input readonly value="${H.attr(url)}"></label>
          <button class="btn ghost" data-act="copyText" data-copy="${H.attr(url)}">Copy</button>
        </div>
        <p class="fineprint" style="margin-top:10px">Phone and Mac must be on the same Wi-Fi. The local server listens on your network so the phone can reach it; every API still requires a signed-in account or a paired device token. Use a trusted network, or a private mesh VPN such as Tailscale when you are away.</p>
      </section>

      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">Lid closed</h3><p class="panel-sub">Keep the Mac reachable while the lid is shut. Arming asks for your Mac password once.</p></div></div>
        <div class="truth-card" style="margin-bottom:12px">
          <span class="dot ${armed ? 'live' : ''}"></span>
          <div><b>${armed ? 'Lid-closed mode armed' : 'Mac can sleep with the lid shut'}</b>
          <small>${H.esc(awake.note || 'Checking the real power state…')}</small></div>
        </div>
        <div class="kv"><span>Sleep disabled</span><b>${awake.sleep_disabled ? 'yes' : 'no'}</b></div>
        <div class="kv"><span>Armed for</span><b>${awake.armed_remaining_seconds ? `${Math.round(awake.armed_remaining_seconds / 60)} min` : 'not armed'}</b></div>
        <div class="kv"><span>Battery</span><b>${power.percent ? `${power.percent}% · ${H.esc(power.source)}` : '—'}</b></div>
        <div class="actions-row" style="display:flex;gap:8px;margin-top:12px">
          <button class="btn primary" data-act="phoneArmLid">Arm lid-closed</button>
          <button class="btn ghost" data-act="phoneAwake">Block idle sleep</button>
          <button class="btn ghost" data-act="phoneAllowSleep">Allow sleep</button>
        </div>
        <p class="fineprint" style="margin-top:10px">The privileged helper releases itself when the window ends or the battery drops below ${awake.battery_guard || 20}%. Gravity never reports armed unless <span class="mono">pmset</span> actually says so.</p>
      </section>
    </div>

    <section class="card panel" style="margin-top:16px">
      <div class="panel-head"><div><h3 class="panel-title">Remote control</h3><p class="panel-sub">Pause every paired phone at once — useful if a device is lost.</p></div></div>
      <div class="truth-card" style="margin-bottom:12px">
        <span class="dot ${phone.paused ? '' : 'live'}"></span>
        <div><b>${phone.paused ? 'Paused' : 'Live'}</b>
        <small>${phone.paused ? 'Paired phones are refused until you resume.' : 'Paired phones can run commands right now.'}</small></div>
      </div>
      <button class="btn ${phone.paused ? 'primary' : 'ghost'}" data-act="phonePauseToggle">${phone.paused ? 'Resume remote control' : 'Pause remote control'}</button>
    </section>

    <section class="card panel" style="margin-top:16px">
      <div class="panel-head"><div><h3 class="panel-title">Paired devices</h3><p class="panel-sub">Revoke a phone the moment it is lost. Revocation is immediate.</p></div></div>
      <div class="list">
        ${devices.length ? devices.map((device) => `
          <div class="row-item">
            <div class="row-main"><b>${H.esc(device.name || 'Phone')}</b>
              <small>${H.esc(device.platform || 'android')} · token ${H.esc(device.token_preview || '')} · added ${H.ago(device.created_at)}</small>
              <small>Last seen ${device.last_seen ? H.ago(device.last_seen) : 'never'}</small>
            </div>
            <div class="row-side">
              ${device.revoked
                ? '<span class="tag">revoked</span>'
                : `<button class="btn ghost small danger" data-act="phoneRevoke" data-id="${device.id}">Revoke</button>`}
            </div>
          </div>`).join('') : '<p class="fineprint">No phone is paired yet.</p>'}
      </div>
    </section>

    <section class="card panel" style="margin-top:16px">
      <div class="panel-head"><div><h3 class="panel-title">What the phone can do</h3><p class="panel-sub">Same engine, same honest statuses — nothing is simulated.</p></div></div>
      <div class="kv"><span>Push-to-talk commands</span><b>yes</b></div>
      <div class="kv"><span>Live activity feed</span><b>yes</b></div>
      <div class="kv"><span>Approve or deny actions</span><b>yes</b></div>
      <div class="kv"><span>Screen peek</span><b>yes, with Screen Recording granted</b></div>
      <div class="kv"><span>Lid-closed access</span><b>${armed ? 'armed now' : 'needs arming'}</b></div>
      <p class="fineprint" style="margin-top:10px">Install it as an app: open the address in Chrome, then <b>⋮ → Add to Home screen</b>. Chrome only offers full install over HTTPS or localhost; on plain LAN HTTP it still runs in the browser tab.</p>
    </section>
  </div>`;
};

/* --------------------------- Expansion actions --------------------------- */

async function handleExpansionAction(action, el) {
  const x = expansionData();
  const id = Number(el.dataset.id || 0);
  switch (action) {
    case 'refreshBridge': {
      await refreshTab('bridge');
      toast('Bridge status refreshed');
      return true;
    }
    case 'rotateBridgeToken': {
      if (!window.confirm('Rotate the bridge token? The extension stops until you paste the new one.')) return true;
      const result = await api('/bridge/token/rotate', { method: 'POST' });
      x.bridgeToken = result.token || '';
      await refreshTab('bridge');
      toast('Bridge token rotated', 'ok');
      return true;
    }
    case 'revealMcpToken': {
      if (x.mcpToken) { x.mcpToken = ''; renderView(); return true; }
      const result = await api('/mcp/token');
      x.mcpToken = result.token || '';
      renderView();
      return true;
    }
    case 'rotateMcpToken': {
      if (!window.confirm('Rotate the MCP token? Existing MCP clients stop working.')) return true;
      const result = await api('/mcp/token/rotate', { method: 'POST' });
      x.mcpToken = result.token || '';
      await refreshTab('bridge');
      toast('MCP token rotated', 'ok');
      return true;
    }
    case 'checkUpdates': {
      const result = await api('/updates/check?force=true');
      x.updates = result;
      await refreshTab('bridge');
      toast(result.message || 'Checked for updates');
      return true;
    }
    case 'runRoutine': {
      const result = await api(`/routines/${id}/run`, { method: 'POST', body: {} });
      if (result.status === 'awaiting_approval') toast(result.message || 'Waiting for approval');
      else toast(result.message || 'Routine finished', result.ok ? 'ok' : 'err');
      await refreshTab('automations');
      return true;
    }
    case 'dryRunRoutine': {
      const result = await api(`/routines/${id}/dry-run`);
      toast(result.message || 'Checked routine', result.ok ? 'ok' : 'err');
      return true;
    }
    case 'deleteRoutine': {
      if (!window.confirm('Delete this routine?')) return true;
      await api(`/routines/${id}`, { method: 'DELETE' });
      await refreshTab('automations');
      toast('Routine deleted', 'ok');
      return true;
    }
    case 'approveRoutine':
    case 'rejectRoutine': {
      const approve = action === 'approveRoutine';
      const result = await api(`/approvals/${id}/decide`, { method: 'POST', body: { approve } });
      toast(result.message || (approve ? 'Approved' : 'Rejected'), result.ok ? 'ok' : 'err');
      await refreshTab('automations');
      return true;
    }
    case 'undoAction': {
      const result = await api(`/undo/${id}`, { method: 'POST' });
      toast(result.message || 'Undone', result.ok ? 'ok' : 'err');
      await refreshTab('automations');
      return true;
    }
    case 'undoLast': {
      const result = await api('/undo/last', { method: 'POST' });
      toast(result.message || 'Undone', result.ok ? 'ok' : 'err');
      await refreshTab('automations');
      return true;
    }
    case 'companionPair': {
      const result = await api('/companion/pair', { method: 'POST' });
      if (!result.ok) { toast(result.message || 'Could not pair', 'err'); return true; }
      x.pairCode = result.code || '';
      renderView();
      toast('Pairing code created', 'ok');
      return true;
    }
    case 'companionUnlink': {
      if (!window.confirm('Unlink every Telegram chat?')) return true;
      const result = await api('/companion/link', { method: 'DELETE' });
      toast(result.message || 'Unlinked', 'ok');
      await refreshTab('companion');
      return true;
    }
    case 'phonePairCode': {
      const result = await api('/mobile/pair-code', { method: 'POST' });
      const x0 = expansionData();
      x0.phone = {
        ...(x0.phone || {}),
        ...result,
        pair_code: result.code || '',
        pair_expires_in: result.expires_in || 0,
      };
      renderView();
      toast('Pairing code created — it expires in 5 minutes', 'ok');
      return true;
    }
    case 'phonePauseToggle': {
      const current = !!(expansionData().phone || {}).paused;
      const result = await api('/mobile/pause', { method: 'POST', body: { paused: !current } });
      toast(result.message || (result.paused ? 'Paused' : 'Resumed'), 'ok');
      await refreshTab('phone');
      return true;
    }
    case 'phoneRevoke': {
      if (!window.confirm('Revoke this phone? It loses access immediately.')) return true;
      const result = await api(`/mobile/devices/${id}`, { method: 'DELETE' });
      toast(result.message || 'Revoked', result.ok ? 'ok' : 'err');
      await refreshTab('phone');
      return true;
    }
    case 'phoneArmLid': {
      toast('Approve the macOS prompt to arm lid-closed mode');
      const result = await api('/keepawake', { method: 'POST', body: { minutes: 120 } });
      toast(result.message || 'Checked lid-closed mode', result.ok ? 'ok' : 'err');
      await refreshTab('phone');
      return true;
    }
    case 'phoneAwake': {
      const result = await api('/keepawake/awake', { method: 'POST' });
      toast(result.message || 'Idle sleep blocked', result.ok ? 'ok' : 'err');
      await refreshTab('phone');
      return true;
    }
    case 'phoneAllowSleep': {
      const result = await api('/keepawake', { method: 'DELETE' });
      toast(result.message || 'Sleep allowed', result.ok ? 'ok' : 'err');
      await refreshTab('phone');
      return true;
    }
    case 'openUrl': {
      if (!el.dataset.url) return true;
      openExternalUrl(el.dataset.url);
      return true;
    }
    default:
      return false;
  }
}

async function handleExpansionSubmit(form) {
  const x = expansionData();
  if (form.id === 'routineForm') {
    const stepsText = fieldValue(form, 'steps');
    let steps;
    try { steps = JSON.parse(stepsText); }
    catch (_) { toast('Steps must be valid JSON', 'err'); return true; }
    const body = {
      name: fieldValue(form, 'name'),
      schedule: fieldValue(form, 'schedule'),
      steps,
      require_approval: !!form.elements.require_approval?.checked,
    };
    try {
      const result = await api('/routines', { method: 'POST', body });
      toast(`Created ${result.name}`, 'ok');
      await refreshTab('automations');
    } catch (err) {
      toast(err.message || 'Could not create the routine', 'err');
    }
    return true;
  }
  if (form.id === 'integrationTestForm') {
    const service = fieldValue(form, 'service');
    const action = fieldValue(form, 'action');
    let payload = {};
    const raw = fieldValue(form, 'payload');
    if (raw) {
      try { payload = JSON.parse(raw); }
      catch (_) { toast('Payload must be valid JSON', 'err'); return true; }
    }
    try {
      const result = await api(`/integrations/${encodeURIComponent(service)}/${encodeURIComponent(action)}`, {
        method: 'POST', body: { payload },
      });
      setNote('#integrationOut', result.message || JSON.stringify(result).slice(0, 400), result.ok ? 'ok' : 'err');
      toast(result.ok ? `${service}: ${action} succeeded` : (result.message || 'Integration failed'), result.ok ? 'ok' : 'err');
      await refreshTab('integrations');
    } catch (err) {
      toast(err.message || 'Integration failed', 'err');
    }
    return true;
  }
  if (form.id === 'integrationSecretsForm') {
    const values = {};
    const secrets = {};
    for (const [key] of INTEGRATION_CONFIG) {
      const input = form.elements[`config_${key}`];
      if (input) values[key] = String(input.value || '').trim();
    }
    for (const [key] of INTEGRATION_SECRETS) {
      const input = form.elements[`secret_${key}`];
      if (input && String(input.value || '').trim()) secrets[key] = String(input.value).trim();
    }
    const result = await api('/settings', { method: 'PUT', body: { values, secrets } });
    G.settings = result;
    toast('Integration credentials saved', 'ok');
    await refreshTab('integrations');
    return true;
  }
  if (form.id === 'updateFeedForm') {
    const values = { update_feed_url: fieldValue(form, 'update_feed_url') };
    const result = await api('/settings', { method: 'PUT', body: { values } });
    G.settings = result;
    toast('Update feed saved', 'ok');
    return true;
  }
  if (form.id === 'companionForm') {
    const values = { companion_enabled: form.elements.companion_enabled?.checked ? 'on' : 'off' };
    const secrets = {};
    const token = fieldValue(form, 'companion_telegram_token');
    if (token) secrets.companion_telegram_token = token;
    const result = await api('/settings', { method: 'PUT', body: { values, secrets } });
    G.settings = result;
    toast('Companion settings saved', 'ok');
    await refreshTab('companion');
    return true;
  }
  if (form.id === 'companionNotifyForm') {
    const text = fieldValue(form, 'text');
    try {
      const result = await api('/companion/notify', { method: 'POST', body: { text } });
      toast(result.ok ? 'Message delivered' : (result.message || 'Could not deliver'), result.ok ? 'ok' : 'err');
      form.reset();
    } catch (err) {
      toast(err.message || 'Could not deliver', 'err');
    }
    return true;
  }
  return false;
}

/* ----------------------------- Screen presence ----------------------------- */

Views.screen = function screenView() {
  const x = expansionData();
  const watch = (x.screen || {}).watch || {};
  const session = watch.session || {};
  const result = G.screenResult || {};
  const connected = !!((G.provider || {}).provider && (G.provider || {}).provider !== 'local');
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Screen AI</p>
        <h1 class="page-title">Gravity can see what you see</h1>
        <p class="page-sub">Real screen capture and Apple Vision OCR on every display. Translation and visual reasoning use your connected model and report <code>needs_setup</code> when none is connected.</p>
      </div>
      ${statusPill(watch.running, watch.running ? `${H.esc(session.mode || 'watch')} running` : 'Not watching')}
    </div>

    <div class="view-grid">
      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">Look at this screen</h3>
        <p class="panel-sub">OCR is local. It never invents text that is not visible.</p></div></div>
        <div class="actions-row" style="display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn primary small" data-act="screenInvoice">Invoice total</button>
          <button class="btn ghost small" data-act="screenDescribe">Describe this screen</button>
          <button class="btn ghost small" data-act="screenChanged">What changed?</button>
          <button class="btn ghost small" data-act="screenNote">Save screen to note</button>
          <button class="btn ghost small" data-act="screenExpense">Log invoice expense</button>
        </div>
        <label class="field" style="margin-top:14px"><span>Translate visible text into</span>
          <div class="secret-row"><input id="screenLanguage" value="Hindi" placeholder="Hindi, Spanish, hi…">
          <button class="btn primary small" data-act="screenTranslate">Translate</button></div>
        </label>
        <p class="fineprint">${connected
          ? `${H.esc((G.provider || {}).label || 'Connected model')} is available for translation. Vision needs a connected ChatGPT account.`
          : 'Connect ChatGPT or Gemini in Settings → Accounts & connections to translate; ChatGPT is required for screen vision.'}</p>
        <p class="fineprint">Live vision uses the screen only — no camera. Each answer is grounded in a real screenshot plus the text OCR actually read.</p>
      </section>

      <section class="card panel">
        <div class="panel-head"><div><h3 class="panel-title">Live presence</h3>
        <p class="panel-sub">Gravity re-reads the screen on a timer. Translation and read-aloud act on new text; live vision sends the actual screenshot and OCR to your connected ChatGPT account.</p></div></div>
        <div class="form-grid">
          <label class="field"><span>Mode</span><select id="screenMode">
            <option value="translate" ${(session.mode || 'translate') === 'translate' ? 'selected' : ''}>Translate new text</option>
            <option value="read" ${session.mode === 'read' ? 'selected' : ''}>Read new text aloud</option>
            <option value="changes" ${session.mode === 'changes' ? 'selected' : ''}>Notify on changes</option>
            <option value="vision" ${session.mode === 'vision' ? 'selected' : ''}>Live vision — describe the screen</option>
          </select></label>
          <label class="field"><span>Target language (translate mode)</span><input id="screenLiveLanguage" value="${H.attr(session.language || 'hi')}"></label>
          <label class="field"><span>Seconds between reads</span><input id="screenInterval" type="number" min="1.5" step="0.5" value="${H.attr(session.interval || 5)}"></label>
          <label class="field span-2"><span>Vision question (screen only, no camera)</span><input id="screenVisionPrompt" value="${H.attr(session.prompt || 'What am I looking at right now? Describe the current screen in two short sentences and call out anything that changed. Use only what is visible.')}"></label>
        </div>
        <div class="actions-row" style="display:flex;gap:8px;margin-top:4px">
          <button class="btn primary small" data-act="screenWatchStart">Start watching</button>
          <button class="btn ghost small" data-act="screenWatchStop">Stop</button>
          <button class="btn ghost small" data-act="screenWatchRefresh">Refresh status</button>
        </div>
        ${watch.running ? `<p class="fineprint" style="margin-top:12px">Running since ${H.esc(session.started_at || 'recently')} · ${Number(session.changes) || 0} change(s) · status ${H.esc(session.status || 'starting')}</p>` : ''}
      </section>
    </div>

    <section class="card panel" style="margin-top:16px">
      <div class="panel-head"><div><h3 class="panel-title">Last result</h3>
      <p class="panel-sub">The exact message returned by the tool, including setup and error states.</p></div></div>
      <pre class="screen-output" id="screenOut">${H.esc(result.message || result.text || 'Nothing run yet.')}</pre>
      ${result.translation ? `<h4 class="panel-title" style="margin-top:14px">Translation</h4><pre class="screen-output">${H.esc(result.translation)}</pre>` : ''}
      ${result.ocr_text ? `<details style="margin-top:12px"><summary class="fineprint">Text OCR actually read</summary><pre class="screen-output">${H.esc(result.ocr_text)}</pre></details>` : ''}
    </section>
  </div>`;
};
