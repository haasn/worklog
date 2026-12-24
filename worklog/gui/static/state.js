import {api, post} from './api.js';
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
// The report has replaced #review.
export const page = () => location.hash.slice(1).replace(/^review$/, '') || 'report';
export const timezone = () => state.report?.policy.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
export const currentToast = () => toast;

/** Find a project or task by ID, or by name as accepted in links. */
const find = (rows, id) => rows.find(row => row.id === id) ?? rows.find(row => row.name === id);
export const project = id => find(state.report.projects, id);
export const task = id => find(state.report.tasks, id);

export const subtasks = id => state.report.tasks.filter(row => row.parent === id);

/** Name a task along with the one it belongs to. */
export const taskName = row => row?.parent ? `${task(row.parent).name} › ${row.name}` : row?.name;

/** Sort tasks by name, with subtasks below their parent. */
export function sortTasks(rows) {
  const top = row => row.parent ? task(row.parent) : row;
  return [...rows].sort((a, b) => byName(top(a), top(b)) || !!a.parent - !!b.parent || byName(a, b));
}

/** Divide the report of a task with subtasks by those. */
export const defaultGroup = () => {
  const row = state.report && task(query().get('task'));
  return row && subtasks(row.id).length ? 'subtask' : 'project';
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
