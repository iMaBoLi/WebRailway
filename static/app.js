const $ = id => document.getElementById(id);
let chat = Number(localStorage.chat) || null;
let quote = '', drawn = '', timer, noteTimer, state = null, wasBusy = new Set();
let accountKey = '';
let me = null; // the signed-in user
let shown = {chat: null, count: 0}, launched = false; // for the message animations

function note(text) {
  $('note').textContent = text;
  $('note').hidden = false;
  clearTimeout(noteTimer);
  noteTimer = setTimeout(() => $('note').hidden = true, 6000);
}
function show(signedIn) { $('app').hidden = !signedIn; $('signin').hidden = signedIn; }

async function api(path, body) {
  const response = await fetch('/api/' + path, body === undefined ? {} : {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Requested-With': 'railway-web'},
    body: JSON.stringify(body)
  });
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && path !== 'signin') showSignIn();
  if (!response.ok) throw new Error(data.error || 'HTTP ' + response.status);
  return data;
}
async function call(path, body) {
  try {
    const data = await api(path, body);
    if (data.note) note(data.note);
    return data;
  } catch (error) { note(error.message); }
}

function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...children.filter(c => c !== null && c !== undefined && c !== ''));
  return node;
}
function auto(tag, cls, ...children) { const node = el(tag, cls, ...children); node.dir = 'auto'; return node; }
function btn(text, click, cls) {
  const node = el('button', cls, text);
  node.type = 'button';
  node.onclick = click;
  return node;
}
const sure = text => confirm(text || 'Are you sure?');
const query = params => new URLSearchParams(params).toString();

/* ---------------- chat ---------------- */

function setQuote(text) {
  quote = text;
  $('quote').textContent = text.slice(0, 140);
  $('quotebar').hidden = !text;
}
function openChat(id) {
  chat = id;
  localStorage.chat = id || '';
  setQuote('');
  $('side').classList.remove('open');
  refresh();
}
/* A chat in a list: its name cut to the box, and a three-dot button for its actions. */
function chatRow(title, detail, on, open, items) {
  const node = btn('', open, 'chatname');
  node.append(auto('span', '', title), detail ? auto('small', '', detail) : '');
  node.title = title;
  const dots = btn('⋮', () => openMenu(dots, items()), 'dots');
  dots.setAttribute('aria-label', 'Chat options');
  return el('div', 'chatrow' + (on ? ' on' : ''), node, dots);
}
function openMenu(anchor, items) {
  const menu = $('chatmenu');
  menu.replaceChildren(...items.map(([label, run, cls]) => btn(label, () => { menu.hidden = true; run(); }, cls)));
  menu.hidden = false;
  const at = anchor.getBoundingClientRect();
  menu.style.top = Math.max(8, Math.min(at.bottom + 4, innerHeight - menu.offsetHeight - 8)) + 'px';
  menu.style.left = Math.max(8, at.right - menu.offsetWidth) + 'px';
}
document.addEventListener('click', e => { if (!e.target.closest('#chatmenu, .dots')) $('chatmenu').hidden = true; }, true);
document.addEventListener('keydown', e => { if (e.key === 'Escape') $('chatmenu').hidden = true; });
window.addEventListener('resize', () => $('chatmenu').hidden = true);

function chatItems(id) {
  const info = () => state.chats.find(c => c.id === id) || {};
  return [
    info().has_task && !info().busy ? ['🔄 Check result', async () => { if (await call('last', {chat: id})) openChat(id); }] : null,
    ['➡️ Continue in a new chat', async () => { const data = await call('continue', {chat: id}); if (data) openChat(data.chat); }],
    ['✏️ Rename', async () => {
      const title = prompt('New title', info().title);
      if (title && await call('rename', {chat: id, title})) { drawFind(); refresh(); }
    }],
    ['📄 Export HTML', () => location.href = '/api/export?chat=' + id],
    ['📝 Export Markdown', () => location.href = '/api/export?format=md&chat=' + id],
    ['🗑️ Delete chat', async () => {
      if (!sure('Delete this chat?') || !await call('delete-chat', {chat: id})) return;
      if (id === chat) openChat(null); else await refresh();
      drawFind();
    }, 'danger']].filter(Boolean);
}
const chatButton = (c, detail) => chatRow(c.title || 'New chat', detail, c.id === chat, () => openChat(c.id), () => chatItems(c.id));

