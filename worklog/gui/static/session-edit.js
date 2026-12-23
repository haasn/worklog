import {el} from './dom.js';
import {edit, project, state, task, timezone} from './state.js';
import {countSessions} from './text.js';
import {formatDate, hours, localDate, localTime, sessionTimes, timeLabel} from './time.js';
import {showDialog} from './ui.js';

const MINUTE = 60_000_000;
const DAY = 24 * 60 * MINUTE;
// Report stamps have six fractional digits; Date by itself would truncate a previous join.
const ticks = iso => Date.parse(iso) * 1000 + Number((iso.match(/\.(\d{3})(\d{1,3})/)?.[2] ?? '').padEnd(3, '0'));
const stamp = at => new Date(Math.floor(at / 1000)).toISOString().replace('Z', `${String((at % 1000 + 1000) % 1000).padStart(3, '0')}Z`);
const duration = value => hours(value / 1_000_000);
const labelAt = (at, zone, day) => timeLabel(at / 1000, zone, day);
const clock = (at, zone) => localTime(at / 1000, zone);
const period = ([start, end], zone) => sessionTimes({start: stamp(start), end: stamp(end)}, zone);
const context = session => task(session.task_id)?.name ?? session.tags?.find(tag => tag.branch)?.branch ?? session.hints?.[0] ?? 'Unassigned';

function editor(title, content, action, confirm, {danger = false, timeline = false} = {}) {
  const close = () => dialog.close();
  const submit = el('button', {type: 'submit', class: danger ? 'danger' : 'primary'}, action);
  const form = el('form', {onsubmit: event => { event.preventDefault(); confirm(); }},
    el('div', {class: 'dialog-header row'}, el('h2', null, title), el('span', {class: 'spacer'}),
      el('button', {type: 'button', class: 'quiet', 'aria-label': 'Close', onclick: close}, '×')),
    el('div', {class: 'dialog-body'}, content),
    el('div', {class: 'dialog-footer actions'}, el('button', {type: 'button', class: 'quiet', autofocus: danger, onclick: close}, 'Cancel'), submit));
  const dialog = showDialog({label: title, content: form, className: `sheet session-edit${timeline ? ' session-edit-wide' : ''}`});
  return {dialog, submit};
}

function save(dialog, message, body) {
  dialog.close();
  return edit(message, ['session', body]).catch(() => {}); // The edit already reports errors.
}

// A wall time can have two instants when the clocks go back, or none when they go forward.
function instants(value, zone) {
  const wall = Date.parse(`${value}Z`) * 1000;
  if (!Number.isFinite(wall)) return [];
  const offsets = [-DAY, 0, DAY].map(delta => {
    const probe = wall + delta;
    return Date.parse(`${clock(probe, zone)}Z`) * 1000 - probe;
  });
  return [...new Set(offsets)].map(offset => wall - offset).filter(at => clock(at, zone) === value);
}

function timeFields(labels, zone, onchange) {
  let times = [];
  const inputs = labels.map((label, index) => el('input', {type: 'datetime-local', required: true,
    autofocus: index === 0, oninput: () => onchange()}));
  return {
    node: el('div', {class: 'session-edit-fields'}, inputs.map((input, i) => el('label', {class: 'field'}, el('span', null, labels[i]), input))),
    set(values) {
      times = values;
      inputs.forEach((input, i) => { input.value = clock(times[i], zone); });
    },
    read(valid) {
      const candidates = inputs.map((input, i) => input.value === clock(times[i], zone) ? [times[i]] :
        instants(input.value, zone).sort((a, b) => Math.abs(a - times[i]) - Math.abs(b - times[i])));
      if (candidates.some(values => !values.length)) return {error: `Enter a valid local time (${zone}).`};
      const choices = candidates.reduce((rows, values) => rows.flatMap(row => values.map(value => [...row, value])), [[]]);
      return {values: choices.find(valid)};
    },
  };
}

function scrubber(labels, zone, move) {
  let min, max, points;
  const controls = labels.map((label, i) => el('input', {type: 'range', 'aria-label': label,
    oninput: event => move(i, Number(event.currentTarget.value)),
    onkeydown: event => {
      const directions = {ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -5, PageUp: 5};
      const direction = directions[event.key];
      const whole = (direction > 0 ? Math.floor : Math.ceil)(points[i] / MINUTE);
      const at = event.key === 'Home' ? min : event.key === 'End' ? max : (whole + direction) * MINUTE;
      if (!Number.isFinite(at)) return;
      event.preventDefault();
      move(i, at);
    }}));
  const band = el('div', {class: 'session-edit-band'});
  const first = el('small');
  const last = el('small');
  return {
    node: el('div', null, el('div', {class: 'session-edit-scrub'}, band, controls), el('div', {class: 'session-edit-axis'}, first, last)),
    set(range, values, start, end, join) {
      [min, max] = range;
      points = values;
      const pct = at => `${100 * (at - min) / (max - min)}%`;
      const day = clock(min, zone).slice(0, 10) !== clock(max, zone).slice(0, 10);
      first.textContent = labelAt(min, zone, day);
      last.textContent = labelAt(max, zone, day);
      controls.forEach((control, i) => {
        control.min = min;
        control.max = max;
        control.value = points[i];
        control.setAttribute('aria-valuetext', labelAt(points[i], zone, true));
      });
      band.style.left = pct(start);
      band.style.width = `${100 * (end - start) / (max - min)}%`;
      band.style.setProperty('--split-left', join ? `${100 * (join.left - start) / (end - start)}%` : '');
      band.style.setProperty('--split-right', join ? `${100 * (join.right - start) / (end - start)}%` : '');
      band.classList.toggle('split', !!join);
    },
  };
}

