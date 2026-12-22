export const dimensions = {
  year: 'Year', month: 'Month', day: 'Day', task: 'Task', project: 'Project',
  branch: 'Branch', repository: 'Repository', source: 'Source', machine: 'Machine',
};
export const statuses = {assigned: 'Assigned', unassigned: 'Unassigned', conflict: 'Conflict', excluded: 'Excluded'};

export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs ?? {})) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat()) {
    if (child != null && child !== false) node.append(child);
  }
  return node;
}

export function option(value, label, selected = false) {
  return el('option', {value, selected}, label);
}

export function taskOptions(tasks, selected = '', placeholder = 'Choose a task') {
  return [option('', placeholder, !selected), ...tasks.map(task => option(task.id,
    `${task.name}${task.project ? ` · ${task.project}` : ''}${task.archived ? ' (archived)' : ''}`, task.id === selected,
  ))];
}

export function panel(title, subtitle, ...children) {
  return el('section', {class: 'panel'}, el('header', {class: 'panel-header'},
    el('div', null, el('h2', null, title), subtitle && el('p', null, subtitle))), ...children);
}

export function empty(title, text) {
  return el('div', {class: 'empty'}, el('strong', null, title), text && el('p', null, text));
}

export function paged(items, render, {label, size = 50, initialIndex = 0} = {}) {
  const pageCount = Math.ceil(items.length / size);
  if (pageCount <= 1) return render(items);
  let page = Math.floor(initialIndex / size);
  const body = el('div');
  const count = el('span', {class: 'page-count', role: 'status'});
  const jump = () => go(Number(input.value) - 1);
  const input = el('input', {type: 'number', min: 1, max: pageCount, step: 1, onchange: jump, onkeydown: event => {
    if (event.key === 'Enter') { event.preventDefault(); jump(); }
  }});
  const previous = el('button', {class: 'small', type: 'button', onclick: () => go(page - 1)}, 'Previous');
  const next = el('button', {class: 'small', type: 'button', onclick: () => go(page + 1)}, 'Next');
  function go(index) {
    if (Number.isInteger(index)) page = Math.min(Math.max(0, index), pageCount - 1);
    input.value = page + 1;
    if ((page === 0 && document.activeElement === previous) || (page === pageCount - 1 && document.activeElement === next)) input.focus();
    previous.disabled = page === 0;
    next.disabled = page === pageCount - 1;
    const start = page * size;
    const end = Math.min(start + size, items.length);
    body.replaceChildren(render(items.slice(start, end)));
    count.textContent = `${(start + 1).toLocaleString()}–${end.toLocaleString()} of ${items.length.toLocaleString()} ${label}`;
  }
  go(page);
  return el('div', null, el('div', {class: 'pager', role: 'group', 'aria-label': `Pages of ${label}`}, count,
    el('div', {class: 'page-actions'}, previous, el('label', {class: 'field inline'}, 'Page', input, `/ ${pageCount.toLocaleString()}`), next)), body);
}

export function duration(seconds) {
  if (!Number.isFinite(seconds)) return '—';
  if (seconds === 0) return '0m';
  if (seconds < 1) return '<1s';
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const rest = Math.floor(seconds) % 60;
  return [hours && `${hours}h`, minutes && `${minutes}m`, rest && `${rest}s`].filter(Boolean).join(' ');
}

const clocks = new Map();
const dayFormat = new Intl.DateTimeFormat(undefined, {dateStyle: 'full', timeZone: 'UTC'});

