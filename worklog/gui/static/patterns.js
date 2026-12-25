import {state} from './state.js';

/** The regular expressions of a task, as {attribute: [regex, …]}. */
const directories = ['data.cwd', 'data.directory'];
const quote = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** The key of patterns for an attribute. */
export const patternKey = field => field === 'data.title_matches' ? 'window_title' : field.replace(/^data\./, '');

/** Match exactly one value, everything below a directory, or part of a window title. */
export function valueRegex(field, value) {
  if (field === 'data.title_matches') return quote(value);
  return directories.includes(field) ? `^${quote(value.replace(/\/$/, ''))}(/|$)` : `^${quote(value)}$`;
}

export const addValue = (patterns, field, value) => addRegex(patterns, patternKey(field), valueRegex(field, value));

export function addRegex(patterns, key, regex) {
  const known = patterns[key] ?? [];
  return known.includes(regex) ? patterns : {...patterns, [key]: [...known, regex]};
}

export function removeRegex(patterns, key, regex) {
  const {[key]: known = [], ...rest} = patterns;
  const left = known.filter(other => other !== regex);
  return left.length ? {...patterns, [key]: left} : rest;
}

export const listPatterns = patterns => Object.entries(patterns).flatMap(([key, list]) => list.map(regex => ({key, regex})));

/** Describe a task as its table in tasks.toml. */
const taskTable = ({parent, name, color, archived, over = [], patterns = {}}) =>
  patternTable(patterns, {...(parent && {parent}), name, ...(color && {color}), ...(archived && {archived}), ...(over.length && {over})});

/** Add patterns to a table of the config. */
export function patternTable(patterns, table = {}) {
  for (const [key, list] of Object.entries(patterns)) {
    const [attribute, source] = key.split(/\.(.*)/s, 2).reverse();
    const target = source ? table[source] ??= {} : table;
    target[attribute] = list.length === 1 ? list[0] : list;
  }
  return table;
}

/** Make an ID from a name, which is the name of the table. Several new tasks also need those `taken` by the others. */
export function newTaskId(name, taken = []) {
  const base = name.normalize('NFKD').toLowerCase().replace(/\p{M}/gu, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'task';
  const used = [...state.report.tasks.map(row => row.id), ...taken, 'none', 'several', 'excluded', 'unclaimed'];
  let id = base;
  for (let number = 2; used.includes(id); number++) id = `${base}-${number}`;
  return id;
}

/** Change a task to its new fields. An existing one still has its former `config`. */
export const taskChange = row => ({id: row.id, value: taskTable(row), expected: row.config ?? null});
export const saveTasks = (...rows) => ['tasks', {changes: rows.map(taskChange)}];
/** Change an existing task as it is by then, which returns its new fields. */
export const updateTask = (id, change) => ({tasks}) => {
  const row = tasks.find(row => row.id === id);
  if (!row) throw new Error('This task no longer exists.');
  return saveTasks({...row, ...change(row)});
};
export const deleteTask = ({id, config}) => ['tasks', {changes: [{id, value: null, expected: config}]}];
