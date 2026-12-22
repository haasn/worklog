import {
  api, dimensions, downloadSummary, el, empty, evidenceInspector, filters, localDate,
  option, overview, panel, queryFor, sessionList, statuses, taskOptions,
} from './report.js';
import {createEditor} from './editor.js';
import {manage, ruleEditor, taskEditor} from './manage.js';
import {correctSession, review} from './review.js';
import {settings, settingsEditor} from './settings.js';

const views = {
  overview: ['Activity reporting', 'Overview', 'Understand how your journal adds up, from recorded activity to rounded time.'],
  timeline: ['Activity reporting', 'Timeline', 'Follow consolidated work sessions and trace them back to the original journal observations.'],
  review: ['Classification', 'Review', 'Resolve ambiguous or unmatched work and revisit manual decisions as your journal changes.'],
  tasks: ['Classification', 'Tasks & rules', 'Name your work and teach the report how to match the evidence that belongs to it.'],
  settings: ['Preferences', 'Settings', 'Configure how Worklog groups observations, allocates calendar dates and rounds time.'],
};

const byId = id => document.getElementById(id);
const controls = byId('report-controls');
const fields = controls.elements;
const content = byId('content');
const inspector = byId('inspector');
const groups = byId('groups');
const filterPopover = byId('filters');
let state;
let activeQuery = new URLSearchParams('group_by=task');
let lastRequestedQuery = activeQuery;
let pending;
let drill;
let timelineStatus = '';
const timelineVisibility = {};
const reviewVisibility = {};
const openEditor = createEditor(byId('editor'), (query, success, undo) => {
  notify(success, undo);
  load(query);
});
const edit = options => openEditor(state, activeQuery, options);

function notify(message, undo) {
  byId('notice').hidden = !message;
  byId('notice-text').textContent = message;
  byId('notice-actions').replaceChildren(...(undo ? [el('button', {class: 'small', type: 'button', onclick: () => edit(undo)}, 'Undo')] : []));
}

function currentView() {
  const view = location.hash.slice(1);
  return Object.hasOwn(views, view) ? view : 'overview';
}

function seedDates(timezone) {
  const now = new Date();
  const today = localDate(now, timezone);
  const month = today.slice(0, 7);
  fields.day.value = today;
  fields.month.value = month;
  fields.year.value = today.slice(0, 4);
  fields.after.value = `${month}-01`;
  const next = new Date(`${month}-01T00:00:00Z`);
  next.setUTCMonth(next.getUTCMonth() + 1);
  fields.before.value = next.toISOString().slice(0, 10);
}

function updatePeriod() {
  for (const field of controls.querySelectorAll('[data-period]')) {
    field.hidden = field.dataset.period !== fields.period.value;
    field.querySelector('input').disabled = field.hidden;
  }
}

function updateControlCounts() {
  const data = new FormData(controls);
  byId('group-count').textContent = data.getAll('group_by').length;
  byId('filter-count').textContent = filters.filter(key => data.get(key)?.trim()).length;
}

function showError(message) {
  byId('error-text').textContent = message;
  byId('request-error').hidden = !message;
}

function correct(session) {
  if (inspector.open) inspector.close();
  correctSession(state, edit, session);
}

function inspect(session) {
  byId('inspector-content').replaceChildren(...evidenceInspector(state, session, target => el('button', {
    class: 'small primary', type: 'button', disabled: !target.evidence.length, onclick: () => correct(target),
  }, 'Correct session')));
  inspector.showModal();
  byId('inspector-content').scrollTop = 0;
}

function showDrill(row) {
  drill = row;
  timelineStatus = '';
  location.hash = 'timeline';
}

function timeline() {
  const included = drill && new Set(drill.session_ids);
  const sessions = state.sessions.filter(session => (!included || included.has(session.id)) && (!timelineStatus || session.status === timelineStatus));
  const count = `${sessions.length.toLocaleString()} ${sessions.length === 1 ? 'session' : 'sessions'}`;
  return panel('Work sessions', `${count} · ${state.policy.timezone}`,
    el('div', {class: 'list-controls'},
      el('label', {class: 'field inline'}, el('span', null, 'Status'), el('select', {onchange: event => {
        timelineStatus = event.target.value;
        render();
        content.querySelector('select').focus();
      }}, option('', 'All statuses', !timelineStatus), Object.entries(statuses).map(([key, label]) => option(key, label, key === timelineStatus)))),
      drill && el('div', {class: 'drill'}, el('span', null, `Summary row: ${Object.values(drill.group).join(' / ')}`),
        el('button', {class: 'small', type: 'button', onclick: () => { drill = undefined; render(); content.querySelector('select').focus(); }}, 'Clear')),
    ), sessionList(state, sessions, inspect, {visibility: timelineVisibility, tracks: true}),
    el('p', {class: 'panel-note'}, 'Tracks show elapsed time since the start of each local day and stop at its end. Text durations show whole sessions.'));
}