function message(m) {
  const role = ['user', 'agent'].includes(m.role) ? m.role : 'system';
  const name = {user: 'You', agent: 'Railway Agent', system: 'System'}[role];
  const head = el('div', 'who', role === 'agent' ? el('span', 'avatar', 'R') : null,
    role === 'agent' ? el('b', '', name) : name, ' · ' + new Date(m.ts * 1000).toLocaleString());
  const meta = m.meta && el('div', 'meta', ...[
    el('span', 'cost', m.meta.cents ? '💰 ' + (m.meta.shared ? '≈ ' : '') + cost(m.meta.cents) : '💰 cost not reported'),
    el('span', '', '🧠 ' + m.meta.model + (m.meta.effort ? ' · ' + m.meta.effort : '')),
    el('span', '', '⏱️ ' + duration(m.meta.seconds)),
    m.meta.steps ? el('span', '', m.meta.steps + ' steps') : null,
    el('span', '', m.meta.account)].filter(Boolean));
  if (meta && m.meta.shared) meta.title = 'Other chats ran on this account at the same time, so their cost may be included.';
  head.append(btn('Reply', () => { setQuote(m.text); $('text').focus(); }, 'ghost'),
    btn('Copy', () => navigator.clipboard.writeText(m.text).then(() => note('Copied.')), 'ghost'));
  const bubble = auto('div', 'bubble');
  bubble.innerHTML = m.html; // escaped by the server
  bubble.querySelectorAll('a').forEach(a => { a.target = '_blank'; a.rel = 'noopener'; });
  bubble.querySelectorAll('pre').forEach(pre => {
    pre.append(btn('Copy', () => navigator.clipboard.writeText(pre.querySelector('code').textContent)
      .then(() => note('Copied.')), 'copy'));
  });
  const work = m.meta?.activity && activity(m.meta.activity);
  return el('div', 'msg ' + role, ...(role === 'agent' ? [el('div', 'agentbox', ...[head, bubble, work, meta].filter(Boolean))] : [head, bubble, work, meta].filter(Boolean)));
}

const todoList = todos => el('ul', 'todos', ...todos.map(t =>
  el('li', t.status, el('span', 'mark', TODO_MARK[t.status] || '⚪'), auto('span', '', t.text))));
const timelineOf = events => el('ol', 'timeline', ...events.map(e => el('li', e.kind,
  el('time', 'muted', new Date(e.ts * 1000).toLocaleTimeString()), auto('span', '', e.text))));

/* Everything the agent reported while working, kept with its answer. */
function activity(a) {
  const panel = el('details', 'activity', el('summary', '', 'Agent activity · ' + a.steps + ' steps · ' + a.events.length + ' events'),
    a.tools.length ? el('div', 'chips', ...a.tools.map(t => el('span', 'chip', t))) : null,
    a.todos.length ? todoList(a.todos) : null, timelineOf(a.events));
  panel.open = true;
  return panel;
}

async function drawFind() {
  const q = $('find').value.trim();
  if (!q) return drawChats();
  const data = await call('search?' + query({q}));
  if (data) $('chats').replaceChildren(...data.hits.map(h => chatButton(h, h.snippet)));
}
function drawChats() {
  $('chats').replaceChildren(...[...state.chats].reverse().map(c =>
    chatButton(c, (c.busy ? 'Working… ' : '') + (c.account || ''))));
}

const cost = cents => '$' + (cents / 100).toFixed(2);
const duration = s => Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2, '0');
const TODO_MARK = {completed: '✅', in_progress: '⏳'};

/* Everything known about the running request. Rebuilt on each poll, keeping the reader's scroll. */
function drawLive(live) {
  const box = $('live');
  box.hidden = !live;
  if (!live) return box.replaceChildren();
  const old = box.querySelector('.timeline');
  const stick = !old || old.scrollHeight - old.scrollTop - old.clientHeight < 30;
  const top = old ? old.scrollTop : 0;
  const clock = el('span', 'clock', duration(Date.now() / 1000 - live.started));
  clock.dataset.since = live.started;
  const head = el('summary', '', el('span', 'pulse'), el('b', '', live.phase),
    el('span', 'muted', [live.cents ? '💰 ' + cost(live.cents) : '', live.account, live.where, live.steps ? live.steps + ' steps' : ''].filter(Boolean).join(' · ')),
    clock);
  const timeline = timelineOf(live.events);
  const panel = el('details', 'progress', head,
    live.tools.length ? el('div', 'chips', ...live.tools.map(t => el('span', 'chip', t))) : null,
    live.todos.length ? todoList(live.todos) : null,
    timeline,
    live.text ? auto('div', 'partial', live.text) : null);
  panel.open = localStorage.progress !== 'closed';
  head.onclick = () => { localStorage.progress = panel.open ? 'closed' : 'open'; savePrefs(); };
  box.replaceChildren(panel);
  timeline.scrollTop = stick ? timeline.scrollHeight : top;
}
setInterval(() => document.querySelectorAll('[data-since]').forEach(n =>
  n.textContent = duration(Date.now() / 1000 - n.dataset.since)), 1000);

