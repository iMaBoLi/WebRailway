/* Appearance, remembered in this browser: colors, chat background, text size, shapes, motion. */
const ACCENTS = {emerald: ['#2ee6b6', '#38c6f4'], ocean: ['#38bdf8', '#6366f1'], sunset: ['#fb923c', '#f43f5e'], rose: ['#fb7185', '#f472b6'],
  gold: ['#facc15', '#fb923c'], crimson: ['#f87171', '#fb923c'], lime: ['#a3e635', '#2dd4bf'], mono: ['#e2e8f0', '#94a3b8'],
  violet: ['#a78bfa', '#e879f9'], cyber: ['#22d3ee', '#f0abfc'], fire: ['#ff5a36', '#ffc83d'], candy: ['#ff6ad5', '#6ee7ff']};
const BACKGROUNDS = {dark: ['', '#000000', '#0b1020', '#111827', '#1a1033', '#06231c', '#2a0f16', '#1f1f1f'],
  light: ['', '#ffffff', '#f5efe0', '#eaf2ff', '#f3ecff', '#e8f7ee', '#fdeef0', '#ececec']};
const look = Object.assign({accent: localStorage.accent || 'emerald', custom: ['#7c3aed', '#06b6d4'], paint: {},
  size: 14, shape: 'round', motion: true, train: true}, JSON.parse(localStorage.look || '{}'));
localStorage.removeItem('picture');
const root = document.documentElement;
function applyLook() {
  localStorage.look = JSON.stringify(look);
  const [a, b] = look.accent === 'custom' ? look.custom : ACCENTS[look.accent] || ACCENTS.emerald;
  // The light theme needs darker accents to stay readable.
  const shade = c => root.dataset.theme === 'light' ? `color-mix(in srgb, ${c} 62%, #000)` : c;
  root.style.setProperty('--accent', shade(a));
  root.style.setProperty('--accent2', shade(b));
  root.style.setProperty('--soft', 'color-mix(in srgb, var(--accent) 15%, var(--card))');
  root.style.setProperty('--glow', 'color-mix(in srgb, var(--accent) 16%, transparent)');
  root.style.setProperty('--fsize', look.size + 'px');
  const paint = look.paint[root.dataset.theme]; // one solid color for each of light and dark
  paint ? root.style.setProperty('--paint', paint) : root.style.removeProperty('--paint');
  root.dataset.shape = look.shape;
  root.dataset.motion = look.motion ? 'on' : 'off';
  root.dataset.train = look.train ? 'on' : 'off';
}

function change(fields) { Object.assign(look, fields); applyLook(); drawThemes(); }
function drawThemes() {
  const range = (label, key, min, max) => {
    const input = el('input');
    input.type = 'range'; input.min = min; input.max = max; input.value = look[key];
    input.oninput = () => { look[key] = Number(input.value); applyLook(); };
    return el('label', 'modelline', label, input);
  };
  const check = (label, key) => {
    const input = el('input');
    input.type = 'checkbox'; input.checked = look[key];
    input.onchange = () => change({[key]: input.checked});
    return el('label', 'check', input, label);
  };
  const choices = (rows, key) => el('div', 'choices', ...Object.entries(rows).map(([id, label]) =>
    btn(label, () => id === 'image' && !localStorage.picture ? file.click() : change({[key]: id}), look[key] === id ? 'on' : '')));
  const colors = look.custom.map((value, i) => {
    const input = el('input');
    input.type = 'color'; input.value = value;
    input.onchange = () => { look.custom[i] = input.value; change({accent: 'custom'}); };
    return input;
  });
  const theme = root.dataset.theme, painted = look.paint[theme] || '';
  const setPaint = value => change({paint: {...look.paint, [theme]: value}});
  const own = el('input');
  own.type = 'color'; own.value = painted || (theme === 'light' ? '#eef3f2' : '#07100f');
  own.onchange = () => setPaint(own.value);
  const backgrounds = el('div', 'swatches', ...BACKGROUNDS[theme].map(value => {
    const s = btn(value ? '' : 'Auto', () => setPaint(value), painted === value ? 'on' : '');
    if (value) s.style.background = value;
    s.setAttribute('aria-label', value || 'Default background');
    return s;
  }));
  const swatches = el('div', 'swatches', ...Object.entries(ACCENTS).map(([id, [a, b]]) => {
    const s = btn('', () => change({accent: id}), look.accent === id ? 'on' : '');
    s.style.background = `linear-gradient(130deg,${a},${b})`;
    s.title = id;
    s.setAttribute('aria-label', id);
    return s;
  }));
  $('themes').replaceChildren(
    el('div', 'drawerhead', el('b', 'grow', 'Themes'), btn('❌', () => $('themes').hidden = true, 'ghost')),
    btn('🌓 Light / Dark', () => { root.dataset.theme = localStorage.theme = root.dataset.theme === 'dark' ? 'light' : 'dark'; applyLook(); }),
    el('small', 'muted', 'Color'), swatches,
    el('div', 'row', el('span', 'grow', 'My own colors'), ...colors),
    el('small', 'muted', 'Chat background'), backgrounds,
    el('div', 'row', el('span', 'grow', 'Another color'), own),
    range('Text size', 'size', 12, 19),
    el('small', 'muted', 'Shape'), choices({round: 'Round', square: 'Sharp', glass: 'Glass'}, 'shape'),
    check('Animations', 'motion'), check('Header train', 'train'));
}
$('theme').onclick = () => { $('themes').hidden = !$('themes').hidden; drawThemes(); };
applyLook();
