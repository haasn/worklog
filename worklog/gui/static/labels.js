import {api, post} from './api.js';
import {el} from './dom.js';
import {excludeValue} from './exclude.js';
import {fieldName, newColor, nextColor, patternName} from './fields.js';
import {addRegex, addValue, listPatterns, projectId, removeRegex, saveProjects, saveTask} from './patterns.js';
import {dot, openPicker} from './picker.js';
import {pickRule, regexText} from './rule-picker.js';
import {edit, isWithin, keepFilter, link, pathOf, project, projectOf, sortTasks, state, task, taskName, timezone, tint} from './state.js';
import {countSessions, plural} from './text.js';
import {hours, timeLabel} from './time.js';
import {dropdown, heading, showDialog} from './ui.js';

const projectIds = () => state.report.projects.map(row => row.id);
const suggestedName = value => value.split('/').filter(Boolean).at(-1) ?? value;
const action = (label, variant, onclick, attrs) => el('button', {type: 'button', class: variant, onclick, ...attrs}, label);
const removeButton = (label, remove) => action('×', 'quiet label-remove', remove, {'aria-label': `Remove ${label}`});
const entries = count => plural(count, 'entry', 'entries');
const setCount = (sectionHeading, count) => { sectionHeading.querySelector('.count').textContent = count.toLocaleString(); };

const attributeText = ({field, value}) => [el('span', {class: 'muted'}, fieldName(field)), ` ${value}`];
const patternText = ({key, regex}) => [el('span', {class: 'muted'}, patternName(key)), ' ', regexText(regex)];
// Most suggestions are detected projects, so only name other attributes.
const suggestionText = item => item.field === 'project' ? item.value : attributeText(item);

function ruleEvidence({key, regex, count, values, distinct}) {
  return el('div', {class: 'label-evidence'},
    el('div', {class: 'row'}, el('strong', {class: 'spacer'}, patternName(key)), el('small', null, entries(count))),
    regexText(regex), values.map(({field, value, count}) => el('div', {class: 'label-hit'},
      el('small', null, fieldName(field)), el('code', null, value), el('span', null, `× ${count.toLocaleString()}`))),
    distinct > values.length && el('small', {class: 'label-rest'}, `and ${(distinct - values.length).toLocaleString()} more`));
}

const trunks = ['master', 'main', 'trunk', 'develop'];

/** The last used branches of a project which no task matches, or only the given one and those above it. */
const freeBranches = async id => (await api(`/api/branches?${new URLSearchParams({task: id})}`)).branches
  .filter(row => !row.task && row.projects.length && !trunks.includes(row.branch));

/** Unlike the server, this may not understand all of Python's regex syntax. */
const matchesBranch = (patterns, branch) => (patterns.branch ?? []).some(regex => {
  try {
    return new RegExp(regex, 'i').test(branch);
  } catch {
    return false;
  }
});

let overlapId = 0;

