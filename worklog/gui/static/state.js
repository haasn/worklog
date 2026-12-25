import {api, post} from './api.js';
import {shade} from './colors.js';
import {el} from './dom.js';
import {byName} from './text.js';

/** The last report, and the query it is for. The one to show lives in the URL, so that it survives a reload. */
export const state = {report: null, search: null, error: null};
/** Where the page on screen was rendered. */
let shown = null;
export const setShown = () => { shown = location.href; };

const listeners = [];
/** What the server last reported, even if a later edit is about to replace it. */
let latest = null;
let request;
let loadedAt = 0;
let edits = Promise.resolve();
let waiting = 0;
let toast = null;

export const onChange = listener => listeners.push(listener);
export const update = () => listeners.forEach(listener => listener());

export const query = () => new URLSearchParams(location.search);
const kept = ['date', 'after', 'before', 'group_by', 'project', 'task', 'subtask'];
/** The attributes to filter by, which stay when another project or task is selected. */
export const filters = () => [...query()].filter(([key]) => !kept.includes(key));
export const page = () => location.hash === '#settings' ? 'settings' : 'report';
export const timezone = () => state.report?.policy.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
export const currentToast = () => toast;

/** Projects are the tasks at the top. */
export const isProject = row => row.parent == null;
export const projects = () => state.report.tasks.filter(isProject);

/** Find a task by ID, or by path or name as accepted in links. */
const find = (rows, id) => rows.find(row => row.id === id) ?? (id && rows.find(row => pathOf(row).map(({name}) => name).join('/') === id)) ?? rows.find(row => row.name === id);
export const project = id => find(projects(), id);
export const task = id => find(state.report.tasks, id);

export const subtasks = id => state.report.tasks.filter(row => row.parent === id);

/** List a task after everything above it. */
export function pathOf(row) {
  const path = [];
  for (let next = row; next && !path.includes(next); next = state.report.tasks.find(other => other.id === next.parent)) path.unshift(next);
  return path;
}

/** Whether a task is another one, or below it. */
export const isWithin = (row, other) => !!other && pathOf(row).includes(other);

/** The project which a task belongs to, unless that was deleted. */
export const projectOf = row => pathOf(row).find(isProject);

/** Name a task along with those above it, or else a project. */
export const taskName = row => row && (isProject(row) ? [row] : pathOf(row).filter(other => !isProject(other))).map(({name}) => name).join(' › ');

/** The task which the report is about, if any. */
export const selected = () => task(query().get('task')) ?? project(query().get('project'));

/** What does not count as work, divided by whether somebody or a rule decided that. */
export const uncounted = {unclaimed: 'Unassigned', excluded: 'Not work'};
export const isUncounted = () => ['none', ...Object.keys(uncounted)].includes(query().get('project'));

/** The query which selects a task, or everything. */
export const select = row => ({project: null, task: row?.id ?? null, subtask: null});

/** The most specific task which a part of a session surely belongs to. */
export function nodeOf(part) {
  const [first, ...rest] = (part.task_id ? [part.task_id] : part.candidates).map(id => pathOf(task(id)));
  return first?.findLast(row => rest.every(path => path.includes(row))) ?? project(part.project_id);
}

/** Name a task along with everything above it. */
export const pathName = row => pathOf(row).map(({name}) => name).join(' › ');

/** The color to show for a task, which has some of those above it. */
export function tint(row) {
  const [own, ...above] = pathOf(row).reverse();
  return above.reduce((color, parent) => `color-mix(in oklab, ${shade(parent.color)} 25%, ${color})`, shade(own?.color));
}

/** Sort tasks below their parent, those with subtasks first and then by name. */
export function sortTasks(rows) {
  const paths = new Map(rows.map(row => [row, pathOf(row)]));
  const divided = new Set(rows.filter(row => !row.archived).map(row => row.parent));
  return [...rows].sort((a, b) => {
    const [left, right] = [paths.get(a), paths.get(b)];
    const index = left.findIndex((row, position) => row !== right[position]);
    return index < 0 ? left.length - right.length : right[index] ? divided.has(right[index].id) - divided.has(left[index].id) || byName(left[index], right[index]) : 1;
  });
}

/** What the time can be divided by. */
export const groupings = {task: 'Task', source: 'Source', machine: 'Machine', repository: 'Repository', branch: 'Branch'};

/** Whether the report has a level below what is selected. */
export function isDivided() {
  const params = query();
  if (params.has('subtask') || params.get('task') === 'none') return false;
  // Only the report says which tasks have others below them.
  const row = state.report && selected();
  return row ? subtasks(row.id).length > 0 : !state.report || params.get('project') === 'none' || !params.has('project') && !params.has('task');
}

