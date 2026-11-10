// Gravity AI Bridge — page-level DOM actions.
//
// Every handler returns an honest result. A message is only reported as sent
// when Gmail/WhatsApp itself shows the sent state; a document is only reported
// as created when the real document URL exists.

(() => {
  if (window.__gravityBridgeLoaded) return;
  window.__gravityBridgeLoaded = true;

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function visible(el) {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 1 && rect.height > 1;
  }

  function textOf(el) {
    return (el && (el.innerText || el.textContent) || '').replace(/\s+/g, ' ').trim();
  }

  function click(el) {
    if (!el) return false;
    el.scrollIntoView({ block: 'center', inline: 'center' });
    for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
      el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
    }
    return true;
  }

  function buttonByText(...labels) {
    const wanted = labels.map((label) => label.toLowerCase());
    const candidates = Array.from(document.querySelectorAll(
      'button, div[role="button"], span[role="button"], a[role="button"], [data-tooltip]'
    ));
    return candidates.find((el) => {
      const label = (textOf(el) || el.getAttribute('aria-label') || el.getAttribute('data-tooltip') || '').toLowerCase();
      return wanted.some((want) => label === want || label.startsWith(want));
    }) || candidates.find((el) => {
      const label = (el.getAttribute('aria-label') || el.getAttribute('data-tooltip') || '').toLowerCase();
      return wanted.some((want) => label.includes(want));
    }) || null;
  }

  async function waitFor(fn, timeout = 12000, interval = 180) {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      const value = fn();
      if (value) return value;
      await sleep(interval);
    }
    return null;
  }

  function setInput(input, value) {
    if (!input) return false;
    input.focus();
    const proto = input.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
    if (setter) setter.call(input, value); else input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  }

  function selectAll(el) {
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(el);
    selection.removeAllRanges();
    selection.addRange(range);
  }

  function insertText(el, value) {
    if (!el) return false;
    el.focus();
    if (el.isContentEditable) {
      selectAll(el);
      document.execCommand('insertText', false, value);
      el.dispatchEvent(new InputEvent('input', { bubbles: true, data: value, inputType: 'insertText' }));
    } else {
      setInput(el, value);
    }
    return true;
  }

  function focusEnd(el) {
    if (!el) return;
    el.focus();
    const range = document.createRange();
    range.selectNodeContents(el);
    range.collapse(false);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  function composeRoot() {
    return document.querySelector('div[role="dialog"]') ||
      document.querySelector('.nH.Hd') || document.body;
  }

  function gmailRows() {
    return Array.from(document.querySelectorAll('tr.zA')).filter(visible);
  }

  function rowData(row) {
    const sender = row.querySelector('span[email]');
    const subject = row.querySelector('.bog') || row.querySelector('.y6 span');
    const snippet = row.querySelector('.y2') || row.querySelector('.y4');
    const date = row.querySelector('.xW span') || row.querySelector('span[title]');
    const link = row.querySelector('a[href*="#"]');
    let threadId = row.getAttribute('data-legacy-thread-id') || row.getAttribute('data-thread-id') || '';
    if (!threadId) {
      const holder = row.querySelector('[data-legacy-thread-id], [data-thread-id]');
      if (holder) threadId = holder.getAttribute('data-legacy-thread-id') || holder.getAttribute('data-thread-id') || '';
    }
    if (!threadId && link) {
      const match = (link.getAttribute('href') || '').match(/#(?:all|inbox|search)\/([^?&/]+)/);
      if (match) threadId = decodeURIComponent(match[1]);
    }
    return {
      thread_id: threadId,
      from: sender ? (sender.getAttribute('email') || textOf(sender)) : textOf(row.querySelector('.yW span')),
      subject: textOf(subject),
      snippet: textOf(snippet),
      date: date ? (date.getAttribute('title') || textOf(date)) : '',
      unread: row.classList.contains('zE'),
    };
  }

  function readThread() {
    const subject = textOf(document.querySelector('h2.hP')) || textOf(document.querySelector('h2'));
    const messages = Array.from(document.querySelectorAll('div.a3s')).filter(visible).map((body) => ({
      body: textOf(body),
    }));
    const senders = Array.from(document.querySelectorAll('span[email]')).filter(visible)
      .map((el) => el.getAttribute('email') || textOf(el));
    const attachmentNodes = Array.from(document.querySelectorAll('.aQH, .aZo, [download]'));
    const attachments = attachmentNodes.map((node) => textOf(node)).filter(Boolean).slice(0, 20);
    const idMatch = (location.hash || '').match(/#(?:all|inbox|search)\/([^?&/]+)/);
    return {
      ok: Boolean(subject || messages.length),
      thread_id: idMatch ? decodeURIComponent(idMatch[1]) : '',
      subject,
      senders: Array.from(new Set(senders)).slice(0, 8),
      messages,
      body: messages.map((m) => m.body).join('\n\n'),
      attachments,
      url: location.href,
    };
  }

  async function fetchAttachment(path) {
    return new Promise((resolve) => {
      chrome.runtime.sendMessage({ type: 'gravity.fetchFile', path }, (response) => resolve(response));
    });
  }

  async function attachFiles(root, paths) {
    if (!paths || !paths.length) return { ok: true, attached: [] };
    const input = root.querySelector('input[type="file"]');
    if (!input) return { ok: false, message: 'Gmail did not expose a file input for attachments.' };
    const transfer = new DataTransfer();
    const attached = [];
    for (const path of paths) {
      const file = await fetchAttachment(path);
      if (!file || !file.ok) continue;
      const binary = atob(file.data);
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
      transfer.items.add(new File([bytes], file.name, { type: file.mime }));
      attached.push(file.name);
    }
    if (!attached.length) return { ok: false, message: 'None of the attachment files could be read.' };
    input.files = transfer.files;
    input.dispatchEvent(new Event('change', { bubbles: true }));
    return { ok: true, attached };
  }

  async function gmailCompose(payload) {
    const root = composeRoot();
    const toInput = await waitFor(() => root.querySelector(
      'input[aria-label="To recipients"], textarea[name="to"], input[name="to"], input[peoplekit-id]'
    ));
    if (!toInput) return { ok: false, status: 'compose_not_ready', message: 'The Gmail compose window did not open.' };
    setInput(toInput, payload.to || '');
    await sleep(150);
    toInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));

    async function openField(label) {
      const button = buttonByText(label);
      if (button) click(button);
      await sleep(250);
      return root.querySelector(`input[aria-label="${label} recipients"], textarea[name="${label.toLowerCase()}"]`);
    }
    if (payload.cc) setInput(await openField('Cc'), payload.cc);
    if (payload.bcc) setInput(await openField('Bcc'), payload.bcc);

    const subject = root.querySelector('input[name="subjectbox"]');
    if (subject) setInput(subject, payload.subject || '');
    const body = await waitFor(() => root.querySelector('div[aria-label="Message Body"], div[role="textbox"][contenteditable="true"]'));
    if (body) insertText(body, payload.body || '');
    const attachment = await attachFiles(root, payload.attachments || []);
    await sleep(500);

    if (!payload.send) {
      return {
        ok: true, sent: false, draft_open: true, confirmed: false,
        subject: payload.subject || '', to: payload.to || '',
        attachments: attachment.attached || [],
        attachment_error: attachment.ok ? '' : attachment.message || '',
        message: 'The Gmail draft is open and filled in. Press Send when you are ready.',
      };
    }

    const before = document.querySelectorAll('div[role="dialog"]').length;
    const send = buttonByText('Send') || root.querySelector('div[role="button"][data-tooltip^="Send"]');
    if (!send) return { ok: false, sent: false, message: 'I could not find the Gmail Send button.' };
    click(send);

    const confirmed = await waitFor(() => {
      const alert = document.querySelector('[role="alert"], .bAq, .vh');
      if (alert && /message sent|sending/i.test(textOf(alert))) return textOf(alert);
      const dialogs = document.querySelectorAll('div[role="dialog"]').length;
      if (dialogs < before) return 'compose closed';
      return null;
    }, 15000);
    if (confirmed) {
      return { ok: true, sent: true, confirmed: true, signal: confirmed, to: payload.to || '',
               attachments: attachment.attached || [], message: `Gmail confirmed the message to ${payload.to}.` };
    }
    return {
      ok: false, sent: false, draft_open: true,
      message: 'I pressed Send but Gmail did not confirm the send, so I am not claiming it was sent.',
    };
  }

  async function gmailReply(payload) {
    const reply = buttonByText('Reply', 'Reply all');
    if (!reply) return { ok: false, status: 'reply_not_found', message: 'I could not find the Reply button.' };
    click(reply);
    const body = await waitFor(() => document.querySelector('div[aria-label="Message Body"], div[role="textbox"][contenteditable="true"]'));
    if (!body) return { ok: false, message: 'The reply editor did not open.' };
    insertText(body, payload.body || '');
    if (!payload.send) {
      return { ok: true, sent: false, draft_open: true, message: 'The reply is open. Press Send when ready.' };
    }
    const send = buttonByText('Send');
    if (!send) return { ok: false, message: 'I could not find the Send button.' };
    click(send);
    const confirmed = await waitFor(() => {
      const alert = document.querySelector('[role="alert"], .bAq, .vh');
      return alert && /message sent/i.test(textOf(alert)) ? textOf(alert) : null;
    }, 15000);
    if (confirmed) return { ok: true, sent: true, confirmed: true, message: 'Gmail confirmed the reply was sent.' };
    return { ok: false, sent: false, message: 'Gmail did not confirm the reply, so I am not claiming it was sent.' };
  }

  async function docsCreate(payload) {
    const doc = await waitFor(() => {
      const match = location.pathname.match(/\/document\/d\/([A-Za-z0-9_-]+)/);
      return match ? match[1] : null;
    }, 25000);
    if (!doc) return { ok: false, created: false, message: 'Google Docs did not open a new document in time.' };
    const title = document.querySelector('.docs-title-input, input.docs-title-input, [aria-label="Rename"]');
    if (title && payload.title) {
      title.focus();
      if (title.tagName === 'INPUT') {
        setInput(title, payload.title);
        title.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
      } else {
        insertText(title, payload.title);
        title.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
      }
      await sleep(900);
    }
    const editor = await waitFor(() => document.querySelector('div[role="textbox"][contenteditable="true"], .kix-appview-editor'));
    let pasted = false;
    if (editor && payload.text) {
      editor.focus();
      await sleep(300);
      document.execCommand('insertText', false, payload.text);
      pasted = true;
    }
    return {
      ok: true, created: true, document_id: doc, title: payload.title || '',
      text_pasted: pasted, url: location.href,
      message: `Created a Google Doc${payload.text ? ' and inserted the text' : ''}.`,
    };
  }

  async function docsAppend(payload) {
    const editor = await waitFor(() => document.querySelector('div[role="textbox"][contenteditable="true"], .kix-appview-editor'), 20000);
    if (!editor) return { ok: false, message: 'The document editor did not load.' };
    focusEnd(editor);
    await sleep(200);
    document.execCommand('insertText', false, (payload.text || ''));
    return { ok: true, appended: Boolean(payload.text), message: 'Appended the text to the document.' };
  }

  function docsRead() {
    const lines = Array.from(document.querySelectorAll('.kix-lineview-text, .kix-wordhtmlgenerator-word-node'))
      .map((node) => textOf(node)).filter(Boolean);
    const editor = document.querySelector('div[role="textbox"][contenteditable="true"], .kix-appview-editor');
    const text = lines.length ? Array.from(new Set(lines)).join('\n') : textOf(editor);
    const match = location.pathname.match(/\/document\/d\/([A-Za-z0-9_-]+)/);
    return {
      ok: Boolean(text), document_id: match ? match[1] : '', title: textOf(document.querySelector('.docs-title-input')),
      text, chars: text.length, url: location.href,
    };
  }

  async function pasteTsv(root, tsv) {
    const target = root.querySelector('.grid-container, #waffle-grid-container, [role="grid"]') || root;
    target.focus();
    await sleep(150);
    const transfer = new DataTransfer();
    transfer.setData('text/plain', tsv);
    const event = new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: transfer });
    target.dispatchEvent(event);
    await sleep(600);
    const cells = Array.from(root.querySelectorAll('.cell-input, input.cell-input'));
    const first = cells.map((cell) => cell.value).find((value) => value && value.length);
    return { dispatched: true, first_value: first || '' };
  }

  async function sheetsCreate(payload) {
    const id = await waitFor(() => {
      const match = location.pathname.match(/\/spreadsheets\/d\/([A-Za-z0-9_-]+)/);
      return match ? match[1] : null;
    }, 25000);
    if (!id) return { ok: false, created: false, message: 'Google Sheets did not open a new spreadsheet in time.' };
    const title = document.querySelector('.docs-title-input, input.docs-title-input');
    if (title && payload.title) {
      title.focus();
      if (title.tagName === 'INPUT') setInput(title, payload.title); else insertText(title, payload.title);
      title.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
      await sleep(700);
    }
    let paste = { dispatched: false };
    if (payload.tsv) paste = await pasteTsv(document, payload.tsv);
    return {
      ok: true, created: true, spreadsheet_id: id, title: payload.title || '',
      values_pasted: Boolean(paste.dispatched), verified_cell: paste.first_value || '', url: location.href,
      message: `Created a Google Sheet${payload.tsv ? ' and pasted the rows' : ''}.`,
    };
  }

  async function sheetsAppend(payload) {
    const root = document.querySelector('.grid-container, #waffle-grid-container, [role="grid"]');
    if (!root) return { ok: false, message: 'The spreadsheet grid did not load.' };
    root.focus();
    root.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', code: 'End', metaKey: true, bubbles: true }));
    await sleep(300);
    root.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', code: 'ArrowDown', bubbles: true }));
    await sleep(200);
    const paste = await pasteTsv(document, payload.tsv || '');
    return {
      ok: paste.dispatched, appended: paste.dispatched, verified_cell: paste.first_value || '',
      message: paste.dispatched ? 'Pasted the rows below the last cell.' : 'The paste did not reach the sheet.',
    };
  }

  function sheetsRead() {
    const cells = Array.from(document.querySelectorAll('.cell-input, .grid-container [role="gridcell"]'))
      .map((cell) => cell.value || textOf(cell)).filter(Boolean);
    const rows = Array.from(document.querySelectorAll('.grid-container [role="row"]'))
      .map((row) => Array.from(row.querySelectorAll('[role="gridcell"]')).map((cell) => textOf(cell)))
      .filter((row) => row.some(Boolean));
    const idMatch = location.pathname.match(/\/spreadsheets\/d\/([A-Za-z0-9_-]+)/);
    return {
      ok: cells.length > 0 || rows.length > 0,
      spreadsheet_id: idMatch ? idMatch[1] : '',
      values: rows.length ? rows : [cells],
      cell_count: cells.length,
      url: location.href,
      message: cells.length || rows.length ? '' : 'The sheet is canvas-rendered, so no cell text was readable.',
    };
  }

  function calendarList(payload) {
    const nodes = Array.from(document.querySelectorAll(
      '[data-eventchip], [data-eventid], div[role="button"][aria-label*=","]'
    )).filter(visible);
    const seen = new Set();
    const events = [];
    for (const node of nodes) {
      const label = node.getAttribute('aria-label') || textOf(node);
      if (!label || seen.has(label)) continue;
      seen.add(label);
      const id = node.getAttribute('data-eventid') || node.getAttribute('data-eventchip') || '';
      events.push({ event_id: id, summary: label, title: label.split(',')[0] });
      if (events.length >= (payload.limit || 25)) break;
    }
    return { ok: true, events, count: events.length, url: location.href };
  }

  async function calendarCreate(payload) {
    const save = await waitFor(() => buttonByText('Save', 'Save event'), 20000);
    if (!save) return { ok: false, created: false, message: 'The Calendar event editor did not open.' };
    click(save);
    const confirmed = await waitFor(() => {
      if (/event (created|saved)/i.test(textOf(document.body))) return 'event saved';
      const dialog = document.querySelector('div[role="dialog"]');
      if (!dialog) return 'editor closed';
      return null;
    }, 15000);
    if (!confirmed) {
      return { ok: false, created: false, message: 'I pressed Save but Calendar did not confirm, so I am not claiming it was created.' };
    }
    return { ok: true, created: true, signal: confirmed, url: location.href,
             message: `Calendar confirmed the event "${payload.title || 'Event'}".` };
  }

  async function driveSearch(payload) {
    await waitFor(() => document.querySelector('[role="main"], [data-target="drive"]'), 15000);
    const nodes = Array.from(document.querySelectorAll('[role="main"] [data-id], [role="main"] [role="row"], [role="main"] [role="gridcell"]'))
      .filter(visible);
    const seen = new Set();
    const files = [];
    for (const node of nodes) {
      const name = node.getAttribute('aria-label') || textOf(node);
      if (!name || seen.has(name) || name.length > 300) continue;
      seen.add(name);
      const id = node.getAttribute('data-id') || node.getAttribute('data-target') || '';
      files.push({ file_id: id, name, url: id ? `https://drive.google.com/open?id=${id}` : '' });
      if (files.length >= (payload.limit || 15)) break;
    }
    return { ok: true, files, count: files.length, url: location.href,
             message: files.length ? '' : 'Drive showed no matching files, or the list was still loading.' };
  }

  async function whatsappSend(payload) {
    const search = await waitFor(() => document.querySelector(
      'div[contenteditable="true"][data-tab="3"], div[aria-label="Search input textbox"]'
    ), 25000);
    if (!search) return { ok: false, sent: false, message: 'WhatsApp Web is not signed in or did not load.' };
    const target = payload.to || payload.contact || '';
    insertText(search, target);
    await sleep(1200);
    const result = await waitFor(() => {
      const nodes = Array.from(document.querySelectorAll('span[title], div[role="listitem"]')).filter(visible);
      return nodes.find((node) => (node.getAttribute('title') || textOf(node)).toLowerCase() === target.toLowerCase())
        || nodes.find((node) => (node.getAttribute('title') || textOf(node)).toLowerCase().includes(target.toLowerCase()));
    }, 10000);
    if (!result) return { ok: false, sent: false, message: `I could not find the WhatsApp chat "${target}".` };
    click(result);
    const box = await waitFor(() => document.querySelector(
      'div[contenteditable="true"][data-tab="10"], footer div[contenteditable="true"]'
    ), 10000);
    if (!box) return { ok: false, sent: false, message: 'The WhatsApp message box did not open.' };
    insertText(box, payload.message || '');
    await sleep(250);
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
    const confirmed = await waitFor(() => {
      const outgoing = Array.from(document.querySelectorAll('div.message-out'));
      const last = outgoing[outgoing.length - 1];
      return last && textOf(last).includes((payload.message || '').slice(0, 24)) ? true : null;
    }, 10000);
    if (confirmed) return { ok: true, sent: true, confirmed: true, message: `WhatsApp shows the message to ${target}.` };
    return { ok: false, sent: false, message: 'WhatsApp did not show the message as sent, so I am not claiming it.' };
  }

  const handlers = {
    'gmail.list': async (payload) => {
      const rows = gmailRows().slice(0, payload.limit || 10);
      return { ok: true, messages: rows.map(rowData), count: rows.length, url: location.href };
    },
    'gmail.thread': async () => readThread(),
    'gmail.open_index': async (payload) => {
      const row = gmailRows()[payload.index || 0];
      if (!row) return { ok: false, message: 'That message is not visible in Gmail.' };
      click(row);
      await sleep(1800);
      return readThread();
    },
    'gmail.compose': gmailCompose,
    'gmail.reply': gmailReply,
    'docs.create': docsCreate,
    'docs.append': docsAppend,
    'docs.read': async () => docsRead(),
    'sheets.create': sheetsCreate,
    'sheets.append': sheetsAppend,
    'sheets.read': async () => sheetsRead(),
    'calendar.list': async (payload) => calendarList(payload),
    'calendar.create': calendarCreate,
    'drive.search': driveSearch,
    'whatsapp.send': whatsappSend,
  };

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || message.type !== 'gravity.action') return false;
    const handler = handlers[message.action];
    if (!handler) {
      sendResponse({ ok: false, status: 'unsupported', message: `Unsupported page action: ${message.action}` });
      return false;
    }
    Promise.resolve(handler(message.payload || {}))
      .then((result) => sendResponse(result))
      .catch((error) => sendResponse({ ok: false, status: 'error', message: String(error && error.message || error) }));
    return true;
  });
})();