/** Edit or create a task, which is a project if it is not part of another one. They only differ in what they relate to. */
export function editLabel(kind, record = {}) {
  const isTask = kind === 'tasks';
  const noun = isTask ? 'task' : 'project';
  const title = `${record.id ? 'Edit' : 'New'} task`;
  const above = () => task(draft.parent) ?? project(draft.parent);
  const owner = () => above() && projectOf(above());
  const draft = {name: '', archived: false, patterns: {}, over: [], ...record};
  draft.color ??= record.id ? null : newColor(above());
  const winners = new Map();
  const winner = id => {
    const own = !!record.over?.includes(id);
    const other = !!(record.id && project(id)?.over.includes(record.id));
    return own === other ? null : own ? 'this' : 'other';
  };
  const chosen = id => winners.get(id) ?? winner(id);
  const expandedPairs = new Set();
  let shared = [];
  let generation = 0;
  const suggestions = isTask ? Promise.resolve([]) : api('/api/suggestions').then(result => result.suggestions, () => []);
  const name = el('input', {class: 'label-editor-name', value: draft.name, required: true, autocomplete: 'off', placeholder: 'Name',
    'aria-label': 'Name', oninput: renderShared});
  const color = el('input', {type: 'color', value: draft.color ?? '#8a93a6', 'aria-label': 'Color',
    oninput: () => { draft.color = color.value; renderShared(); }});
  const metric = el('div', {class: 'label-metric', 'aria-live': 'polite'});
  const sharedStatus = el('small', {class: 'label-shared-status muted'});
  const sharedRows = el('div');
  const review = el('details', {class: 'label-shared', hidden: true},
    el('summary', null, el('span', {class: 'spacer'}, 'Shared matches'), sharedStatus), sharedRows);
  review.addEventListener('toggle', () => { if (review.open) renderShared(); });
  const problem = el('p', {class: 'problem', role: 'alert', hidden: true});
  const submit = el('button', {type: 'submit', class: 'primary'}, record.id ? 'Save changes' : 'Create task');
  const archive = record.id && action(record.archived ? 'Unarchive' : 'Archive', 'quiet', toggleArchived);

  const linked = el('div', {class: 'label-scope'});
  const inherited = () => above() ? pathOf(above()).flatMap(row => 'parent' in row ? row.over : []) : [];
  const addProject = action('+ Project', 'add', event => openPicker(event.currentTarget, {
    label: 'Project', placeholder: 'Project…',
    items: state.report.projects.filter(row => !row.archived && row !== owner() && ![...draft.over, ...inherited()].includes(row.id)).map(row => ({
      label: row.name, color: row.color, pick: () => setOver([...draft.over, row.id]),
    })),
  }), {'aria-haspopup': 'listbox'});
  const projectHeading = heading('Also claims work from', 0, addProject);

  const nodeName = row => 'parent' in row ? `${projectOf(row)?.name ?? 'Deleted project'} › ${taskName(row)}` : row.name;
  // Projects are stored differently, so only a new task can still become one, or the other way around.
  const parentChoice = (isTask || !record.id) && dropdown({label: 'Choose a task…', value: isTask ? draft.parent : '', items: [
    ...(record.id ? [] : [{value: '', label: 'None (top level)'}]),
    ...sortTasks([...state.report.projects, ...state.report.tasks]).filter(row => (!row.archived || row.id === record.parent) && projectOf(row) &&
      !(record.id && isWithin(row, task(record.id))))
      .map(row => ({value: row.id, label: nodeName(row), color: tint(row)}))],
  onchange: value => {
    if (isTask === !value) {
      const chosen = draft.color !== newColor(above()) && {color: draft.color};
      dialog.close();
      return editLabel(value ? 'tasks' : 'projects', {name: name.value, patterns: draft.patterns, ...chosen, ...(value && {parent: value})});
    }
    const unchanged = !record.id && draft.color === newColor(above());
    draft.parent = value;
    if (unchanged) color.value = draft.color = newColor(above());
    renderScope();
    loadBranches();
    countMatches();
  }});

  const branchRows = el('div', {class: 'label-branch-rows'});
  const branchSearch = el('input', {class: 'label-branch-search', type: 'search', hidden: true,
    placeholder: 'Find a branch…', 'aria-label': 'Find a branch', oninput: filterBranches});
  const branchToggle = action('', 'accent label-branch-toggle', () => {
    branchesExpanded = !branchesExpanded;
    if (!branchesExpanded) branchSearch.value = '';
    renderRules();
    if (branchesExpanded) branchSearch.focus();
  });
  const addBranch = action('+ Branch', 'add', event => chooseRule(event.currentTarget, undefined, 'branch'), {'aria-haspopup': 'dialog'});
  const branchHeading = heading('Branches', 0, addBranch);
  const recent = el('div', {class: 'label-recent'});
  let branchesExpanded = false;
  let branchRequest = 0;
  let free = [];

  const ruleRows = el('div', {class: 'label-rule-well'});
  const addRule = action('+ Rule', 'add', event => chooseRule(event.currentTarget), {'aria-haspopup': 'dialog'});
  const ruleHeading = heading(isTask ? 'Other rules' : 'Match any rule', 0, addRule);

  function renderScope() {
    const rows = [...inherited().map(id => ({id, own: false})), ...draft.over.map(id => ({id, own: true}))].filter(({id}) => project(id));
    setCount(projectHeading, rows.length);
    linked.replaceChildren(...(rows.length ? rows.map(({id, own}) => {
      const {name, color} = project(id);
      return el('span', {class: `row ${own ? '' : 'muted'}`, title: own ? null : 'From the task which this is part of'}, dot(color), name,
        own && removeButton(name, () => { setOver(draft.over.filter(other => other !== id)); addProject.focus(); }));
    }) : [el('span', {class: 'muted'}, 'No other projects')]));
  }

  function setOver(projects) {
    draft.over = projects;
    renderScope();
    countMatches();
  }

  function filterBranches() {
    const filter = branchSearch.value.trim().toLowerCase();
    for (const row of branchRows.children) row.hidden = !row.textContent.toLowerCase().includes(filter);
  }

  function renderRecent() {
    const rows = free.filter(({branch}) => !matchesBranch(draft.patterns, branch)).slice(0, 8);
    recent.hidden = !rows.length;
    recent.replaceChildren(el('small', null, 'Recent branches without a task'),
      el('div', {class: 'label-branch-offers'}, rows.map(({branch}) => action(`+ ${branch}`, 'quiet', () => {
        draft.patterns = addValue(draft.patterns, 'branch', branch);
        if (!name.value) name.value = suggestedName(branch);
        renderRules();
        addBranch.focus();
        countMatches();
      }))));
  }

  async function loadBranches() {
    const request = ++branchRequest;
    free = [];
    renderRecent();
    if (!owner()) return;
    try {
      const rows = await freeBranches(draft.parent);
      if (request === branchRequest && dialog.open) {
        free = rows;
        renderRecent();
      }
    } catch { /* Optional branch suggestions. */ }
  }

  async function chooseRule(anchor, item, field) {
    const offered = await suggestions;
    if (!dialog.open || !anchor.isConnected) return;
    pickRule(anchor, {...item, field, projects: isTask ? owner()?.id ?? '' : '', suggestions: offered, onpick(key, regex, recordedValue) {
      if (item?.key === key && item.regex === regex) return;
      if (item?.key === key && !draft.patterns[key].includes(regex)) {
        draft.patterns = {...draft.patterns, [key]: draft.patterns[key].map(value => value === item.regex ? regex : value)};
      } else {
        if (item) draft.patterns = removeRegex(draft.patterns, item.key, item.regex);
        draft.patterns = addRegex(draft.patterns, key, regex);
      }
      if (!name.value && recordedValue) name.value = suggestedName(recordedValue);
      renderRules();
      (isTask && key === 'branch' ? addBranch : addRule).focus();
      countMatches();
    }});
  }

  function renderRules() {
    const patterns = listPatterns(draft.patterns);
    const other = patterns.filter(item => !isTask || item.key !== 'branch');
    const line = (item, branch) => {
      const label = `${patternName(item.key)} ${item.regex}`;
      return el('div', {class: 'label-rule-row'},
        action([!branch && el('small', null, patternName(item.key)), regexText(item.regex)], 'label-rule-edit',
          event => chooseRule(event.currentTarget, item, branch ? 'branch' : undefined), {'aria-label': `Edit ${label}`, 'aria-haspopup': 'dialog'}),
        removeButton(label, () => {
          draft.patterns = removeRegex(draft.patterns, item.key, item.regex);
          renderRules();
          (branch ? addBranch : addRule).focus();
          countMatches();
        }));
    };
    setCount(ruleHeading, other.length);
    ruleRows.replaceChildren(...(other.length ? other.map(item => line(item, false)) : [el('p', {class: 'muted'}, 'No rules yet')]));
    if (!isTask) return;
    const branches = patterns.filter(item => item.key === 'branch');
    setCount(branchHeading, branches.length);
    branchesExpanded &&= branches.length > 3;
    const shown = branchesExpanded ? branches : branches.slice(0, 3);
    branchSearch.hidden = !branchesExpanded;
    if (!branchesExpanded) branchSearch.value = '';
    branchToggle.hidden = branches.length <= 3;
    branchToggle.textContent = branchesExpanded ? 'Show fewer ↑' : `View all ${branches.length.toLocaleString()} branches →`;
    branchToggle.setAttribute('aria-expanded', String(branchesExpanded));
    branchRows.replaceChildren(...(shown.length ? shown.map(item => line(item, true)) : [el('p', {class: 'muted'}, 'No branch rules yet')]));
    filterBranches();
    renderRecent();
  }

  function updateSharedStatus() {
    const unresolved = shared.filter(row => !chosen(row.project_id)).length;
    sharedStatus.textContent = `${plural(shared.length, 'project', 'projects')} · ${unresolved ? `${unresolved.toLocaleString()} unresolved` : 'All resolved'}`;
  }

  function renderShared() {
    if (!review.open || !shared.length) return;
    const ownName = name.value.trim() || 'This project';
    const rows = shared.map(({project_id: id, count, rules}) => {
      const other = project(id);
      const otherName = other?.name ?? id;
      const detail = el('div', {class: 'label-breakdown', id: `label-overlap-${++overlapId}`, hidden: true});
      const fillDetail = () => {
        if (detail.childNodes.length) return;
        for (const [owner, label] of [[null, ownName], [id, otherName]]) {
          detail.append(el('section', null, el('h3', null, label),
            rules.filter(rule => rule.project_id === owner).map(ruleEvidence)));
        }
      };
      const toggle = action('Details', 'accent label-detail-toggle', () => {
        detail.hidden = !detail.hidden;
        if (detail.hidden) expandedPairs.delete(id);
        else { expandedPairs.add(id); fillDetail(); }
        toggle.setAttribute('aria-expanded', String(!detail.hidden));
      }, {'aria-label': `Details for ${otherName}`, 'aria-controls': detail.id, 'aria-expanded': String(expandedPairs.has(id))});
      if (expandedPairs.has(id)) { detail.hidden = false; fillDetail(); }
      const choice = dropdown({label: `Count overlaps with ${otherName} as`, value: chosen(id) ?? '', items: [
        !winner(id) && {value: '', label: 'Choose…'},
        {value: 'other', label: otherName, color: other?.color},
        {value: 'this', label: ownName, color: color.value},
      ].filter(Boolean), onchange: value => {
        if (!value || value === winner(id)) winners.delete(id);
        else winners.set(id, value);
        updateSharedStatus();
      }});
      return el('div', {class: 'label-pair'}, el('div', null, otherName, el('small', null, entries(count))), toggle, choice, detail);
    });
    sharedRows.replaceChildren(el('div', {class: 'row label-shared-columns muted'}, el('span', {class: 'spacer'}, 'Also matches'), 'Count as'), ...rows);
  }

  async function countMatches() {
    const request = ++generation;
    const updateShared = rows => {
      shared = rows;
      review.hidden = !rows.length;
      if (!rows.length) sharedRows.replaceChildren();
      updateSharedStatus();
      renderShared();
    };
    if (!Object.keys(draft.patterns).length) {
      metric.replaceChildren(el('small', null, isTask ? 'Manual labeling only' : 'Add a rule to match activity.'));
      updateShared([]);
      return;
    }
    try {
      const result = await post('/api/match', {patterns: draft.patterns, ...(draft.id && {id: draft.id}), ...(isTask && {parent: draft.parent, over: draft.over})});
      if (request !== generation || !dialog.open) return;
      metric.replaceChildren(plural(result.count, 'match', 'matches'), result.last && el('small', null, `Last match · ${timeLabel(result.last, timezone(), true)}`));
      if (!isTask) updateShared(result.shared.sort((a, b) => !!chosen(a.project_id) - !!chosen(b.project_id)));
    } catch (error) {
      if (request !== generation || !dialog.open) return;
      metric.replaceChildren(el('span', {class: 'problem'}, error.message));
      updateShared([]);
    }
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

  const content = () => JSON.stringify([name.value.trim(), draft.color, draft.patterns, draft.over, draft.parent, [...winners]]);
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
        isTask ? saveTask(changed) : saveProjects({id: record.id, draft: changed, record}));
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

  const form = el('form', {onsubmit: event => {
    event.preventDefault();
    draft.name = name.value.trim();
    const own = record.id ?? projectId(draft.name, projectIds());
    if (isTask && !above()) return fail(new Error('Choose what this is part of.'));
    const steps = [isTask ? saveTask(draft) : saveProjects({id: own, draft, record})];
    for (const [id, value] of winners) {
      steps.push(['prefer', value === 'this' ? {project_id: own, over: [id]} : {project_id: id, over: [own]}]);
    }
    save([`${record.id ? 'Saved' : 'Created'} ${draft.name}`, ...steps]);
  }},
  el('header', {class: 'dialog-header label-editor-header'}, color,
    el('div', {class: 'spacer'}, el('h2', null, title), name), metric),
  el('div', {class: 'dialog-body label-editor-body'},
    parentChoice && el('section', null, heading('Part of'), parentChoice),
    isTask && el('section', null, projectHeading, linked),
    isTask && el('section', null, branchHeading, branchSearch, branchRows, branchToggle, recent),
    el('section', null, ruleHeading, ruleRows,
      isTask && el('p', {class: 'hint'}, 'Branches, worktrees and files only match within the project. Anything else also claims activity which no project matches.')),
    !isTask && review,
    problem),
  el('footer', {class: 'dialog-footer label-editor-footer'}, archive,
    record.id && action('Delete', 'quiet danger', () => save([`Deleted ${record.name}`, isTask ?
      ['tasks', {id: record.id, revision: record.revision, deleted: true}] : saveProjects({id: record.id, record})], true)),
    el('span', {class: 'spacer'}), action('Cancel', 'quiet', () => dialog.close()), submit));
  const dialog = showDialog({label: title, content: form, className: 'sheet label-editor'});
  if (isTask) renderScope();
  renderRules();
  if (isTask) loadBranches();
  countMatches();
  (record.id || Object.keys(draft.patterns).length ? submit : name).focus({preventScroll: true});
}