function drawTyping(busy) {
  const node = $('log').querySelector('.typingrow');
  if (!busy) return node && node.remove();
  if (node) return;
  const atEnd = $('log').scrollHeight - $('log').scrollTop - $('log').clientHeight < 60;
  $('log').append(el('div', 'msg typingrow enter', el('div', 'typing', el('i'), el('i'), el('i'))));
  if (atEnd) $('log').scrollTop = $('log').scrollHeight;
}

function draw() {
  const current = state.current;
  if (!current) chat = null;
  if (!$('find').value.trim()) drawChats();

  const names = state.accounts.map(a => a.name + (a.limited ? ':limited' : '')).join();
  const pinned = current && current.pin || '';
  if (names + '|' + chat !== accountKey) {
    accountKey = names + '|' + chat;
    $('account').replaceChildren(new Option('Auto account', ''),
      ...state.accounts.map(a => new Option(a.name + (a.limited ? ' (at limit)' : ''), a.name)));
    $('account').value = current ? pinned : localStorage.pin || '';
  }

  $('title').textContent = current ? current.title || 'New chat' : 'New chat';
  $('where').textContent = current && current.account ? current.account + ' · ' + current.project + ' / ' + current.env : '';
  const messages = current ? current.messages : [];
  const key = JSON.stringify([chat, messages.length]);
  if (key !== drawn) {
    drawn = key;
    const nodes = messages.map(message);
    if (shown.chat === chat) nodes.slice(shown.count).forEach(node => {
      if (launched && node.classList.contains('user')) launched = false; // it flew in already
      else node.classList.add('enter');
    });
    shown = {chat, count: messages.length};
    if (messages.length) $('log').replaceChildren(...nodes);
    else $('log').replaceChildren(el('div', 'empty', el('h2', '', 'What should the agent do?'),
      el('p', '', state.accounts.length ? 'Ask about your deployments, logs or code. Persian and English both work.'
        : 'Start by adding a Railway account on the Accounts page.')));
    $('log').scrollTop = $('log').scrollHeight;
  }
  drawTyping(!!(current && current.live));
  const spent = messages.reduce((n, m) => n + (m.meta?.cents || 0), 0);
  $('where').textContent += spent ? ' · this chat ' + cost(spent) : '';
  syncSettings();
  const live = current && current.live;
  drawLive(live);
  $('approve').hidden = !(current && current.pending && !live);
  $('send').disabled = !!live;
  $('stop').hidden = !live && !(current && current.pending);

  const busy = new Set(state.chats.filter(c => c.busy).map(c => c.id));
  const finished = [...wasBusy].some(id => !busy.has(id));
  wasBusy = busy;
  if (finished && document.hidden && window.Notification && Notification.permission === 'granted')
    new Notification('The Railway Agent answered');
}

async function refresh() {
  clearTimeout(timer);
  const asked = chat;
  try {
    const data = await api('state' + (asked ? '?chat=' + asked : ''));
    if (asked !== chat) return; // the user switched chats while this was loading
    state = data;
    show(true);
    draw();
    timer = setTimeout(refresh, wasBusy.size ? 2000 : 15000);
  } catch (error) {
    if (!$('app').hidden) timer = setTimeout(refresh, 5000);
  }
}

/* Railway takes up to 4 images; other files go as text. A request to it must stay under 1 MB. */
const MAX_IMAGES = 4, MAX_IMAGE_CHARS = 175000, MAX_TEXT_CHARS = 60000;
let files = [];

const base64 = blob => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(reader.result.split(',')[1]);
  reader.onerror = () => reject(reader.error);
  reader.readAsDataURL(blob);
});

