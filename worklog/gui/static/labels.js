import {api, post} from './api.js';
import {el} from './dom.js';
import {excludeValue} from './exclude.js';
import {fieldName, nextColor, patternName, pickAttribute, pickValue} from './fields.js';
import {addRegex, addValue, listPatterns, patternKey, projectId, removeRegex, saveProjects, saveTask} from './patterns.js';
import {dot, openPicker} from './picker.js';
import {edit, keepFilter, link, project, state, timezone} from './state.js';
import {byName, countSessions, describeMatches, plural} from './text.js';
import {hours, timeLabel} from './time.js';

const projectIds = () => state.report.projects.map(row => row.id);

const attributeText = ({field, value}) => [el('span', {class: 'muted'}, fieldName(field)), ` ${value}`];
const patternText = ({key, regex}) => [el('span', {class: 'muted'}, patternName(key)), ' ', el('code', null, regex)];
// Most suggestions are detected projects, so only name other attributes.
const suggestionText = item => item.field === 'project' ? item.value : attributeText(item);
/** Show which patterns of both projects match the same entries, and what they found there. */
const overlapReasons = (rules, own) => el('ul', {class: 'reasons'}, [...rules].sort((a, b) => !!a.project_id - !!b.project_id).map(rule =>
  el('li', null, el('strong', null, rule.project_id ? project(rule.project_id)?.name : own), ' by ', patternText(rule),
    el('ul', null, rule.values.map(item => el('li', null, item.value === null ? el('span', {class: 'muted'}, fieldName(item.field)) : attributeText(item), el('span', {class: 'muted'}, ` × ${item.count.toLocaleString()}`))),
      rule.distinct > rule.values.length && el('li', {class: 'muted'}, `and ${rule.distinct - rule.values.length} more`)))));
const chip = (content, label, remove) => el('span', {class: 'chip'}, content,
  el('button', {type: 'button', 'aria-label': `Remove ${label}`, onclick: remove}, '×'));

const trunks = ['master', 'main', 'trunk', 'develop'];

/** The branches of projects which were last used and no task matches. */
const freeBranches = async projects => (await api(`/api/branches?${new URLSearchParams({projects: projects.join()})}`)).branches
  .filter(row => !row.task && row.projects.length && !trunks.includes(row.branch));

/** Whether a pattern being edited covers a branch. Unlike the server, this may not understand all of Python's syntax. */
const matchesBranch = (patterns, branch) => (patterns.branch ?? []).some(regex => {
  try {
    return new RegExp(regex, 'i').test(branch);
  } catch {
    return false;
  }
});

