import {api, post} from './api.js';
import {shade} from './colors.js';
import {el} from './dom.js';
import {byName} from './text.js';

/** The report on screen. The query lives in the URL, so that it survives a reload. */
export const state = {report: null, error: null, busy: false};

const listeners = [];
let request;
let loadedAt = 0;
let edits = Promise.resolve();
let toast = null;

export const onChange = listener => listeners.push(listener);
export const update = () => listeners.forEach(listener => listener());

export const query = () => new URLSearchParams(location.search);
const kept = ['date', 'after', 'before', 'group_by', 'project', 'task', 'subtask'];
/** The attributes to filter by, which stay when another project or task is selected. */
export const filters = () => [...query()].filter(([key]) => !kept.includes(key));
// The report has replaced #review, and tasks are listed below their project.
export const page = () => location.hash.slice(1).replace(/^review$/, '').replace(/^tasks$/, 'projects') || 'report';
export const timezone = () => state.report?.policy.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
export const currentToast = () => toast;

/** Find a project or task by ID, or by path or name as accepted in links. */
const find = (rows, id) => rows.find(row => row.id === id) ?? (id && rows.find(row => pathOf(row).map(({name}) => name).join('/') === id)) ?? rows.find(row => row.name === id);
export const project = id => find(state.report.projects, id);
export const task = id => find(state.report.tasks, id);

export const subtasks = id => state.report.tasks.filter(row => row.parent === id);

/** List a project or task after everything above it. */
export function pathOf(row) {
  const path = [];
  for (let next = row; next && !path.includes(next); next = state.report.tasks.find(other => other.id === next.parent) ?? state.report.projects.find(other => other.id === next.parent)) path.unshift(next);
  return path;
}

const isTask = row => 'parent' in row;

/** Whether a project or task is another one, or below it. */
export const isWithin = (row, other) => !!other && pathOf(row).includes(other);

/** The project which a task belongs to, unless that was deleted. */
export const projectOf = row => pathOf(row).find(other => !isTask(other));

/** Name a task along with those above it, or else a project. */
export const taskName = row => row && (isTask(row) ? pathOf(row).filter(isTask) : [row]).map(({name}) => name).join(' › ');

/** The project or task which the report is about, if any. */
export const selected = () => task(query().get('task')) ?? project(query().get('task')) ?? project(query().get('project'));

/** The query which selects a project or task, or everything. */
export const select = row => ({project: null, task: null, subtask: null, ...(row && {[isTask(row) ? 'task' : 'project']: row.id})});

/** The most specific project or task which a part of a session surely belongs to. */
export function nodeOf(part) {
  const [first, ...rest] = (part.task_id ? [part.task_id] : part.candidates).map(id => pathOf(task(id)));
  return first?.findLast(row => rest.every(path => path.includes(row))) ?? project(part.project_id);
}

/** Name a project or task along with everything above it. */
export const pathName = row => pathOf(row).map(({name}) => name).join(' › ');

/** The color to show for a project or task, which has some of those above it. */
export function tint(row) {
  const [own, ...above] = pathOf(row).reverse();
  return above.reduce((color, parent) => `color-mix(in oklab, ${shade(parent.color)} 25%, ${color})`, shade(own?.color));
}

/** Sort projects or tasks below their parent, those with subtasks first and then by name. */
export function sortTasks(rows) {
  const paths = new Map(rows.map(row => [row, pathOf(row)]));
  const divided = new Set(rows.filter(row => !row.archived).map(row => row.parent));
  return [...rows].sort((a, b) => {
    const [left, right] = [paths.get(a), paths.get(b)];
    const index = left.findIndex((row, position) => row !== right[position]);
    return index < 0 ? left.length - right.length : right[index] ? divided.has(right[index].id) - divided.has(left[index].id) || byName(left[index], right[index]) : 1;
  });
}

/** Divide the report of a project or task by those below it. */
export const defaultGroup = () => {
  const row = state.report && selected();
  return row && subtasks(row.id).length ? 'task' : 'project';
};

function reportQuery() {
  const params = query();
  if (!params.has('group_by')) params.set('group_by', defaultGroup());
  return params;
}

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

export async function load() {
  request?.abort();
  const controller = request = new AbortController();
  const known = !!state.report;
  state.busy = true;
  update();
  try {
    state.report = await api(`/api/report?${reportQuery()}`, {signal: controller.signal});
    state.error = null;
    loadedAt = Date.now();
  } catch (error) {
    if (controller.signal.aborted) return;
    state.error = error.message;
  }
  if (request === controller) {
    request = undefined;
    state.busy = false;
    // Only the report says whether the task has subtasks to group by.
    if (!known && state.report && !query().has('group_by') && defaultGroup() !== state.report.summary.group_by.join()) load();
    else update();
  }
}

/** Reload when returning to a report which may be out of date. */
export function refresh() {
  if (!request && Date.now() - loadedAt > 60_000) load();
}

/** Filter by the ID of a record which is about to change, or no longer if it is about to be deleted. */
export function keepFilter(kind, id, deleted) {
  const params = query();
  const lookup = {project, task}[kind];
  if (!params.has(kind) || lookup(params.get(kind))?.id !== id) return;
  history.replaceState(null, '', href({[kind]: deleted ? null : id}));
}

export function dismiss() {
  toast = null;
  update();
}

/**
 * Apply one edit, or several, as a single step to undo. Each is [action, body].
 */
export function edit(message, ...steps) {
  const run = async () => {
    const results = [];
    let failure;
    state.busy = true;
    update();
    const search = location.search;
    try {
      for (const [action, body] of steps) {
        results.push(await post(`/api/edit/${action}?${reportQuery()}`, body));
      }
    } catch (error) {
      failure = error;
    }
    state.busy = !!request;
    if (results.length) {
      const undos = results.map(result => result.undo).reverse();
      const undo = undos.length === 1 ? undos[0] :
        {action: undos[0].action, body: {changes: undos.flatMap(item => item.body.changes)}};
      toast = {message, undo: message ? () => edit('', [undo.action, undo.body]) : null};
      if (search === location.search && !request) {
        state.report = results.at(-1).report;
        state.error = null;
        loadedAt = Date.now();
      } else load();
    }
    if (failure) {
      toast = {...toast, message: failure.message, error: true};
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
