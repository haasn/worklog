import {api, downloadSummary} from './api.js';
import {el, empty, option} from './dom.js';
import {dimensions, evidenceInspector, negligible, overview, panel, queryFor, sessionList, statuses, taskOptions} from './report.js';
import {localDate} from './time.js';
import {createEditor} from './editor.js';
import {manage, taskEditor, tasksInScope} from './manage.js';
import {correctSession, review} from './review.js';
import {settings} from './settings.js';
import {isDataKey, observedInput, projectScope, selectorCatalog, selectorLabels} from './selectors.js';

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
const newProject = byId('new-project');
const projectChooser = byId('project-chooser');
const projectSearch = byId('project-search');
const projectChoices = byId('project-choices');
const chooserError = byId('project-chooser-error');
const allProjects = byId('all-projects');
const projectLinks = byId('project-links');
const catalog = selectorCatalog();
const dataFilters = new Map();
let detectedProjects = [];
let changingProjects = false;
let scope;
let requestedScope;
let filterAttempt = 0;
let state;
let activeQuery = new URLSearchParams('group_by=task');
let lastRequestedQuery = activeQuery;
let pending;
let drill;
let timelineStatus = '';
const timelineVisibility = {};
const reviewVisibility = {};
function refreshReport(success, undo) {
  notify(success, undo);
  return pending ? load(lastRequestedQuery, requestedScope) : load(activeQuery, scope);
}
const openEditor = createEditor(byId('editor'), (_query, success, undo) => refreshReport(success, undo));
const edit = options => openEditor(state, activeQuery, options);
edit.policySaved = undo => refreshReport('Accounting policy updated.', undo);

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
  byId('filter-count').textContent = [...activeQuery.keys()].filter(key => key === 'task' || Object.hasOwn(selectorLabels, key) || isDataKey(key)).length;
}

function draftScope() {
  return projectScope(projectFilter.text(), projectFilter.literal(), detectedProjects);
}

async function detectProjects() {
  detectedProjects = (await catalog.get()).project;
}

async function draftSelectors() {
  await detectProjects();
  return catalog.scoped(draftScope());
}

function updateTaskFilter(projectScope) {
  if (!state) return;
  const selected = fields.task.value;
  const tasks = tasksInScope(state.records.tasks, projectScope);
  fields.task.replaceChildren(...taskOptions(tasks, selected, 'Any task'));
}

function applyProject(project) {
  filterAttempt++;
  projectFilter.set(project ?? '', project !== undefined);
  const nextScope = draftScope();
  const query = new URLSearchParams(lastRequestedQuery);
  if (nextScope) query.set('project', nextScope.pattern);
  else query.delete('project');
  if (state && nextScope && !tasksInScope(state.records.tasks, nextScope).some(task => task.id === query.get('task'))) query.delete('task');
  if (!query.has('task')) fields.task.value = '';
  return load(query, nextScope);
}

function renderProjectLinks(projects) {
  const previous = state?.records.projects;
  if (previous?.length === projects.length && projects.every((row, i) => row.revision === previous[i].revision)) return;
  const sorted = [...projects].sort((a, b) => a.name.localeCompare(b.name));
  projectLinks.replaceChildren(...sorted.map(({name, id, revision}) => el('div', {class: 'project-row'},
    el('button', {class: 'project-link', type: 'button', 'data-project': name, title: name,
      onclick: () => applyProject(name)}, name),
    el('button', {class: 'small project-action', type: 'button', title: 'Remove from sidebar',
      'aria-label': `Remove ${name} from sidebar`, onclick: () => changeProject({id, revision, deleted: true}, name)}, '×'))));
}

function renderProjectChoices() {
  const selected = new Set(state.records.projects.map(row => row.name));
  const search = projectSearch.value.trim().toLowerCase();
  const matches = detectedProjects.filter(name => !selected.has(name) && name.toLowerCase().includes(search));
  const buttons = matches.slice(0, 100).map(name => el('button', {type: 'button',
    onclick: () => changeProject({name}, name)}, name));
  projectChoices.replaceChildren(...buttons, ...(!matches.length || matches.length > buttons.length ? [el('p', {role: 'status'},
    matches.length ? 'Type to narrow the choices.' : search ? 'No matching projects to add.' : 'No detected projects to add.')] : []));
}