/** Edit or create a project or task. The two only differ in what they relate to. */
export function editLabel(kind, record = {}) {
  const noun = kind === 'projects' ? 'project' : 'task';
  const draft = {name: '', color: nextColor(state.report[kind]), archived: false, patterns: {}, projects: [], ...record};
  const winners = new Map();
  /** Which project already wins over the other, if either. */
  const winner = id => {
    const own = record.over?.includes(id);
    const other = record.id && project(id)?.over.includes(record.id);
    return own === other ? null : own ? 'this' : other ? 'other' : null;
  };
  let generation = 0;
  const name = el('input', {value: draft.name, required: true, autocomplete: 'off', placeholder: 'Name'});
  const color = el('input', {type: 'color', value: draft.color ?? '#8a93a6', 'aria-label': 'Color', oninput: () => { draft.color = color.value; }});
  const attributes = el('div', {class: 'chips'});
  const branches = el('div', {class: 'chips'});
  const recent = el('div', {class: 'chips'});
  const linked = el('div', {class: 'chips'});
  const matches = el('div', {class: 'matches', 'aria-live': 'polite'});
  const suggestions = el('div', {class: 'chips'});
  const problem = el('p', {class: 'problem', role: 'alert', hidden: true});
  const submit = el('button', {class: 'primary'}, record.id ? 'Save' : `Create ${noun}`);
  const archive = record.id && el('button', {type: 'button', onclick: toggleArchived}, record.archived ? 'Unarchive' : 'Archive');

  const key = el('input', {class: 'pattern-key', list: 'pattern-keys', placeholder: 'Anything', 'aria-label': 'Attribute, such as branch or git.branch', spellcheck: 'false', autocomplete: 'off'});
  const regex = el('input', {class: 'pattern-regex', placeholder: 'Regular expression', 'aria-label': 'Regular expression', spellcheck: 'false', autocomplete: 'off',
    onkeydown: event => { if (event.key === 'Enter' && regex.value) { event.preventDefault(); addTyped(); } }});
  const addTyped = () => {
    if (!regex.value) return;
    draft.patterns = addRegex(draft.patterns, key.value.trim() || 'match', regex.value);
    key.value = regex.value = '';
    render();
  };
  const keys = el('datalist', {id: 'pattern-keys'});
  api('/api/fields').then(({fields}) => keys.replaceChildren(...[...new Set(['window_title', 'page', 'page_title', ...fields.map(({field}) => field.replace(/^data\./, ''))])]
    .map(value => el('option', {value})))).catch(() => {});

  const add = (field, value) => {
    draft.patterns = addValue(draft.patterns, field, value);
    if (!name.value) name.value = value.split('/').filter(Boolean).at(-1);
    render();
  };

  const addTypedValue = (field, text) => {
    draft.patterns = addRegex(draft.patterns, patternKey(field), text);
    render();
  };

  let free = [];
  let freeOf;
  /** Offer branches to add with one click. */
  function suggestBranches() {
    const scope = draft.projects.join();
    if (freeOf !== scope) {
      freeOf = scope;
      freeBranches(draft.projects).then(rows => {
        if (freeOf !== scope) return;
        free = rows;
        suggestBranches();
      }).catch(() => {});
    }
    const rest = free.filter(({branch}) => !matchesBranch(draft.patterns, branch)).slice(0, 8);
    recent.replaceChildren(...rest.map(({branch}) => el('button', {type: 'button', class: 'label empty-label', onclick: () => add('branch', branch)}, `+ ${branch}`)));
  }

  async function count() {
    const request = ++generation;
    if (!Object.keys(draft.patterns).length) {
      matches.replaceChildren(kind === 'tasks' ? 'Without patterns, only label sessions by hand.' : 'Add a pattern to match activity.');
      return;
    }
    try {
      const result = await post('/api/match', {patterns: draft.patterns, ...(draft.id && {id: draft.id}), ...(kind === 'tasks' && {projects: draft.projects})});
      if (request !== generation) return;
      const latest = result.last && `, last on ${timeLabel(result.last, timezone(), true)}`;
      const shared = kind === 'projects' ? result.shared.sort((a, b) => !!winner(a.project_id) - !!winner(b.project_id)) : [];
      matches.replaceChildren(el('p', null, describeMatches(result) + (latest ?? '')),
        ...shared.map(({project_id: id, count: number, rules}) => {
          const other = project(id);
          const settled = winner(id);
          const option = (value, label) => el('label', null, el('input', {type: 'radio', name: `over-${id}`, checked: (winners.get(id) ?? settled) === value,
            onchange: () => { if (value === settled) winners.delete(id); else winners.set(id, value); }}), label);
          return el('fieldset', {class: `shared${settled ? '' : ' unsettled'}`}, el('legend', null, `${number.toLocaleString()} of them also match ${other.name}. Count them as:`),
            option('this', name.value || 'This project'), option('other', other.name),
            el('details', {open: !settled}, el('summary', null, 'Why both match'), overlapReasons(rules, name.value || 'This project')));
        }));
    } catch (error) {
      if (request === generation) matches.replaceChildren(el('p', {class: 'problem'}, error.message));
    }
  }

  function render() {
    const chips = listPatterns(draft.patterns).map(item => {
      const own = kind === 'tasks' && item.key === 'branch';
      const remove = () => { draft.patterns = removeRegex(draft.patterns, item.key, item.regex); render(); };
      const text = el('button', {type: 'button', class: 'pattern', title: 'Edit', onclick: () => {
        remove();
        key.value = item.key === 'match' ? '' : item.key;
        regex.value = item.regex;
        regex.focus();
      }}, own ? el('code', null, item.regex) : patternText(item));
      return {own, node: chip(text, `${patternName(item.key)} ${item.regex}`, remove)};
    });
    const nodes = own => chips.filter(item => item.own === own).map(item => item.node);
    attributes.replaceChildren(...nodes(false), el('button', {type: 'button', class: 'label empty-label', onclick: event => pickAttribute(event.currentTarget, {
      placeholder: 'Match by…', projects: kind === 'tasks' ? draft.projects.join() : '', onpick: add, onregex: addTypedValue,
    })}, '+ Recorded value'));
    if (kind === 'tasks') {
      branches.replaceChildren(...nodes(true), el('button', {type: 'button', class: 'label empty-label', onclick: event =>
        pickValue(event.currentTarget, {field: 'branch', projects: draft.projects.join(), onpick: add, onregex: addTypedValue})}, '+ Branch'));
      suggestBranches();
    }
    if (kind === 'tasks') linked.replaceChildren(...draft.projects.map(id => chip([dot(project(id)?.color), project(id)?.name ?? 'Deleted project'], project(id)?.name, () => {
      draft.projects = draft.projects.filter(other => other !== id);
      render();
    })), el('button', {type: 'button', class: 'label empty-label', onclick: event => openPicker(event.currentTarget, {
      label: 'Project', placeholder: 'Project…',
      items: state.report.projects.filter(row => !row.archived && !draft.projects.includes(row.id)).map(row => ({label: row.name, color: row.color,
        pick: () => { draft.projects = [...draft.projects, row.id]; render(); }})),
    })}, '+ Project'));
    count();
  }

  function fail(error) {
    problem.textContent = error.message;
    problem.hidden = false;
  }

  async function save(steps, deleted = false) {
    submit.disabled = true;
    if (record.id) keepFilter(noun, record.id, deleted);
    try {
      await edit(...steps);
      dialog.close();
    } catch (error) {
      fail(error);
    } finally {
      submit.disabled = false;
    }
  }

  const content = () => JSON.stringify([name.value.trim(), draft.color, draft.patterns, draft.projects, [...winners], key.value, regex.value]);
  const saved = content();

  /** Applies at once, but leaves any other changes to be saved or cancelled. */
  async function toggleArchived() {
    const archived = !record.archived;
    const changed = {...record, archived};
    archive.disabled = submit.disabled = true;
    problem.hidden = true;
    keepFilter(noun, record.id);
    try {
      const [{report}] = await edit(`${archived ? 'Archived' : 'Unarchived'} ${record.name}`,
        kind === 'projects' ? saveProjects({id: record.id, draft: changed, record}) : saveTask(changed));
      if (content() === saved) {
        dialog.close();
        return;
      }
      record = report[kind].find(row => row.id === record.id);
      Object.assign(draft, {archived, revision: record.revision});
      archive.textContent = archived ? 'Unarchive' : 'Archive';
    } catch (error) {
      fail(error);
    } finally {
      archive.disabled = submit.disabled = false;
    }
  }

  const form = el('form', {class: 'editor', onsubmit: event => {
    event.preventDefault();
    addTyped();
    draft.name = name.value.trim();
    const own = record.id ?? projectId(draft.name, projectIds());
    const steps = [kind === 'projects' ? saveProjects({id: own, draft, record}) : saveTask(draft)];
    for (const [id, chosen] of winners) {
      steps.push(['prefer', chosen === 'this' ? {project_id: own, over: [id]} : {project_id: id, over: [own]}]);
    }
    save([`${record.id ? 'Saved' : 'Created'} ${draft.name}`, ...steps]);
  }},
  el('div', {class: 'editor-name'}, color, name),
  kind === 'tasks' && el('section', null, el('h3', null, 'Projects'), linked, el('p', {class: 'hint'}, 'If any are set, the task only matches within them.')),
  kind === 'tasks' && el('section', null, el('h3', null, 'Branches'), branches, recent),
  el('section', null, el('h3', null, kind === 'tasks' ? 'Other patterns' : 'Matches any of'), attributes,
    el('div', {class: 'pattern-form'}, key, regex, el('button', {type: 'button', onclick: addTyped}, 'Add'), keys),
    el('p', {class: 'hint'}, 'Upper and lower case are the same. Leave the attribute empty to search all of them.'), matches), suggestions, problem,
  el('div', {class: 'editor-actions'},
    record.id && el('button', {type: 'button', class: 'danger', onclick: () => save([`Deleted ${record.name}`, kind === 'projects' ? saveProjects({id: record.id, record}) : ['tasks', {id: record.id, revision: record.revision, deleted: true}]], true)}, 'Delete'),
    archive,
    el('span', {class: 'spacer'}),
    el('button', {type: 'button', onclick: () => dialog.close()}, 'Cancel'), submit));
  const title = record.id ? `Edit ${noun}` : `New ${noun}`;
  const dialog = el('dialog', {'aria-label': title, onclose: () => dialog.remove()}, el('h2', null, title), form);
  document.body.append(dialog);
  render();
  dialog.showModal();
  (record.id || Object.keys(draft.patterns).length ? submit : name).focus();
  if (kind === 'projects') api('/api/suggestions').then(result => {
    const show = () => {
      const rest = result.suggestions.filter(item => addValue(draft.patterns, item.field, item.value) !== draft.patterns);
      suggestions.replaceChildren(...(rest.length ? [el('h3', null, 'Recent activity outside your projects')] : []), ...rest.map(item =>
        el('button', {type: 'button', class: 'label empty-label', onclick: () => { add(item.field, item.value); show(); }}, '+ ', suggestionText(item))));
    };
    show();
  }).catch(() => {});
}

