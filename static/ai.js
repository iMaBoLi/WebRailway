/* The free AIs: their own chats and keys, apart from the Railway pages above (only helpers are shared). */
let aiPid = localStorage.aiPid || 'auto', aiModel = localStorage.aiModel || '', aiChat = Number(localStorage.aiChat) || null;
let aiData = null, aiTimer, aiDrawn = '', aiSending = false;

const aiOpen = () => !$('page-ais').hidden && !$('app').hidden;
const panelOpen = () => !$('page-panel').hidden && !$('app').hidden;
const provider = id => aiData?.providers.find(p => p.id === id);
const state_of = p => !p.enabled ? 'off' : !p.slots ? 'no key' : p.ready ? 'ready' : 'paused';

function openChatAI(c) {
  aiChat = c?.id || null;
  localStorage.aiChat = aiChat || '';
  if (c) setModel(c.pid, c.model);
  $('aiside').classList.remove('open');
  aiDrawn = '';
  aiRefresh();
}
function setModel(pid, model = '') {
  aiPid = localStorage.aiPid = pid;
  aiModel = localStorage.aiModel = model;
  savePrefs();
  drawPicker();
}

/* The sliding dashboard: every AI as a tile, the model of the chosen one above. */
function drawPicker() {
  if (!aiData) return;
  if (aiPid !== 'auto' && !provider(aiPid)) aiPid = 'auto';
  const p = provider(aiPid), name = p ? p.name : '✨ Auto';
  $('aipick').textContent = name + (aiModel ? ' · ' + aiModel : '') + ' ▾';
  $('aisub').textContent = p ? p.limit : 'Moves to the next AI when one is blocked';
  $('aimodel').value = aiModel;
  $('aimodel').disabled = !p;
  const find = $('aifind').value.trim().toLowerCase();
  const rows = [{id: 'auto', name: '✨ Auto'}, ...aiData.providers].filter(r => r.name.toLowerCase().includes(find));
  $('ailist').replaceChildren(...rows.map(r => {
    const sign = r.id === 'auto' ? 'any AI' : state_of(r);
    const b = btn('', () => {
      setModel(r.id);
      if (r.id !== 'auto' && !r.slots) { note(r.id === 'openai' ? 'OpenAI needs a paid key. For free, choose ChatGPT Free (no key).' : 'Add a key for ' + r.name + ' first.'); opened.add(r.id); $('panelfind').value = r.name; location.hash = '#panel'; drawPanel(); return; }
      loadModels_ai();
    }, 'aitile' + (r.id === aiPid ? ' on' : ''));
    b.append(el('span', 'avatar', r.name[0]), el('b', '', r.name), el('small', sign === 'ready' ? 'ok' : 'muted', sign));
    return b;
  }));
}
async function loadModels_ai() {
  const pid = aiPid;
  $('aimodels').replaceChildren();
  if (pid === 'auto' || !provider(pid)?.slots) return;
  const data = await call('ai-models?' + query({id: pid}));
  if (data && pid === aiPid) $('aimodels').replaceChildren(...data.models.map(m => new Option(m)));
}

async function loadAIs() {
  const data = await call('ais');
  if (!data) return;
  aiData = data;
  drawPicker();
  if (panelOpen()) drawPanel();
}
async function changeAI(id, fields) { if (await call('ai', {id, ...fields})) loadAIs(); }

/* The management panel: usage, then one expandable row per AI with its accounts (keys). */
let panelShow = 'all';
const opened = new Set();
const FILTERS = {all: ['All', () => true], on: ['Connected', p => p.keys.length > 0],
  free: ['No key needed', p => p.keyless], off: ['Not connected', p => !p.keyless && !p.keys.length]};

function drawPanel() {
  if (!aiData) return;
  const all = aiData.providers, sum = (rows, k) => rows.reduce((n, r) => n + r[k], 0);
  $('aitotals').replaceChildren(
    tile('AIs connected', all.filter(FILTERS.on[1]).length),
    tile('Keys', all.reduce((n, p) => n + p.keys.length, 0)),
    tile('Requests today', sum(all, 'requests')),
    tile('Tokens today', sum(all, 'tokens').toLocaleString('en')));
  const days = [...Array(7)].map((_, i) => new Date(Date.parse(aiData.today) - (6 - i) * 864e5).toISOString().slice(0, 10));
  const counts = days.map(d => sum(Object.values(aiData.usage[d] || {}), 'requests'));
  const max = Math.max(1, ...counts);
  $('aiusage').replaceChildren(el('h2', '', 'Requests, last 7 days'),
    el('div', 'bars', ...days.map((d, i) => {
      const bar = el('i');
      bar.style.height = counts[i] / max * 60 + 2 + 'px';
      return el('div', '', el('small', '', counts[i]), bar, el('small', 'muted', d.slice(5)));
    })));
  $('panelfilter').replaceChildren(...Object.entries(FILTERS).map(([id, [label, test]]) =>
    btn(label + ' ' + all.filter(test).length, () => { panelShow = id; drawPanel(); }, id === panelShow ? 'on' : '')));
  const find = $('panelfind').value.trim().toLowerCase();
  const rows = all.filter(p => FILTERS[panelShow][1](p) && p.name.toLowerCase().includes(find));
  $('aicards').replaceChildren(...rows.length ? rows.map(providerCard) : [el('p', 'muted', 'Nothing here.')]);
}