function clock(timezone) {
  if (!clocks.has(timezone)) clocks.set(timezone, {
    date: new Intl.DateTimeFormat('en-CA', {timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit'}),
    dayTime: new Intl.DateTimeFormat(undefined, {timeZone: timezone, dateStyle: 'medium', timeStyle: 'short'}),
    time: new Intl.DateTimeFormat(undefined, {timeZone: timezone, hour: 'numeric', minute: '2-digit'}),
    offset: new Intl.DateTimeFormat(undefined, {timeZone: timezone, timeZoneName: 'shortOffset'}),
  });
  return clocks.get(timezone);
}

export function localDate(value, timezone) {
  return clock(timezone).date.format(value);
}

export function timeLabel(value, timezone, includeDay = false) {
  const {dayTime, time} = clock(timezone);
  return (includeDay ? dayTime : time).format(new Date(value));
}

export function queryFor(period, data) {
  const query = new URLSearchParams();
  if (period === 'range') {
    const after = data.get('after');
    const before = data.get('before');
    if (after >= before) throw new Error('The end date must be after the start date.');
    query.set('after', after);
    query.set('before', before);
  } else if (period === 'all') {
    query.set('date', 'all');
  } else {
    const date = data.get(period);
    const month = period === 'month' ? Number(date.slice(5)) : 1;
    if (month < 1 || month > 12) throw new Error('Enter a month from 01 to 12 in YYYY-MM format.');
    query.set('date', date);
  }
  const groups = data.getAll('group_by');
  if (!groups.length) throw new Error('Choose at least one grouping dimension.');
  query.set('group_by', groups.join(','));
  return query;
}

export async function api(path, options) {
  const response = await fetch(path, options);
  let body;
  try {
    body = await response.json();
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error(`The server did not return JSON (${response.status}).`);
  }
  if (!response.ok) throw new Error(body.error || `Request failed (${response.status}).`);
  return body;
}

export function downloadSummary(summary) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(summary, null, 2) + '\n'], {type: 'application/json'}));
  const link = el('a', {href: url, download: `worklog-${summary.period.start?.slice(0, 10) ?? 'all'}.json`});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function statusBadge(status) {
  return el('span', {class: `badge ${status}`}, statuses[status] || status);
}

export function taskName(state, id) {
  return state.records.tasks.find(task => task.id === id)?.name || id;
}