/** Point out a project which shares activity with others until it is decided which of them wins. */
export function ambiguityButton(row) {
  const others = state.report.ambiguous[row.id];
  if (!others) return null;
  const title = `Some activity also matches ${others.map(id => project(id)?.name).join(', ')}. Choose which project it counts as.`;
  return el('button', {type: 'button', class: 'ambiguity', title, 'aria-label': `${row.name}: ${title}`, 'data-focus': `ambiguity-${row.id}`,
    onclick: () => editLabel('projects', row)}, '⚠');
}

/** List projects with their tasks below them. */
export function labelPage() {
  const archived = row => pathOf(row)[0].archived;
  const rows = sortTasks([...state.report.projects, ...state.report.tasks]).sort((a, b) => archived(a) - archived(b));
  return [
    el('header', {class: 'row label-page-header'},
      el('h1', {class: 'spacer'}, 'Projects'), el('span', {class: 'count muted'}, rows.length.toLocaleString()),
      action('+ Project', 'add', () => editLabel('projects'), {'data-focus': 'new', 'aria-haspopup': 'dialog'})),
    rows.length ? el('ul', {class: 'card label-page-list'}, rows.map(row => {
      const isTask = 'parent' in row;
      const open = () => editLabel(isTask ? 'tasks' : 'projects', row);
      const node = el('li', {class: 'label-page-row', onclick: event => { if (!event.target.closest('button')) open(); }},
        el('div', {class: 'row'}, action([dot(tint(row)), row.name], 'quiet label-page-edit', open, {'data-focus': row.id, 'aria-haspopup': 'dialog'}),
          !isTask && ambiguityButton(row), row.archived && el('span', {class: 'badge'}, 'Archived'),
          !projectOf(row) && el('span', {class: 'badge'}, 'Without a project')),
        el('div', {class: 'label-page-rules'}, listPatterns(row.patterns).map(item => el('span', null, patternText(item))),
          projectOf(row) && action('+ Task', 'accent', () => editLabel('tasks', {parent: row.id}),
            {'data-focus': `sub-${row.id}`, 'aria-haspopup': 'dialog', 'aria-label': `New task in ${row.name}`})));
      node.style.setProperty('--depth', pathOf(row).length - 1);
      return node;
    })) : el('p', {class: 'card empty'}, 'No projects yet.'),
  ];
}

