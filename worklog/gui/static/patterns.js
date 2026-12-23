/** The regular expressions of a project or task, as {attribute: [regex, …]}. */
const directories = ['data.cwd', 'data.directory'];
const quote = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** The key of patterns for an attribute. */
export const patternKey = field => field === 'data.title_matches' ? 'window_title' : field.replace(/^data\./, '');

/** Add a pattern which matches exactly one value of an attribute, or everything below a directory. */
export function addValue(patterns, field, value) {
  if (field === 'data.title_matches') return addRegex(patterns, patternKey(field), quote(value));
  const regex = directories.includes(field) ? `^${quote(value.replace(/\/$/, ''))}(/|$)` : `^${quote(value)}$`;
  return addRegex(patterns, patternKey(field), regex);
}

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

/** Describe a project as its table in the config. */
export const projectTable = ({name, color, archived, over = [], patterns = {}}) =>
  patternTable(patterns, {name, ...(color && {color}), ...(archived && {archived}), ...(over.length && {over})});

/** Add patterns to a table of the config. */
export function patternTable(patterns, table = {}) {
  for (const [key, list] of Object.entries(patterns)) {
    const [attribute, source] = key.split(/\.(.*)/s, 2).reverse();
    const target = source ? table[source] ??= {} : table;
    target[attribute] = list.length === 1 ? list[0] : list;
  }
  return table;
}

/** Make an ID from a name, which is the name of the table. */
export function projectId(name, taken) {
  const base = name.normalize('NFKD').toLowerCase().replace(/\p{M}/gu, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'project';
  const used = [...taken, 'none', 'several', 'excluded'];
  let id = base;
  for (let number = 2; used.includes(id); number++) id = `${base}-${number}`;
  return id;
}

/** Save projects as a single edit. Each is a draft with the record it replaces, if any. */
export const saveProjects = (...rows) => ['config', {changes: rows.map(({id, draft, record}) =>
  ({table: ['project', id], value: draft ? projectTable(draft) : null, expected: record?.config ?? null}))}];

const taskFields = ['id', 'revision', 'name', 'color', 'archived', 'patterns', 'projects'];

export const taskRecord = record => Object.fromEntries(taskFields.filter(key => key in record).map(key => [key, record[key]]));
export const saveTask = record => ['tasks', taskRecord(record)];