/** Point out a project which shares activity with others until it is decided which of them wins. */
export function ambiguityButton(row) {
  const others = state.report.ambiguous[row.id];
  if (!others) return null;
  const title = `Some activity also matches ${others.map(id => project(id)?.name).join(', ')}. Choose which project it counts as.`;
  return el('button', {type: 'button', class: 'ambiguity', title, 'aria-label': `${row.name}: ${title}`, 'data-focus': `ambiguity-${row.id}`,
    onclick: () => editLabel('projects', row)}, '⚠');
}

export function labelPage(kind) {
  const rows = [...state.report[kind]].sort((a, b) => a.archived - b.archived || byName(a, b));
  const noun = kind === 'projects' ? 'project' : 'task';
  return [
    el('header', {class: 'page-header'}, el('h1', null, kind === 'projects' ? 'Projects' : 'Tasks'),
      el('button', {type: 'button', class: 'primary', 'data-focus': 'new', onclick: () => editLabel(kind)}, `New ${noun}`)),
    rows.length ? el('ul', {class: 'card label-list'}, rows.map(row => el('li', {class: row.archived && 'archived', onclick: event => {
      if (!event.target.closest('button')) editLabel(kind, row);
    }},
    el('button', {type: 'button', class: 'label-name', 'data-focus': row.id, onclick: () => editLabel(kind, row)}, dot(row.color), row.name),
    kind === 'projects' && ambiguityButton(row),
    el('div', {class: 'chips'},
      kind === 'tasks' && row.projects.map(id => project(id)).filter(Boolean).map(owner => el('span', {class: 'chip'}, dot(owner.color), owner.name)),
      listPatterns(row.patterns).map(item => el('span', {class: 'chip'}, patternText(item))),
      row.archived && el('span', {class: 'badge'}, 'Archived')))))
      : el('p', {class: 'card empty'}, `No ${kind} yet.`),
    kind === 'tasks' && branchPanel(),
  ];
}