/** Offer a branch as a new part of a project or task, or as a pattern of an existing one. */
function pickBranchTask(anchor, row, parent) {
  const tasks = state.report.tasks.filter(task => !task.archived && task !== parent && isWithin(task, parent));
  openPicker(anchor, {
    label: 'Task', placeholder: 'Add to task…',
    items: [
      {label: 'New task…', pick: () => editLabel('tasks', {name: row.branch, patterns: addValue({}, 'branch', row.branch), parent: parent.id})},
      ...sortTasks(tasks).map(task => ({label: taskName(task), color: tint(task), heading: 'Add to',
        pick: () => edit(`Added to ${task.name}`, saveTask({...task, patterns: addValue(task.patterns, 'branch', row.branch)})).catch(() => {})})),
    ],
  });
}

function branchRow(row, parent, name, detail) {
  return el('li', {class: 'label-assignment'},
    el('div', {class: 'spacer'}, el('span', {class: 'row label-assignment-name'}, row.projects.map(id => dot(project(id)?.color)), name),
      detail && el('small', null, detail)),
    action('+ Task', 'add', event => pickBranchTask(event.currentTarget, row, parent), {
      'data-focus': `branch-${row.branch}`, 'aria-haspopup': 'listbox', 'aria-label': `Assign task for ${row.branch}`,
    }));
}

