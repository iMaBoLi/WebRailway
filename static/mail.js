/* Temporary email: the saved addresses on the side, the inbox of the chosen one beside them. */
let mailData = null, mailId = localStorage.mailId || '', mailOpened = null, mailRows = null, mailTimer;

const mailOpen = () => !$('page-mail').hidden && !$('app').hidden;
const mailBox = () => mailData?.boxes.find(b => b.id === mailId);
const mailService = id => mailData?.providers.find(p => p.id === id);
const copyText = (text, what) => navigator.clipboard.writeText(text).then(() => note(what + ' copied.'));

function pickBox(id) {
  mailId = localStorage.mailId = id || '';
  mailOpened = mailRows = null;
  $('mailside').classList.remove('open');
  drawBoxes();
  drawInbox();
  loadInbox();
}

async function loadMail() {
  const data = await call('mail');
  if (!data) return;
  mailData = data;
  if (!mailBox()) mailId = data.boxes.at(-1)?.id || '';
  if ($('mailprovider').options.length === 0) {
    $('mailprovider').replaceChildren(new Option('🎲 Any service', ''), ...data.providers.map(p => new Option(p.name, p.id)));
    drawDomains();
  }
  drawBoxes();
  drawInbox();
}
function drawDomains() {
  const domains = mailService($('mailprovider').value)?.domains || [];
  $('maildomain').replaceChildren(new Option('Any domain', ''), ...domains.map(d => new Option('@' + d, d)));
  $('maildomain').disabled = !domains.length;
}

function drawBoxes() {
  if (!mailData) return;
  const find = $('mailfind').value.trim().toLowerCase();
  const rows = [...mailData.boxes].reverse().filter(b => (b.address + ' ' + b.label).toLowerCase().includes(find));
  $('mailboxes').replaceChildren(...rows.map(b => chatRow((b.unread ? '(' + b.unread + ') ' : '') + (b.label || b.address),
    b.label ? b.address : mailService(b.provider)?.name, b.id === mailId, () => pickBox(b.id), () => [
      ['📋 Copy address', () => copyText(b.address, 'Address')],
      ['✏️ Label', async () => {
        const label = prompt('Label for ' + b.address, b.label);
        if (label !== null && await call('mail-box', {id: b.id, label})) loadMail();
      }],
      ['🗑️ Delete address', async () => {
        if (!sure('Delete ' + b.address + '?') || !await call('mail-box', {id: b.id, delete: true})) return;
        await loadMail();
        pickBox(mailId);
      }, 'danger']])));
  $('mailtotal').textContent = mailData.boxes.length + ' addresses';
  $('mailclear').disabled = $('mailcopyall').disabled = !mailData.boxes.length;
}

function mailRow(m) {
  const row = btn('', () => readMail(m), 'mailrow' + (m.seen ? '' : ' unread'));
  row.append(el('span', 'avatar', (m.from[0] || '?').toUpperCase()),
    el('span', 'grow', el('b', '', m.subject), el('small', 'muted', m.from + (m.ts ? ' · ' + new Date(m.ts * 1000).toLocaleString() : ''))));
  return row;
}
function drawInbox(error) {
  const box = mailBox();
  $('mailaddress').textContent = box?.address || 'Temp mail';
  $('mailinfo').textContent = box ? mailService(box.provider).name + ' · mail is kept ' + mailService(box.provider).keeps : '';
  $('mailcopy').hidden = $('mailrefresh').hidden = !box;
  $('mailview').hidden = !mailOpened;
  if (!mailOpened) $('mailview').replaceChildren();
  $('mailmessages').hidden = !!mailOpened;
  const empty = text => el('div', 'empty', el('h2', '', '📭'), el('p', '', text));
  $('mailmessages').replaceChildren(...!box ? [empty('Make an address on the side. You can have as many as you like.')]
    : error ? [empty(error)]
    : !mailRows ? [empty('Loading the inbox…')]
    : mailRows.length ? mailRows.map(mailRow) : [empty('No mail yet. The inbox refreshes by itself.')]);
}