/** Offer a branch as a new task, or as a pattern of an existing one. */
function pickBranchTask(anchor, row) {
  const tasks = state.report.tasks.filter(task => !task.archived && (!task.projects.length || task.projects.some(id => row.projects.includes(id))));
  openPicker(anchor, {
    label: 'Task', placeholder: 'Add to task…',
    items: [
      {label: 'New task…', pick: () => editLabel('tasks', {name: row.branch, patterns: addValue({}, 'branch', row.branch), projects: row.projects.length === 1 ? row.projects : []})},
      ...tasks.sort(byName).map(task => ({label: task.name, color: task.color, heading: 'Add to',
        pick: () => edit(`Added to ${task.name}`, saveTask({...task, patterns: addValue(task.patterns, 'branch', row.branch)})).catch(() => {})})),
    ],
  });
}

/** List all branches which no task matches. */
function branchPanel() {
  const chips = el('div', {class: 'chips'});
  const panel = el('section', {class: 'card padded', hidden: true}, el('h2', null, 'Branches without a task'), chips);
  freeBranches([]).then(rows => {
    const item = row => el('button', {type: 'button', class: 'label empty-label', 'data-focus': `branch-${row.branch}`, 'aria-haspopup': 'listbox',
      onclick: event => pickBranchTask(event.currentTarget, row)}, row.projects.map(id => dot(project(id)?.color)), row.branch);
    const more = rows.length > 16 && el('button', {type: 'button', class: 'quiet', onclick: () => chips.replaceChildren(...rows.map(item))}, `Show ${rows.length - 16} more`);
    chips.replaceChildren(...rows.slice(0, 16).map(item), ...(more ? [more] : []));
    panel.hidden = !rows.length;
  }).catch(() => {});
  return panel;
}

