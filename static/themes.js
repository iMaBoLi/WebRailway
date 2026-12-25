/* Appearance, remembered in this browser: colors, chat background, text size, shapes, motion. */
const ACCENTS = {emerald: ['#2ee6b6', '#38c6f4'], ocean: ['#38bdf8', '#6366f1'], sunset: ['#fb923c', '#f43f5e'], rose: ['#fb7185', '#f472b6'],
  gold: ['#facc15', '#fb923c'], crimson: ['#f87171', '#fb923c'], lime: ['#a3e635', '#2dd4bf'], mono: ['#e2e8f0', '#94a3b8'],
  violet: ['#a78bfa', '#e879f9'], cyber: ['#22d3ee', '#f0abfc'], fire: ['#ff5a36', '#ffc83d'], candy: ['#ff6ad5', '#6ee7ff']};
const BACKGROUNDS = {none: 'None', aurora: '🌌 Aurora', stars: '✨ Stars', snow: '❄️ Snow', rain: '🌧 Rain', bubbles: '🫧 Bubbles',
  hearts: '💖 Hearts', fire: '🔥 Embers', matrix: '🟩 Matrix', waves: '🌊 Waves', grid: '🕸 Neon grid', image: '🖼 My picture'};
const look = Object.assign({accent: localStorage.accent || 'emerald', custom: ['#7c3aed', '#06b6d4'], bg: 'none', strength: 60,
  size: 14, shape: 'round', motion: true, train: true}, JSON.parse(localStorage.look || '{}'));
const root = document.documentElement;
const sky = el('canvas');
sky.id = 'sky';
document.body.prepend(sky);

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
  root.style.setProperty('--strength', look.strength / 100);
  root.dataset.bg = look.bg;
  root.dataset.shape = look.shape;
  root.dataset.motion = look.motion ? 'on' : 'off';
  root.dataset.train = look.train ? 'on' : 'off';
  const picture = localStorage.picture;
  root.style.setProperty('--picture', picture ? `url("${picture}")` : 'none');
  particles();
}

let drops = [], frame = 0;
const MOVING = {stars: '✦', snow: '•', rain: '|', bubbles: '○', hearts: '♥', fire: '•', matrix: '01'};
function particles() {
  cancelAnimationFrame(frame);
  const ctx = sky.getContext('2d'), kind = look.bg;
  sky.width = innerWidth; sky.height = innerHeight;
  ctx.clearRect(0, 0, sky.width, sky.height);
  if (!MOVING[kind]) return;
  drops = [...Array(innerWidth < 700 ? 45 : 110)].map(() => ({x: Math.random() * sky.width, y: Math.random() * sky.height,
    s: 8 + Math.random() * 16, v: .3 + Math.random(), p: Math.random() * 6}));
  const still = !look.motion || matchMedia('(prefers-reduced-motion:reduce)').matches;
  const draw = () => {
    ctx.clearRect(0, 0, sky.width, sky.height);
    const color = {snow: '#dbeafe', hearts: '#fb7185', fire: '#fb923c', matrix: '#22c55e'}[kind]
      || getComputedStyle(root).getPropertyValue('--accent2').trim();
    ctx.fillStyle = color.startsWith('#') ? color : '#38c6f4';
    for (const d of drops) {
      const up = ['bubbles', 'hearts', 'fire'].includes(kind);
      const speed = {rain: 9, matrix: 3, stars: .08}[kind] || 1;
      d.y += (up ? -1 : 1) * d.v * speed;
      d.p += .02;
      d.x += kind === 'rain' || kind === 'matrix' ? 0 : Math.sin(d.p) * .4;
      if (d.y > sky.height + 20) d.y = -20;
      if (d.y < -20) d.y = sky.height + 20;
      ctx.globalAlpha = kind === 'stars' ? .3 + .7 * Math.abs(Math.sin(d.p * 2)) : .75;
      ctx.font = d.s + 'px monospace';
      ctx.fillText(kind === 'matrix' ? MOVING.matrix[Math.floor(d.p * 4) % 2] : MOVING[kind], d.x, d.y);
    }
    if (!still) frame = requestAnimationFrame(draw);
  };
  draw();
}
addEventListener('resize', particles);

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
  const file = el('input');
  file.type = 'file'; file.accept = 'image/*'; file.hidden = true;
  file.onchange = async () => {
    try { // scaled down so that it fits in the browser's storage
      const bitmap = await createImageBitmap(file.files[0]), canvas = el('canvas');
      const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
      canvas.width = bitmap.width * scale; canvas.height = bitmap.height * scale;
      canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      localStorage.picture = canvas.toDataURL('image/jpeg', .8);
      change({bg: 'image'});
    } catch { note('This picture cannot be used.'); }
  };
  const swatches = el('div', 'swatches', ...Object.entries(ACCENTS).map(([id, [a, b]]) => {
    const s = btn('', () => change({accent: id}), look.accent === id ? 'on' : '');
    s.style.background = `linear-gradient(130deg,${a},${b})`;
    s.title = id;
    s.setAttribute('aria-label', id);
    return s;
  }));
  $('themes').replaceChildren(
    el('div', 'drawerhead', el('b', 'grow', 'Themes'), btn('✕', () => $('themes').hidden = true, 'ghost')),
    btn('🌓 Light / Dark', () => { root.dataset.theme = localStorage.theme = root.dataset.theme === 'dark' ? 'light' : 'dark'; applyLook(); }),
    el('small', 'muted', 'Color'), swatches,
    el('div', 'row', el('span', 'grow', 'My own colors'), ...colors),
    el('small', 'muted', 'Chat background'), choices(BACKGROUNDS, 'bg'),
    el('div', 'row', btn('Upload a picture', () => file.click()),
      localStorage.picture ? btn('Remove picture', () => { localStorage.removeItem('picture'); change({bg: 'none'}); }, 'danger') : null), file,
    range('Background strength', 'strength', 10, 100),
    range('Text size', 'size', 12, 19),
    el('small', 'muted', 'Shape'), choices({round: 'Round', square: 'Sharp', glass: 'Glass'}, 'shape'),
    check('Animations', 'motion'), check('Header train', 'train'));
}
$('theme').onclick = () => { $('themes').hidden = !$('themes').hidden; drawThemes(); };
applyLook();