async function loadInbox() {
  clearTimeout(mailTimer);
  if (!mailOpen() || !mailId) return;
  const id = mailId;
  let failed = '';
  if (!document.hidden) {
    try {
      const data = await api('mail-inbox?' + query({id}));
      if (id !== mailId) return;
      mailRows = data.messages;
      const box = mailBox(), unread = mailRows.filter(m => !m.seen).length;
      if (box && box.unread !== unread) { box.unread = unread; drawBoxes(); }
    } catch (error) {
      if (id !== mailId) return;
      failed = error.message;
    }
    if (!mailOpened) drawInbox(mailRows ? '' : failed);
  }
  clearTimeout(mailTimer);
  mailTimer = setTimeout(loadInbox, failed ? 30000 : 10000);
}

/* A message is shown in a sandbox: no scripts, and nothing loaded from outside unless asked. */
function mailFrame(content, pictures) {
  const frame = el('iframe');
  frame.sandbox = 'allow-popups allow-popups-to-escape-sandbox';
  const html = /<\/?[a-z][^>]*>/i.test(content) ? content
    : '<pre style="white-space:pre-wrap;font:14px/1.6 sans-serif">' + content.replace(/&/g, '&amp;').replace(/</g, '&lt;') + '</pre>';
  frame.srcdoc = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:'
    + (pictures ? ' https:' : '') + '"><meta name="referrer" content="no-referrer"><base target="_blank">' + html;
  return frame;
}
async function readMail(m) {
  const id = mailId;
  let data;
  try { data = await api('mail-message?' + query({id, mid: m.id})); }
  catch (error) { return note(error.message); }
  if (id !== mailId) return;
  mailOpened = m.id;
  m.seen = true;
  let frame = mailFrame(data.body);
  const pictures = btn('🖼️ Show pictures', () => {
    const next = mailFrame(data.body, true);
    frame.replaceWith(next);
    frame = next;
    pictures.remove();
  });
  const back = () => { mailOpened = null; drawInbox(); };
  $('mailview').replaceChildren(
    el('div', 'row', btn('← Inbox', back), el('span', 'grow'), pictures,
      btn('🗑️ Delete', async () => {
        if (!sure('Delete this message?') || !await call('mail-delete', {id, mid: m.id})) return;
        mailRows = mailRows.filter(other => other.id !== m.id);
        back();
      }, 'danger')),
    auto('h2', '', m.subject),
    el('small', 'muted', m.from + (m.address && m.address !== m.from ? ' <' + m.address + '>' : '')),
    frame);
  drawInbox();
}

$('mailprovider').onchange = drawDomains;
$('mailnew').onsubmit = async e => {
  e.preventDefault();
  const data = await call('mail-create', {provider: $('mailprovider').value, domain: $('maildomain').value,
    name: $('mailname').value, count: Number($('mailcount').value) || 1});
  if (!data) return;
  $('mailname').value = '';
  $('mailfind').value = '';
  await loadMail();
  pickBox(data.ids.at(-1));
};
$('mailfind').oninput = drawBoxes;
$('mailcopy').onclick = () => copyText(mailBox().address, 'Address');
$('mailrefresh').onclick = () => { mailOpened = null; drawInbox(); loadInbox(); };
$('mailcopyall').onclick = () => copyText(mailData.boxes.map(b => b.address).join('\n'), 'All addresses');
$('mailclear').onclick = async () => {
  if (!sure('Delete all ' + mailData.boxes.length + ' addresses?') || !await call('mail-box', {delete_all: true})) return;
  await loadMail();
  pickBox('');
};
$('mailmenu').onclick = () => toggleList($('mailside'));

async function openMail() {
  clearTimeout(mailTimer);
  if (!mailOpen()) return;
  await loadMail();
  loadInbox();
}
window.addEventListener('hashchange', openMail);
new MutationObserver(openMail).observe($('app'), {attributes: true});