function taskDot(task) {
  const dot = el('span', {class: 'task-dot', 'aria-hidden': 'true'});
  if (typeof task?.color === 'string' && /^#[\da-f]{6}$/i.test(task.color)) dot.style.backgroundColor = task.color;
  return dot;
}

export function taskLabel(state, id) {
  if (!id) return '—';
  const task = state.records.tasks.find(item => item.id === id);
  return el('span', {class: 'task-label'}, taskDot(task), task?.name || id);
}

export function metrics(summary) {
  const {totals, unresolved_seconds} = summary;
  return el('section', {class: 'metrics', 'aria-label': 'Report totals'}, [
    ['Actual time', totals.actual_seconds, 'Accounted activity', 'actual'],
    ['Rounded time', totals.rounded_seconds, summary.policy.rounding === '0m' ? 'Rounding disabled' : `Each session to the nearest ${summary.policy.rounding}`, 'rounded'],
    ['Needs review', unresolved_seconds, `${duration(totals.unassigned_seconds)} unassigned · ${duration(totals.conflict_seconds)} in conflict`, 'unresolved'],
    ['Excluded time', totals.excluded_seconds, 'Outside the accounted total', 'excluded'],
  ].map(([label, amount, description, kind]) => el('article', {class: `metric ${kind}`},
    el('p', {class: 'metric-label'}, el('span', {'aria-hidden': 'true'}), label),
    el('strong', null, duration(amount)), el('p', {class: 'metric-description'}, description),
  )));
}

export function overview(state, drill, widenPeriod) {
  const {summary} = state;
  const {rows, group_by: groups, period} = summary;
  const bounds = period.start || period.end_exclusive
    ? `${period.start?.slice(0, 10) ?? 'Open start'} → ${period.end_exclusive ? `${period.end_exclusive.slice(0, 10)} (exclusive)` : 'Open end'}` : 'All time';
  const labels = `${bounds} · ${period.timezone}`;
  if (!rows.length) {
    const points = state.sessions.filter(session => session.actual_seconds === 0);
    const pointOnly = points.length > 0 && points.length === state.sessions.length;
    return [metrics(summary), panel('Summary', labels, pointOnly ?
      el('div', {class: 'empty'}, el('strong', null, 'Point activity found, but no time was recorded'),
        el('p', null, `${points.length.toLocaleString()} zero-duration ${points.length === 1 ? 'session matches' : 'sessions match'} this report.`),
        el('div', {class: 'empty-actions'}, el('a', {href: '#timeline'}, 'See point activity in Timeline'), widenPeriod)) :
      el('div', {class: 'empty'}, el('strong', null, 'No accounted time in this report'),
        el('p', null, 'Choose another period or clear filters to see more activity.'), widenPeriod))];
  }
  const maximum = rows.reduce((max, row) => Math.max(max, row.actual_seconds, row.rounded_seconds), 0);
  const amount = (seconds, kind) => {
    const bar = el('span', {class: `amount-fill ${kind}`, 'aria-hidden': 'true'});
    bar.style.width = `${maximum ? 100 * seconds / maximum : 0}%`;
    return el('td', {class: 'numeric'}, duration(seconds), el('span', {class: 'amount-track'}, bar));
  };
  const table = page => el('div', {class: 'table-wrap', tabindex: '0', role: 'region', 'aria-label': 'Summary rows'}, el('table', null,
    el('thead', null, el('tr', null, [...groups.map(key => dimensions[key]), 'Actual', 'Rounded', 'Sessions'].map(label => el('th', {scope: 'col'}, label)))),
    el('tbody', null, page.map(row => el('tr', null,
      groups.map(key => el('td', null, key === 'task' && row.task_id ? taskLabel(state, row.task_id) : row.group[key] ?? '—')),
      amount(row.actual_seconds, 'actual'), amount(row.rounded_seconds, 'rounded'),
      el('td', null, el('button', {class: 'small link-button', type: 'button', onclick: () => drill(row)}, `${row.session_count} ${row.session_count === 1 ? 'session' : 'sessions'} →`)),
    ))),
  ));
  return [metrics(summary), panel('Summary', labels, paged(rows, table, {label: 'summary rows'}),
    el('p', {class: 'panel-note'}, 'Duration bars share one scale across all rows. Evidence and session counts are not additive.'))];
}

export function sessionTimes(session, timezone) {
  const start = localDate(new Date(session.start), timezone);
  const end = localDate(new Date(session.end), timezone);
  const formatter = clock(timezone).offset;
  const offset = value => formatter.formatToParts(new Date(value)).find(part => part.type === 'timeZoneName').value;
  const startOffset = offset(session.start);
  const endOffset = offset(session.end);
  const showOffsets = startOffset !== endOffset;
  return `${timeLabel(session.start, timezone)}${showOffsets ? ` ${startOffset}` : ''} – ${timeLabel(session.end, timezone, start !== end)}${showOffsets ? ` ${endOffset}` : ''}`;
}

export const evidenceProject = (session, index) => session.evidence_projects?.[index] ?? session.evidence[index].project;

function sessionContext(session) {
  const fields = [
    ['Project', (_, index) => evidenceProject(session, index)], ['Branch', event => event.branch], ['Repo', event => event.data?.repository],
    ['Source', event => event.source],
  ];
  const values = fields.map(() => new Set());
  for (const [evidenceIndex, event] of session.evidence.entries()) {
    fields.forEach(([, select], index) => {
      const value = select(event, evidenceIndex);
      if (typeof value === 'string' && value && values[index].size < 3) values[index].add(value);
    });
    if (values.every(items => items.size === 3)) break;
  }
  return fields.flatMap(([label], index) => {
    const names = [...values[index]];
    if (!names.length) return [];
    const text = `${names.slice(0, 2).join(', ')}${names.length > 2 ? ', …' : ''}`;
    return el('span', {class: 'context-chip'}, el('b', null, `${label} `), text);
  });
}

function dayStart(utcMidnight, timezone) {
  const date = new Date(utcMidnight).toISOString().slice(0, 10);
  const day = 86_400_000;
  let left = utcMidnight - day;
  let right = utcMidnight + day;
  // Find the local date boundary rather than assuming every day lasts 24 hours.
  while (right - left > 1) {
    const middle = Math.floor((left + right) / 2);
    if (localDate(middle, timezone) < date) left = middle;
    else right = middle;
  }
  return right;
}

function dayScale(date, timezone) {
  const midnight = Date.parse(date);
  const start = dayStart(midnight, timezone);
  const end = dayStart(midnight + 86_400_000, timezone);
  const span = end - start;
  const position = value => Math.min(100, Math.max(0, 100 * (value - start) / span));
  const ticks = [[0, 'Start'], [100, 'End']];
  for (const hours of [6, 12, 18]) {
    const at = start + hours * 3_600_000;
    // Leave space for the End label on days shortened by an offset change.
    if (position(at) < 88) ticks.push([position(at), `+${hours}h`]);
  }
  const axis = el('div', {class: 'day-axis', 'aria-hidden': 'true'}, ticks.map(([at, label]) => {
    const tick = el('span', null, label);
    tick.style.left = `${at}%`;
    return tick;
  }));
  function track(session) {
    const left = position(Date.parse(session.start));
    const right = position(Date.parse(session.end));
    const marker = el('span', {class: `time-fill ${session.status}${session.actual_seconds === 0 ? ' point' : ''}`});
    marker.style.left = `${left}%`;
    marker.style.width = `${right - left}%`;
    return el('div', {class: 'time-track', 'aria-hidden': 'true'}, marker);
  }
  return {axis, track};
}

export function sessionList(state, sessions, inspect, {action, visibility = {}, tracks = false} = {}) {
  if (!sessions.length) return empty('No sessions to show', 'Try changing the period or filters.');
  const timezone = state.policy.timezone;
  const ordered = [...sessions].sort((a, b) => Date.parse(a.start) - Date.parse(b.start));
  const pointCount = ordered.reduce((count, session) => count + (session.actual_seconds === 0), 0);
  function renderDays(page) {
    const days = new Map();
    for (const session of page) {
      const date = localDate(new Date(session.start), timezone);
      if (!days.has(date)) days.set(date, []);
      days.get(date).push(session);
    }
    return el('div', {class: 'days'}, [...days].map(([date, items]) => {
      const scale = tracks ? dayScale(date, timezone) : null;
      return el('section', {class: 'day'},
        el('h3', null, el('time', {datetime: date}, dayFormat.format(new Date(date)))), scale?.axis,
        el('ul', {class: 'session-list'}, items.map(session => {
          const context = sessionContext(session);
          const count = session.evidence.length;
          return el('li', {class: 'session-row'},
            el('div', {class: 'session-when'}, el('strong', null, sessionTimes(session, timezone)),
              el('small', null, `${session.actual_seconds === 0 ? 'Point · ' : ''}${count.toLocaleString()} ${count === 1 ? 'observation' : 'observations'}`)),
            el('div', {class: 'session-task'}, session.task_id ? taskLabel(state, session.task_id) : statusBadge(session.status),
              el('div', {class: 'session-context'}, context)),
            el('div', {class: 'session-duration'}, el('strong', null, duration(session.actual_seconds)), el('small', null, `${duration(session.rounded_seconds)} rounded`)),
            el('div', {class: 'session-actions'}, el('button', {class: 'small', type: 'button', onclick: () => inspect(session)}, 'Inspect'), action?.(session)),
            scale?.track(session),
          );
        })),
      );
    }));
  }
  const body = el('div');
  function refresh() {
    const shown = visibility.hidePoints ? ordered.filter(session => session.actual_seconds !== 0) : ordered;
    body.replaceChildren(shown.length ? paged(shown, renderDays, {label: 'sessions'}) :
      empty('Only zero-duration points match', 'Uncheck Hide zero-duration points to see them.'));
  }
  refresh();
  return el('div', null, pointCount > 0 && el('div', {class: 'list-controls point-controls'},
    el('label', {class: 'check'}, el('input', {type: 'checkbox', checked: visibility.hidePoints,
      onchange: event => { visibility.hidePoints = event.target.checked; refresh(); }}), 'Hide zero-duration points'),
    el('span', {class: 'field-hint'}, pointCount === ordered.length ?
      `${pointCount.toLocaleString()} ${pointCount === 1 ? 'point' : 'points'} · no recorded time` :
      `${pointCount.toLocaleString()} ${pointCount === 1 ? 'point' : 'points'}`)), body);
}

export function evidenceInspector(state, session, action) {
  const timezone = state.policy.timezone;
  const summary = el('div', {class: 'inspector-summary'}, statusBadge(session.status), session.task_id && taskLabel(state, session.task_id),
    el('p', null, `${timeLabel(session.start, timezone, true)} – ${timeLabel(session.end, timezone, true)} · ${timezone}`),
    el('dl', {class: 'facts'}, [['Actual', session.actual_seconds], ['Rounded', session.rounded_seconds], ['Measured', session.measured_seconds]].map(([label, seconds]) =>
      el('div', null, el('dt', null, label), el('dd', null, duration(seconds))))), action?.(session));
  const explanation = panel('How this session was formed', null, el('div', {class: 'panel-body'},
    session.reasons.length ? el('ul', {class: 'reasons'}, session.reasons.map(reason => el('li', null, reason))) : el('p', null, 'No additional reasons recorded.'),
    session.candidates.length ? el('p', null, 'Candidate tasks: ', session.candidates.map(id => taskName(state, id)).join(', ')) : null,
    el('p', {class: 'exact-range'}, `UTC · ${session.start} → ${session.end}`),
  ));
  const events = [...session.evidence].sort((a, b) => a.ts.localeCompare(b.ts));
  const evidence = panel('Journal evidence', `${events.length} original observations · not additive`, events.length ?
    paged(events, page => el('div', {class: 'evidence-list'}, page.map(event => el('details', null,
      el('summary', null, el('strong', null, event.type), el('span', null, `${event.source} · ${event.machine}`), el('time', {datetime: event.ts}, timeLabel(event.ts, timezone, true))),
      el('pre', null, JSON.stringify(event, null, 2)),
    ))), {label: 'observations'}) : empty('No observations attached'));
  return [summary, explanation, evidence];
}