function editTime(session, split) {
  const zone = timezone();
  const start = ticks(session.start);
  const end = ticks(session.end);
  const joins = split ? (session.joins ?? []).map(({left, right}) => ({left: ticks(left), right: ticks(right)})) : [];
  if (split && end - start < 2 && !joins.length) return;
  const joinAt = at => joins.find(join => join.left === at);
  const padding = Math.max(15 * MINUTE, Math.round((end - start) / 3));
  let before = -Infinity;
  let after = Infinity;
  if (!split) for (const other of state.report.sessions) {
    if (other.id === session.id || other.start === other.end) continue;
    const from = ticks(other.start), to = ticks(other.end);
    if (to <= start) before = Math.max(before, to);
    if (from >= end) after = Math.min(after, from);
  }
  const lo = split ? start : Math.max(before, start - padding);
  const hi = split ? end : Math.min(after, end + padding);
  const middle = Math.floor(start + (end - start) / 2);
  const distance = join => Math.abs((join.left + join.right) / 2 - middle);
  const nearest = joins.reduce((best, join) => !best || distance(join) < distance(best) ? join : best, null);
  const roundedMiddle = Math.round(middle / MINUTE) * MINUTE;
  let points = split ? [nearest?.left ?? (start < roundedMiddle && roundedMiddle < end ? roundedMiddle : middle)] : [start, end];
  const labels = split ? ['Split at'] : ['Start', 'End'];
  const fields = timeFields(labels, zone, () => refresh());
  const summary = el('div', {class: 'session-edit-summary'});
  const hint = el('small', {class: 'session-edit-hint', 'aria-live': 'polite'});
  // A prior join can restore a point session at either edge of the merged interval.
  const valid = ([a, b]) => split ? !!joinAt(a) || (start < a && a < end) : a < b;
  const ruler = scrubber(labels, zone, (i, at) => {
    const rounded = Math.round(at / MINUTE) * MINUTE;
    const [min, max] = range();
    const lower = split ? start + 1 : i === 1 ? points[0] + 1 : min;
    const upper = split ? end - 1 : i === 0 ? points[1] - 1 : max;
    const snap = split && joins.find(join => Math.round(join.left / MINUTE) * MINUTE === rounded);
    const proposed = at === min || at === max ? at : rounded;
    points = points.map((point, index) => index === i ? snap?.left ?? Math.max(lower, Math.min(upper, proposed)) : point);
    fields.set(points);
    refresh();
  });
  const buttons = joins.map(join => el('button', {type: 'button', onclick: () => { fields.set([join.left]); refresh(); }},
    join.left === join.right ? labelAt(join.left, zone) : period([join.left, join.right], zone)));
  const joinsRow = joins.length > 0 && el('div', {class: 'session-edit-joins row'},
    el('small', null, joins.length === 1 ? 'Previous join' : 'Previous joins'), buttons);
  const day = localDate(start / 1000, zone);
  const action = split ? 'Split' : 'Apply';
  fields.set(points);
  const {dialog, submit} = editor(split ? 'Split session' : 'Adjust time', [
    el('small', null, `${formatDate(day, {day: 'numeric', month: 'long'})} · ${context(session)}`),
    summary, ruler.node, fields.node, joinsRow, hint,
  ], action, () => {
    if (!refresh()) return;
    if (split) return save(dialog, 'Split the session', {op: 'split', id: session.id, at: stamp(points[0])});
    if (points[0] === start && points[1] === end) return dialog.close();
    save(dialog, 'Changed the times', {op: 'move', id: session.id, start: stamp(points[0]), end: stamp(points[1])});
  }, {timeline: true});

  function range() {
    const min = Math.min(lo, ...points), max = Math.max(hi, ...points);
    return [min, Math.max(min + 1, max)];
  }
  function refresh() {
    const {values, error} = fields.read(valid);
    submit.disabled = !values;
    if (values) points = values;
    const join = split && joinAt(points[0]);
    const cut = split && (join || {left: points[0], right: points[0]});
    const [from, to] = split ? [start, end] : points;
    ruler.set(range(), points, from, to, cut);
    summary.replaceChildren(...(cut ? [duration(cut.left - start), el('small', null, '+'), duration(end - cut.right)] :
      [period(points, zone), el('small', null, duration(to - from))]));
    buttons.forEach((button, i) => button.setAttribute('aria-pressed', String(joins[i] === join)));
    hint.textContent = error ?? (!values ? (split ? 'Choose a time inside the session.' : 'The end must be after the start.') :
      join ? `Restores the previous boundary${join.right > join.left ? ` and ${duration(join.right - join.left)} gap` : ''}.` :
      from < before || to > after ? 'Overlapping sessions may be trimmed.' :
      split ? 'Drag the marker to divide the session.' : 'Drag either end or enter exact times.');
    return !!values;
  }
  refresh();
}