export const defaultGroup = () => isDivided() ? 'task' : state.report && selected() ? 'branch' : 'source';

/** What the time is divided by. Links can also have the former or several groupings. */
export function groupBy() {
  const named = (query().get('group_by') ?? '').split(',').map(name => ['project', 'subtask'].includes(name) ? 'task' : name)
    .find(name => Object.hasOwn(groupings, name));
  return named && (named !== 'task' || isDivided()) ? named : defaultGroup();
}

function reportQuery() {
  const params = query();
  const group = groupBy();
  params.set('group_by', group === 'task' && !params.has('project') && !params.has('task') ? 'project' : group);
  return params;
}

/** Whether the report is divided differently, as what is below the selected task was not known or has changed. */
const isOutdated = () => state.report.summary.group_by.join() !== reportQuery().get('group_by');

export function href(changes, target = page()) {
  const params = query();
  for (const [key, value] of Object.entries(changes)) {
    if (value == null) params.delete(key);
    else params.set(key, value);
  }
  const search = params.toString();
  return `${location.pathname}${search && `?${search}`}#${target}`;
}

export function navigate(changes, target) {
  const before = location.search;
  history.replaceState({top: window.scrollY}, '');
  history.pushState(null, '', href(changes, target));
  toast = null;
  if (location.search === before) update();
  else load();
}

export function link(changes, target, ...content) {
  return el('a', {href: href(changes, target), onclick: event => {
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    navigate(changes, target);
  }}, content);
}

/** Show that something is going on, without rendering the page again. */
const setBusy = busy => document.getElementById('content').setAttribute('aria-busy', String(busy));

export async function load() {
  request?.abort();
  const controller = request = new AbortController();
  const {search} = location;
  setBusy(true);
  let changed = true;
  try {
    latest = await api(`/api/report?${reportQuery()}`, {signal: controller.signal});
    changed = !!state.error || search !== state.search || JSON.stringify(latest) !== JSON.stringify(state.report);
    if (changed) state.report = latest;
    state.search = search;
    state.error = null;
    loadedAt = Date.now();
  } catch (error) {
    if (controller.signal.aborted) return;
    state.error = error.message;
  }
  if (request === controller) {
    request = undefined;
    setBusy(false);
    if (!state.error && (search !== location.search || isOutdated())) load();
    else if (changed || shown !== location.href) update();
  }
}

/** Reload when returning to a report which may be out of date. */
export function refresh() {
  if (!request && Date.now() - loadedAt > 60_000) load();
}

/**
 * Select a task by its ID if it is about to change, or no longer if it is about to be deleted.
 * Returns a function to go back if that fails.
 */
export function keepSelected(id, deleted) {
  if (selected()?.id !== id) return () => {};
  const before = location.href;
  history.replaceState(null, '', href({project: null, task: deleted ? null : id}));
  const {href: after} = location;
  return () => {
    if (location.href !== after || after === before) return;
    history.replaceState(null, '', before);
    load();
  };
}

export function dismiss() {
  toast = null;
  update();
}

/**
 * Apply one edit, or several, as a single step to undo. Each is [action, body], or returns that for the latest
 * report, so that it can follow others which are not done yet.
 */
export function edit(message, ...steps) {
  waiting++;
  const run = async () => {
    waiting--;
    const results = [];
    let failure;
    setBusy(true);
    const {search} = location;
    try {
      for (const step of steps) {
        const [action, body] = typeof step === 'function' ? step(latest) : step;
        const result = await post(`/api/edit/${action}?${reportQuery()}`, body);
        results.push(result);
        latest = result.report ?? latest;
      }
    } catch (error) {
      failure = error;
    }
    setBusy(!!request);
    if (results.length) {
      const undos = results.map(result => result.undo).reverse();
      const undo = undos.length === 1 ? undos[0] :
        {action: undos[0].action, body: {changes: undos.flatMap(item => item.body.changes)}};
      toast = {message, undo: message ? () => edit('', [undo.action, undo.body]) : null};
      if (waiting && !failure) {
        // The next edit also reports this one, and may already be on screen.
      } else if (!results.at(-1).report) {
        // What the report was about is gone.
        history.replaceState(null, '', href(select()));
        load();
      } else if (search === location.search && !request) {
        state.report = results.at(-1).report;
        state.search = search;
        state.error = null;
        if (isOutdated()) load();
      } else load();
    }
    if (failure) {
      // Only what was saved before it failed can be undone.
      toast = {message: failure.message, error: true, undo: results.length ? toast.undo : null};
      update();
      // The report was probably out of date.
      load();
      throw failure;
    }
    if (!message) toast = null;
    update();
    return results;
  };
  const result = edits.then(run);
  edits = result.catch(() => {});
  return result;
}
