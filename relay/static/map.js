import { div, el, btn, ib, span, strong, small, icon } from './ui.js';

// Broad sample centers in Portland, Oregon. No contact field, user coordinates,
// browser location or address can be interpolated into a tile request.
const centers = new Map([
  ['Pearl District', [45.5297, -122.6835]],
  ['Old Town', [45.524, -122.671]],
  ['Downtown', [45.516, -122.679]],
  ['Goose Hollow', [45.519, -122.696]],
  ['South Waterfront', [45.494, -122.67]],
  ['Lloyd District', [45.532, -122.656]],
  ['Kerns', [45.526, -122.637]],
  ['Buckman', [45.516, -122.65]],
  ['Hosford-Abernethy', [45.505, -122.648]],
  ['Northwest District', [45.534, -122.701]],
]);
export const areas = Array.from(centers.keys()).sort();

function project([lat, lng], zoom) {
  const width = 256 * 2 ** zoom;
  const y = Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI;
  return [width * (lng / 360 + 0.5), width * (1 - y) / 2];
}

function position(node, x, y) {
  node.style.left = Math.round(x) + 'px';
  node.style.top = Math.round(y) + 'px';
  return node;
}

const offline = new Set();

// One observer for all mounted maps. Unmounting or closing the dialog stops
// observation. No fetches for the hidden job pane on small displays.
const redraw = new ResizeObserver((entries) => {
  for (const { target } of entries) {
    if (!target.isConnected) redraw.unobserve(target);
    else if (target.clientWidth && target.clientHeight) target.scheduleDraw();
  }
});
const visibility = new IntersectionObserver((entries) => {
  for (const { target, isIntersecting } of entries) {
    if (!target.isConnected) visibility.unobserve(target);
    target.visible = isIntersecting;
    if (isIntersecting) target.scheduleDraw();
  }
});
export function stopMaps(root = document) {
  for (const view of root.querySelectorAll('.area-map')) {
    redraw.unobserve(view);
    visibility.unobserve(view);
    view.dispose?.();
  }
}

export function makeMap({ provider, selected, locations, choose, overview = false }) {
  const map = el('section', { class: 'area-map', 'aria-label': 'Approximate service areas' });
  const layer = div('raster');
  const marks = div('marks');
  const status = el('div', { class: 'map-status', role: 'status' });
  const zoom = div('zoom');
  const report = () => {
    if (provider.error) return 'Map settings unavailable';
    if (!provider.template) return 'Map provider turned off';
    if (!locations.length) return 'No service area selected';
    return '';
  };
  if (report()) {
    status.append(icon('MapPin', 22), strong(report()),
      small(!locations.length ? 'Choose an area in the customer record.' : 'Job details are still available.'));
    map.append(status);
    return map;
  }
  const link = el('a', { href: provider.copyright, class: 'attribution',
    target: '_blank', rel: 'noopener noreferrer' }, provider.credit);
  map.append(layer, marks, status, zoom, link);

  let sequence = 0, deadline, debounce, last = '', level, center;
  const initial = () => {
    level = overview && locations.length > 1 ? (map.clientHeight >= 470 && map.clientWidth > 490 ? 13 : 12) : 14;
    center = overview && locations.length > 1 ? [45.514, -122.669] : centers.get(locations[0].area);
  };
  function offlineMessage() {
    ++sequence;
    clearTimeout(deadline);
    layer.replaceChildren();
    marks.replaceChildren();
    zoom.hidden = true;
    map.dataset.state = 'failed';
    status.replaceChildren(strong('Map unavailable'), small('Tiles could not load. Job details are still available.'),
      btn('Retry map', () => {
        offline.delete(provider.template);
        last = '';
        draw();
      }, 'outline', 'RotateCcw'));
  }
  function draw() {
    const w = map.clientWidth, h = map.clientHeight;
    if (!w || !h || !map.isConnected || !map.visible) return;
    if (offline.has(provider.template)) return offlineMessage();
    if (!center) initial();
    const key = [w, h, level, center].join(':');
    if (last === key) return;
    last = key;
    const ticket = ++sequence;
    clearTimeout(deadline);
    map.dataset.state = 'loading';
    status.replaceChildren('Loading map…');
    marks.replaceChildren();
    const [cx, cy] = project(center, level);
    const left = Math.round(cx - w / 2), top = Math.round(cy - h / 2);
    const tiles = [];
    // Only tiles intersecting this visible viewport. Ordinary image loads
    // preserve the browser cache, default user agent and request validators.
    for (let x = Math.floor(left / 256); x * 256 < left + w; x++) {
      for (let y = Math.floor(top / 256); y * 256 < top + h; y++) {
        const src = provider.template.replace('{z}', level).replace('{x}', x).replace('{y}', y);
        const image = el('img', { alt: '', width: 256, height: 256, decoding: 'async',
          referrerpolicy: 'origin', crossorigin: 'anonymous', draggable: 'false' });
        tiles.push({ image: position(image, x * 256 - left, y * 256 - top), src });
      }
    }
    layer.replaceChildren(...tiles.map(t => t.image));
    zoom.hidden = false;
    const change = (by) => {
      level = Math.max(12, Math.min(16, level + by));
      draw();
    };
    const plus = ib('Zoom in', 'Plus', () => change(1));
    const minus = ib('Zoom out', 'Minus', () => change(-1));
    plus.disabled = level === 16;
    minus.disabled = level === 12;
    zoom.replaceChildren(plus, minus);
    if (overview) zoom.append(ib('Fit areas', 'MapPinned', () => { initial(); draw(); }));
    const failed = () => {
      if (ticket !== sequence || !map.isConnected || !map.visible) return;
      offline.add(provider.template);
      offlineMessage();
    };
    let pending = tiles.length;
    deadline = setTimeout(failed, 10000);
    for (const { image, src } of tiles) {
      image.onerror = failed;
      image.onload = () => {
        if (ticket !== sequence || !map.isConnected) return;
        if (image.naturalWidth !== 256 || image.naturalHeight !== 256) return failed();
        if (--pending > 0) return;
        clearTimeout(deadline);
        map.dataset.state = 'ready';
        status.replaceChildren();
        for (const [i, location] of locations.entries()) {
          const [x, y] = project(centers.get(location.area), level);
          const title = location.area + ' · ' + location.count + (location.count === 1 ? ' visit' : ' visits');
          const pin = overview
            ? btn(String(i + 1), () => {
                center = centers.get(location.area);
                choose(location.area);
                for (const other of marks.children) other.classList.toggle('current', other === pin);
              }, 'point', '', { 'aria-label': title, title })
            : span('point site-pin', icon('Wrench', 17));
          pin.classList.toggle('current', selected === location.area);
          marks.append(position(pin, x - left, y - top));
        }
      };
      image.src = src;
    }
  }
  map.scheduleDraw = () => {
    clearTimeout(debounce);
    debounce = setTimeout(draw, 110);
  };
  map.dispose = () => {
    ++sequence;
    clearTimeout(deadline);
    clearTimeout(debounce);
    map.visible = false;
  };
  visibility.observe(map);
  redraw.observe(map);
  return map;
}
