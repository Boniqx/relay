import { areas, makeMap, stopMaps } from './map.js';
import {
  $,
  el,
  div,
  span,
  small,
  strong,
  heading,
  icon,
  btn,
  ib,
  logo,
  dayKey,
  today,
  day,
  pretty,
  time,
  lower,
  avatar,
  badge,
  priority,
  blank,
  dialog,
  close,
  modal,
  notify,
  options,
  field,
  errorBox,
  submit,
  stateLabels,
} from './ui.js';

const app = $('#app');
dialog.addEventListener('close', () => stopMaps(dialog));
const labels = { jobs: 'job', customers: 'customer', parts: 'part', runs: 'run' };
const pages = {
  jobs: 'Dispatch board',
  customers: 'Customers',
  parts: 'Parts inventory',
  runs: 'Planner runs',
};
const statuses = ['Scheduled', 'In progress', 'On hold', 'Completed'];
const priorities = ['Urgent', 'High', 'Normal', 'Low'];
const compact = window.matchMedia('(max-width: 1000px)');
const emptyFilters = () => ({ q: '', status: '', priority: '', technician: '', sort: 'time', scope: '', queue: '', area: '' });
let user,
  data,
  section = 'jobs',
  date = today(),
  filters = emptyFilters(),
  chosen,
  mobileDetail = false;
let requestKeys = new Map(),
  revision = 0;
const byId = (type, id) => data[type].find((row) => row.id === id);
const customer = (job) => byId('customers', job.customer_id);
const required = (job) => byId('parts', job.part_id);
const canPlan = (job) => ['Scheduled', 'On hold'].includes(job.status);
const coordLabel = (name) => (name === 'redis' ? 'Redis' : 'Single process');