const BRANCHES = 5;
let known = {rows: []};
let allBranches = null;

/** List the branches in the sessions on screen which no task matches, or only the given one. */
export function branchPanel(row) {
  const {id} = row;
  if (known.id !== id) known = {id, rows: []};
  const seen = new Map();
  for (const session of state.report.sessions) {
    const seconds = session.parts.filter(part => part.needs_review && (part.task_id ?? part.project_id) === id).reduce((sum, part) => sum + part.rounded_seconds, 0);
    for (const branch of new Set(session.tags.map(tag => tag.branch).filter(Boolean))) {
      const item = seen.get(branch) ?? {last: '', sessions: 0, seconds: 0};
      seen.set(branch, {last: session.end > item.last ? session.end : item.last, sessions: item.sessions + (seconds > 0), seconds: item.seconds + seconds});
    }
  }
  const title = heading('Branches without a task', 0);
  const list = el('ul', {class: 'label-assignment-list'});
  const more = action('', 'accent', () => {
    allBranches = id;
    fill();
    list.children[BRANCHES]?.querySelector('a').focus();
  });
  const panel = el('section', {class: 'card labels-panel'}, title, list, more);
  function fill() {
    const rows = known.rows.filter(row => seen.has(row.branch)).map(row => ({...row, ...seen.get(row.branch)}))
      .sort((a, b) => b.seconds - a.seconds || b.last.localeCompare(a.last));
    setCount(title, rows.length);
    list.replaceChildren(...rows.slice(0, allBranches === id ? rows.length : BRANCHES).map(item => branchRow(item, row,
      link({branch: item.branch}, 'report', item.branch), item.seconds > 0 && `${countSessions(item.sessions)}, ${hours(item.seconds)} without a task`)));
    more.hidden = allBranches === id || rows.length <= BRANCHES;
    more.textContent = `Show ${(rows.length - BRANCHES).toLocaleString()} more`;
    panel.hidden = !rows.length;
  }
  // Show what is known already, so that nothing moves unless it changed.
  fill();
  freeBranches(id).then(rows => {
    if (known.id !== id) return;
    known.rows = rows;
    if (panel.isConnected) fill();
  }).catch(() => {});
  return panel;
}

