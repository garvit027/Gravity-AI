/**
 * Gravity AI — records views: expenses, tasks, grievances, mail, knowledge, activity.
 */

Views.expenses = function expensesView() {
  const items = G.data.expenses || [];
  const total = items.reduce((sum, r) => sum + Number(r.amount || 0), 0);
  const byCategory = {};
  items.forEach((r) => { byCategory[r.category || 'General'] = (byCategory[r.category || 'General'] || 0) + Number(r.amount || 0); });
  const rows = Object.entries(byCategory).sort((a, b) => b[1] - a[1]);
  const max = rows.length ? rows[0][1] : 1;
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Expenses</p>
        <h1 class="page-title">Every rupee, accounted for</h1>
        <p class="page-sub">Log by voice or here. Totals and categories update from your own records only.</p>
      </div>
      <div class="actions-row" style="display:flex;gap:8px">
        <a class="btn ghost" href="/api/export/expenses.csv">Export CSV</a>
        <a class="btn ghost" href="/api/export/all.json">Export all</a>
      </div>
    </div>

    <div class="view-grid wide-left">
      <section class="card list-panel">
        <div class="list-head"><h3>${items.length} expense${items.length === 1 ? '' : 's'}</h3><span>${H.money(total)} total</span></div>
        ${items.length ? `<div class="list">${items.map((r) => `
          <div class="row-item">
            <div class="row-main">
              <b>${H.esc(r.title)}</b>
              <small>${H.date(r.spent_at, false)} · ${H.esc(r.category)} · ${H.esc(r.payment_method)}${r.notes ? ` · ${H.esc(r.notes)}` : ''}</small>
            </div>
            <div class="row-side">
              <span class="row-amount">${H.money(r.amount, r.currency)}</span>
              <div class="row-actions"><button class="icon-btn" data-act="deleteExpense" data-id="${r.id}" aria-label="Delete expense">×</button></div>
            </div>
          </div>`).join('')}</div>` : emptyState('No expenses yet', 'Say “Spent 250 rupees on lunch” or add one on the right.')}
      </section>

      <div class="sticky-panel">
        <section class="card panel">
          <div class="panel-head"><div><h3 class="panel-title">Log an expense</h3><p class="panel-sub">Writes a real, user-scoped record.</p></div></div>
          <form id="expenseForm">
            <label class="field"><span>What was it?</span><input name="title" required placeholder="Lunch"></label>
            <div class="form-grid">
              <label class="field"><span>Amount</span><input name="amount" type="number" min="0.01" step="0.01" required placeholder="250"></label>
              <label class="field"><span>Currency</span><select name="currency"><option>INR</option><option>USD</option><option>EUR</option><option>GBP</option><option>AED</option></select></label>
              <label class="field"><span>Category</span><input name="category" placeholder="Food"></label>
              <label class="field"><span>Paid with</span><select name="payment_method"><option>Card</option><option>Cash</option><option>UPI</option><option>Net banking</option><option>Other</option></select></label>
            </div>
            <label class="field"><span>Notes</span><input name="notes" placeholder="Optional"></label>
            <button class="btn primary wide" type="submit">Save expense</button>
          </form>
        </section>

        <section class="card panel" style="margin-top:14px">
          <div class="panel-head"><div><h3 class="panel-title">By category</h3></div></div>
          ${rows.length ? `<div class="amount-breakdown">${rows.map(([cat, amount]) => `
            <div class="breakdown-row">
              <span style="width:88px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${H.esc(cat)}</span>
              <span class="bar" style="width:${Math.max(4, Math.round((amount / max) * 90))}px"></span>
              <b>${H.money(amount)}</b>
            </div>`).join('')}</div>` : `<p class="muted" style="font-size:11.5px">Categories appear after your first expense.</p>`}
        </section>
      </div>
    </div>
  </div>`;
};

Views.tasks = function tasksView() {
  const items = G.data.tasks || [];
  const pending = items.filter((t) => t.status !== 'completed');
  const done = items.filter((t) => t.status === 'completed');
  const row = (t) => `
    <div class="row-item ${t.status === 'completed' ? 'done' : ''}">
      <button class="check ${t.status === 'completed' ? 'done' : ''}" data-act="toggleTask" data-id="${t.id}" aria-label="Toggle task">
        ${t.status === 'completed' ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="m5 12 5 5L20 6"/></svg>' : ''}
      </button>
      <div class="row-main">
        <b>${H.esc(t.title)}</b>
        <small>${t.due_at ? `Due ${H.date(t.due_at)}` : 'No due date'} · ${H.esc(t.priority || 'medium')} priority${t.notes ? ` · ${H.esc(t.notes)}` : ''}</small>
      </div>
      <div class="row-side">
        ${H.tag(t.status === 'completed' ? 'done' : (t.category || 'General'), t.status === 'completed' ? 'green' : '')}
        <div class="row-actions"><button class="icon-btn" data-act="deleteTask" data-id="${t.id}" aria-label="Delete task">×</button></div>
      </div>
    </div>`;
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Tasks &amp; reminders</p>
        <h1 class="page-title">Nothing slips</h1>
        <p class="page-sub">Reminders are stored with real due dates and can be created entirely by voice.</p>
      </div>
      <span class="chip">${pending.length} open · ${done.length} done</span>
    </div>
    <div class="view-grid wide-left">
      <section class="card list-panel">
        <div class="list-head"><h3>Pending</h3><span>${pending.length}</span></div>
        ${pending.length ? `<div class="list">${pending.map(row).join('')}</div>` : emptyState('You are clear', 'Ask Gravity to “remind me to submit the form on Friday”.')}
        ${done.length ? `<div class="list-head" style="border-top:1px solid var(--line)"><h3>Completed</h3><span>${done.length}</span></div><div class="list">${done.map(row).join('')}</div>` : ''}
      </section>
      <div class="sticky-panel">
        <section class="card panel">
          <div class="panel-head"><div><h3 class="panel-title">New reminder</h3><p class="panel-sub">Due dates use your Mac's local timezone.</p></div></div>
          <form id="taskForm">
            <label class="field"><span>Task</span><input name="title" required placeholder="Submit the form"></label>
            <label class="field"><span>Due</span><input name="due_at" type="datetime-local"></label>
            <div class="form-grid">
              <label class="field"><span>Priority</span><select name="priority"><option value="low">Low</option><option value="medium" selected>Medium</option><option value="high">High</option></select></label>
              <label class="field"><span>Category</span><input name="category" placeholder="General"></label>
            </div>
            <label class="field"><span>Notes</span><input name="notes" placeholder="Optional"></label>
            <button class="btn primary wide" type="submit">Create reminder</button>
          </form>
        </section>
        <section class="card panel" style="margin-top:14px">
          <div class="panel-head"><div><h3 class="panel-title">Calendar events</h3><p class="panel-sub">Real .ics files you can open in Calendar.</p></div></div>
          <form id="eventForm">
            <label class="field"><span>Event</span><input name="title" required placeholder="Project review"></label>
            <label class="field"><span>Starts</span><input name="starts_at" type="datetime-local" required></label>
            <label class="field"><span>Location</span><input name="location" placeholder="Optional"></label>
            <button class="btn ghost wide" type="submit">Create event</button>
          </form>
          <div class="list" style="margin-top:12px">
            ${(G.data.events || []).length ? (G.data.events || []).map((e) => `
              <div class="row-item" style="padding-left:0;padding-right:0">
                <div class="row-main"><b>${H.esc(e.title)}</b><small>${H.date(e.starts_at)}${e.location ? ` · ${H.esc(e.location)}` : ''}</small></div>
                <div class="row-side"><button class="btn ghost small" data-act="openEvent" data-id="${e.id}">Open</button></div>
              </div>`).join('') : '<p class="muted" style="font-size:11.5px">No events yet.</p>'}
          </div>
        </section>
      </div>
    </div>
  </div>`;
};

Views.tickets = function ticketsView() {
  const items = G.data.tickets || [];
  const open = items.filter((t) => t.status !== 'resolved');
  const row = (t) => `
    <div class="row-item">
      <div class="row-main">
        <b>${H.esc(t.title)}</b>
        <small>${H.esc(t.ticket_number)} · ${H.esc(t.department)} · ${H.ago(t.created_at)}</small>
        ${t.description ? `<small style="margin-top:4px;color:var(--muted-2)">${H.esc(t.description)}</small>` : ''}
      </div>
      <div class="row-side">
        ${H.tag(t.priority, t.priority === 'high' ? 'red' : t.priority === 'low' ? 'blue' : 'amber')}
        ${H.tag(t.status.replace('_', ' '), t.status === 'resolved' ? 'green' : '')}
        <div class="row-actions">
          ${t.status !== 'resolved'
            ? `<button class="btn ghost small" data-act="resolveTicket" data-id="${t.id}">Resolve</button>`
            : `<button class="btn ghost small" data-act="reopenTicket" data-id="${t.id}">Reopen</button>`}
          <button class="icon-btn" data-act="deleteTicket" data-id="${t.id}" aria-label="Delete grievance">×</button>
        </div>
      </div>
    </div>`;
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Grievances</p>
        <h1 class="page-title">Complaints that keep a number</h1>
        <p class="page-sub">Every grievance gets a real tracking ID, department and status history.</p>
      </div>
      <span class="chip">${open.length} open</span>
    </div>
    <div class="view-grid wide-left">
      <section class="card list-panel">
        <div class="list-head"><h3>All grievances</h3><span>${items.length}</span></div>
        ${items.length ? `<div class="list">${items.map(row).join('')}</div>` : emptyState('No grievances filed', 'Say “File a grievance about the broken wifi in the hostel”.')}
      </section>
      <div class="sticky-panel">
        <section class="card panel">
          <div class="panel-head"><div><h3 class="panel-title">File a grievance</h3><p class="panel-sub">Creates a numbered ticket.</p></div></div>
          <form id="ticketForm">
            <label class="field"><span>Subject</span><input name="title" required placeholder="Broken wifi in the hostel"></label>
            <label class="field"><span>Details</span><textarea name="description" rows="4" placeholder="What happened, when, and where"></textarea></label>
            <div class="form-grid">
              <label class="field"><span>Department</span><select name="department"><option>General Support</option><option>Hostel Administration</option><option>IT &amp; Network</option><option>Facilities</option><option>Academics</option><option>Finance</option></select></label>
              <label class="field"><span>Priority</span><select name="priority"><option value="low">Low</option><option value="medium" selected>Medium</option><option value="high">High</option></select></label>
            </div>
            <button class="btn primary wide" type="submit">File grievance</button>
          </form>
        </section>
      </div>
    </div>
  </div>`;
};

Views.mail = function mailView() {
  const items = G.data.emails || [];
  const statusTone = { sent: 'green', draft: 'amber', failed: 'red' };
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Mail</p>
        <h1 class="page-title">Drafts stay drafts</h1>
        <p class="page-sub">Gravity only says “sent” when your own SMTP server accepts the message. Otherwise it is saved honestly as a draft.</p>
      </div>
      <span class="chip">${items.length} message${items.length === 1 ? '' : 's'}</span>
    </div>
    <div class="view-grid wide-left">
      <section class="card list-panel">
        <div class="list-head"><h3>Messages</h3><span>most recent first</span></div>
        ${items.length ? `<div class="list">${items.map((m) => `
          <div class="row-item" style="align-items:flex-start">
            <div class="row-main">
              <b>${H.esc(m.subject)}</b>
              <small>To ${H.esc(m.to_addr)} · ${H.ago(m.created_at)}</small>
              <small style="margin-top:4px;color:var(--muted-2);white-space:pre-wrap">${H.esc(String(m.body || '').slice(0, 180))}${String(m.body || '').length > 180 ? '…' : ''}</small>
              ${m.error ? `<small style="color:var(--red);margin-top:4px">${H.esc(m.error)}</small>` : ''}
            </div>
            <div class="row-side">
              ${H.tag(m.status, statusTone[m.status] || '')}
              <div class="row-actions">
                <button class="btn ghost small" data-act="resendEmail" data-id="${m.id}">${m.status === 'sent' ? 'Send again' : 'Send'}</button>
                <button class="icon-btn" data-act="deleteEmail" data-id="${m.id}" aria-label="Delete message">×</button>
              </div>
            </div>
          </div>`).join('')}</div>` : emptyState('No mail yet', 'Ask Gravity to “draft an email to my professor about the deadline”.')}
      </section>
      <div class="sticky-panel">
        <section class="card panel">
          <div class="panel-head"><div><h3 class="panel-title">Compose</h3><p class="panel-sub">Real SMTP. Add credentials in Settings.</p></div></div>
          <form id="mailForm">
            <label class="field"><span>To</span><input name="to" type="email" required placeholder="name@example.com"></label>
            <label class="field"><span>Subject</span><input name="subject" required placeholder="About the deadline"></label>
            <label class="field"><span>Message</span><textarea name="body" rows="7" required placeholder="Write the message…"></textarea></label>
            <div class="actions-row" style="display:flex;gap:8px">
              <button class="btn ghost" type="submit" name="mode" value="draft">Save draft</button>
              <button class="btn primary" type="submit" name="mode" value="send">Send now</button>
            </div>
          </form>
        </section>
      </div>
    </div>
  </div>`;
};

Views.notes = function notesView() {
  const items = G.data.notes || [];
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Knowledge</p>
        <h1 class="page-title">Your second brain</h1>
        <p class="page-sub">Notes are written as Markdown files on this Mac and indexed per account. Ask Gravity to search them any time.</p>
      </div>
      <a class="btn ghost" href="/api/export/all.json">Export knowledge</a>
    </div>
    <div class="view-grid wide-left">
      <section class="card list-panel">
        <div class="list-head"><h3>Notes</h3><span>${items.length}</span></div>
        ${items.length ? `<div class="list">${items.map((n) => `
          <div class="row-item" style="align-items:flex-start">
            <div class="row-main">
              <b>${H.esc(n.title)}</b>
              <small>${H.ago(n.updated_at)}${n.tags ? ` · ${H.esc(n.tags)}` : ''}</small>
              <small style="margin-top:5px;color:var(--muted-2);white-space:pre-wrap;line-height:1.55">${H.esc(String(n.content || '').slice(0, 260))}${String(n.content || '').length > 260 ? '…' : ''}</small>
            </div>
            <div class="row-side"><div class="row-actions"><button class="icon-btn" data-act="deleteNote" data-id="${n.id}" aria-label="Delete note">×</button></div></div>
          </div>`).join('')}</div>` : emptyState('Knowledge base empty', 'Ask Gravity to “save a note about the hackathon judging criteria”.')}
      </section>
      <div class="sticky-panel">
        <section class="card panel">
          <div class="panel-head"><div><h3 class="panel-title">New note</h3><p class="panel-sub">Saved as Markdown and indexed.</p></div></div>
          <form id="noteForm">
            <label class="field"><span>Title</span><input name="title" required placeholder="Hackathon notes"></label>
            <label class="field"><span>Content</span><textarea name="content" rows="9" required placeholder="What should Gravity remember?"></textarea></label>
            <label class="field"><span>Tags</span><input name="tags" placeholder="hackathon, ideas"></label>
            <button class="btn primary wide" type="submit">Save note</button>
          </form>
        </section>
      </div>
    </div>
  </div>`;
};

Views.activity = function activityView() {
  const items = G.data.activity || [];
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Activity</p>
        <h1 class="page-title">Nothing hidden</h1>
        <p class="page-sub">Every tool call, voice command and UI action is written to an audit log scoped to your account.</p>
      </div>
      <span class="chip">${items.length} recent events</span>
    </div>
    <section class="card list-panel">
      <div class="list-head"><h3>Audit trail</h3><span>newest first · 100 max</span></div>
      ${items.length ? `<div class="list">${items.map((a) => {
        const ok = a.status === 'success';
        return `<div class="audit-item">
          <div class="audit-icon ${ok ? 'ok' : 'err'}">${ok ? '✓' : '!'}</div>
          <div class="audit-main">
            <b>${H.esc(TOOL_LABELS[a.tool] || a.intent || a.tool || 'Action')}</b>
            <small>${a.transcript ? `“${H.esc(a.transcript)}” · ` : ''}${H.esc(a.source || 'ui')}${a.model ? ` · ${H.esc(a.model)}` : ''}</small>
          </div>
          <span class="audit-time">${H.ago(a.created_at)}</span>
        </div>`;
      }).join('')}</div>` : emptyState('No activity yet', 'Your first voice command will appear here.')}
    </section>
  </div>`;
};

Views.memory = function memoryView() {
  const items = G.data.memories || [];
  return `
  <div>
    <div class="page-head">
      <div>
        <p class="eyebrow">Memory</p>
        <h1 class="page-title">What Gravity remembers</h1>
        <p class="page-sub">Durable facts and preferences, stored only for your account. They are injected into every conversation, and you can delete any of them.</p>
      </div>
      <button class="btn ghost" data-act="clearMemories" ${items.length ? '' : 'disabled'}>Forget everything</button>
    </div>
    <div class="view-grid wide-left">
      <section class="card list-panel">
        <div class="list-head"><h3>Memories</h3><span>${items.length}</span></div>
        ${items.length ? `<div class="list">${items.map((m) => `
          <div class="row-item" style="align-items:flex-start">
            <div class="row-main">
              <b>${H.esc(m.content)}</b>
              <small>Saved ${H.ago(m.created_at)}${m.tags ? ` · ${H.esc(m.tags)}` : ''}</small>
            </div>
            <div class="row-side"><div class="row-actions"><button class="icon-btn" data-act="deleteMemory" data-id="${m.id}" aria-label="Forget memory">×</button></div></div>
          </div>`).join('')}</div>` : emptyState('Nothing remembered yet', 'Say “remember that I prefer morning meetings” or add a fact here.')}
      </section>
      <div class="sticky-panel">
        <section class="card panel">
          <div class="panel-head"><div><h3 class="panel-title">Add a memory</h3><p class="panel-sub">Plain sentence. Gravity reads these before every reply.</p></div></div>
          <form id="memoryForm">
            <label class="field"><span>Fact or preference</span><textarea name="content" rows="5" required placeholder="I prefer meetings before noon"></textarea></label>
            <label class="field"><span>Tags</span><input name="tags" placeholder="work, preferences"></label>
            <button class="btn primary wide" type="submit">Remember this</button>
          </form>
        </section>
      </div>
    </div>
  </div>`;
};

function emptyState(title, text) {
  return `<div class="empty"><div class="empty-orb"></div><b>${H.esc(title)}</b><p>${H.esc(text)}</p></div>`;
}