async function readImage(file) {
  if (file.size * 4 / 3 <= MAX_IMAGE_CHARS) return {name: file.name, type: file.type, data: await base64(file)};
  const bitmap = await createImageBitmap(file); // too large: scale down and save as JPEG
  const canvas = document.createElement('canvas');
  for (let side = 2000; side > 300; side *= 0.8) {
    const scale = Math.min(1, side / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const context = canvas.getContext('2d');
    context.fillStyle = '#fff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const data = (canvas.toDataURL('image/jpeg', 0.8)).split(',')[1];
    if (data.length <= MAX_IMAGE_CHARS) return {name: file.name, type: 'image/jpeg', data};
  }
  throw new Error('Image is too large');
}

async function readText(file) {
  if (file.size > MAX_TEXT_CHARS * 4) throw new Error('too large');
  const text = new TextDecoder('utf-8', {fatal: true}).decode(await file.arrayBuffer());
  if (text.includes('\0')) throw new Error('binary');
  return {name: file.name, text};
}

async function addFiles(list) {
  for (const file of list) {
    const image = /^image\/(png|jpeg|gif|webp)$/.test(file.type);
    try {
      if (image && files.filter(f => f.data).length >= MAX_IMAGES) { note('At most ' + MAX_IMAGES + ' images.'); continue; }
      const item = image ? await readImage(file) : await readText(file);
      if (!image && files.reduce((n, f) => n + (f.text || '').length, item.text.length) > MAX_TEXT_CHARS) {
        note(file.name + ': text files may have ' + MAX_TEXT_CHARS + ' characters in total.');
        continue;
      }
      files.push(item);
    } catch (error) {
      note(file.name + ' cannot be sent. Only images and text files (up to ' + MAX_TEXT_CHARS + ' characters) are accepted.');
    }
  }
  drawFiles();
}

function drawFiles() {
  $('files').hidden = !files.length;
  $('files').replaceChildren(...files.map(f => btn('📎 ' + f.name + ' ❌', () => {
    files = files.filter(other => other !== f);
    drawFiles();
  })));
}

/* The box grows with its text, up to the max-height of the style sheet. */
function grow() {
  const box = $('text');
  box.style.height = 'auto';
  box.style.height = box.scrollHeight + 'px';
}

let sending = false;
async function send() {
  const text = $('text').value.trim();
  if ((!text && !quote && !files.length) || $('send').disabled || sending) return;
  sending = true;
  const sent = files, draft = $('text').value, from = chat;
  // Show the message at once, flying up from the box.
  $('send').classList.add('fly');
  setTimeout(() => $('send').classList.remove('fly'), 700);
  $('log').querySelector('.empty')?.remove();
  const early = el('div', 'msg user enter', auto('div', 'bubble line', text || quote || 'Attached files'));
  $('log').append(early);
  $('log').scrollTop = $('log').scrollHeight;
  $('text').value = '';
  grow();
  const data = await call('ask', {chat, text: draft.trim(), quote, account: $('account').value, files: sent, settings: prefsChat === chat ? prefs : null});
  sending = false;
  if (!data) { // give the draft back
    early.remove();
    $('text').value = draft + $('text').value;
    return grow();
  }
  files = files.filter(f => !sent.includes(f));
  drawFiles();
  if (chat !== from) return; // the user opened another chat meanwhile
  launched = true;
  if (from === null) shown = {chat: data.chat, count: 0};
  openChat(data.chat);
}
async function onChat(path, extra) {
  const data = await call(path, {chat, ...extra});
  if (data) refresh();
  return data;
}
/* ---------------- model and cost settings ---------------- */

let savedNote = '', prefsChat = null, prefs = null, offer = null, offerKey = null;
const EFFORTS = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
const rank = e => { const i = EFFORTS.indexOf(e); return i < 0 ? EFFORTS.length : i; };
const currentModel = () => offer?.models.find(m => m.id === (prefs.model || offer.defaultModel));
const efforts = () => [...(currentModel()?.reasoningEfforts || [])].sort((a, b) => rank(a) - rank(b));

function syncSettings() {
  const owner = state.current?.id || null; // each chat has its own settings
  if (!prefs || owner !== prefsChat) {
    const {note, ...rest} = state.settings; // the saved text is only written by its Save button
    prefs = rest;
    prefsChat = owner;
    $('usernote').value = $('usernote').dataset.saved = savedNote = note;
    if (offer) drawSettings();
  }
  const key = $('account').value + '|' + state.accounts.map(a => a.name + a.limited).join();
  if (key !== offerKey) loadModels(key);
  else drawSettings();
}
async function loadModels(key) {
  offerKey = key;
  const data = await call('models?' + query({account: $('account').value}));
  if (key !== offerKey) return;
  offer = data || null;
  if (!data) offerKey = null; // try again on the next poll
  drawSettings();
}
function options(select, rows, value) {
  const signature = JSON.stringify(rows);
  if (select.dataset.rows !== signature) {
    select.dataset.rows = signature;
    select.replaceChildren(...rows.map(([id, label]) => new Option(label, id)));
  }
  select.value = value;
}
function drawSettings() {
  const models = offer?.models || [];
  const fallback = models.find(m => m.id === offer.defaultModel);
  const rows = [['', '🧠 Default' + (fallback ? ' (' + fallback.displayName + ')' : ' model')],
    ...models.map(m => [m.id, m.displayName + ' · ' + m.provider])];
  if (prefs.model && !models.some(m => m.id === prefs.model)) rows.push([prefs.model, prefs.model]);
  options($('model'), rows, prefs.model);
  const levels = efforts();
  options($('effort'), [['', '⚡ Default effort'], ...levels.map(e => [e, '⚡ ' + e])], levels.includes(prefs.effort) ? prefs.effort : '');
  $('effort').disabled = !levels.length;
  $('handoff').value = prefs.handoff;
  const box = $('usernote');
  noteState();
  $('concise').checked = prefs.concise;
  $('saverhint').textContent = offer?.error || 'Changing the model in a running chat starts a new agent session.';
  const preset = prefs.handoff === 'minimal' && prefs.concise ? 'saver'
    : prefs.handoff === 'balanced' && !prefs.concise && !prefs.effort ? 'balanced'
    : prefs.handoff === 'full' && !prefs.concise ? 'full' : '';
  document.querySelectorAll('[data-preset]').forEach(b => b.classList.toggle('on', b.dataset.preset === preset));
  $('savertoggle').lastElementChild.textContent = {saver: 'Saver', balanced: 'Balanced', full: 'Full'}[preset] || 'Custom';
}
/* The text that goes to every new agent. */
function noteState() {
  const box = $('usernote'), dirty = box.value.trim() !== (box.dataset.saved || '');
  $('savenote').disabled = !dirty;
  $('notestate').textContent = dirty ? 'Not saved yet' : box.dataset.saved ? 'Saved'
    : prefs?.handoff === 'prompt' ? 'Empty: only your message is sent' : '';
}
async function saveNote() {
  if (!prefs) return;
  const owner = prefsChat;
  const data = await call('settings', {chat: owner, note: $('usernote').value.trim()});
  if (!data || owner !== prefsChat) return; // another chat is open now
  savedNote = data.settings.note;
  $('usernote').value = $('usernote').dataset.saved = savedNote;
  noteState();
}
function setPrefs(change) {
  Object.assign(prefs, change);
  drawSettings();
  call('settings', {chat: prefsChat, ...prefs});
}
/* Presets leave the model alone: Railway does not say what each one costs. */
function usePreset(name) {
  const levels = efforts().filter(e => e !== 'none');
  setPrefs({saver: {handoff: 'minimal', concise: true, effort: levels[0] || ''},
    balanced: {handoff: 'balanced', concise: false, effort: ''},
    full: {handoff: 'full', concise: false, effort: levels[levels.length - 1] || ''}}[name]);
}

/* ---------------- accounts ---------------- */

const money = n => '$' + Number(n).toFixed(2);
const stat = (label, value) => el('div', 'stat', el('span', 'muted', label), el('b', '', value));
const tile = (label, value) => el('div', 'tile', el('b', '', value), el('span', '', label));
const day = value => value ? new Date(value).toLocaleDateString() : '—';
const moment = seconds => seconds ? new Date(seconds * 1000).toLocaleString() : '—';

function usageBlock(w) {
  const a = w.agent;
  if (!a) return null;
  const used = a.totalUsedCents / 100, limit = a.hardLimitCents != null ? a.hardLimitCents / 100 : null;
  const percent = limit ? Math.min(100, Math.round(used / limit * 100)) : 0;
  const fill = el('i');
  fill.style.width = percent + '%';
  return el('div', 'agentuse', el('div', 'row', auto('small', 'grow muted', w.name),
      el('b', '', money(used) + (limit != null ? ' / ' + money(limit) : ''))),
    el('div', 'meter', fill),
    el('small', 'muted', (limit != null ? money(Math.max(0, limit - used)) + ' left · ' : '') + 'resets ' + day(a.billingPeriodEnd)));
}

async function loadAccounts(fresh) {
  if (!$('accounts').children.length) $('accounts').replaceChildren(el('p', 'muted', 'Loading usage…'));
  const data = await call('accounts' + (fresh ? '?fresh=1' : ''));
  if (!data) return;
  const change = async (name, fields) => { if (await call('account', {name, ...fields})) { loadAccounts(); refresh(); } };
  const rows = data.accounts;
  const spaces = rows.flatMap(a => a.workspaces);
  const limitedNow = a => a.blocked_until * 1000 > Date.now();
  const stats = (icon, label, value) => el('div', 'tile', el('i', '', icon), el('div', '', el('b', '', value), el('span', '', label)));
  $('totals').replaceChildren(...rows.length ? [
    stats('👥', 'Accounts', rows.length),
    stats('⛔', 'At limit', rows.filter(a => limitedNow(a) || a.exhausted).length),
    stats('💳', 'Agent usage', money(spaces.reduce((n, w) => n + (w.agent?.totalUsedCents || 0), 0) / 100)),
    stats('⏭️', 'Next for new chats', data.next || 'None')] : []);
  const fact = (value, label) => el('div', '', el('b', '', value), el('small', 'muted', label));
  $('accounts').replaceChildren(...rows.map((a, index) => {
    const limited = limitedNow(a) || a.exhausted;
    const toggle = el('input', 'switch');
    toggle.type = 'checkbox';
    toggle.checked = a.auto;
    toggle.onchange = () => change(a.name, {auto: toggle.checked});
    return el('div', 'card account ' + (limited ? 'limited' : a.running ? 'running' : 'ready'),
      el('div', 'acctop', el('span', 'avatar', a.name[0].toUpperCase()),
        el('div', 'grow', auto('h2', '', a.full_name || a.name), el('div', 'muted ltr', a.email || '')),
        el('span', 'status', limited ? 'At limit' : a.running ? a.running + ' running' : 'Ready')),
      ...a.workspaces.map(usageBlock),
      el('div', 'facts', fact('#' + (index + 1), data.next === a.name ? 'next in line' : 'order'),
        fact(a.chats, 'chats'), fact(a.requests, 'requests')),
      el('small', 'muted', 'Last used: ' + moment(a.last_used)),
      a.error ? el('div', 'alert', a.error) : null,
      limitedNow(a) ? el('div', 'alert', 'Paused until ' + moment(a.blocked_until) + ': ' + a.last_error)
        : a.last_error ? el('div', 'alert', a.last_error) : null,
      el('div', 'accfoot', el('label', 'check grow', toggle, 'Auto switch'),
        limitedNow(a) ? btn('↻ Try again', () => change(a.name, {unblock: true})) : null,
        btn('🗑️ Remove', () => sure('Remove account ' + a.name + '?') && change(a.name, {delete: true}), 'danger')));
  }));
  if (!rows.length) $('accounts').replaceChildren(el('div', 'noaccounts', el('span', '', '🚉'), el('b', '', 'No accounts yet'),
    el('p', 'muted', 'Paste an account token above to start.')));
}

/* ---------------- navigation and events ---------------- */

function route() {
  const page = ['#accounts', '#ais', '#panel', '#mail'].includes(location.hash) ? location.hash.slice(1) : 'chat';
  document.querySelectorAll('.page').forEach(p => p.hidden = p.id !== 'page-' + page);
  document.querySelectorAll('nav a').forEach(a => a.classList.toggle('on', a.dataset.page === page || (page === 'panel' && a.dataset.page === 'ais')));
  $('runopts').hidden = true;
  if ($('app').hidden) return;
  if (page === 'accounts') { loadAccounts(); }
}
/* ---------------- the signed-in user ---------------- */

/* What follows the user to every browser. */
const PREF_KEYS = ['theme', 'accent', 'look', 'folded', 'progress', 'pin', 'aiPid', 'aiModel'];
const localPrefs = () => Object.fromEntries(PREF_KEYS.filter(k => localStorage[k] !== undefined).map(k => [k, localStorage[k]]));
let prefsTimer;
function savePrefs() {
  if (!me) return;
  clearTimeout(prefsTimer);
  prefsTimer = setTimeout(flushPrefs, 500);
}
function flushPrefs() {
  clearTimeout(prefsTimer);
  prefsTimer = null;
  return call('prefs', localPrefs());
}
/* Closing the page right after a change must not lose it. */
window.addEventListener('pagehide', () => prefsTimer && fetch('/api/prefs', {method: 'POST', keepalive: true,
  headers: {'Content-Type': 'application/json', 'X-Requested-With': 'railway-web'}, body: JSON.stringify(localPrefs())}));

function applyPrefs(user) {
  const other = localStorage.owner && localStorage.owner !== user.username;
  const saved = Object.keys(user.prefs).length > 0;
  if (other) { localStorage.removeItem('chat'); localStorage.removeItem('aiChat'); localStorage.removeItem('mailId'); chat = null; aiChat = null; mailId = ''; }
  if (other || saved) {
    PREF_KEYS.forEach(k => localStorage.removeItem(k));
    Object.entries(user.prefs).forEach(([k, v]) => localStorage[k] = v);
  }
  localStorage.owner = user.username;
  aiPid = localStorage.aiPid || 'auto';
  aiModel = localStorage.aiModel || '';
  document.querySelectorAll('.page.chat').forEach(p => p.classList.toggle('folded', !!localStorage.folded));
  loadLook();
}

let signingUp = false;
function authMode(signup) {
  signingUp = signup;
  document.querySelectorAll('[data-auth]').forEach(b => b.classList.toggle('on', (b.dataset.auth === 'signup') === signup));
  $('password2').hidden = !signup;
  $('password2').required = signup;
  $('password').autocomplete = signup ? 'new-password' : 'current-password';
  $('password').minLength = signup ? 8 : 0;
  $('authgo').textContent = signup ? 'Create account' : 'Sign in';
  $('autherror').hidden = true;
}
async function showSignIn() {
  if (!$('signin').hidden) return;
  clearTimeout(timer);
  show(false);
  authMode(signingUp);
}

function drawUser() {
  const letter = me.username[0].toUpperCase();
  $('userletter').textContent = $('userletter2').textContent = letter;
  $('username-label').textContent = $('username2').textContent = me.username;
  $('usersince').textContent = 'Member since ' + new Date(me.created * 1000).toLocaleDateString();
  for (const [name, value] of Object.entries(me.counts)) $('count-' + name).textContent = value;
}
function closeUserMenu() {
  $('usermenu').hidden = true;
  $('passwordform').hidden = true;
  $('userbutton').setAttribute('aria-expanded', 'false');
}
$('userbutton').onclick = async () => {
  if (!$('usermenu').hidden) return closeUserMenu();
  drawUser();
  $('usermenu').hidden = false;
  $('userbutton').setAttribute('aria-expanded', 'true');
  const fresh = await call('me');
  if (fresh) { me = fresh; drawUser(); }
};
document.addEventListener('click', e => {
  if (!e.target.closest('#usermenu, #userbutton') || e.target.closest('#usermenu a, #theme, #exportall, #notify')) closeUserMenu();
});
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeUserMenu(); });
$('passwordtoggle').onclick = () => $('passwordform').hidden = !$('passwordform').hidden;
$('passwordform').onsubmit = async e => {
  e.preventDefault();
  if (await call('password', {old: $('oldpass').value, new: $('newpass').value})) { e.target.reset(); closeUserMenu(); }
};
async function start() {
  try { me = await api('me'); }
  catch (error) {
    if ($('signin').hidden && $('app').hidden) { note(error.message); setTimeout(start, 5000); }
    return;
  }
  applyPrefs(me);
  drawUser();
  if (!Object.keys(me.prefs).length) savePrefs();
  await refresh();
  if (!$('app').hidden) route();
}