function providerCard(p) {
  const toggle = el('input', 'switch');
  toggle.type = 'checkbox';
  toggle.checked = p.enabled;
  toggle.onchange = () => changeAI(p.id, {enabled: toggle.checked});
  const model = el('input'), list = el('datalist');
  list.id = 'm-' + p.id;
  model.setAttribute('list', list.id);
  model.value = p.model; model.dir = 'ltr'; model.placeholder = 'automatic';
  model.onfocus = async () => {
    model.onfocus = null;
    if (!p.slots) return;
    const data = await call('ai-models?' + query({id: p.id}));
    if (data) list.replaceChildren(...data.models.map(m => new Option(m)));
  };
  model.onchange = () => changeAI(p.id, {model: model.value});
  const label = el('input'), add = el('input');
  label.placeholder = 'Account name (optional)';
  // Plain text drawn as dots: the browser must not treat a key as a password and offer to save it.
  add.type = 'text'; add.className = 'secret'; add.placeholder = 'API key'; add.autocomplete = label.autocomplete = 'off';
  add.spellcheck = false; add.autocapitalize = 'none';
  const link = el('a', '', p.keyless ? '🔗 Website' : '🔗 Get a key');
  link.href = p.url; link.target = '_blank'; link.rel = 'noopener';
  const isPaused = k => k.blocked_until * 1000 > Date.now();
  const paused = (p.keyless ? [p] : p.keys).some(isPaused);
  const left = Object.entries(p.remaining).map(([k, v]) => k + ': ' + v).join(', ');
  const row = el('details', 'prov ' + state_of(p).replace(' ', ''),
    el('summary', '', el('span', 'avatar', p.name[0]),
      el('span', 'grow', el('b', '', p.name), el('small', 'muted', p.keyless ? 'no key needed' : p.keys.length + ' account(s)')),
      el('span', 'use muted', p.requests + ' today'),
      el('span', 'badge ' + (state_of(p) === 'ready' ? 'ok' : paused ? 'bad' : ''), state_of(p))),
    el('div', 'provbody',
      el('div', 'row', el('small', 'muted grow', p.limit), link),
      el('div', 'summary', tile('Requests today', p.requests), tile('Tokens today', p.tokens.toLocaleString('en'))),
      left ? stat('Left (reported by provider)', left) : null,
      p.keys.length ? el('div', 'keys', ...p.keys.map(k => el('div', 'keyrow',
        el('span', 'dot', isPaused(k) ? '🔴' : '🟢'),
        el('span', 'grow', el('b', '', k.label || 'Account'), el('small', 'muted ltr', '••••' + k.tail + ' · ' + k.requests + ' requests · ' + k.tokens + ' tokens'),
          isPaused(k) ? el('small', 'bad', 'paused: ' + k.error.slice(0, 120)) : null),
        btn('❌', () => sure('Remove this key?') && changeAI(p.id, {remove: k.id}), 'danger')))) : null,
      p.keyless ? null : el('div', 'addkey', label, add,
        btn('+ Add account', () => add.value.trim() && changeAI(p.id, {add: add.value, label: label.value}), 'primary')),
      el('label', 'modelline', 'Default model', model, list),
      p.keyless && paused ? el('small', 'bad', p.error.slice(0, 120)) : null,
      el('div', 'row', el('label', 'check grow', toggle, 'Enabled'),
        paused ? btn('Try again now', () => changeAI(p.id, {unblock: true})) : null,
        p.custom ? btn('Delete this AI', () => sure('Delete ' + p.name + '?') && changeAI(p.id, {delete: true}), 'danger') : null)));
  row.open = opened.has(p.id);
  row.ontoggle = () => row.open ? opened.add(p.id) : opened.delete(p.id);
  return row;
}

