import {api, post} from './api.js';
import {el} from './dom.js';
import {excludeValue} from './exclude.js';
import {fieldName, newColor, nextColor, patternName} from './fields.js';
import {addRegex, addValue, deleteTask, listPatterns, newTaskId, removeRegex, saveTasks, updateTask} from './patterns.js';
import {dot, openPicker} from './picker.js';
import {pickRule, regexText} from './rule-picker.js';
import {edit, isProject, isWithin, keepSelected, link, pathOf, project, projectOf, projects, sortTasks, state, task, taskName, timezone, tint} from './state.js';
import {countSessions, plural} from './text.js';
import {hours, timeLabel} from './time.js';
import {dropdown, heading, showDialog} from './ui.js';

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

/**
 * Edit or create a task, which is a project if it is not part of another one. They only differ in what they relate to.
 * Another `parent` than the current one is a change to save.
 */
export function editLabel(record = {}, parent = record.parent ?? null) {
  const isTask = () => draft.parent != null;
  const title = `${record.id ? 'Edit' : 'New'} task`;
  const above = () => task(draft.parent);
  const owner = () => above() && projectOf(above());
  const draft = {name: '', archived: false, patterns: {}, over: [], ...record, parent};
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
  let suggested;
  const suggestions = () => isTask() ? [] : suggested ??= api('/api/suggestions').then(result => result.suggestions, () => []);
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
  const inherited = () => above() ? pathOf(above()).flatMap(row => isProject(row) ? [] : row.over) : [];
  const addProject = action('+ Task', 'add', event => openPicker(event.currentTarget, {
    label: 'Task', placeholder: 'Task…',
    items: projects().filter(row => !row.archived && row !== owner() && ![...draft.over, ...inherited()].includes(row.id)).map(row => ({
      label: row.name, color: row.color, pick: () => setOver([...draft.over, row.id]),
    })),
  }), {'aria-haspopup': 'listbox'});
  const projectHeading = heading('Also claims work from', 0, addProject);

  const nodeName = row => isProject(row) ? row.name : `${projectOf(row)?.name ?? 'Deleted task'} › ${taskName(row)}`;
  const parentChoice = dropdown({label: 'Choose a task…', value: draft.parent ?? '', items: [
    {value: '', label: 'None (top level)'},
    ...sortTasks(state.report.tasks).filter(row => (!row.archived || row.id === record.parent) && projectOf(row) &&
      !(record.id && isWithin(row, task(record.id))))
      .map(row => ({value: row.id, label: nodeName(row), color: tint(row)}))],
  onchange: value => {
    const unchanged = !record.id && draft.color === newColor(above());
    draft.parent = value || null;
    if (unchanged) color.value = draft.color = newColor(above());
    renderParent();
    renderRules();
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
  const ruleHeading = heading('', 0, addRule);

  const scopeSection = el('section', null, projectHeading, linked);
  const branchSection = el('section', null, branchHeading, branchSearch, branchRows, branchToggle, recent);
  const ruleHint = el('p', {class: 'hint'}, 'Branches, worktrees and files only match within the top-level task. Anything else also claims activity which no other task matches.');

  /** Show what applies at the top, or below another task. */
  function renderParent() {
    scopeSection.hidden = branchSection.hidden = ruleHint.hidden = !isTask();
    ruleHeading.querySelector('h2').textContent = isTask() ? 'Other rules' : 'Match any rule';
    // A task which is moved to the top probably still shares all of its work with where it was.
    if (!isTask() && record.parent != null) review.open = true;
    renderScope();
  }

  function renderScope() {
    const rows = [...inherited().map(id => ({id, own: false})), ...draft.over.map(id => ({id, own: true}))].filter(({id}) => project(id));
    setCount(projectHeading, rows.length);
    linked.replaceChildren(...(rows.length ? rows.map(({id, own}) => {
      const {name, color} = project(id);
      return el('span', {class: `row ${own ? '' : 'muted'}`, title: own ? null : 'From the task which this is part of'}, dot(color), name,
        own && removeButton(name, () => { setOver(draft.over.filter(other => other !== id)); addProject.focus(); }));
    }) : [el('span', {class: 'muted'}, 'No other tasks')]));
  }

  function setOver(over) {
    draft.over = over;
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
    const offered = await suggestions();
    if (!dialog.open || !anchor.isConnected) return;
    pickRule(anchor, {...item, field, projects: isTask() ? owner()?.id ?? '' : '', suggestions: offered, onpick(key, regex, recordedValue) {
      if (item?.key === key && item.regex === regex) return;
      if (item?.key === key && !draft.patterns[key].includes(regex)) {
        draft.patterns = {...draft.patterns, [key]: draft.patterns[key].map(value => value === item.regex ? regex : value)};
      } else {
        if (item) draft.patterns = removeRegex(draft.patterns, item.key, item.regex);
        draft.patterns = addRegex(draft.patterns, key, regex);
      }
      if (!name.value && recordedValue) name.value = suggestedName(recordedValue);
      renderRules();
      (isTask() && key === 'branch' ? addBranch : addRule).focus();
      countMatches();
    }});
  }

  function renderRules() {
    const patterns = listPatterns(draft.patterns);
    const other = patterns.filter(item => !isTask() || item.key !== 'branch');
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
    if (!isTask()) return;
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
    sharedStatus.textContent = `${plural(shared.length, 'task', 'tasks')} · ${unresolved ? `${unresolved.toLocaleString()} unresolved` : 'All resolved'}`;
  }

  function renderShared() {
    if (!review.open || !shared.length) return;
    const ownName = name.value.trim() || 'This task';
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
      metric.replaceChildren(el('small', null, isTask() ? 'Manual labeling only' : 'Add a rule to match activity.'));
      updateShared([]);
      return;
    }
    try {
      const result = await post('/api/match', {patterns: draft.patterns, ...(draft.id && {id: draft.id}), ...(isTask() && {parent: draft.parent, over: draft.over})});
      if (request !== generation || !dialog.open) return;
      metric.replaceChildren(plural(result.count, 'match', 'matches'), result.last && el('small', null, `Last match · ${timeLabel(result.last, timezone(), true)}`));
      updateShared(isTask() ? [] : result.shared.sort((a, b) => !!chosen(a.project_id) - !!chosen(b.project_id)));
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
    const goBack = record.id && keepSelected(record.id, deleted);
    try {
      await edit(...steps);
      dialog.close();
    } catch (error) {
      goBack?.();
      fail(error);
    } finally {
      submit.disabled = false;
    }
  }

  const content = (below = draft.parent) => JSON.stringify([name.value.trim(), draft.color, draft.patterns, draft.over, below, [...winners]]);
  const saved = content(record.parent ?? null);

  /** Applies at once, but leaves any other changes to be saved or cancelled. */
  async function toggleArchived() {
    const archived = !record.archived;
    const changed = {...record, archived};
    archive.disabled = submit.disabled = true;
    problem.hidden = true;
    const goBack = keepSelected(record.id);
    try {
      const [{report}] = await edit(`${archived ? 'Archived' : 'Unarchived'} ${record.name}`,
        saveTasks(changed));
      if (content() === saved) {
        dialog.close();
        return;
      }
      record = report.tasks.find(row => row.id === record.id);
      Object.assign(draft, {archived, config: record.config});
      archive.textContent = archived ? 'Unarchive' : 'Archive';
    } catch (error) {
      goBack();
      fail(error);
    } finally {
      archive.disabled = submit.disabled = false;
    }
  }

  const form = el('form', {onsubmit: event => {
    event.preventDefault();
    draft.name = name.value.trim();
    const own = draft.id = record.id ?? newTaskId(draft.name);
    if (isTask() && !above()) return fail(new Error('Choose what this is part of.'));
    const steps = [saveTasks(draft)];
    // Only tasks at the top can win over others.
    for (const [id, value] of isTask() ? [] : winners) {
      steps.push(['prefer', value === 'this' ? {project_id: own, over: [id]} : {project_id: id, over: [own]}]);
    }
    save([`${record.id ? 'Saved' : 'Created'} ${draft.name}`, ...steps]);
  }},
  el('header', {class: 'dialog-header label-editor-header'}, color,
    el('div', {class: 'spacer'}, el('h2', null, title), name), metric),
  el('div', {class: 'dialog-body label-editor-body'},
    el('section', null, heading('Part of'), parentChoice), scopeSection, branchSection,
    el('section', null, ruleHeading, ruleRows, ruleHint), review,
    problem),
  el('footer', {class: 'dialog-footer label-editor-footer'}, archive,
    record.id && action('Delete', 'quiet danger', () => save([`Deleted ${record.name}`, deleteTask(record)], true)),
    el('span', {class: 'spacer'}), action('Cancel', 'quiet', () => dialog.close()), submit));
  const dialog = showDialog({label: title, content: form, className: 'sheet label-editor'});
  renderParent();
  renderRules();
  loadBranches();
  countMatches();
  (record.id || Object.keys(draft.patterns).length ? submit : name).focus({preventScroll: true});
}

/** Point out a project which shares activity with others until it is decided which of them wins. */
export function ambiguityButton(row) {
  const others = isProject(row) && state.report.ambiguous[row.id];
  if (!others) return null;
  const title = `Some activity also matches ${others.map(id => project(id)?.name).join(', ')}. Choose which one it counts as.`;
  return el('button', {type: 'button', class: 'ambiguity', title, 'aria-label': `${row.name}: ${title}`, 'data-focus': `ambiguity-${row.id}`,
    onclick: () => editLabel(row)}, '⚠');
}

/** Offer a branch as a new part of a project or task, or as a pattern of an existing one. */
function pickBranchTask(anchor, row, parent) {
  const tasks = state.report.tasks.filter(task => !task.archived && task !== parent && isWithin(task, parent));
  openPicker(anchor, {
    label: 'Task', placeholder: 'Add to task…',
    items: [
      {label: 'New task…', pick: () => editLabel({name: row.branch, patterns: addValue({}, 'branch', row.branch), parent: parent.id})},
      ...sortTasks(tasks).map(task => ({label: taskName(task), color: tint(task), heading: 'Add to',
        pick: () => edit(`Added to ${task.name}`, updateTask(task.id, ({patterns}) => ({patterns: addValue(patterns, 'branch', row.branch)}))).catch(() => {})})),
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
    label: 'Task', placeholder: 'Add to task…',
    items: [
      {label: 'New task…', pick: () => editLabel({patterns: addValue({}, field, value), name: suggestedName(value)})},
      ...projects().filter(row => !row.archived).map(row => ({label: row.name, color: row.color, heading: 'Add to',
        pick: () => edit(`Added to ${row.name}`, updateTask(row.id, ({patterns}) => ({patterns: addValue(patterns, field, value)}))).catch(() => {})})),
      {label: 'Never count this', heading: 'Not work', pick: () => excludeValue(field, value)},
    ],
  });
}

let suggested = {report: null, items: null, request: null};

/** Offer unclaimed activity as new projects, or as attributes of existing ones. */
export function suggestionPanel() {
  const title = heading('Add to a task, or never count', 0);
  const list = el('ul', {class: 'label-assignment-list'}, el('li', {class: 'muted'}, 'Loading…'));
  const fill = suggestions => {
    setCount(title, suggestions.length);
    const rows = suggestions.map(item => el('li', {class: 'label-assignment'},
      el('div', {class: 'spacer'}, suggestionText(item), el('small', null, entries(item.count))),
      action('+ Task', 'add', event => pickSuggestionProject(event.currentTarget, item), {
        'aria-haspopup': 'listbox', 'aria-label': `Assign task for ${item.value}`,
      })));
    list.replaceChildren(...(rows.length ? rows : [el('li', {class: 'muted'}, 'No recent unclaimed activity to suggest.')]));
  };
  // Show what is known already, so that the sessions below do not move.
  const shown = suggested.items;
  if (shown) fill(shown);
  if (suggested.report !== state.report) {
    suggested = {...suggested, report: state.report, request: api('/api/suggestions').then(({suggestions}) => suggestions)};
  }
  const current = suggested;
  current.request.then(items => {
    current.items = items;
    if (items !== shown) fill(items);
  }, error => {
    current.report = null;
    list.replaceChildren(el('li', {class: 'problem'}, error.message));
  });
  return el('section', {class: 'card labels-panel'}, title, list);
}

let onboarding = null;

/** With no projects yet, choose the first ones from recent activity. Keeps what was entered as long as it is on screen. */
export function firstRun(recorded) {
  const intro = `${recorded} recorded in this period. Pick what to report on. Use the same name twice to combine rows.`;
  if (onboarding?.isConnected) {
    onboarding.querySelector('p').textContent = intro;
    return onboarding;
  }
  const title = heading('Choose your tasks', 0);
  const list = el('ul', {class: 'label-onboarding-list'}, el('li', {class: 'muted'}, 'Loading…'));
  const button = el('button', {type: 'button', class: 'primary', disabled: true}, 'Create tasks');
  api('/api/suggestions').then(({suggestions}) => {
    const rows = suggestions.map(item => {
      const box = el('input', {type: 'checkbox', onchange: () => { button.disabled = !rows.some(row => row.box.checked); }});
      const name = el('input', {value: suggestedName(item.value), 'aria-label': `Name for ${item.value}`, oninput: () => { box.checked = true; button.disabled = false; }});
      return {item, box, name, node: el('li', {class: 'label-onboarding-row'},
        el('label', {class: 'row'}, box, el('span', null, suggestionText(item), el('small', null, entries(item.count)))), name)};
    });
    setCount(title, rows.length);
    list.replaceChildren(...(rows.length ? rows.map(row => row.node) : [el('li', {class: 'muted'}, 'No recent activity to suggest tasks from.')]));
    button.addEventListener('click', () => {
      // The same name twice means one project with several attributes.
      const named = new Map();
      for (const row of rows.filter(({box}) => box.checked)) {
        const name = row.name.value.trim() || row.item.value;
        const key = name.toLowerCase();
        if (!named.has(key)) named.set(key, {name, patterns: {}});
        const item = named.get(key);
        item.patterns = addValue(item.patterns, row.item.field, row.item.value);
      }
      const colors = [];
      const ids = [];
      const created = [...named.values()].map(item => {
        const color = nextColor(colors);
        colors.push({color});
        const id = newTaskId(item.name, ids);
        ids.push(id);
        return {...item, id, color};
      });
      edit(`Created ${plural(created.length, 'task', 'tasks')}`, saveTasks(...created)).catch(() => {});
    });
  }).catch(error => list.replaceChildren(el('li', {class: 'problem'}, error.message)));
  return onboarding = el('section', {class: 'card labels-panel'}, title,
    el('p', {class: 'muted'}, intro), list,
    el('div', {class: 'actions label-onboarding-actions'},
      action('Create another way…', 'accent', () => editLabel(), {'aria-haspopup': 'dialog'}), button));
}
