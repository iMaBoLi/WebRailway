const $ = id => document.getElementById(id);
const WORDS = {
  password: ['رمز عبور', 'Password'], signin: ['ورود', 'Sign in'], signout: ['خروج', 'Sign out'], close: ['بستن', 'Close'],
  accounts: ['حساب‌ها', 'Accounts'], token: ['توکن حساب Railway', 'Railway account token'], optname: ['نام (اختیاری)', 'Name (optional)'],
  add: ['افزودن', 'Add'], maketoken: ['ساخت توکن', 'Create a token'], remove: ['حذف حساب', 'Remove'], project: ['پروژه', 'Project'],
  load: ['بارگذاری پروژه‌ها', 'Load projects'], choose: ['انتخاب پروژه و محیط', 'Choose project and environment'],
  chats: ['گفتگوها', 'Conversations'], newchat: ['گفتگوی جدید (با حافظه)', 'New (remembers previous)'], cleanchat: ['گفتگوی جدید خالی', 'New clean'],
  searchall: ['جستجو در همه گفتگوها', 'Search all conversations'], search: ['جستجو در این گفتگو', 'Search this conversation'],
  site: ['سایت', 'Site'], theme: ['تغییر پوسته', 'Theme'], notify: ['فعال کردن اعلان', 'Enable notifications'], menu: ['منو', 'Menu'],
  chat: ['گفتگو', 'Chat'], services: ['سرویس‌ها', 'Services'], rename: ['تغییر نام', 'Rename'], delete: ['حذف', 'Delete'], htmlall: ['HTML همه', 'HTML all'],
  approval: ['Agent منتظر تأیید شماست.', 'The agent wants your approval.'], allow: ['تأیید', 'Allow'], deny: ['رد', 'Deny'],
  unquote: ['حذف نقل‌قول', 'Remove quote'], saveprompt: ['ذخیره دستور', 'Save prompt'], dropprompt: ['حذف دستور', 'Delete prompt'],
  savedprompts: ['دستورهای ذخیره‌شده', 'Saved prompts'], ask: ['از Railway Agent بپرسید (Ctrl+Enter)', 'Ask the Railway Agent (Ctrl+Enter)'],
  check: ['دریافت نتیجه', 'Check result'], stop: ['توقف', 'Stop'], send: ['ارسال', 'Send'], reply: ['پاسخ', 'Reply'], copy: ['کپی', 'Copy'],
  refresh: ['بارگذاری سرویس‌ها', 'Load services'], shared: ['متغیرهای مشترک', 'Shared variables'], repo: ['ریپو: owner/name', 'Repository: owner/name'],
  branch: ['برنچ (main)', 'Branch (main)'], create: ['ساخت سرویس', 'Create service'], deployments: ['دیپلوی‌ها', 'Deployments'],
  variables: ['متغیرها', 'Variables'], deploy: ['دیپلوی آخرین نسخه', 'Deploy latest'], domain: ['ساخت دامنه', 'Generate domain'],
  port: ['پورت برنامه (خالی = خودکار)', 'App port (empty = automatic)'], connect: ['اتصال ریپو', 'Connect repo'],
  redeploy: ['دیپلوی دوباره', 'Redeploy'], restart: ['ری‌استارت', 'Restart'], rollback: ['بازگشت', 'Rollback'],
  build: ['لاگ ساخت', 'Build logs'], runlog: ['لاگ اجرا', 'Deploy logs'], toagent: ['ارسال لاگ به Agent', 'Send logs to the agent'],
  show: ['نمایش', 'Show'], save: ['ذخیره', 'Save'], sure: ['مطمئن هستید؟', 'Are you sure?'], empty: ['چیزی نیست.', 'Nothing here.'],
  answered: ['پاسخ Agent آماده است', 'The agent answered'], newname: ['نام جدید', 'New name']
};
let lang = localStorage.lang || 'fa', quote = '', drawn = '', timer, noteTimer, last = null, wasBusy = new Set();
const t = key => (WORDS[key] || [key, key])[lang === 'fa' ? 0 : 1];