let known = [];
let allBranches = false;

/**
 * List the branches of the sessions on screen which no task matches.
 *
 * `unassigned` has the parts of sessions without a task. Branches of other
 * sessions come last, as they can still deserve their own task.
 */
export function branchReview(unassigned) {
  const seen = new Map();
  const visit = (sessions, change) => {
    for (const session of sessions) {
      for (const branch of new Set(session.tags.map(tag => tag.branch).filter(Boolean))) {
        if (!seen.has(branch)) seen.set(branch, {parts: [], last: ''});
        change(seen.get(branch), session);
      }
    }
  };
  visit(state.report.sessions, (item, session) => { if (session.end > item.last) item.last = session.end; });
  for (const {item, part} of unassigned) visit([item], ({parts}) => parts.push({item, part}));
  const list = el('ul', {class: 'card label-list branch-list'});
  const more = el('button', {type: 'button', class: 'quiet', onclick: () => { allBranches = true; fill(); }});
  const panel = el('section', null, el('h2', null, 'Branches without a task'), list, more);
  function fill() {
    const rows = known.filter(row => seen.has(row.branch)).map(row => {
      const parts = seen.get(row.branch).parts.filter(({part}) => row.projects.includes(part.project_id));
      return {...row, last: seen.get(row.branch).last, sessions: new Set(parts.map(({item}) => item)).size,
        seconds: parts.reduce((sum, {part}) => sum + part.rounded_seconds, 0)};
    }).sort((a, b) => b.seconds - a.seconds || b.last.localeCompare(a.last));
    list.replaceChildren(...rows.slice(0, allBranches ? rows.length : 10).map(row => el('li', null,
      el('span', {class: 'branch-name'}, row.projects.map(id => dot(project(id)?.color)), link({branch: row.branch}, 'report', row.branch)),
      el('span', {class: 'muted'}, row.seconds ? `${countSessions(row.sessions)}, ${hours(row.seconds)} without a task` : row.projects.map(id => project(id)?.name).join(', ')),
      el('button', {type: 'button', 'data-focus': `branch-${row.branch}`, 'aria-haspopup': 'listbox', 'aria-label': `Task for ${row.branch}`,
        onclick: event => pickBranchTask(event.currentTarget, row)}, 'Task…'))));
    more.hidden = allBranches || rows.length <= 10;
    more.textContent = `Show ${rows.length - 10} more`;
    panel.hidden = !rows.length;
  }
  // Show what is known already, so that nothing moves unless it changed.
  fill();
  freeBranches([]).then(rows => { known = rows; if (panel.isConnected) fill(); }).catch(() => {});
  return panel;
}

