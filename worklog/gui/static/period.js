import {api} from './api.js';
import {el} from './dom.js';
import {closePopover, openPopover} from './picker.js';
import {navigate, query, timezone} from './state.js';
import {addDays, formatDate, localDate} from './time.js';

const DAY = 86_400_000;
const today = () => localDate(new Date(), timezone());
const weekday = date => (new Date(date).getUTCDay() + 6) % 7;
const monthOf = (date, offset = 0) => {
  const month = new Date(`${date.slice(0, 7)}-01`);
  month.setUTCMonth(month.getUTCMonth() + offset);
  return month.toISOString().slice(0, 7);
};
const monthDays = month => (Date.parse(`${monthOf(month, 1)}-01`) - Date.parse(`${month}-01`)) / DAY;

/** The selected period, with an inclusive end. */
function selected() {
  const params = query();
  const [after, before] = [params.get('after'), params.get('before')];
  if (after || before) return {kind: 'range', start: after, end: before && addDays(before, -1)};
  const date = params.get('date') ?? today().slice(0, 7);
  if (date === 'all') return {kind: 'all'};
  if (date.length === 4) return {kind: 'year', date, start: `${date}-01-01`, end: `${date}-12-31`};
  if (date.length === 7) return {kind: 'month', date, start: `${date}-01`, end: `${date}-${monthDays(date)}`};
  return {kind: 'day', date, start: date, end: date};
}

const byDate = date => ({date: date === today().slice(0, 7) ? null : date, after: null, before: null});

function range(start, end) {
  if (start > end) [start, end] = [end, start];
  return start === end ? byDate(start) : {date: null, after: start, before: addDays(end, 1)};
}

function week(date) {
  const start = addDays(date, -weekday(date));
  return range(start, addDays(start, 6));
}

function shifted(direction) {
  const {kind, date, start, end} = selected();
  if (kind === 'day') return byDate(addDays(date, direction));
  if (kind === 'month') return byDate(monthOf(date, direction));
  if (kind === 'year') return byDate(String(Number(date) + direction).padStart(4, '0'));
  const days = direction * ((Date.parse(end) - Date.parse(start)) / DAY + 1);
  return range(addDays(start, days), addDays(end, days));
}

function title({kind, date, start, end}) {
  if (kind === 'all') return 'All time';
  if (kind === 'year') return date;
  if (kind === 'month') return formatDate(date, {month: 'long', year: 'numeric'});
  if (kind === 'day') return formatDate(date, {weekday: 'short', day: 'numeric', month: 'long', year: 'numeric'});
  if (!start || !end) return start ? `Since ${formatDate(start, {dateStyle: 'long'})}` : `Until ${formatDate(end, {dateStyle: 'long'})}`;
  return new Intl.DateTimeFormat(undefined, {dateStyle: 'long', timeZone: 'UTC'}).formatRange(new Date(start), new Date(end));
}