function translate() {
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === 'fa' ? 'rtl' : 'ltr';
  document.querySelectorAll('[data-t]').forEach(n => n.textContent = t(n.dataset.t));
  document.querySelectorAll('[data-ph]').forEach(n => n.placeholder = t(n.dataset.ph));
}
function note(text) {
  $('note').textContent = text;
  $('note').hidden = false;
  clearTimeout(noteTimer);
  noteTimer = setTimeout(() => $('note').hidden = true, 7000);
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
async function act(path, body) {
  try {
    const data = await api(path, body);
    if (data.note) note(data.note);
    await refresh();
    return data;
  } catch (error) { note(error.message); }
}
async function get(path) {
  try { return await api(path); } catch (error) { note(error.message); }
}

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function btn(text, click, cls) {
  const node = el('button', text, cls);
  node.type = 'button';
  node.onclick = click;
  return node;
}
function row(...nodes) { const node = el('div', '', 'row'); node.append(...nodes); return node; }
function item(title, detail, on, click) {
  const button = btn(title, click, 'item' + (on ? ' on' : ''));
  button.dir = 'auto';
  button.append(el('small', detail));
  return button;
}
function tab(manage) {
  $('manageview').hidden = !manage;
  $('chatview').hidden = manage;
  $('tabmanage').classList.toggle('on', manage);
  $('tabchat').classList.toggle('on', !manage);
}
function setQuote(text) {
  quote = text;
  $('quote').textContent = text.slice(0, 120);
  $('quotebar').hidden = !text;
}
function filter() {
  const q = $('search').value.toLowerCase();
  document.querySelectorAll('.msg').forEach(m => m.hidden = !m.textContent.toLowerCase().includes(q));
}
function openChat(id) { $('side').classList.remove('open'); setQuote(''); tab(false); act('open', {id}); }

function draw(s) {
  last = s;
  $('accounts').replaceChildren(...s.accounts.map(a => {
    const detail = a.email + ' | ' + (a.env ? a.project + ' / ' + a.env : '-');
    const account = item(a.name, detail, a.name === s.active, () => act('use', {name: a.name}));
    account.classList.add('grow');
    return row(account, btn(t('remove'), () => confirm(t('sure')) && act('remove', {name: a.name}), 'danger'));
  }));
  $('chats').replaceChildren(...[...s.chats].reverse().map(c => item(
    '#' + c.id + ' ' + (c.title || '-'),
    (c.account ? c.account + ': ' + c.project + '/' + c.env + ' | ' : '') + c.count + (c.busy ? ' | ...' : ''),
    s.current && c.id === s.current.id, () => openChat(c.id))));

  const current = s.current;
  const messages = current ? current.messages : [];
  $('title').textContent = current ? '#' + current.id + ' ' + current.title : '';
  const key = JSON.stringify([lang, current && current.id, messages.length]);
  if (key !== drawn) {
    drawn = key;
    $('log').replaceChildren(...messages.map(m => {
      const role = ['user', 'agent'].includes(m.role) ? m.role : 'system';
      const box = el('div', '', 'msg ' + role);
      const head = el('div', {user: '', agent: 'Railway Agent | ', system: ''}[role] + new Date(m.ts * 1000).toLocaleString(), 'who');
      head.append(btn(t('reply'), () => { setQuote(m.text); $('text').focus(); }));
      const bubble = el('div', '', 'bubble');
      bubble.innerHTML = m.html; // escaped by the server
      bubble.querySelectorAll('a').forEach(a => { a.target = '_blank'; a.rel = 'noopener'; });
      bubble.querySelectorAll('pre').forEach(pre => {
        const copy = btn(t('copy'), () => navigator.clipboard.writeText(pre.querySelector('code').textContent), 'copy');
        pre.append(copy);
      });
      box.append(head, bubble);
      return box;
    }));
    filter();
    $('log').scrollTop = $('log').scrollHeight;
  }
  const live = current && current.live;
  $('live').textContent = live ? [live.text, ...live.tools].join(' | ') : '';
  $('approve').hidden = !(current && current.pending && !live);
  $('send').disabled = !!live;
  $('stop').disabled = !live && !(current && current.pending);
  $('last').disabled = !!live || !(current && current.has_task);

  const busy = new Set(s.chats.filter(c => c.busy).map(c => c.id));
  const finished = [...wasBusy].some(id => !busy.has(id));
  wasBusy = busy;
  if (finished && document.hidden && window.Notification && Notification.permission === 'granted') new Notification(t('answered'));
}

async function refresh() {
  clearTimeout(timer);
  try {
    const state = await api('state');
    show(true);
    draw(state);
    timer = setTimeout(refresh, wasBusy.size ? 2000 : 15000);
  } catch (error) {
    if (!$('app').hidden) timer = setTimeout(refresh, 5000);
    else show(false);
  }
}
async function loadPrompts() {
  const data = await get('prompts');
  if (!data) return;
  $('prompts').replaceChildren(new Option(t('savedprompts'), ''),
    ...data.prompts.map(p => new Option(p.slice(0, 80), p)));
}

/* ---------------- services ---------------- */

async function loadServices() {
  const data = await get('services');
  if (!data) return;
  $('panel').replaceChildren();
  $('services').replaceChildren(...data.services.map(serviceCard));
  if (!data.services.length) $('services').append(el('div', t('empty'), 'card'));
}

function serviceCard(s) {
  const card = el('div', '', 'card');
  const latest = s.latestDeployment;
  const name = el('b', s.serviceName, 'grow');
  name.dir = 'auto';
  card.append(row(name, el('span', latest ? latest.status : '-', 'badge ' + (latest ? latest.status : ''))));
  const source = s.source && (s.source.repo || s.source.image);
  if (source) card.append(el('div', source, 'ltr'));
  [...s.domains.serviceDomains, ...s.domains.customDomains].forEach(d => {
    const link = el('a', d.domain, 'ltr');
    link.href = 'https://' + d.domain;
    link.target = '_blank';
    link.rel = 'noopener';
    card.append(link);
  });
  const id = s.serviceId;
  card.append(row(
    btn(t('deployments'), () => showDeployments(s)),
    btn(t('variables'), () => showVariables(id, s.serviceName)),
    btn(t('deploy'), () => confirm(t('sure')) && act('action', {action: 'deploy', service: id})),
    btn(t('domain'), async () => {
      const port = prompt(t('port'), '8080');
      if (port !== null && await act('domain', {service: id, port})) loadServices();
    }),
    btn(t('connect'), async () => {
      const repo = prompt(t('repo'));
      if (!repo) return;
      const branch = prompt(t('branch'), 'main');
      if (branch !== null && await act('connect', {service: id, repo, branch})) loadServices();
    })));
  return card;
}

function panel(title) {
  const card = el('div', '', 'card');
  card.append(row(el('b', title, 'grow'), btn(t('close'), () => $('panel').replaceChildren())));
  $('panel').replaceChildren(card);
  card.scrollIntoView({behavior: 'smooth'});
  return card;
}

async function showDeployments(service) {
  const data = await get('deployments?service=' + encodeURIComponent(service.serviceId));
  if (!data) return;
  const card = panel(service.serviceName + ' | ' + t('deployments'));
  const output = el('div');
  data.deployments.forEach(d => {
    const actions = [el('span', d.status, 'badge ' + d.status), el('small', new Date(d.createdAt).toLocaleString(), 'grow'),
      btn(t('build'), () => showLogs(output, d.id, 'build')), btn(t('runlog'), () => showLogs(output, d.id, 'deploy'))];
    const run = kind => () => confirm(t('sure')) && act('action', {action: kind, id: d.id});
    if (d.canRedeploy) actions.push(btn(t('redeploy'), run('redeploy')));
    if (d.status === 'SUCCESS') actions.push(btn(t('restart'), run('restart')), btn(t('stop'), run('stop'), 'danger'));
    if (d.canRollback) actions.push(btn(t('rollback'), run('rollback')));
    card.append(row(...actions));
  });
  if (!data.deployments.length) card.append(el('div', t('empty')));
  card.append(output);
}

async function showLogs(output, id, kind) {
  const data = await get('logs?kind=' + kind + '&id=' + encodeURIComponent(id));
  if (!data) return;
  const text = data.logs.map(l => l.timestamp + ' ' + l.message).join('\n') || t('empty');
  const pre = el('pre', text);
  pre.style.maxHeight = '50vh';
  output.replaceChildren(btn(t('toagent'), () => {
    setQuote(text.slice(-5500));
    tab(false);
    $('text').focus();
  }), pre);
}

async function showVariables(service, title) {
  const data = await get('variables?service=' + encodeURIComponent(service));
  if (!data) return;
  const card = panel((title || t('shared')) + ' | ' + t('variables'));
  const reload = () => showVariables(service, title);
  const editor = (name, value) => {
    const key = el('input'), field = el('input', '', 'grow');
    key.value = name; key.dir = 'ltr'; key.placeholder = 'NAME'; key.readOnly = !!name;
    field.value = value; field.dir = 'ltr'; field.type = name ? 'password' : 'text'; field.placeholder = 'value';
    const save = btn(t('save'), async () => {
      if (await act('variables', {service, name: key.value, value: field.value})) reload();
    }, 'primary');
    if (!name) return row(key, field, save);
    return row(key, field,
      btn(t('show'), () => field.type = field.type === 'password' ? 'text' : 'password'), save,
      btn(t('delete'), async () => {
        if (confirm(t('sure')) && await act('variables', {service, name, delete: true})) reload();
      }, 'danger'));
  };
  Object.keys(data.variables).sort().forEach(name => card.append(editor(name, data.variables[name])));
  card.append(editor('', ''));
}

/* ---------------- events ---------------- */

async function send() {
  const text = $('text').value.trim();
  if ((!text && !quote) || $('send').disabled) return;
  if (await act('ask', {text, quote})) { $('text').value = ''; setQuote(''); }
}
$('signin').onsubmit = async e => {
  e.preventDefault();
  if (await act('signin', {password: $('password').value})) { $('password').value = ''; loadPrompts(); }
};
$('add').onsubmit = async e => {
  e.preventDefault();
  if (await act('accounts', {token: $('token').value, name: $('name').value})) e.target.reset();
};
$('create').onsubmit = async e => {
  e.preventDefault();
  if (await act('service', {repo: $('repo').value, branch: $('branch').value, name: $('sname').value})) {
    e.target.reset();
    loadServices();
  }
};
$('load').onclick = async () => {
  const data = await get('projects');
  if (!data) return;
  const options = [new Option(t('choose'), '')];
  data.projects.forEach(p => p.envs.forEach(env => options.push(
    new Option(p.name + ' (' + p.workspace + ') / ' + env.name, JSON.stringify({id: p.id, env: env.name})))));
  $('project').replaceChildren(...options);
  $('project').hidden = false;
};
$('project').onchange = async e => {
  if (e.target.value && await act('project', JSON.parse(e.target.value))) {
    $('services').replaceChildren();
    $('panel').replaceChildren();
    if (!$('manageview').hidden) loadServices();
  }
};
let findTimer;
$('find').oninput = () => {
  clearTimeout(findTimer);
  findTimer = setTimeout(async () => {
    const q = $('find').value.trim();
    const data = q ? await get('search?q=' + encodeURIComponent(q)) : {hits: []};
    if (data) $('hits').replaceChildren(...data.hits.map(h => item('#' + h.id + ' ' + h.title, h.snippet, false, () => openChat(h.id))));
  }, 300);
};
$('new').onclick = () => { setQuote(''); tab(false); act('new', {}); };
$('clean').onclick = () => { setQuote(''); tab(false); act('new', {clean: true}); };
$('rename').onclick = () => {
  if (!last || !last.current) return;
  const title = prompt(t('newname'), last.current.title);
  if (title) act('rename', {id: last.current.id, title});
};
$('delete').onclick = () => last && last.current && confirm(t('sure')) && act('delete-chat', {id: last.current.id});
$('prompts').onchange = e => { if (e.target.value) $('text').value = e.target.value; };
$('saveprompt').onclick = async () => { if (await act('prompts', {text: $('text').value})) loadPrompts(); };
$('dropprompt').onclick = async () => {
  if ($('prompts').value && await act('prompts', {text: $('prompts').value, delete: true})) loadPrompts();
};
$('send').onclick = send;
$('text').onkeydown = e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) send(); };
$('allow').onclick = () => act('decide', {allow: true});
$('deny').onclick = () => act('decide', {allow: false});
$('stop').onclick = () => act('stop', {});
$('last').onclick = () => act('last', {});
$('unquote').onclick = () => setQuote('');
$('search').oninput = filter;
$('export').onclick = () => location.href = '/api/export';
$('exportall').onclick = () => location.href = '/api/export?all=1';
$('markdown').onclick = () => location.href = '/api/markdown';
$('menu').onclick = $('closemenu').onclick = () => $('side').classList.toggle('open');
$('tabchat').onclick = () => tab(false);
$('tabmanage').onclick = () => { tab(true); if (!$('services').children.length) loadServices(); };
$('reload').onclick = loadServices;
$('shared').onclick = () => showVariables('', '');
$('lang').onclick = () => {
  lang = localStorage.lang = lang === 'fa' ? 'en' : 'fa';
  translate(); loadPrompts(); $('services').replaceChildren(); $('panel').replaceChildren(); refresh();
};
$('notify').onclick = () => window.Notification && Notification.requestPermission();
$('theme').onclick = () => {
  const root = document.documentElement;
  root.dataset.theme = localStorage.theme = root.dataset.theme === 'light' ? 'dark' : 'light';
};
$('signout').onclick = async () => { await act('signout', {}); clearTimeout(timer); show(false); };
document.documentElement.dataset.theme = localStorage.theme || 'dark';
translate();
refresh().then(() => { if (!$('app').hidden) loadPrompts(); });