document.querySelectorAll('[data-auth]').forEach(b => b.onclick = () => authMode(b.dataset.auth === 'signup'));
$('signin').onsubmit = async e => {
  e.preventDefault();
  const fail = text => { $('autherror').textContent = text; $('autherror').hidden = false; };
  if (signingUp && $('password').value !== $('password2').value) return fail('The two passwords are different.');
  $('authgo').disabled = true;
  try {
    await api(signingUp ? 'signup' : 'signin', {username: $('username').value, password: $('password').value});
    location.reload(); // start clean: nothing of an earlier user stays in the page
  } catch (error) { fail(error.message); }
  $('authgo').disabled = false;
};
$('signout').onclick = async () => {
  if (prefsTimer) await flushPrefs();
  if (!await call('signout', {})) return;
  [...PREF_KEYS, 'chat', 'aiChat', 'mailId', 'owner'].forEach(k => localStorage.removeItem(k));
  location.reload();
};
$('add').onsubmit = async e => {
  e.preventDefault();
  const form = e.target;
  if (await call('accounts', {token: $('token').value})) {
    form.reset();
    await refresh();
    loadAccounts(true);
  }
};
$('refreshusage').onclick = () => loadAccounts(true);
$('new').onclick = () => { openChat(null); $('text').focus(); };
/* Chat lists open and close: an overlay on phones, a column that can be folded on wide screens. */
const phone = matchMedia('(max-width:760px)');
function toggleList(aside) {
  if (phone.matches) return aside.classList.toggle('open');
  const closed = aside.closest('.page').classList.toggle('folded');
  localStorage.folded = closed ? '1' : '';
  savePrefs();
}
$('menu').onclick = () => toggleList($('side'));
document.addEventListener('click', e => {
  if (!e.target.closest('aside, .listbtn, #chatmenu')) document.querySelectorAll('aside.open').forEach(a => a.classList.remove('open'));
}, true);