function calendar() {
  const current = selected();
  const now = today();
  let month = monthOf(current.start && current.start <= now && (current.end ?? now) >= now ? now : current.start ?? now);
  let [start, end] = [current.start, current.end];
  let anchor;
  let dragged = false;
  let focused;
  const body = el('div', {class: 'calendar-month'});
  const go = changes => { closePopover(); navigate(changes); };
  const shortcuts = [
    ['Today', () => byDate(now)], ['Yesterday', () => byDate(addDays(now, -1))],
    ['This week', () => week(now)], ['Last week', () => week(addDays(now, -7))],
    ['This month', () => byDate(now.slice(0, 7))], ['Last month', () => byDate(monthOf(now, -1))],
    ['This year', () => byDate(now.slice(0, 4))], ['All time', () => ({date: 'all', after: null, before: null})],
  ];

  function mark() {
    const [left, right] = start && end && start > end ? [end, start] : [start, end];
    for (const button of body.querySelectorAll('[data-date]')) {
      const {date} = button.dataset;
      button.setAttribute('aria-pressed', String(!!left && !!right && left <= date && date <= right));
    }
  }

  let pending = new Set();
  function markPending() {
    for (const button of body.querySelectorAll('[data-date]')) {
      const {date} = button.dataset;
      button.classList.toggle('pending', pending.has(date));
      button.setAttribute('aria-label', formatDate(date, {dateStyle: 'full'}) + (pending.has(date) ? ', needs review' : ''));
    }
  }
  api('/api/pending').then(({dates}) => { pending = new Set(dates); markPending(); }).catch(() => {});

  function show(next, focus) {
    month = next;
    focused = focus;
    const first = `${month}-01`;
    const lead = addDays(first, -weekday(first));
    const weeks = Math.ceil((weekday(first) + monthDays(month)) / 7);
    const tabbable = focus ?? (now.startsWith(month) ? now : first);
    body.replaceChildren(
      el('div', {class: 'calendar-header'},
        el('button', {type: 'button', class: 'quiet', 'aria-label': 'Previous month', onclick: () => show(monthOf(month, -1))}, '‹'),
        el('button', {type: 'button', class: 'quiet', title: 'Select the whole month', onclick: () => go(byDate(month))}, formatDate(month, {month: 'long'})),
        el('button', {type: 'button', class: 'quiet', title: 'Select the whole year', onclick: () => go(byDate(month.slice(0, 4)))}, month.slice(0, 4)),
        el('button', {type: 'button', class: 'quiet', 'aria-label': 'Next month', onclick: () => show(monthOf(month, 1))}, '›')),
      el('div', {class: 'calendar-grid'},
        el('span'), Array.from({length: 7}, (_, day) => el('span', {class: 'calendar-weekday'}, formatDate(addDays(lead, day), {weekday: 'short'}))),
        Array.from({length: weeks}, (_, row) => [
          el('button', {type: 'button', class: 'calendar-week', tabindex: -1, title: 'Select the week', 'aria-label': 'Select the week',
            onclick: () => go(week(addDays(lead, row * 7)))}, '›'),
          Array.from({length: 7}, (_, column) => {
            const date = addDays(lead, row * 7 + column);
            return el('button', {type: 'button', 'data-date': date, tabindex: date === tabbable ? 0 : -1,
              class: date.startsWith(month) ? null : 'outside', 'aria-current': date === now && 'date'}, Number(date.slice(8)));
          }),
        ]).flat(2)));
    mark();
    markPending();
    if (focus) body.querySelector(`[data-date="${focus}"]`).focus();
  }

  const dateAt = event => document.elementFromPoint(event.clientX, event.clientY)?.closest('.calendar-grid button[data-date]')?.dataset.date;
  body.addEventListener('pointerdown', event => {
    const date = event.target.closest('[data-date]')?.dataset.date;
    if (!date || event.button) return;
    event.preventDefault();
    body.setPointerCapture(event.pointerId);
    if (event.shiftKey && start) anchor = start;
    else anchor = date;
    dragged = true;
    [start, end] = [anchor, date];
    mark();
  });
  body.addEventListener('pointermove', event => {
    const date = dragged && dateAt(event);
    if (date && date !== end) { end = date; mark(); }
  });
  body.addEventListener('pointerup', () => {
    if (!dragged) return;
    dragged = false;
    go(range(start, end));
  });
  body.addEventListener('pointercancel', () => {
    if (!dragged) return;
    dragged = false;
    [start, end] = [current.start, current.end];
    mark();
  });
  body.addEventListener('keydown', event => {
    const date = event.target.dataset.date;
    if (!date) return;
    const step = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7}[event.key];
    let next = step && addDays(date, step);
    if (event.key === 'PageUp' || event.key === 'PageDown') {
      const other = monthOf(date, event.key === 'PageUp' ? -1 : 1);
      next = `${other}-${String(Math.min(Number(date.slice(8)), monthDays(other))).padStart(2, '0')}`;
    }
    if (next) {
      if (event.shiftKey) { anchor ??= date; [start, end] = [anchor, next]; } else anchor = undefined;
      show(monthOf(next), next);
    } else if (event.key === 'Enter' || event.key === ' ') {
      go(anchor && focused ? range(anchor, date) : byDate(date));
    } else return;
    event.preventDefault();
  });
  show(month);
  return el('div', {class: 'calendar'},
    el('div', {class: 'calendar-shortcuts', role: 'group', 'aria-label': 'Quick ranges'},
      el('span', {class: 'calendar-caption'}, 'Quick ranges'), shortcuts.map(([label, changes]) => el('button', {type: 'button', class: 'quiet', onclick: () => go(changes())}, label))),
    el('div', {class: 'calendar-body'}, body, el('p', {class: 'hint'}, 'Drag over days to select a range.')));
}

export function periodBar() {
  const period = selected();
  const fixed = period.kind === 'all' || !period.start || !period.end;
  return el('div', {class: 'period', role: 'group', 'aria-label': 'Period'},
    el('button', {type: 'button', class: 'period-step', 'data-focus': 'previous', 'aria-label': 'Previous period', disabled: fixed, onclick: () => navigate(shifted(-1))}, '‹'),
    el('button', {type: 'button', class: 'period-title report-select', 'data-focus': 'period', 'aria-haspopup': 'dialog', onclick: event => {
      openPopover(event.currentTarget, calendar(), {label: 'Choose a period'}).querySelector('[data-date][tabindex="0"]').focus();
    }}, title(period)),
    el('button', {type: 'button', class: 'period-step', 'data-focus': 'next', 'aria-label': 'Next period', disabled: fixed, onclick: () => navigate(shifted(1))}, '›'));
}