function pickSuggestionProject(anchor, {field, value}) {
  openPicker(anchor, {
    label: 'Project', placeholder: 'Add to project…',
    items: [
      {label: 'New project…', pick: () => editLabel('projects', {patterns: addValue({}, field, value), name: suggestedName(value)})},
      ...state.report.projects.filter(row => !row.archived).map(row => ({label: row.name, color: row.color, heading: 'Add to',
        pick: () => edit(`Added to ${row.name}`, saveProjects({id: row.id, record: row, draft: {...row, patterns: addValue(row.patterns, field, value)}})).catch(() => {})})),
      {label: 'Never count this', heading: 'Not work', pick: () => excludeValue(field, value)},
    ],
  });
}

/** Offer unclaimed activity as new projects, or as attributes of existing ones. */
export function suggestionPanel() {
  const title = heading('Add to a project, or never count', 0);
  const list = el('ul', {class: 'label-assignment-list'}, el('li', {class: 'muted'}, 'Loading…'));
  api('/api/suggestions').then(({suggestions}) => {
    setCount(title, suggestions.length);
    const rows = suggestions.map(item => el('li', {class: 'label-assignment'},
      el('div', {class: 'spacer'}, suggestionText(item), el('small', null, entries(item.count))),
      action('+ Project', 'add', event => pickSuggestionProject(event.currentTarget, item), {
        'aria-haspopup': 'listbox', 'aria-label': `Assign project for ${item.value}`,
      })));
    list.replaceChildren(...(rows.length ? rows : [el('li', {class: 'muted'}, 'No recent unclaimed activity to suggest.')]));
  }).catch(error => list.replaceChildren(el('li', {class: 'problem'}, error.message)));
  return el('section', {class: 'card labels-panel'}, title, list);
}