/* Search inside the open chat. */
document.querySelectorAll('.findbar').forEach(bar => {
  const log = $(bar.dataset.log), input = bar.querySelector('input'), count = bar.querySelector('small');
  let at = 0;
  const run = step => {
    const q = input.value.trim().toLowerCase();
    log.querySelectorAll('.hit, .current').forEach(n => n.classList.remove('hit', 'current'));
    const hits = q ? [...log.querySelectorAll('.msg')].filter(m => m.textContent.toLowerCase().includes(q)) : [];
    hits.forEach(m => m.classList.add('hit'));
    at = hits.length ? (step === null ? hits.length - 1 : (at + step + hits.length) % hits.length) : 0;
    count.textContent = q ? (hits.length ? at + 1 + '/' + hits.length : '0') : '';
    hits[at]?.classList.add('current');
    hits[at]?.scrollIntoView({block: 'center'});
  };
  const close = () => { input.value = ''; run(null); bar.hidden = true; };
  input.oninput = () => run(null);
  input.onkeydown = e => { if (e.key === 'Enter') run(-1); if (e.key === 'Escape') close(); };
  bar.querySelectorAll('button').forEach(b => b.onclick = () => +b.dataset.step ? run(+b.dataset.step) : close());
  document.querySelector(`[data-find="${bar.dataset.log}"]`).onclick = () => {
    if (!bar.hidden) return close();
    bar.hidden = false;
    input.focus();
  };
});
let findTimer;
$('find').oninput = () => { clearTimeout(findTimer); findTimer = setTimeout(drawFind, 300); };
$('send').onclick = send;
$('attach').onclick = () => $('fileinput').click();
$('fileinput').onchange = async e => { await addFiles([...e.target.files]); e.target.value = ''; };
$('text').onpaste = e => {
  const pasted = [...e.clipboardData.files];
  if (pasted.length) { e.preventDefault(); addFiles(pasted); }
};
// Phone keyboards have no Shift+Enter, so there Enter adds a new line and the Send button sends.
const touch = matchMedia('(pointer: coarse)');
if (touch.matches && $('hint')) $('hint').textContent = 'Use the Send button to send';
$('text').oninput = grow;
$('text').onkeydown = e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !touch.matches) { e.preventDefault(); send(); }
};
$('account').onchange = () => {
  if (chat) call('settings', {chat, pin: $('account').value});
  else { localStorage.pin = $('account').value; savePrefs(); }
  if (state) syncSettings();
};
$('model').onchange = () => setPrefs({model: $('model').value});
$('effort').onchange = () => setPrefs({effort: $('effort').value});
$('handoff').onchange = () => setPrefs({handoff: $('handoff').value});
$('usernote').oninput = noteState;
$('savenote').onclick = saveNote;
$('concise').onchange = () => setPrefs({concise: $('concise').checked});
document.querySelectorAll('[data-preset]').forEach(b => b.onclick = () => usePreset(b.dataset.preset));
$('savertoggle').onclick = () => $('runopts').hidden = !$('runopts').hidden;
$('runopts').querySelector('[data-close]').onclick = () => $('runopts').hidden = true;
$('allow').onclick = () => onChat('decide', {allow: true});
$('deny').onclick = () => onChat('decide', {allow: false});
$('stop').onclick = () => onChat('stop');
$('unquote').onclick = () => setQuote('');
$('exportall').onclick = () => location.href = '/api/export?all=1';
$('notify').onclick = () => window.Notification && Notification.requestPermission();
window.onhashchange = route;
route();
// themes.js, the last script, calls start() once every part is loaded.
