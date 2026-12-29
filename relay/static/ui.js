import { icons } from './icons.js';

export const $ = (selector) => document.querySelector(selector);
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? '' : v);
  }
  node.append(...children.flat(Infinity).filter((c) => c != null && c !== false));
  return node;
}
export const div = (cls, ...items) => el('div', { class: cls }, ...items);
export const span = (cls, ...items) => el('span', { class: cls }, ...items);
export const small = (...items) => el('small', {}, ...items);
export const strong = (...items) => el('strong', {}, ...items);
export const heading = (level, ...items) => el('h' + level, {}, ...items);
export function icon(name, size = 17) {
  const svg = (tag, attrs) => {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  const graphic = svg('svg', {
    width: size,
    height: size,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
    'stroke-width': 1.8,
    'aria-hidden': true,
  });
  for (const [tag, attrs] of icons[name]) graphic.append(svg(tag, attrs));
  return graphic;
}
export function btn(label, action, cls = '', glyph = '', attrs = {}) {
  return el('button', { type: 'button', class: cls, onclick: action, ...attrs }, glyph && icon(glyph), label);
}
export const ib = (label, glyph, action, cls = 'icon') =>
  btn('', action, cls, glyph, { 'aria-label': label, title: label });

export const logo = () =>
  div('logo', el('img', { src: '/static/mark.svg', alt: '', width: 33, height: 33 }), 'Relay');
export const pad = (n) => String(n).padStart(2, '0');
export const dayKey = (d) => [d.getFullYear(), pad(d.getMonth() + 1), pad(d.getDate())].join('-');
export const today = () => dayKey(new Date());
export const day = (str) => new Date(str + 'T12:00');
export const pretty = (d, opts = { month: 'short', day: 'numeric', year: 'numeric' }) =>
  d.toLocaleDateString('en-US', opts);
export const time = (d) => new Date(d).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
export const lower = (s) => s.toLocaleLowerCase();
export const initials = (s) =>
  s
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => Array.from(w)[0])
    .join('')
    .toUpperCase();
export const avatar = (s) => span('avatar color' + ((s.charCodeAt(0) + s.length) % 6), initials(s));
export const stateLabels = {
  pending: 'Awaiting approval',
  failed: 'Failed',
  applied: 'Applied',
  planning: 'Planning',
  rejected: 'Rejected',
};
export const badge = (s) => span('badge ' + lower(s).replaceAll(' ', '-'), span('dot'), stateLabels[s] || s);
export const priority = (s) => span('priority ' + lower(s), span('bars', el('i'), el('i'), el('i')), s);
export const blank = (symbol, title, text, action = null) =>
  div('blank', icon(symbol, 32), heading(3, title), small(text), action);
export const dialog = $('dialog');
export const close = () => dialog.close();
export function modal(title, body, cls = '') {
  dialog.className = cls;
  dialog.replaceChildren(
    div('modal-top', el('h2', { id: 'dialog-title' }, title), ib('Close', 'X', close)),
    body,
  );
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
dialog.addEventListener('click', (e) => {
  if (e.target !== dialog) return;
  const r = dialog.getBoundingClientRect();
  if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) close();
});
let timer;
export function notify(text, error = false) {
  const box = $('#notice');
  box.replaceChildren(icon(error ? 'TriangleAlert' : 'CircleCheck'), text);
  box.className = error ? 'bad' : 'good';
  clearTimeout(timer);
  timer = setTimeout(() => {
    box.className = '';
    box.replaceChildren();
  }, 3750);
}
export function options(entries, value) {
  return entries.map((item) => {
    const [id, label] = Array.isArray(item) ? item : [item, item];
    return el('option', { value: id, selected: value === id }, label);
  });
}
export function field(label, name, value = '', opts = {}) {
  const { choices, wide, multiline, optional, ...attributes } = opts;
  const props = { name, required: !optional, ...attributes };
  let control;
  if (choices) control = el('select', props, options(choices, value));
  else if (multiline) control = el('textarea', { ...props, rows: 3 }, value);
  else control = el('input', { ...props, value });
  return el('label', { class: wide ? 'wide' : '' }, span('label', label), control);
}
export const errorBox = () => div('error');
export async function submit(form, action) {
  const button = form.querySelector('[type=submit]');
  const error = form.querySelector('.error');
  if (button.disabled) return;
  button.disabled = true;
  error.textContent = '';
  try {
    await action();
  } catch (e) {
    error.textContent = e.message;
    error.setAttribute('role', 'alert');
  } finally {
    button.disabled = false;
  }
}