function showChooserError(message) {
  chooserError.textContent = message;
  chooserError.hidden = !message;
}

async function openProjectChooser() {
  if (changingProjects) return;
  projectSearch.value = '';
  projectSearch.disabled = true;
  showChooserError('');
  projectChoices.replaceChildren(el('p', {role: 'status'}, 'Loading detected projects…'));
  projectChooser.showModal();
  try {
    await detectProjects();
    renderProjectChoices();
    projectSearch.disabled = false;
    if (projectChooser.open) projectSearch.focus();
  } catch (error) {
    projectChoices.replaceChildren();
    showChooserError(error.message);
  }
}

async function changeProject(body, name) {
  if (changingProjects) return;
  changingProjects = true;
  projectChoices.inert = true;
  showChooserError('');
  try {
    await api('/api/projects', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    if (!body.deleted) {
      projectChooser.close();
      await applyProject(name);
    } else if (name === scope?.exact || name === requestedScope?.exact) {
      allProjects.focus();
      await applyProject();
    } else {
      newProject.focus();
      await load(pending ? lastRequestedQuery : activeQuery, pending ? requestedScope : scope);
    }
  } catch (error) {
    if (projectChooser.open) showChooserError(error.message);
    else showError(error.message);
  } finally {
    projectChoices.inert = false;
    changingProjects = false;
  }
}

function markProjects() {
  allProjects.setAttribute('aria-pressed', String(!scope));
  for (const button of projectLinks.querySelectorAll('[data-project]')) {
    button.setAttribute('aria-pressed', String(button.dataset.project === scope?.exact));
  }
}

function widenPeriod() {
  return activeQuery.get('date') !== 'all' && el('button', {class: 'small', type: 'button', onclick: () => {
    fields.period.value = 'all';
    updatePeriod();
    const query = new URLSearchParams(activeQuery);
    query.delete('after');
    query.delete('before');
    query.set('date', 'all');
    load(query, scope);
  }}, 'View all time');
}

function showError(message) {
  byId('error-text').textContent = message;
  byId('request-error').hidden = !message;
}

function correct(session) {
  if (inspector.open) inspector.close();
  correctSession(state, edit, session, scope);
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
  const widen = !state.sessions.length && widenPeriod();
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
    widen && el('div', {class: 'panel-note'}, widen),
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
  byId('project-scope').hidden = !scope || view === 'settings';
  byId('scope-name').textContent = scope?.exact !== undefined ? `Project: ${scope.exact}` : scope ? `Project search: ${scope.text}` : '';
  markProjects();
  const actions = [];
  if (state && view === 'overview') actions.push(el('button', {type: 'button', onclick: () => downloadSummary(state.summary)}, '↓ Download JSON'));
  if (state && view === 'tasks') actions.push(
    el('button', {type: 'button', class: 'primary', onclick: () => taskEditor(edit, {catalog, project: scope?.exact})}, '+ New task'),
  );
  byId('heading-actions').replaceChildren(...actions);
  const reviewCount = byId('review-count');
  const count = state?.sessions.filter(session => !negligible(session) && (session.status === 'unassigned' || session.status === 'conflict')).length ?? 0;
  reviewCount.hidden = !count;
  reviewCount.textContent = count.toLocaleString();
  if (state) {
    const nodes = {
      overview: () => overview(state, showDrill, widenPeriod()), timeline: () => [timeline()],
      review: () => review(state, inspect, correct, edit, {visibility: reviewVisibility, scope, catalog, widenPeriod: widenPeriod()}),
      tasks: () => manage(state, edit, {catalog, scope}), settings: () => settings(state, edit),
    };
    const next = nodes[view]();
    // Leave the live Settings controls attached so a refresh doesn't blur an edit.
    if (view !== 'settings' || content.firstElementChild !== next[0]) content.replaceChildren(...next);
  }
}

async function load(query, nextScope = scope) {
  lastRequestedQuery = query;
  requestedScope = nextScope;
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
    renderProjectLinks(result.records.projects);
    newProject.disabled = false;
    state = result;
    scope = nextScope;
    drill = undefined;
    updateTaskFilter(draftScope());
    updateControlCounts();
    render();
    return result;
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
const projectFilter = observedInput('Project', {placeholder: 'Find a project', choices: async () => (await catalog.get()).project,
  onchange: () => updateTaskFilter(draftScope())});
const selectorFilters = new Map(Object.entries(selectorLabels).filter(([key]) => key !== 'project').map(([key, label]) => [key,
  observedInput(label, {placeholder: `Any ${label.toLowerCase()}`, choices: async () => (await draftSelectors())[key] ?? []})]));
byId('filter-fields').append(projectFilter.field,
  el('label', {class: 'field'}, el('span', null, 'Task'), el('select', {name: 'task'}, option('', 'Any task'))),
  ...[...selectorFilters.values()].map(input => input.field));
const addDataFilter = byId('add-data-filter');
addDataFilter.addEventListener('click', () => {
  const key = observedInput('Event data key', {placeholder: 'data.cwd', choices: async () => Object.keys(await draftSelectors()).filter(isDataKey)});
  const value = observedInput('Event data value', {placeholder: 'Any value', choices: async () => (await draftSelectors())[key.text()] ?? []});
  const row = el('div', {class: 'data-filter'}, key.field, value.field,
    el('button', {class: 'small', type: 'button', 'aria-label': 'Remove event data filter', onclick: () => {
      dataFilters.delete(row);
      row.remove();
      addDataFilter.focus();
    }}, '×'));
  dataFilters.set(row, {key, value});
  byId('data-filters').append(row);
  key.input.focus();
});
allProjects.addEventListener('click', () => applyProject());
byId('clear-project').addEventListener('click', () => {
  applyProject();
  allProjects.focus();
});
newProject.addEventListener('click', openProjectChooser);
projectSearch.addEventListener('input', renderProjectChoices);
projectChooser.addEventListener('cancel', event => { if (changingProjects) event.preventDefault(); });
projectChooser.querySelector('form').addEventListener('submit', event => { if (changingProjects) event.preventDefault(); });
seedDates();
controls.addEventListener('change', event => {
  if (event.target === fields.period) updatePeriod();
});
controls.addEventListener('submit', async event => {
  event.preventDefault();
  const attempt = ++filterAttempt;
  if (projectFilter.text() && projectFilter.literal() === undefined) {
    await detectProjects().catch(() => {});
    if (attempt !== filterAttempt) return;
  }
  let query;
  const nextScope = draftScope();
  try {
    query = queryFor(fields.period.value, new FormData(controls));
    if (fields.task.value) query.set('task', fields.task.value);
    if (nextScope) query.set('project', nextScope.pattern);
    for (const [key, input] of selectorFilters) if (input.pattern()) query.set(key, input.pattern());
    for (const {key, value} of dataFilters.values()) {
      if (!value.pattern()) continue;
      if (!isDataKey(key.text())) throw new Error('Choose an event data key or enter one such as data.cwd.');
      if (query.has(key.text())) throw new Error(`Use ${key.text()} only once in the report filters.`);
      query.set(key.text(), value.pattern());
    }
  } catch (error) {
    showError(error.message);
    byId('retry').hidden = true;
    return;
  }
  groups.open = filterPopover.open = false;
  load(query, nextScope);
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
byId('retry').addEventListener('click', () => load(lastRequestedQuery, requestedScope));
window.addEventListener('hashchange', () => {
  if (location.hash === '#main') return;
  if (currentView() !== 'timeline') drill = undefined;
  render();
  byId('title').focus();
});
render();
load(activeQuery);