async function api(path, method = 'GET', body, headers = {}) {
  let res;
  try {
    res = await fetch('/api/' + path, {
      method,
      headers: {
        ...(body ? { 'Content-Type': 'application/json' } : {}),
        ...(user && method !== 'GET' ? { 'X-CSRF-Token': user.csrf } : {}),
        ...headers,
      },
      body: body ? JSON.stringify(body) : undefined,
      cache: 'no-store',
    });
  } catch {
    throw new Error('Desk unavailable. Check the local server and try again.');
  }
  if (res.status === 204) return;
  const json = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && user && path !== 'login') {
      reset();
      login('Session expired. Sign in again.');
    }
    throw Object.assign(
      new Error(typeof json.detail === 'string' ? json.detail : 'Unable to complete that request.'),
      { status: res.status },
    );
  }
  return json;
}
function reset() {
  revision++;
  user = data = chosen = null;
  section = 'jobs';
  filters = emptyFilters();
  date = today();
  mobileDetail = false;
  requestKeys.clear();
  close();
}
async function load() {
  const ticket = ++revision;
  const rows = await Promise.all([
    ...Object.keys(labels).map(async (kind) => [kind, await api(kind)]),
    api('map').then((config) => ['map', config]).catch(() => ['map', { error: true }]),
    api('runs/modes').then((modes) => ['modes', modes]),
  ]);
  if (ticket !== revision || !user) return false;
  const firstLoad = !data;
  data = Object.fromEntries(rows);
  // Keep older persistent demos useful after the original schedule rolls over.
  if (firstLoad && data.jobs.length && !data.jobs.some((j) => j.scheduled_at.startsWith(date))) date = '';
  render();
  return true;
}
async function refresh() {
  try {
    if (await load()) notify('Desk refreshed');
  } catch (e) {
    notify(e.message, true);
  }
}
function login(message = '') {
  stopMaps(app);
  document.title = 'Sign in · Relay';
  const pass = field('Passphrase', 'password', '', {
    type: 'password',
    autocomplete: 'current-password',
    maxlength: 256,
    placeholder: 'Enter your passphrase',
    'aria-label': 'Passphrase',
  });
  const input = pass.querySelector('input');
  const toggle = ib('Show passphrase', 'Eye', () => {
    const reveal = input.type === 'password';
    input.type = reveal ? 'text' : 'password';
    toggle.replaceChildren(icon(reveal ? 'EyeOff' : 'Eye'));
    toggle.title = reveal ? 'Hide passphrase' : 'Show passphrase';
    toggle.setAttribute('aria-label', toggle.title);
  });
  pass.append(toggle);
  const form = el(
    'form',
    { class: 'login-form' },
    logo(),
    heading(1, 'Sign in to Relay'),
    el('p', {}, 'Manage visits, inventory and dispatch plans.'),
    field('Email', 'email', 'alex@relay.example', {
      type: 'email',
      autocomplete: 'username',
      maxlength: 254,
    }),
    pass,
    div('error', message),
    el('button', { class: 'primary', type: 'submit' }, 'Sign in', icon('ArrowRight')),
    div(
      'login-note',
      icon('LockKeyhole', 16),
      span('', 'Private workspace with synthetic records. Use the temporary passphrase from your local launch.'),
    ),
  );
  form.onsubmit = (e) => {
    e.preventDefault();
    submit(form, async () => {
      user = await api('login', 'POST', Object.fromEntries(new FormData(form)));
      input.value = '';
      await load();
    });
  };
  app.replaceChildren(
    div(
      'sign-in',
      div('access', form),
      div('art',
        el('img', { src: '/static/condenser.svg', alt: '', width: 700, height: 610 }),
      ),
    ),
  );
}
function go(kind, extra = {}) {
  section = kind;
  chosen = null;
  mobileDetail = false;
  filters = { ...emptyFilters(), ...extra };
  close();
  render();
  window.scrollTo(0, 0);
}
function profile() {
  modal(
    'Your desk',
    div(
      'body-content',
      div('person', avatar(user.name), div('', strong(user.name), small(user.email))),
      line('Database', 'SQLite · synthetic data'),
      line('Default planner', 'Rule-based simulation'),
      line('OpenAI', data.modes.openai ? 'Opt-in for eligible jobs' : 'Disabled'),
      line('Map', data.map.credit || (data.map.error ? 'Settings unavailable' : 'Turned off')),
      line('Coordination', coordLabel(user.coordinator)),
      small('Service areas are approximate. Only public map tiles load externally. No addresses are geocoded or technicians contacted.'),
      small('Planning uses deterministic rules by default. Remote model inference is unverified.'),
      btn(
        'Sign out',
        async () => {
          try {
            await api('logout', 'POST');
            reset();
            login();
          } catch (e) {
            close();
            notify(e.message, true);
          }
        },
        'outline',
        'LogOut',
      ),
    ),
  );
}
function nav() {
  const items = [
    ['jobs', 'Dispatch', 'CalendarDays'],
    ['customers', 'Customers', 'Users'],
    ['parts', 'Parts', 'Package'],
    ['runs', 'Planner runs', 'Waypoints'],
  ];
  const pending = data.runs.filter((r) => r.status === 'pending').length;
  return el(
    'header',
    {},
    div(
      'topbar',
      logo(),
      el(
        'nav',
        { 'aria-label': 'Workspace' },
        items.map(([key, text, symbol]) =>
          btn(
            [text, key === 'runs' && pending > 0 ? span('count', pending) : null],
            () => go(key),
            'nav-item',
            symbol,
            { 'aria-current': key === section ? 'page' : null },
          ),
        ),
      ),
      div(
        'account',
        span('local', icon('Layers3', 15), 'Synthetic data'),
        ib('Refresh desk', 'RefreshCw', refresh),
        btn([avatar(user.name), icon('ChevronDown', 14)], profile, 'profile', '', {
          'aria-label': 'Your desk',
        }),
      ),
    ),
  );
}
function moveDate(value) {
  date = value;
  chosen = null;
  filters = emptyFilters();
  mobileDetail = false;
  render();
}
function stepDate(n) {
  const d = day(date || today());
  d.setDate(d.getDate() + n);
  if (d.getFullYear() >= 1 && d.getFullYear() <= 9999) moveDate(dayKey(d));
}
function calendar() {
  const form = el(
    'form',
    { class: 'body-content' },
    field('Visit date', 'date', date || today(), { type: 'date', min: '0001-01-01', max: '9999-12-31' }),
    div(
      'actions',
      btn(
        'All dates',
        () => {
          close();
          moveDate('');
        },
        'plain',
      ),
      btn(
        'Today',
        () => {
          close();
          moveDate(today());
        },
        'outline',
      ),
      el('button', { type: 'submit', class: 'primary' }, 'Show jobs'),
    ),
  );
  form.onsubmit = (e) => {
    e.preventDefault();
    close();
    moveDate(form.elements.date.value);
  };
  modal('Choose a date', form);
}
function head() {
  const jobs = section === 'jobs';
  return div(
    'head',
    heading(1, pages[section]),
    jobs
      ? div(
          'datebar',
          ib('Previous day', 'ChevronLeft', () => stepDate(-1)),
          btn(
            date
              ? pretty(day(date), { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
              : 'All dates',
            calendar,
            'calendar',
            'CalendarDays',
            { 'aria-label': 'Choose date' },
          ),
          ib('Next day', 'ChevronRight', () => stepDate(1)),
          date !== today() && btn('Today', () => moveDate(today()), 'today'),
        )
      : null,
    jobs && btn('Area map', showMap, 'outline area-button', 'MapPinned'),
    section === 'runs'
      ? span('run-mode', icon('Waypoints'), 'Rule-based simulation by default')
      : btn('New ' + labels[section], () => edit(section), 'primary', 'Plus'),
  );
}
function render() {
  document.title = pages[section] + ' · Relay';
  stopMaps(app);
  app.replaceChildren(nav(), el('main', {}, head(), div('workspace')));
  workspace();
}
function workspace() {
  const area = $('.workspace');
  stopMaps(area);
  area.replaceChildren();
  const search = el('input', {
    type: 'search',
    'aria-label': 'Search ' + section,
    placeholder:
      section === 'jobs' && !compact.matches
        ? 'Search jobs, customers, technicians…'
        : 'Search ' + section + '…',
    value: filters.q,
    maxlength: 120,
  });
  search.oninput = () => {
    filters.q = search.value;
    chosen = null;
    populate();
  };
  const tool = div('tools', div('search', icon('Search', 18), search));
  if (section === 'jobs') {
    const n = Number(!!filters.priority) + Number(!!filters.technician) + Number(!!filters.area);
    tool.append(
      btn(
        ['Filters', n ? span('count', n) : null],
        showFilters,
        'outline' + (n ? ' active' : ''),
        'SlidersHorizontal',
      ),
      btn(
        [filters.sort === 'time' ? 'Time' : 'Priority', icon('ChevronDown', 14)],
        chooseSort,
        'outline sort',
        'ArrowDownUp',
        { 'aria-label': 'Sort jobs' },
      ),
    );
  } else if (section === 'parts' || section === 'runs') {
    const items =
      section === 'parts'
        ? [['', 'All stock'], 'In stock', 'Low stock', 'Out of stock']
        : [['', 'All statuses'], ...Object.entries(stateLabels)];
    tool.append(
      el(
        'select',
        {
          'aria-label': 'Filter ' + section,
          onchange: (e) => {
            filters.scope = e.target.value;
            populate();
          },
        },
        options(items, filters.scope),
      ),
    );
  }
  const panel = div('panel list-panel', tool, div('results'));
  area.append(panel);
  if (section === 'jobs') area.append(el('aside', { class: 'panel details', 'aria-label': 'Selected job' }));
  populate();
}
function chooseSort() {
  modal(
    'Sort jobs',
    div(
      'body-content',
      ['time', 'priority'].map((key) =>
        btn(
          [
            key === 'time' ? 'Scheduled time' : 'Priority, highest first',
            filters.sort === key ? icon('Check') : null,
          ],
          () => {
            filters.sort = key;
            close();
            workspace();
          },
          'option',
        ),
      ),
    ),
  );
}
function showFilters() {
  const techs = [...new Set(data.jobs.map((j) => j.technician).filter(Boolean))].sort();
  const form = el(
    'form',
    { class: 'body-content' },
    field('Priority', 'priority', filters.priority, {
      optional: true,
      choices: [['', 'All priorities'], ...priorities],
    }),
    field('Service area', 'area', filters.area, {
      optional: true,
      choices: [['', 'All areas'], ['-', 'No area assigned'], ...areas],
    }),
    field('Technician', 'technician', filters.technician, {
      optional: true,
      choices: [['', 'Everyone'], ['-', 'Unassigned'], ...techs],
    }),
    div(
      'actions',
      btn(
        'Clear filters',
        () => {
          filters.area = filters.priority = filters.technician = filters.queue = '';
          close();
          workspace();
        },
        'plain',
      ),
      el('button', { type: 'submit', class: 'primary' }, 'Apply filters'),
    ),
  );
  form.onsubmit = (e) => {
    e.preventDefault();
    Object.assign(filters, Object.fromEntries(new FormData(form)));
    chosen = null;
    close();
    workspace();
  };
  modal('Filter jobs', form);
}
const matches = (...words) => lower(words.join(' ')).includes(lower(filters.q.trim()));
function jobsForDay() {
  return data.jobs
    .filter(
      (j) =>
        (!date || j.scheduled_at.startsWith(date)) &&
        (!filters.priority || j.priority === filters.priority) &&
        (!filters.technician || (j.technician || '-') === filters.technician) &&
        (!filters.area || (customer(j)?.area || '-') === filters.area) &&
        matches(j.title, '#' + j.number, customer(j)?.name, customer(j)?.area, j.technician, j.notes, required(j)?.sku),
    )
    .sort(
      (a, b) =>
        (filters.sort === 'priority' ? priorities.indexOf(a.priority) - priorities.indexOf(b.priority) : 0) ||
        a.scheduled_at.localeCompare(b.scheduled_at) ||
        a.number - b.number,
    );
}
const queues = [
  ['short', 'Short on parts', 'Package', (j) => canPlan(j) && required(j)?.stock < j.quantity],
  ['unassigned', 'Unassigned', 'UserRound', (j) => j.status !== 'Completed' && !j.technician],
  ['waiting', 'For approval', 'ClipboardCheck', (j) => data.runs.some((r) => r.job_id === j.id && r.status === 'pending')],
];
function visibleJobs(pool) {
  const queue = queues.find(([key]) => filters.queue === key);
  return pool.filter((j) => (!filters.status || j.status === filters.status) && (!queue || queue[3](j)));
}
function queueStrip(pool) {
  return div('queue-strip',
    queues.map(([key, label, symbol, test]) => {
      const count = pool.filter(test).length;
      return btn([label, span('count', count)], () => {
        filters.queue = filters.queue === key ? '' : key;
        filters.status = '';
        mobileDetail = false;
        chosen = null;
        populate();
      }, 'queue-button', symbol, { 'aria-pressed': String(key === filters.queue) });
    }),
  );
}
function populate() {
  const results = $('.results');
  results.replaceChildren();
  if (section !== 'jobs') return directory(results);
  const pool = jobsForDay(),
    rows = visibleJobs(pool);
  const toolbar = $('.list-panel .tools');
  $('.queue-strip')?.remove();
  toolbar.after(queueStrip(pool));
  const active = rows.find((j) => j.id === chosen) || rows[0];
  chosen = active?.id;
  const tabs = div(
    'tabs',
    ...['', ...statuses].map((key) =>
      btn(
        [key || 'All jobs', span('count', pool.filter((j) => !key || j.status === key).length)],
        () => {
          filters.queue = '';
          filters.status = key;
          chosen = null;
          populate();
        },
        'tab',
        '',
        { 'aria-pressed': String(!filters.queue && filters.status === key) },
      ),
    ),
  );
  results.append(tabs);
  if (filters.status) {
    const current = tabs.querySelector('[aria-pressed=true]');
    tabs.scrollLeft = current.getBoundingClientRect().left - tabs.getBoundingClientRect().left - 15;
  }
  if (rows.length) {
    results.append(
      div(
        'grid-row heading',
        ...['Time', 'Job / Customer', 'Technician', 'Priority', 'Status'].map((x) => span('', x)),
      ),
    );
    const list = div('job-list');
    for (const j of rows) {
      const [clock, period] = time(j.scheduled_at).split(' ');
      list.append(
        btn(
          [
            div(
              'clock',
              date ? null : small(pretty(new Date(j.scheduled_at), { month: 'short', day: 'numeric' })),
              clock,
              span('ampm', period),
            ),
            div('job-name', strong(j.title), small('#' + j.number + ' · ' + (customer(j)?.name || 'Customer unavailable'))),
            span(
              'tech',
              j.technician ? avatar(j.technician) : icon('UserRound'),
              span('tech-name', j.technician || 'Unassigned'),
            ),
            priority(j.priority),
            badge(j.status),
          ],
          () => selectJob(j),
          'grid-row job-row',
          '',
          { 'aria-pressed': String(j.id === chosen), 'data-number': j.number },
        ),
      );
    }
    results.append(list);
  } else {
    results.append(
      blank(
        'CalendarDays',
        'No matching jobs',
        'Try another date or clear your filters.',
        btn('Clear filters', () => { filters = emptyFilters(); workspace(); }, 'outline'),

      ),
    );
  }
  const aside = $('.details');
  stopMaps(aside);
  aside.replaceChildren(
    active
      ? detail(active, rows)
      : blank('ClipboardList', 'No job selected', 'Select a visit to see its details.'),
  );
  $('.workspace').classList.toggle('open-detail', !!active && mobileDetail);
}
function selectJob(j) {
  chosen = j.id;
  mobileDetail = compact.matches;
  populate();
  if (mobileDetail) window.scrollTo(0, 0);
  else $('.job-row[aria-pressed=true]')?.focus({ preventScroll: true });
}
function map(j) {
  const area = customer(j)?.area;
  return div('locator',
    makeMap({ provider: data.map, locations: area ? [{ area, count: 1 }] : [], selected: area }),
    div('location-name', icon('MapPin', 15), span('', area || 'No area assigned'), small('Approximate area')),
  );
}
function showMap() {
  const rows = visibleJobs(jobsForDay());
  if (!rows.length) {
    return modal('Service areas', blank('MapPinned', 'No matching visits', 'Update your filters or choose another date.'));
  }
  const groups = new Map();
  for (const row of rows) {
    const name = customer(row)?.area || '';
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(row);
  }
  const locations = [...groups.entries()].filter(([a]) => !!a).map(([area, items]) => ({ area, count: items.length }));
  const selected = customer(rows.find(j => j.id === chosen) || rows[0])?.area;
  const list = div('places');
  const choose = (area) => {
    for (const node of list.children) {
      const current = node.dataset.area === area;
      node.classList.toggle('marked', current);
      if (current) node.scrollIntoView({ block: 'nearest', behavior: 'instant' });
    }
  };
  const chart = makeMap({ provider: data.map, selected, locations, choose, overview: true });
  for (const [i, {area}] of [...locations, ...(groups.has('') ? [{area: ''}] : [])].entries()) {
    list.append(el('section', { class: 'place' + (area === selected ? ' marked' : ''), 'data-area': area },
      div('place-head', span('index', area ? i + 1 : '–'), strong(area || 'No area assigned')),
      groups.get(area).map(job =>
        btn([div('stack', strong(customer(job)?.name), small(time(job.scheduled_at) + ' · #' + job.number + ' · ' + job.title)),
          icon('ChevronRight', 16)], () => {
          close();
          selectJob(job);
          if (!compact.matches) $('.job-row[aria-pressed=true]')?.scrollIntoView({block:'nearest'});
        }, 'place-job')),
    ));
  }
  modal('Service areas', div('area-view',
    div('area-explainer', strong('Portland, OR'), small('Approximate neighborhoods for the filtered visits. Select a job to open it.')),
    div('atlas', chart, list)), 'atlas-dialog');
}
function line(label, value) {
  return div('pair', small(label), strong(value));
}
function inference(r) {
  if (r.mode === 'simulation') return 'Deterministic rules · no AI inference';
  if (r.inference === 'fixture') return 'Simulated response · no AI inference';
  if (r.live_inference) return 'Live inference · validated response';
  return 'Live inference unconfirmed';
}
function attempt(r) {
  return r.mode === 'openai' ? 'Single attempt' : 'Attempt ' + r.attempt + ' of 3';
}
function planOptions(j, run) {
  if (run) return div(
    'plan-action',
    btn('Review plan', () => viewRun(run), 'primary', 'Waypoints'),
    small(inference(run)),
  );
  const scoped = [1041, 1044].includes(j.number) && j.version === 1 && required(j)?.version === 1;
  const enabled = data.modes.openai && scoped;
  const select = el(
    'select',
    { 'aria-label': 'Planning mode', autocomplete: 'off' },
    el('option', { value: 'simulation' }, 'Rule-based simulation'),
    el('option', { value: 'openai', disabled: !enabled },
      enabled ? 'OpenAI · synthetic run' : 'OpenAI · unavailable'),
  );
  const hint = small();
  const change = () => {
    hint.textContent = select.value === 'openai'
      ? 'Up to 3 requests to OpenAI · approval required'
      : data.modes.openai && !scoped ? 'OpenAI requires an untouched #1041 or #1044.'
          : 'No AI inference. Review changes before applying.';
  };
  select.addEventListener('change', change);
  change();
  return div(
    'plan-action',
    select,
    btn('Plan dispatch', startPlan(j, select), 'primary', 'Waypoints'),
    hint,
  );
}
function confirmModel(mode, number) {
  if (mode === 'simulation') return true;
  if (mode !== 'openai') return false;
  const target = 'OpenAI (up to 3 requests, quota or fees may apply)';
  return window.confirm('Confirm job #' + number + ' is synthetic. Send status, priority, quantity and stock to ' +
    target + ' for this run? Changes still require approval.');
}
function detail(j, rows) {
  const site = customer(j),
    part = required(j);
  const history = data.runs.filter((r) => r.job_id === j.id);
  const run = history.find((r) => ['pending', 'planning'].includes(r.status)) || history[0];
  const review = run && ['pending', 'planning'].includes(run.status);
  const actions = div(
    'job-controls',
    ib('Edit job', 'Pencil', () => edit('jobs', j)),
    ib('Delete job', 'Trash2', () => remove('jobs', j), 'icon danger-icon'),
  );
  return div(
    'detail-content',
    btn(
      'Back to jobs',
      () => {
        mobileDetail = false;
        populate();
      },
      'back',
      'ArrowLeft',
    ),
    map(j),
    div(
      'detail-body',
      div('job-id', span('serial', 'Job #' + j.number), badge(j.status), actions),
      heading(2, j.title),
      div(
        'customer-info',
        icon('Building2'),
        div(
          '',
          btn(
            [site?.name || 'Customer unavailable', icon('ArrowUpRight', 14)],
            () => site && edit('customers', site),
            'link',
          ),
          small(site?.address || ''),
        ),
      ),
      div(
        'summary',
        line(
          'Scheduled',
          div(
            'inline',
            icon('Clock3', 16),
            time(j.scheduled_at),
            date ? '' : pretty(new Date(j.scheduled_at), { month: 'short', day: 'numeric' }),
          ),
        ),
        line('Technician', div('inline', j.technician && avatar(j.technician), j.technician || 'Unassigned')),
        line('Priority', priority(j.priority)),
      ),
      div(
        'part-block',
        div('part-icon', icon('Package', 23)),
        div(
          'part-text',
          small('Required part'),
          part
            ? btn([part.name, ' × ' + j.quantity], () => edit('parts', part), 'link')
            : strong('No part selected'),
        ),
        part && span(part.stock >= j.quantity ? 'available' : 'short', part.stock + ' in stock'),
      ),
      j.notes && div('notes', strong('Service notes'), el('p', {}, j.notes)),
      review || canPlan(j)
        ? planOptions(j, review ? run : null)
        : run
          ? btn('View latest run', () => viewRun(run), 'outline', 'History')
          : small('Planning is available for scheduled and on-hold jobs.'),
    ),
  );
}

function stockLabel(p) {
  return p.stock === 0 ? 'Out of stock' : p.stock <= 3 ? 'Low stock' : 'In stock';
}
function directory(results) {
  const isRun = section === 'runs',
    isSite = section === 'customers';
  const headers = isSite
    ? ['Customer', 'Contact', 'Address', 'Jobs']
    : isRun
      ? ['Job', 'Created', 'Attempt', 'Decision']
      : ['Part', 'SKU', 'Available', 'Stock level'];
  const rows = data[section].filter((row) => {
    if (isRun)
      return (
        (!filters.scope || row.status === filters.scope) &&
        matches(row.job_title, '#' + row.number, row.planner, row.id, row.plan?.sku)
      );
    if (isSite) return matches(row.name, row.contact, row.address, row.area, row.phone, row.email);
    return (!filters.scope || stockLabel(row) === filters.scope) && matches(row.name, row.sku);
  });
  if (!rows.length) {
    results.append(
      isRun && !data.runs.length
        ? blank(
            'Waypoints',
            'No plans yet',
            'Open a scheduled or on-hold job and choose Plan dispatch.',
            btn('Open dispatch', () => go('jobs'), 'outline', 'CalendarDays'),
          )
        : blank(
            'Search',
            'No matches',
            'Change your search or filters.',
            btn('Clear search', () => go(section), 'outline'),
          ),
    );
    return;
  }
  results.append(div('directory heading', ...headers.map((h) => span('', h)), span('')));
  for (const r of rows) {
    const jobs = data.jobs.filter((j) => j.customer_id === r.id).length;
    const cells = isSite
      ? [
          div('record', span('tile', icon('Building2', 19)), strong(r.name)),
          div('stack', r.contact || 'No contact', small(r.phone || r.email)),
          div('stack', r.address, r.area && small(r.area)),
          span('', jobs + ' job' + (jobs === 1 ? '' : 's')),
        ]
      : isRun
        ? [
            div(
              'record',
              span('tile', icon('Waypoints', 19)),
              div('stack', strong(r.job_title), small('Job #' + r.number + ' · ' + r.mode)),
            ),
            div('stack', pretty(new Date(r.created_at)), small(time(r.created_at))),
            span('', attempt(r)),
            badge(r.status),
          ]
        : [
            div('record', span('tile', icon('Package', 19)), strong(r.name)),
            span('', r.sku),
            span('', r.stock + ' units'),
            badge(stockLabel(r)),
          ];
    results.append(
      btn(
        [...cells, icon('ChevronRight')],
        () => (isRun ? viewRun(r) : edit(section, r)),
        'directory data-row',
      ),
    );
  }
}
function formFields(kind, row) {
  const r = row || {};
  if (kind === 'customers')
    return [
      field('Customer name', 'name', r.name, { wide: true, maxlength: 120 }),
      field('Service address', 'address', r.address, { wide: true, maxlength: 200 }),
      field('Service area', 'area', r.area || '', {
        optional: true, choices: [['', 'No area assigned'], ...areas],
      }),
      field('Contact name', 'contact', r.contact, { optional: true, maxlength: 80 }),
      field('Email', 'email', r.email, { type: 'email', optional: true, maxlength: 254 }),
      field('Phone', 'phone', r.phone, { type: 'tel', optional: true, maxlength: 30 }),
    ];
  if (kind === 'parts')
    return [
      field('Part name', 'name', r.name, { wide: true, maxlength: 120 }),
      field('SKU', 'sku', r.sku, { maxlength: 40, placeholder: 'e.g. VAL-100' }),
      field('Stock', 'stock', r.stock ?? 0, { type: 'number', min: 0, max: 999999 }),
    ];
  return [
    field('Job title', 'title', r.title, { wide: true, maxlength: 120 }),
    field('Customer', 'customer_id', r.customer_id || '', {
      choices: [['', 'Select customer'], ...data.customers.map((c) => [c.id, c.name])],
    }),
    field('Scheduled for', 'scheduled_at', r.scheduled_at || (date || today()) + 'T09:00', {
      type: 'datetime-local',
      min: '0001-01-01T00:00',
      max: '9999-12-31T23:59',
    }),
    field('Technician', 'technician', r.technician, {
      optional: true,
      wide: true,
      placeholder: 'Unassigned',
      maxlength: 80,
      list: 'tech-list',
    }),
    el(
      'datalist',
      { id: 'tech-list' },
      options([...new Set(data.jobs.map((j) => j.technician).filter(Boolean))]),
    ),
    field('Status', 'status', r.status || 'Scheduled', { choices: statuses }),
    field('Priority', 'priority', r.priority || 'Normal', { choices: priorities }),
    field('Required part', 'part_id', r.part_id || '', {
      optional: true,
      choices: [['', 'No part'], ...data.parts.map((p) => [p.id, p.name + ' · ' + p.sku])],
    }),
    field('Quantity', 'quantity', r.quantity || 0, {
      type: 'number',
      min: r.part_id ? 1 : 0,
      max: 999,
      readonly: !r.part_id,
    }),
    field('Service notes', 'notes', r.notes, {
      multiline: true,
      optional: true,
      wide: true,
      maxlength: 2000,
    }),
  ];
}
function edit(kind, row = null, after = null) {
  const label = labels[kind],
    title = (row ? 'Edit ' : 'New ') + label;
  if (kind === 'jobs' && !data.customers.length) {
    return modal(
      title,
      blank(
        'Users',
        'Add a customer first',
        'Every job needs a service address.',
        btn('New customer', () => edit('customers', null, () => edit('jobs')), 'primary', 'Plus'),
      ),
    );
  }
  const linked = row && kind !== 'jobs'
    ? data.jobs.filter((j) => (kind === 'customers' ? j.customer_id : j.part_id) === row.id) : [];
  const demand = linked.filter(canPlan).reduce((n, j) => n + j.quantity, 0);
  const form = el(
    'form',
    { class: 'edit-form' },
    div('fields', formFields(kind, row)),
    linked.length
      ? div(
          'linked',
          strong('Linked jobs'),
          kind === 'parts' && small(demand + ' units needed across scheduled and on-hold visits. Stock is issued only on approval.'),
          linked.map((j) =>
            btn(['#' + j.number + ' ' + j.title, icon('ArrowUpRight', 15)], () => openJob(j), 'link'),
          ),
        )
      : null,
    kind === 'customers' ? small('Only the service area is mapped. The address stays private.') : null,
    kind === 'jobs' ? div('job-checks', el('div', { class: 'supply', role: 'status' }),
      small('Manual edits update the job only. Use Plan dispatch to issue stock.')) : null,
    errorBox(),
    div(
      'actions',
      row ? btn('Delete ' + label, () => remove(kind, row), 'danger-link', 'Trash2') : null,
      btn('Cancel', close, 'outline'),
      el('button', { type: 'submit', class: 'primary' }, row ? 'Save changes' : 'Create ' + label),
    ),
  );
  if (kind === 'jobs') {
    const quantity = form.elements.quantity;
    const check = () => {
      const part = byId('parts', form.elements.part_id.value);
      const visit = form.elements.scheduled_at.value;
      const tech = lower(form.elements.technician.value.trim());
      const conflict = tech && data.jobs.find((j) => j.id !== row?.id && j.status !== 'Completed' &&
        j.scheduled_at === visit && lower(j.technician) === tech);
      const box = form.querySelector('.supply');
      box.replaceChildren();
      if (conflict && form.elements.status.value !== 'Completed')
        box.append(div('warning', icon('TriangleAlert', 16), 'Same technician and time as job #' + conflict.number + '.'));
      if (part) {
        const shortage = Number(quantity.value) - part.stock;
        box.append(div(shortage > 0 ? 'warning' : 'sufficient', icon('Package', 16),
          part.sku + ' · ' + part.stock + ' available' + (shortage > 0 ? ' · Short by ' + shortage : '')));
      }
    };
    form.addEventListener('input', check);
    check();
    form.elements.part_id.onchange = (e) => {
      const hasPart = !!e.target.value;
      quantity.readOnly = !hasPart;
      quantity.min = hasPart ? 1 : 0;
      quantity.value = hasPart ? Math.max(1, Number(quantity.value)) : 0;
      check();
    };
  }
  form.onsubmit = (e) => {
    e.preventDefault();
    submit(form, async () => {
      const values = Object.fromEntries(new FormData(form));
      if (kind === 'parts') values.stock = Number(values.stock);
      if (kind === 'jobs') {
        values.part_id = values.part_id || null;
        values.quantity = Number(values.quantity);
      }
      if (row) values.version = row.version;
      const saved = await api(kind + (row ? '/' + row.id : ''), row ? 'PUT' : 'POST', values);
      if (!form.isConnected || !dialog.open) {
        await reloadSaved();
        return;
      }
      close();
      if (kind === 'jobs') {
        chosen = saved.id;
        date = saved.scheduled_at.slice(0, 10);
        filters = emptyFilters();
        mobileDetail = compact.matches;
      } else if (section === kind) filters = emptyFilters();
      if (await reloadSaved()) {
        notify(titleCase(label) + (row ? ' updated' : ' created'));
        if (!dialog.open) after?.();
      }
    });
  };
  modal(title, form, 'editor');
}
const titleCase = (s) => s[0].toUpperCase() + s.slice(1);
async function reloadSaved() {
  try {
    return await load();
  } catch {
    notify('Change saved. Refresh the desk to see it.', true);
    return false;
  }
}
function openJob(j) {
  date = j.scheduled_at.slice(0, 10);
  go('jobs');
  selectJob(j);
}
function remove(kind, row) {
  const label = labels[kind];
  const form = el(
    'form',
    { class: 'body-content' },
    el('p', {}, 'Delete ', strong(row.title || row.name), '? This action cannot be undone.'),
    errorBox(),
    div(
      'actions',
      btn('Cancel', close, 'outline'),
      el('button', { type: 'submit', class: 'danger' }, 'Delete ' + label),
    ),
  );
  form.onsubmit = (e) => {
    e.preventDefault();
    submit(form, async () => {
      await api(kind + '/' + row.id + '?version=' + row.version, 'DELETE');
      if (!form.isConnected || !dialog.open) {
        await reloadSaved();
        return;
      }
      close();
      mobileDetail = false;
      if (await reloadSaved()) notify(titleCase(label) + ' deleted');
    });
  };
  modal('Confirm deletion', form);
}
function startPlan(j, select) {
  return async (e) => {
    const mode = select.value;
    if (!confirmModel(mode, j.number)) return;
    const button = e.currentTarget;
    button.disabled = select.disabled = true;
    button.textContent = 'Checking stock…';
    const scope = j.id + '/' + mode;
    if (!requestKeys.has(scope)) requestKeys.set(scope, crypto.randomUUID());
    try {
      const body = { job_id: j.id, mode, synthetic: mode !== 'simulation' };
      const r = await api('runs', 'POST', body, { 'Idempotency-Key': requestKeys.get(scope) });
      requestKeys.delete(scope);
      const current = button.isConnected && !dialog.open;
      if (await reloadSaved()) {
        if (current && !dialog.open && section === 'jobs' && chosen === j.id)
          viewRun(byId('runs', r.id) || r);
        else notify('Job #' + j.number + ' updated in Planner runs.');
      }
    } catch (e) {
      if (e.status === 409) {
        requestKeys.delete(scope);
        await reloadSaved();
      }
      notify(e.message, true);
      button.disabled = select.disabled = false;
      button.replaceChildren(icon('Waypoints'), 'Plan dispatch');
    }
  };
}
const toolNames = {
  start: 'Run started',
  openai_preflight: 'OpenAI preflight',
  openai_request: 'Transport handoff',
  openai_timing: 'Elapsed time',
  openai_usage: 'Token counts',
  openai_call: 'Validated call',
  openai_result: 'Read result',
  retry: 'Retry started',
  read_job: 'Read job',
  read_part: 'Check inventory',
  propose_plan: 'Propose plan',
  request_approval: 'Request approval',
  approve: 'Approval recorded',
  reject: 'Plan rejected',
  issue_part: 'Issue stock',
  start_job: 'Start job',
  failure: 'Attempt failed',
  coordination_error: 'Coordination unavailable',
};
function viewRun(r, message = '') {
  const plan = r.plan,
    job = byId('jobs', r.job_id),
    part = job && required(job);
  const pending = r.status === 'pending',
    failed = r.status === 'failed',
    applied = r.status === 'applied';
  const trace = el(
    'details',
    { class: 'trace', open: failed || applied },
    el('summary', {}, icon('History', 16), 'Tool trace (' + r.trace.length + ')', icon('ChevronDown', 15)),
    r.trace.map((step) =>
      div(
        'step',
        span('node'),
        div('stack', strong(toolNames[step.tool] || step.tool), small(step.detail)),
        small(
          'Try ' + step.attempt,
          el('br'),
          new Date(step.at).toLocaleTimeString('en-US', { hour12: false }),
        ),
      ),
    ),
  );
  const note = div('error', message);
  const controls = div('actions');
  const act = (action) => async () => {
    const body = { attempt: r.attempt };
    const buttons = controls.querySelectorAll('button');
    buttons.forEach((b) => (b.disabled = true));
    try {
      const updated = await api('runs/' + r.id + '/' + action, 'POST', body);
      if (await reloadSaved()) {
        if (dialog.open && controls.isConnected) viewRun(byId('runs', updated.id) || updated);
        else notify('Job #' + r.number + ' updated in Planner runs.');
      }
    } catch (e) {
      if (user && dialog.open && controls.isConnected) {
        try {
          await load();
          if (dialog.open && controls.isConnected) viewRun(byId('runs', r.id) || r, e.message);
        } catch {
          note.textContent = e.message;
        }
      }
    } finally {
      buttons.forEach((b) => (b.disabled = false));
    }
  };
  if (pending)
    controls.append(
      btn('Reject plan', act('reject'), 'outline'),
      btn('Approve & apply', act('approve'), 'primary', 'Check'),
    );
  else if (failed && r.mode !== 'openai' && r.attempt < 3 && job && canPlan(job)) {
    const back = () => viewRun(byId('runs', r.id));
    controls.append(
      part
        ? btn('Edit stock', () => edit('parts', part, back), 'outline')
        : btn('Edit job', () => edit('jobs', job, back), 'outline'),
      btn('Retry planning', act('retry'), 'primary', 'RotateCcw'),
    );
  } else if (r.status === 'planning')
    controls.append(
      btn(
        'Refresh run',
        async () => {
          await refresh();
          if (user && dialog.open && controls.isConnected) viewRun(byId('runs', r.id));
        },
        'outline',
        'RefreshCw',
      ),
    );
  else {
    if (job) controls.append(btn('View job', () => openJob(job), 'outline', 'ArrowUpRight'));
    controls.append(btn('Done', close, 'primary'));
  }
  const change =
    plan && !failed
      ? div(
          'change',
          strong(applied ? 'Changes applied' : pending ? 'Proposed changes' : 'Declined changes'),
          line('Job status', plan.from_status + ' → In progress'),
          line(plan.part_name, plan.stock + ' → ' + (plan.stock - plan.quantity) + ' in stock'),
          small(plan.sku + ' · ' + plan.quantity + ' required'),
        )
      : null;
  const explanation = pending
    ? 'Nothing changes until you approve.'
    : applied
      ? 'Stock and job updated together.'
      : failed
        ? r.attempt >= 3
          ? 'Retry limit reached. Correct the job or part and start a new run.'
          : 'No changes applied.'
        : r.status === 'rejected'
          ? 'No changes applied.'
          : 'Reading job and stock…';
  modal(
    pending ? 'Review dispatch plan' : 'Run details',
    div(
      'run-detail',
      div(
        'job-id',
        span('serial', 'Job #' + r.number),
        badge(r.status),
        small(attempt(r)),
      ),
      heading(3, r.job_title),
      div('mode', icon('Waypoints', 16), r.planner + ' · ' + coordLabel(r.coordinator)),
      small(inference(r)),
      failed ? div('alert', icon('TriangleAlert'), r.error) : plan ? el('p', {}, plan.summary) : null,
      change,
      div('explain', icon(applied ? 'CircleCheck' : 'ShieldCheck', 16), explanation),
      trace,
      small('Run ' + r.id),
      note,
      controls,
    ),
    'review',
  );
}
async function boot() {
  try {
    user = await api('me');
    await load();
  } catch (e) {
    login(e.status === 401 ? '' : e.message);
  }
}
boot();