function aiMessage(m) {
  const head = el('div', 'who', m.role === 'agent' ? el('b', '', m.meta ? m.meta.name + ' · ' + m.meta.model : 'AI') : m.role === 'user' ? 'You' : 'System',
    ' · ' + new Date(m.ts * 1000).toLocaleString(), btn('Copy', () => navigator.clipboard.writeText(m.text).then(() => note('Copied.')), 'ghost'));
  const bubble = auto('div', 'bubble');
  bubble.innerHTML = m.html; // escaped by the server
  bubble.querySelectorAll('a').forEach(a => { a.target = '_blank'; a.rel = 'noopener'; });
  return el('div', 'msg enter ' + (m.role === 'agent' ? 'agent' : m.role), ...(m.role === 'agent' ? [el('div', 'agentbox', head, bubble)] : [head, bubble]));
}

async function aiRefresh() {
  clearTimeout(aiTimer);
  if (!aiOpen()) return;
  const id = aiChat;
  let data;
  try { data = await api('ai-chat?' + query({id: id || ''})); }
  catch (error) { aiTimer = setTimeout(aiRefresh, 4000); return note(error.message); }
  if (id !== aiChat) return;
  const log = $('ailog'), live = data.live;
  $('aichats').replaceChildren(...[...data.chats].reverse().map(c => {
    return chatRow((c.busy ? '⏳ ' : '') + c.title, '', c.id === id, () => openChatAI(c), () => [['🗑️ Delete chat', async () => {
      if (!sure('Delete this chat?') || !await call('ai-delete', {chat: c.id})) return;
      if (c.id === aiChat) openChatAI(null); else aiRefresh();
    }, 'danger']]);
  }));
  $('ainame').textContent = data.chats.find(c => c.id === data.id)?.title || 'New chat';
  $('aistop').hidden = !live;
  $('aisend').disabled = !!live;
  const key = JSON.stringify([data.id, data.messages.length]);
  if (key !== aiDrawn) {
    // Only new messages are added, so the old ones do not replay their animation.
    const shown = aiDrawn && JSON.parse(aiDrawn);
    const from = shown && shown[0] === data.id ? shown[1] : 0;
    if (!from) log.replaceChildren();
    log.querySelectorAll('.empty, .working').forEach(n => n.remove());
    log.append(...data.messages.slice(from).map(aiMessage));
    if (!data.messages.length) log.append(el('div', 'empty', 'Ask anything. You can switch AI at any time; the chat history goes with you.'));
    log.scrollTop = log.scrollHeight;
    aiDrawn = key;
  }
  log.querySelector('.working')?.remove();
  if (live) {
    log.append(el('div', 'msg working', el('div', 'typing', el('i'), el('i'), el('i')),
      el('small', 'muted', duration(live.seconds) + ' · ' + (live.events.at(-1)?.text || 'Working'))));
    log.scrollTop = log.scrollHeight;
    aiTimer = setTimeout(aiRefresh, 1500);
  }
}

async function aiSend() {
  const text = $('aitext').value.trim();
  if (!text || aiSending || $('aisend').disabled) return;
  aiSending = true;
  const from = aiChat;
  const data = await call('ai-ask', {pid: aiPid, model: aiModel, chat: from, text});
  aiSending = false;
  if (!data) return;
  $('aitext').value = '';
  if (from !== aiChat) return;
  aiChat = data.chat;
  localStorage.aiChat = aiChat;
  aiRefresh();
}

function openPage() {
  $('modeldrawer').hidden = true;
  if (!aiOpen() && !panelOpen()) return;
  loadAIs().then(loadModels_ai);
  aiDrawn = '';
  aiRefresh();
}
$('aisend').onclick = aiSend;
$('aitext').onkeydown = e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !matchMedia('(pointer:coarse)').matches) { e.preventDefault(); aiSend(); }
};
$('aistop').onclick = async () => { await call('ai-stop', {chat: aiChat}); aiRefresh(); };
$('ainew').onclick = () => { openChatAI(null); $('aitext').focus(); };
$('aimenu').onclick = () => toggleList($('aiside'));
$('aipick').onclick = $('aimodelchip').onclick = () => { $('modeldrawer').hidden = !$('modeldrawer').hidden; drawPicker(); };
$('modeldrawer').querySelector('[data-close]').onclick = () => $('modeldrawer').hidden = true;
$('aifind').oninput = drawPicker;
$('panelfind').oninput = drawPanel;
$('aimodel').onchange = () => setModel(aiPid, $('aimodel').value.trim());
window.addEventListener('hashchange', openPage);
new MutationObserver(() => openPage()).observe($('app'), {attributes: true});

/* A browser that cannot draw text as dots gets a real password box, so a key never shows on screen. */
if (!CSS.supports('-webkit-text-security', 'disc')) new MutationObserver(function hide() {
  document.querySelectorAll('input.secret[type=text]').forEach(i => i.type = 'password');
  return hide;
}()).observe(document.body, {childList: true, subtree: true});
