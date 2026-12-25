const $ = id => document.getElementById(id);
let chat = Number(localStorage.chat) || null;
let quote = '', drawn = '', timer, noteTimer, state = null, wasBusy = new Set();
let accountKey = '';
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
  if (response.status === 401 && path !== 'signin') show(false);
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
function chatButton(c, detail) {
  const node = btn('', () => openChat(c.id), c.id === chat ? 'on' : '');
  node.append(c.title || 'New chat', el('small', '', detail));
  node.dir = 'auto';
  return node;
}

function message(m) {
  const role = ['user', 'agent'].includes(m.role) ? m.role : 'system';
  const name = {user: 'You', agent: 'Railway Agent', system: 'System'}[role];
  const head = el('div', 'who', role === 'agent' ? el('span', 'avatar', 'R') : null,
    role === 'agent' ? el('b', '', name) : name, ' · ' + new Date(m.ts * 1000).toLocaleString());
  head.append(btn('Reply', () => { setQuote(m.text); $('text').focus(); }, 'ghost'),
    btn('Copy', () => navigator.clipboard.writeText(m.text).then(() => note('Copied.')), 'ghost'));
  const bubble = auto('div', 'bubble');
  bubble.innerHTML = m.html; // escaped by the server
  bubble.querySelectorAll('a').forEach(a => { a.target = '_blank'; a.rel = 'noopener'; });
  bubble.querySelectorAll('pre').forEach(pre => {
    pre.append(btn('Copy', () => navigator.clipboard.writeText(pre.querySelector('code').textContent)
      .then(() => note('Copied.')), 'copy'));
  });
  return el('div', 'msg ' + role, ...(role === 'agent' ? [el('div', 'agentbox', head, bubble)] : [head, bubble]));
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

const duration = s => Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2, '0');
const TODO_MARK = {completed: '✓', in_progress: '▸'};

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
    el('span', 'muted', [live.account, live.where, live.steps ? live.steps + ' steps' : ''].filter(Boolean).join(' · ')),
    clock);
  const timeline = el('ol', 'timeline', ...live.events.map(e => el('li', e.kind,
    el('time', 'muted', new Date(e.ts * 1000).toLocaleTimeString()), auto('span', '', e.text))));
  const panel = el('details', 'progress', head,
    live.tools.length ? el('div', 'chips', ...live.tools.map(t => el('span', 'chip', t))) : null,
    live.todos.length ? el('ul', 'todos', ...live.todos.map(t =>
      el('li', t.status, el('span', 'mark', TODO_MARK[t.status] || '○'), auto('span', '', t.text)))) : null,
    timeline,
    live.text ? auto('div', 'partial', live.text) : null);
  panel.open = localStorage.progress !== 'closed';
  head.onclick = () => localStorage.progress = panel.open ? 'closed' : 'open';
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
  const live = current && current.live;
  drawLive(live);
  $('approve').hidden = !(current && current.pending && !live);
  $('send').disabled = !!live;
  $('stop').hidden = !live && !(current && current.pending);
  $('last').hidden = !!live || !(current && current.has_task);
  ['continue', 'rename', 'exporthtml', 'exportmd', 'delete'].forEach(id => $(id).disabled = !current);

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
    else show(false);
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
  $('files').replaceChildren(...files.map(f => btn('📎 ' + f.name + ' ✕', () => {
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
  const data = await call('ask', {chat, text: draft.trim(), quote, account: $('account').value, files: sent});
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
/* ---------------- accounts ---------------- */

const money = n => '$' + Number(n).toFixed(2);
const stat = (label, value) => el('div', 'stat', el('span', 'muted', label), el('b', '', value));
const tile = (label, value) => el('div', 'tile', el('b', '', value), el('span', '', label));
const day = value => value ? new Date(value).toLocaleDateString() : '—';
const moment = seconds => seconds ? new Date(seconds * 1000).toLocaleString() : '—';

function usageBlock(w) {
  const block = el('div', 'space', el('div', 'row', auto('b', 'grow', w.name), w.plan ? el('span', 'badge', w.plan) : null));
  const b = w.billing, a = w.agent;
  if (a) {
    const used = a.totalUsedCents / 100, limit = a.hardLimitCents != null ? a.hardLimitCents / 100 : null;
    const percent = limit ? Math.min(100, Math.round(used / limit * 100)) : 0;
    const ring = el('div', 'ring', limit ? percent + '%' : '∞');
    ring.style.setProperty('--p', percent);
    block.append(el('div', 'gauge', ring, el('div', 'grow',
      stat('Agent usage', money(used) + (limit != null ? ' of ' + money(limit) : '')),
      limit != null ? stat('Agent limit left', money(Math.max(0, limit - used))) : null,
      stat('Resets', day(a.billingPeriodEnd)))));
  }
  if (b) {
    block.append(stat('Credits left', money(b.remainingUsageCreditBalance)), stat('Used this period', money(b.currentUsage)));
    if (b.billingPeriod) block.append(stat('Billing period ends', day(b.billingPeriod.end)));
    if (b.isTrialing) block.append(stat('Trial days left', b.trialDaysRemaining));
    if (b.hasExhaustedFreePlan) block.append(el('div', 'bad', 'Free plan used up'));
  } else block.append(el('div', 'muted', 'Credits are not readable with this token.'));
  return block;
}

async function loadAccounts(fresh) {
  if (!$('accounts').children.length) $('accounts').replaceChildren(el('p', 'muted', 'Loading usage…'));
  const data = await call('accounts' + (fresh ? '?fresh=1' : ''));
  if (!data) return;
  const change = async (name, fields) => { if (await call('account', {name, ...fields})) { loadAccounts(); refresh(); } };
  const rows = data.accounts;
  const spaces = rows.flatMap(a => a.workspaces);
  const limitedNow = a => a.blocked_until * 1000 > Date.now();
  $('totals').replaceChildren(...rows.length ? [
    tile('Accounts', rows.length),
    tile('At limit', rows.filter(a => limitedNow(a) || a.exhausted).length),
    tile('Credits left', money(spaces.reduce((n, w) => n + (w.billing?.remainingUsageCreditBalance || 0), 0))),
    tile('Agent usage', money(spaces.reduce((n, w) => n + (w.agent?.totalUsedCents || 0), 0) / 100)),
    tile('Next for new chats', data.next || 'None')] : []);
  $('accounts').replaceChildren(...rows.map((a, index) => {
    const limited = limitedNow(a) || a.exhausted;
    const toggle = el('input');
    toggle.type = 'checkbox';
    toggle.checked = a.auto;
    toggle.onchange = () => change(a.name, {auto: toggle.checked});
    return el('div', 'card account' + (limited ? ' limited' : ''),
      el('div', 'row', el('span', 'avatar', a.name[0].toUpperCase()),
        el('div', 'grow', auto('h2', '', a.full_name || a.name), el('div', 'muted ltr', a.email || '')),
        el('span', 'badge ' + (limited ? 'bad' : a.running ? 'busy' : 'ok'),
          limited ? 'At limit' : a.running ? a.running + ' running' : 'Ready')),
      el('div', 'tiles', tile('Order', '#' + (index + 1) + (data.next === a.name ? ' · next' : '')),
        tile('Chats', a.chats), tile('Requests sent', a.requests), tile('Workspaces', a.workspaces.length)),
      stat('Name in chats', a.name),
      stat('Added', moment(a.added)),
      stat('Last used', moment(a.last_used)),
      a.project ? stat('Agent project', a.project + ' / ' + a.env) : null,
      ...a.workspaces.map(usageBlock),
      a.error ? el('div', 'bad', a.error) : null,
      limitedNow(a) ? el('small', 'muted', 'Paused until ' + moment(a.blocked_until) + ': ' + a.last_error)
        : a.last_error ? el('small', 'bad', a.last_error) : null,
      el('div', 'row', el('label', 'check grow', toggle, 'Auto switch'),
        limitedNow(a) ? btn('Try again now', () => change(a.name, {unblock: true})) : null,
        btn('Remove', () => sure('Remove account ' + a.name + '?') && change(a.name, {delete: true}), 'danger')));
  }));
  if (!rows.length) $('accounts').replaceChildren(el('p', 'muted', 'No accounts yet.'));
}

/* ---------------- navigation and events ---------------- */

function route() {
  const page = location.hash === '#accounts' ? 'accounts' : 'chat';
  document.querySelectorAll('.page').forEach(p => p.hidden = p.id !== 'page-' + page);
  document.querySelectorAll('nav a').forEach(a => a.classList.toggle('on', a.dataset.page === page));
  if ($('app').hidden) return;
  if (page === 'accounts') loadAccounts();
}
async function start() {
  await refresh();
  if (!$('app').hidden) route();
}

$('signin').onsubmit = async e => {
  e.preventDefault();
  if (await call('signin', {password: $('password').value})) { $('password').value = ''; start(); }
};
$('signout').onclick = async () => { await call('signout', {}); clearTimeout(timer); show(false); };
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
$('menu').onclick = () => $('side').classList.toggle('open');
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
$('account').onchange = () => localStorage.pin = $('account').value;
$('allow').onclick = () => onChat('decide', {allow: true});
$('deny').onclick = () => onChat('decide', {allow: false});
$('stop').onclick = () => onChat('stop');
$('last').onclick = () => onChat('last');
$('unquote').onclick = () => setQuote('');
$('continue').onclick = async () => { const data = await call('continue', {chat}); if (data) openChat(data.chat); };
$('rename').onclick = () => {
  const title = prompt('New title', state.current.title);
  if (title) onChat('rename', {title});
};
$('delete').onclick = async () => { if (sure('Delete this chat?') && await call('delete-chat', {chat})) openChat(null); };
$('exporthtml').onclick = () => location.href = '/api/export?chat=' + chat;
$('exportmd').onclick = () => location.href = '/api/export?format=md&chat=' + chat;
$('exportall').onclick = () => location.href = '/api/export?all=1';
$('notify').onclick = () => window.Notification && Notification.requestPermission();
document.querySelector('.menu div').onclick = () => document.querySelector('.menu').open = false;
$('theme').onclick = () => {
  const root = document.documentElement;
  root.dataset.theme = localStorage.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
};
document.documentElement.dataset.theme = localStorage.theme || 'dark';
window.onhashchange = route;
route();
start();