export const adjustTime = (anchor, session) => editTime(session, false);
export const splitSession = (anchor, session) => editTime(session, true);

export function canMerge(sessions) {
  const [first] = sessions;
  return sessions.length > 1 && first.start !== sessions.at(-1).end && Number.isInteger(first.order) &&
    sessions.every((session, index) => session.order === first.order + index);
}

function confirmation(sessions, merge) {
  const verb = merge ? 'Merge' : 'Exclude';
  const zone = timezone();
  const rows = sessions.map(session => el('li', {class: 'session-edit-item row'},
    el('div', {class: 'spacer'}, `${formatDate(localDate(ticks(session.start) / 1000, zone), {month: 'short', day: 'numeric'})} · ${sessionTimes(session, zone)}`,
      el('small', null, [context(session), ...new Set(session.parts.map(part => project(part.project_id)?.name).filter(Boolean))].join(' · '))),
    hours(session.actual_seconds)));
  let preview = 'Remove these sessions from the session list and totals.';
  if (merge) {
    const start = ticks(sessions[0].start);
    const end = ticks(sessions.at(-1).end);
    const gap = sessions.slice(1).reduce((sum, session, i) => sum + Math.max(0, ticks(session.start) - ticks(sessions[i].end)), 0);
    const names = new Set(sessions.flatMap(session => session.parts.map(part => task(part.task_id)?.name).filter(Boolean)));
    preview = [el('strong', null, `${period([start, end], zone)} · ${duration(end - start)}`),
      el('small', null, `${names.size > 1 ? 'Multiple tasks' : [...names][0] ?? 'Unassigned'} · ${gap ? `Includes ${duration(gap)} between sessions` : 'No gaps'}`)];
  }
  const {dialog} = editor(`${verb} ${countSessions(sessions.length)}?`,
    [el('ul', {class: 'session-edit-list'}, rows), el('div', {class: 'session-edit-preview'}, preview)], verb,
    () => save(dialog, merge ? 'Merged the sessions' : `Excluded ${countSessions(sessions.length)}`,
      {op: merge ? 'merge' : 'exclude', ids: sessions.map(session => session.id), ...(!merge && {excluded: true})}), {danger: !merge});
}

export const mergeSessions = (anchor, sessions) => { if (canMerge(sessions)) confirmation(sessions, true); };
export const excludeSessions = (anchor, sessions) => {
  if (sessions.length && sessions.every(session => session.start !== session.end)) confirmation(sessions, false);
};

export function addSession(anchor, date, pickTask) {
  const zone = timezone();
  let chosen;
  const valid = ([start, end]) => start < end;
  const fields = timeFields(['Start', 'End'], zone, () => refresh());
  fields.set([9, 10].map(hour => {
    const value = `${date}T${String(hour).padStart(2, '0')}:00`;
    return instants(value, zone)[0] ?? Date.parse(`${value}Z`) * 1000;
  }));
  const hint = el('small', {class: 'session-edit-hint', 'aria-live': 'polite'});
  const choose = el('button', {type: 'button', class: 'add', 'aria-haspopup': 'listbox', onclick: () =>
    pickTask(choose, {sessions: [{parts: []}], onpick: (id, name) => {
      if (!dialog.open) return;
      chosen = id;
      choose.textContent = name;
      refresh();
      (submit.disabled ? choose : submit).focus();
    }})}, 'Choose a task');
  const {dialog, submit} = editor('Add session', [fields.node, el('div', {class: 'row session-edit-joins'}, choose), hint], 'Add', () => {
    const values = refresh();
    if (chosen && values) save(dialog, 'Added a session', {op: 'add', start: stamp(values[0]), end: stamp(values[1]), task_id: chosen});
  });
  function refresh() {
    const {values, error} = fields.read(valid);
    submit.disabled = !chosen || !values;
    hint.textContent = error ?? (!values ? 'The end must be after the start.' : '');
    return values;
  }
  refresh();
}
