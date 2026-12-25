/* The free AIs: their own chats and keys, apart from the Railway pages above (only helpers are shared). */
let aiPid = localStorage.aiPid || 'auto', aiChat = Number(localStorage.aiChat) || null;
let aiData = null, aiTimer, aiDrawn = '', aiListed = '', aiSending = false;

const aiOpen = () => !$('page-ais').hidden && !$('app').hidden;
const current = () => aiData?.providers.find(p => p.id === aiPid);

function pick(pid, id = null) {
  aiPid = localStorage.aiPid = pid;
  aiChat = id;
  localStorage.aiChat = id || '';
  if (!id) $('aiside').classList.remove('open');
  aiDrawn = '';
  drawAIs();
  aiRefresh();
}
function showSettings(open) {
  $('aisettings').hidden = !open;
  $('ailog').hidden = $('aicompose').hidden = open;
  $('aigear').textContent = open ? '💬 Chat' : '⚙ Keys';
}

function drawAIs() {
  const rows = [{id: 'auto', name: '✨ Auto (any AI)'}, ...aiData.providers];
  if (!rows.some(p => p.id === aiPid)) aiPid = 'auto';
  const sign = p => p.id === 'auto' ? '' : !p.enabled ? 'off' : !p.slots ? 'no key' : p.ready ? '● ready' : 'paused';
  const key = aiPid + rows.map(p => p.id + sign(p)).join();
  if (key !== aiListed) {
    aiListed = key;
    $('ailist').replaceChildren(...rows.map(p => btn(p.name, () => { showSettings(p.id !== 'auto' && !p.slots); pick(p.id); }, p.id === aiPid ? 'on' : '')));
    [...$('ailist').children].forEach((b, i) => b.append(el('small', rows[i].ready ? 'ok' : '', sign(rows[i]))));
  }
  const p = current();
  $('ainame').textContent = p ? p.name : '✨ Auto';
  $('aisub').textContent = p ? p.limit : 'Moves to the next AI when one is blocked';
}

function drawCard() {
  const p = current();
  $('aicard').replaceChildren(p ? providerCard(p) : el('p', 'muted', 'Pick an AI in the list to manage its keys.'));
}
async function loadAIs() {
  const data = await call('ais');
  if (!data) return;
  aiData = data;
  drawAIs();
  drawCard();
  const f = $('github').elements;
  f.repo.value = data.github.repo;
  f.branch.value = data.github.branch;
  f.token.placeholder = data.github.token ? 'Saved token …' + data.github.token : 'GitHub token';
}

async function changeAI(id, fields) { if (await call('ai', {id, ...fields})) loadAIs(); }