function render() {
  const view = currentView();
  const [eyebrow, title, description] = views[view];
  byId('eyebrow').textContent = eyebrow;
  byId('title').textContent = title;
  byId('description').textContent = description;
  byId('breadcrumb').textContent = title;
  document.title = `Worklog · ${title}`;
  for (const link of byId('navigation').querySelectorAll('[data-view]')) {
    if (link.dataset.view === view) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  const timezone = byId('timezone');
  timezone.hidden = !state;
  if (state) timezone.textContent = state.policy.timezone;
  controls.hidden = view === 'tasks' || view === 'settings';
  const actions = [];
  if (state && view === 'overview') actions.push(el('button', {type: 'button', onclick: () => downloadSummary(state.summary)}, '↓ Download JSON'));
  if (state && view === 'tasks') actions.push(
    el('button', {type: 'button', disabled: !state.records.tasks.some(task => !task.archived), onclick: () => ruleEditor(state, edit)}, '+ New rule'),
    el('button', {type: 'button', class: 'primary', onclick: () => taskEditor(edit)}, '+ New task'),
  );
  if (state && view === 'settings') actions.push(el('button', {type: 'button', class: 'primary', onclick: () => settingsEditor(state, edit)}, 'Edit policy'));
  byId('heading-actions').replaceChildren(...actions);
  const reviewCount = byId('review-count');
  const count = state?.sessions.filter(session => session.status === 'unassigned' || session.status === 'conflict').length ?? 0;
  reviewCount.hidden = !count;
  reviewCount.textContent = count.toLocaleString();
  if (state) {
    const nodes = {
      overview: () => overview(state, showDrill), timeline: () => [timeline()],
      review: () => review(state, inspect, correct, edit, reviewVisibility), tasks: () => manage(state, edit), settings: () => settings(state),
    };
    content.replaceChildren(...nodes[view]());
  }
}

async function load(query) {
  lastRequestedQuery = query;
  pending?.abort();
  const controller = new AbortController();
  pending = controller;
  content.setAttribute('aria-busy', 'true');
  const undo = byId('notice-actions').querySelector('button');
  if (undo) undo.disabled = true;
  byId('retry').hidden = false;
  showError('');
  try {
    const result = await api(`/api/state?${query}`, {signal: controller.signal});
    if (controller.signal.aborted) return;
    activeQuery = new URLSearchParams(query);
    if (!query.has('date') && !query.has('after')) {
      seedDates(result.policy.timezone);
      if (result.summary.period.start) fields.month.value = result.summary.period.start.slice(0, 7);
      activeQuery.set('date', fields.month.value);
    }
    state = result;
    drill = undefined;
    const task = fields.task.value;
    const options = taskOptions(result.records.tasks, task, 'Any task');
    if (task && !result.records.tasks.some(record => record.id === task)) options.push(option(task, 'Unavailable task', true));
    fields.task.replaceChildren();
    for (const item of options) fields.task.append(item);
    updateControlCounts();
    render();
  } catch (error) {
    if (controller.signal.aborted) return;
    showError(state ? `${error.message} The previous report is still displayed.` : error.message);
    if (!state) content.replaceChildren(empty('Report unavailable', 'Retry or choose a different period.'));
  } finally {
    if (pending === controller) {
      pending = undefined;
      content.setAttribute('aria-busy', 'false');
      if (undo) undo.disabled = false;
    }
  }
}

byId('group-fields').append(...Object.entries(dimensions).map(([key, label]) => el('label', {class: 'check'},
  el('input', {type: 'checkbox', name: 'group_by', value: key, checked: key === 'task'}), label)));
byId('filter-fields').append(...filters.map(key => el('label', {class: 'field'}, el('span', null, dimensions[key]), key === 'task'
  ? el('select', {name: key}, option('', 'Any task'))
  : el('input', {name: key, placeholder: `Any ${key}`, autocomplete: 'off'}))));
seedDates();
controls.addEventListener('change', event => {
  if (event.target === fields.period) updatePeriod();
});
controls.addEventListener('submit', event => {
  event.preventDefault();
  let query;
  try {
    query = queryFor(fields.period.value, new FormData(controls));
  } catch (error) {
    showError(error.message);
    byId('retry').hidden = true;
    return;
  }
  groups.open = filterPopover.open = false;
  load(query);
});
document.addEventListener('click', event => {
  for (const popover of [groups, filterPopover]) {
    if (popover.open && !popover.contains(event.target) && !event.target.closest('button[type="submit"]')) popover.open = false;
  }
});
for (const popover of [groups, filterPopover]) popover.addEventListener('keydown', event => {
  if (event.key === 'Escape' && popover.open) {
    popover.open = false;
    popover.querySelector('summary').focus();
  }
});
byId('retry').addEventListener('click', () => load(lastRequestedQuery));
window.addEventListener('hashchange', () => {
  if (location.hash === '#main') return;
  if (currentView() !== 'timeline') drill = undefined;
  render();
  byId('title').focus();
});
render();
load(activeQuery);