/** With no projects yet, choose the first ones from recent activity. */
export function firstRun(recorded) {
  const title = heading('Choose your projects', 0);
  const list = el('ul', {class: 'label-onboarding-list'}, el('li', {class: 'muted'}, 'Loading…'));
  const button = el('button', {type: 'button', class: 'primary', disabled: true}, 'Create projects');
  api('/api/suggestions').then(({suggestions}) => {
    const rows = suggestions.map(item => {
      const box = el('input', {type: 'checkbox', onchange: () => { button.disabled = !rows.some(row => row.box.checked); }});
      const name = el('input', {value: suggestedName(item.value), 'aria-label': `Name for ${item.value}`, oninput: () => { box.checked = true; button.disabled = false; }});
      return {item, box, name, node: el('li', {class: 'label-onboarding-row'},
        el('label', {class: 'row'}, box, el('span', null, suggestionText(item), el('small', null, entries(item.count)))), name)};
    });
    setCount(title, rows.length);
    list.replaceChildren(...(rows.length ? rows.map(row => row.node) : [el('li', {class: 'muted'}, 'No recent activity to suggest projects from.')]));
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
  return el('section', {class: 'card labels-panel'}, title,
    el('p', {class: 'muted'}, `${recorded} recorded in this period. Pick what to report on. Use the same name twice to combine rows.`), list,
    el('div', {class: 'actions label-onboarding-actions'},
      action('Create another way…', 'accent', () => editLabel('projects'), {'aria-haspopup': 'dialog'}), button));
}