function providerCard(p) {
  const toggle = el('input');
  toggle.type = 'checkbox';
  toggle.checked = p.enabled;
  toggle.onchange = () => changeAI(p.id, {enabled: toggle.checked});
  const model = el('input', 'grow');
  model.value = p.model; model.dir = 'ltr'; model.placeholder = 'model (empty = automatic)';
  const list = el('datalist');
  list.id = 'models-' + p.id;
  model.setAttribute('list', list.id);
  model.onfocus = async () => {
    model.onfocus = null;
    const data = await call('ai-models?' + query({id: p.id}));
    if (data) list.replaceChildren(...data.models.map(m => new Option(m)));
  };
  model.onchange = () => changeAI(p.id, {model: model.value});
  const add = el('input', 'grow');
  add.type = 'password'; add.placeholder = 'API key (several: separate with spaces)'; add.autocomplete = 'off';
  const link = el('a', '', p.keyless ? 'Website' : 'Get a key');
  link.href = p.url; link.target = '_blank'; link.rel = 'noopener';
  const paused = (p.keyless ? [p] : p.keys).some(k => k.blocked_until * 1000 > Date.now());
  const left = Object.entries(p.remaining).map(([k, v]) => k + ': ' + v).join(', ');
  return el('div', 'card', auto('h2', '', p.name), el('small', 'muted', p.limit), link,
    stat('Used today (from this site)', p.requests + ' requests · ' + p.tokens + ' tokens'),
    left ? stat('Left (reported by provider)', left) : null,
    el('div', 'row', model, list),
    ...p.keys.map(k => el('div', 'row', el('span', 'grow ltr', '…' + k.tail),
      k.blocked_until * 1000 > Date.now() ? el('small', 'bad', 'paused: ' + k.error.slice(0, 90)) : null,
      btn('Remove', () => sure('Remove this key?') && changeAI(p.id, {remove: k.id}), 'danger'))),
    p.keyless ? null : el('div', 'row', add, btn('Add key', () => add.value.trim() && changeAI(p.id, {add: add.value}))),
    p.keyless && paused ? el('small', 'bad', p.error.slice(0, 120)) : null,
    el('div', 'row', el('label', 'check grow', toggle, 'Use it'),
      paused ? btn('Try again now', () => changeAI(p.id, {unblock: true})) : null,
      p.custom ? btn('Delete this AI', () => sure('Delete ' + p.name + '?') && changeAI(p.id, {delete: true}), 'danger') : null));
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
  const pid = aiPid, id = aiChat;
  let data;
  try { data = await api('ai-chat?' + query({pid, id: id || ''})); }
  catch (error) { aiTimer = setTimeout(aiRefresh, 4000); return note(error.message); }
  if (pid !== aiPid || id !== aiChat) return;
  const log = $('ailog'), live = data.live;
  $('aichats').replaceChildren(...[...data.chats].reverse().map(c => {
    const b = btn((c.busy ? '⏳ ' : '') + c.title, () => { showSettings(false); $('aiside').classList.remove('open'); pick(pid, c.id); }, c.id === id ? 'on' : '');
    b.dir = 'auto';
    return b;
  }));
  $('aidelete').hidden = !data.id;
  $('aistop').hidden = !live;
  $('aisend').disabled = !!live;
  const key = JSON.stringify([pid, data.id, data.messages.length]);
  if (key !== aiDrawn) {
    // Only new messages are added, so the old ones do not replay their animation.
    const shown = aiDrawn && JSON.parse(aiDrawn);
    const from = shown && shown[0] === pid && shown[1] === data.id ? shown[2] : 0;
    if (!from) log.replaceChildren();
    log.querySelectorAll('.empty, .working').forEach(n => n.remove());
    log.append(...data.messages.slice(from).map(aiMessage));
    if (!data.messages.length) log.append(el('div', 'empty', 'Ask anything. Each AI keeps its own chats and history.'));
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
  const pid = aiPid;
  const data = await call('ai-ask', {pid, chat: aiChat, text, github: $('airepo').checked});
  aiSending = false;
  if (!data) return;
  $('aitext').value = '';
  if (pid === aiPid) pick(pid, data.chat);
}

async function openAIs() {
  await loadAIs();
  aiDrawn = '';
  aiRefresh();
}
$('aisend').onclick = aiSend;
$('aitext').onkeydown = e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !matchMedia('(pointer:coarse)').matches) { e.preventDefault(); aiSend(); }
};
$('aistop').onclick = async () => { await call('ai-stop', {chat: aiChat}); aiRefresh(); };
$('ainew').onclick = () => { showSettings(false); $('aiside').classList.remove('open'); pick(aiPid); $('aitext').focus(); };
$('aidelete').onclick = async () => { if (sure('Delete this chat?') && await call('ai-delete', {chat: aiChat})) pick(aiPid); };
$('aimenu').onclick = () => $('aiside').classList.toggle('open');
$('aigear').onclick = () => { showSettings($('aisettings').hidden); drawCard(); };
$('ailist').addEventListener('click', drawCard);
$('airepo').checked = localStorage.aiRepo === '1';
$('airepo').onchange = () => localStorage.aiRepo = $('airepo').checked ? '1' : '';
$('github').onsubmit = async e => {
  e.preventDefault();
  const f = e.target.elements;
  if (await call('github', {repo: f.repo.value, branch: f.branch.value, token: f.token.value})) {
    f.token.value = '';
    loadAIs();
  }
};
$('custom').onsubmit = async e => {
  e.preventDefault();
  if (await call('ai-custom', Object.fromEntries(new FormData(e.target)))) { e.target.reset(); loadAIs(); }
};
window.addEventListener('hashchange', () => { if (location.hash === '#ais') openAIs(); });
new MutationObserver(() => { if (aiOpen() && !aiData) openAIs(); }).observe($('app'), {attributes: true});