/** Offer unclaimed activity as new projects, or as attributes of existing ones. */
export function suggestionPanel() {
  const chips = el('div', {class: 'chips'});
  api('/api/suggestions').then(({suggestions}) => {
    chips.replaceChildren(...suggestions.map(item => el('button', {type: 'button', class: 'label empty-label', 'aria-haspopup': 'listbox', onclick: event => {
      openPicker(event.currentTarget, {
        label: 'Project', placeholder: 'Add to project…',
        items: [
          {label: 'New project…', pick: () => editLabel('projects', {patterns: addValue({}, item.field, item.value), name: item.value.split('/').at(-1)})},
          ...state.report.projects.filter(row => !row.archived).map(row => ({label: row.name, color: row.color, heading: 'Add to',
            pick: () => edit(`Added to ${row.name}`, saveProjects({id: row.id, record: row, draft: {...row, patterns: addValue(row.patterns, item.field, item.value)}})).catch(() => {})})),
          {label: 'Never count this', heading: 'Not work', pick: () => excludeValue(item.field, item.value)},
        ],
      });
    }}, '+ ', suggestionText(item))));
  }).catch(() => {});
  return el('section', {class: 'card padded'}, el('h2', null, 'Add to a project, or never count'), chips);
}

/** With no projects yet, choose the first ones from recent activity. */
export function firstRun(recorded) {
  const list = el('ul', {class: 'checklist'}, el('li', null, 'Loading…'));
  const button = el('button', {type: 'button', class: 'primary', disabled: true}, 'Create projects');
  api('/api/suggestions').then(({suggestions}) => {
    const rows = suggestions.map(item => {
      const box = el('input', {type: 'checkbox', onchange: () => { button.disabled = !rows.some(row => row.box.checked); }});
      const name = el('input', {value: item.value.split('/').at(-1), 'aria-label': `Name for ${item.value}`, oninput: () => { box.checked = true; button.disabled = false; }});
      return {item, box, name, node: el('li', null, el('label', null, box, el('span', null, suggestionText(item))), name,
        el('small', null, plural(item.count, 'entry', 'entries')))};
    });
    list.replaceChildren(...(rows.length ? rows.map(row => row.node) : [el('li', null, 'No recent activity to suggest projects from.')]));
    button.addEventListener('click', () => {
      // The same name twice means one project with several attributes.
      const projects = new Map();
      for (const row of rows.filter(({box}) => box.checked)) {
        const name = row.name.value.trim() || row.item.value;
        const key = name.toLowerCase();
        if (!projects.has(key)) projects.set(key, {name, patterns: {}});
        const item = projects.get(key);
        item.patterns = addValue(item.patterns, row.item.field, row.item.value);
      }
      const colors = [];
      const ids = projectIds();
      const created = [...projects.values()].map(item => {
        const color = nextColor(colors);
        colors.push({color});
        const id = projectId(item.name, ids);
        ids.push(id);
        return {id, draft: {...item, color}};
      });
      edit(`Created ${plural(created.length, 'project', 'projects')}`, saveProjects(...created)).catch(() => {});
    });
  }).catch(error => list.replaceChildren(el('li', {class: 'problem'}, error.message)));
  return el('section', {class: 'card padded first-run'}, el('h2', null, 'Choose your projects'),
    el('p', null, `${recorded} recorded in this period. Pick what to report on. Use the same name twice to combine rows.`), list,
    el('div', {class: 'editor-actions'}, el('button', {type: 'button', onclick: () => editLabel('projects')}, 'Create another way…'), button));
}
