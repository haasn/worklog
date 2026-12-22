export const dimensions = {
  year: 'Year', month: 'Month', day: 'Day', task: 'Task', project: 'Project',
  branch: 'Branch', repository: 'Repository', source: 'Source', machine: 'Machine',
};
export const filters = ['task', 'project', 'branch', 'repository', 'source', 'machine'];
export const statuses = {assigned: 'Assigned', unassigned: 'Unassigned', conflict: 'Conflict', excluded: 'Excluded'};

export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs ?? {})) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat().filter(child => child != null && child !== false));
  return node;
}

export function option(value, label, selected = false) {
  return el('option', {value, selected}, label);
}

export function taskOptions(tasks, selected = '', placeholder = 'Choose a task') {
  return [option('', placeholder, !selected), ...tasks.map(task => option(
    task.id, task.archived ? `${task.name} (archived)` : task.name, task.id === selected,
  ))];
}

export function panel(title, subtitle, ...children) {
  return el('section', {class: 'panel'}, el('header', {class: 'panel-header'},
    el('div', null, el('h2', null, title), subtitle && el('p', null, subtitle))), ...children);
}

export function empty(title, text) {
  return el('div', {class: 'empty'}, el('strong', null, title), text && el('p', null, text));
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
  } else {
    const date = data.get(period);
    const month = period === 'month' ? Number(date.slice(5)) : 1;
    if (month < 1 || month > 12) throw new Error('Enter a month from 01 to 12 in YYYY-MM format.');
    query.set('date', date);
  }
  const groups = data.getAll('group_by');
  if (!groups.length) throw new Error('Choose at least one grouping dimension.');
  query.set('group_by', groups.join(','));
  for (const key of filters) {
    const value = data.get(key)?.trim();
    if (value) query.set(key, value);
  }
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
  const link = el('a', {href: url, download: `worklog-${summary.period.start.slice(0, 10)}.json`});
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
    ['Rounded time', totals.rounded_seconds, summary.policy.rounding === '0m' ? 'Rounding disabled' : `Rounded up by ${summary.policy.rounding} per session`, 'rounded'],
    ['Needs review', unresolved_seconds, `${duration(totals.unassigned_seconds)} unassigned · ${duration(totals.conflict_seconds)} in conflict`, 'unresolved'],
    ['Excluded time', totals.excluded_seconds, 'Outside the accounted total', 'excluded'],
  ].map(([label, amount, description, kind]) => el('article', {class: `metric ${kind}`},
    el('p', {class: 'metric-label'}, el('span', {'aria-hidden': 'true'}), label),
    el('strong', null, duration(amount)), el('p', {class: 'metric-description'}, description),
  )));
}

export function overview(state, drill) {
  const {summary} = state;
  const {rows, group_by: groups, period} = summary;
  const labels = `${period.start.slice(0, 10)} → ${period.end_exclusive.slice(0, 10)} (exclusive) · ${period.timezone}`;
  if (!rows.length) return [metrics(summary), panel('Summary', labels, empty('No summary rows', 'Try another period or clear the report filters.'))];
  const table = el('table', null,
    el('thead', null, el('tr', null, [...groups.map(key => dimensions[key]), 'Actual', 'Rounded', 'Sessions'].map(label => el('th', {scope: 'col'}, label)))),
    el('tbody', null, rows.map(row => el('tr', null,
      groups.map(key => el('td', null, key === 'task' && row.task_id ? taskLabel(state, row.task_id) : row.group[key] ?? '—')),
      el('td', {class: 'numeric'}, duration(row.actual_seconds)), el('td', {class: 'numeric'}, duration(row.rounded_seconds)),
      el('td', null, el('button', {class: 'small link-button', type: 'button', onclick: () => drill(row)}, `${row.session_count} ${row.session_count === 1 ? 'session' : 'sessions'} →`)),
    ))),
  );
  return [metrics(summary), panel('Summary', labels,
    el('div', {class: 'table-wrap', tabindex: '0', role: 'region', 'aria-label': 'Summary rows'}, table),
    el('p', {class: 'panel-note'}, 'A session can appear in more than one calendar row. Evidence and session counts are not additive.'))];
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

export function sessionList(state, sessions, inspect, action) {
  if (!sessions.length) return empty('No sessions to show', 'Try changing the period or filters.');
  const days = new Map();
  const timezone = state.policy.timezone;
  for (const session of [...sessions].sort((a, b) => Date.parse(a.start) - Date.parse(b.start))) {
    const date = localDate(new Date(session.start), timezone);
    if (!days.has(date)) days.set(date, []);
    days.get(date).push(session);
  }
  return el('div', {class: 'days'}, [...days].map(([date, items]) => el('section', {class: 'day'},
    el('h3', null, el('time', {datetime: date}, dayFormat.format(new Date(date)))),
    el('ul', {class: 'session-list'}, items.map(session => {
      const sources = [...new Set(session.evidence.map(event => event.source))];
      return el('li', {class: 'session-row'},
        el('div', {class: 'session-when'}, el('strong', null, sessionTimes(session, timezone)), el('small', null, `${session.evidence.length} observations`)),
        el('div', {class: 'session-task'}, session.task_id ? taskLabel(state, session.task_id) : statusBadge(session.status),
          el('small', null, sources.join(' · ') || 'No sources')),
        el('div', {class: 'session-duration'}, el('strong', null, duration(session.actual_seconds)), el('small', null, `${duration(session.rounded_seconds)} rounded`)),
        el('div', {class: 'session-actions'}, el('button', {class: 'small', type: 'button', onclick: () => inspect(session)}, 'Inspect'), action?.(session)),
      );
    })),
  )));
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
  const evidence = panel('Journal evidence', `${session.evidence.length} original observations · not additive`,
    session.evidence.length ? el('div', {class: 'evidence-list'}, [...session.evidence].sort((a, b) => a.ts.localeCompare(b.ts)).map(event => el('details', null,
      el('summary', null, el('strong', null, event.type), el('span', null, `${event.source} · ${event.machine}`), el('time', {datetime: event.ts}, timeLabel(event.ts, timezone, true))),
      el('pre', null, JSON.stringify(event, null, 2)),
    ))) : empty('No observations attached'));
  return [summary, explanation, evidence];
}
