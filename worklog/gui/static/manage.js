import {field, recordKey} from './editor.js';
import {el, empty} from './dom.js';
import {panel, taskLabel, taskOptions} from './report.js';
import {globMatcher, isDataKey, observedInput, selectorLabels} from './selectors.js';

export const tasksInScope = (tasks, scope) => scope ? tasks.filter(task => scope.matches(task.project)) : tasks;
const sorted = tasks => [...tasks].sort((a, b) => Number(a.archived) - Number(b.archived) || a.name.localeCompare(b.name));
const textInput = (name, value, attrs) => el('input', {name, value, ...attrs});

function undoEdit(kind, previous) {
  return saved => saved?.id && saved.revision ? {
    kind, heading: `Undo ${kind === 'tasks' ? 'task' : 'rule'} change`,
    intro: 'Preview the previous configuration before restoring it.',
    build: () => previous ? {...previous, ...recordKey(saved)} : {...recordKey(saved), deleted: true},
    success: 'Change undone.',
  } : null;
}

export function taskEditor(edit, {catalog, task, project = task?.project, name = task?.name, onSaved}) {
  const projectInput = onSaved ? null : observedInput('Project', {literal: project ?? undefined, placeholder: 'No specific project',
    choices: async () => (await catalog.get()).project});
  const color = el('input', {type: 'color', name: 'color', value: task?.color ?? '#5545bc', disabled: !!task && !task.color, 'aria-label': 'Task color'});
  return edit({
    kind: 'tasks', heading: task ? 'Edit task' : 'New task',
    intro: onSaved ? 'Create a task, then continue to the rule for this session.' :
      'Tasks give work a stable identity in rules and reports.',
    fields: [
      field('Name', textInput('task_name', name, {required: true, autocomplete: 'off', placeholder: 'e.g. Dashboard maintenance'})),
      projectInput?.field ?? el('p', {class: 'field-hint'}, project ? `Project: ${project}` : 'No project on this evidence'),
      !onSaved && el('p', {class: 'field-hint'}, 'Rules for a project task can only match activity in that exact project.'),
      el('div', {class: 'color-row'}, el('label', {class: 'check'}, el('input', {type: 'checkbox', name: 'use_color', checked: !task || !!task.color,
        onchange: event => { color.disabled = !event.target.checked; }}), 'Use a task color'), color),
      !onSaved && el('label', {class: 'check'}, el('input', {type: 'checkbox', name: 'archived', checked: task?.archived}), 'Archive this task'),
      !onSaved && el('p', {class: 'field-hint'}, 'Archived tasks remain in the catalog. Existing rules still apply until their end date or removal.'),
    ],
    build(data) {
      const name = data.get('task_name').trim();
      if (!name) throw new Error('Enter a task name.');
      return {...recordKey(task), name, project: (projectInput ? projectInput.text() : project) || null,
        color: data.get('color'), archived: data.has('archived')};
    },
    success: task ? 'Task updated.' : 'Task created.', undo: undoEdit('tasks', task), onSaved,
  });
}

function selectorScope(value) {
  const literal = value.literal();
  return literal !== undefined ? {exact: literal} : {matches: globMatcher(value.pattern())};
}

function matchEditor(match, exact, catalog, taskProject, scope) {
  const rows = el('div', {class: 'selector-rows'});
  const inputs = new Map();
  const scopedValues = () => {
    const project = taskProject();
    const projectRow = [...inputs.values()].find(({key, value}) => key.text() === 'project' && value.text());
    return catalog.scoped(project != null ? {exact: project} : projectRow ? selectorScope(projectRow.value) : scope);
  };
  const add = (name = '', pattern = '') => {
    const key = observedInput('Selector key', {value: name, required: true, placeholder: 'branch or data.cwd',
      choices: async () => Object.entries(await scopedValues())
        .filter(([name, choices]) => choices.length && (Object.hasOwn(selectorLabels, name) || isDataKey(name)))
        .map(([name]) => name)});
    const value = observedInput('Pattern', {value: pattern, literal: exact && pattern ? pattern : undefined,
      required: true, placeholder: 'e.g. demo-*', choices: async () => (await scopedValues())[key.text()] ?? []});
    const row = el('div', {class: 'selector-row'}, key.field, value.field,
      el('button', {class: 'small', type: 'button', onclick: () => {
        inputs.delete(row);
        row.remove();
        addButton.focus();
      }}, 'Remove'));
    rows.append(row);
    inputs.set(row, {key, value});
    return key.input;
  };
  const addButton = el('button', {class: 'small', type: 'button', onclick: () => add().focus()}, '+ Add selector');
  for (const [name, pattern] of Object.entries(match)) add(name, pattern);
  return {
    fields: el('div', {class: 'selector-editor'}, el('h3', null, 'Match all selectors'), rows, addButton,
      el('p', {class: 'field-hint'}, 'Choose observed values for exact matches, or type case-sensitive globs such as demo-*.')),
    read() {
      const entries = new Map();
      for (const {key, value} of inputs.values()) {
        const name = key.text();
        const pattern = value.pattern();
        if (!Object.hasOwn(selectorLabels, name) && !isDataKey(name)) throw new Error('Choose a selector or enter an event data key such as data.cwd.');
        if (!pattern) throw new Error('Every selector needs a pattern.');
        if (entries.has(name)) throw new Error(`Use ${name} only once in a rule.`);
        entries.set(name, pattern);
      }
      if (!entries.size) throw new Error('Add at least one selector.');
      return Object.fromEntries(entries);
    },
  };
}

export function ruleEditor(state, edit, {catalog, scope, rule, taskId = rule?.task_id, seed, onNewTask}) {
  const tasks = sorted(tasksInScope(state.records.tasks, scope).filter(task => !task.archived || task.id === rule?.task_id));
  const selector = el('select', {name: 'task_id', required: true}, taskOptions(tasks, taskId));
  const taskProject = () => tasks.find(task => task.id === selector.value)?.project;
  const defaultMatch = (taskProject() ?? scope?.exact) ? {branch: ''} : {project: ''};
  const match = matchEditor(rule?.match ?? seed ?? defaultMatch, !!seed, catalog, taskProject, scope);
  return edit({
    kind: 'rules', heading: rule ? 'Edit rule' : seed ? 'Create rule from session' : 'New rule',
    intro: seed ? 'This rule starts from the session’s evidence. Check the task and selectors before saving.' :
      'A rule proposes a task for matching evidence. Manual review decisions take precedence.',
    fields: [el('div', {class: 'rule-task'}, field('Task', selector), onNewTask &&
      el('button', {class: 'small', type: 'button', onclick: onNewTask}, '+ New task')), match.fields,
      el('div', {class: 'form-grid'}, field('From (optional)', textInput('after', rule?.after, {type: 'date'})),
        field('Until (optional, exclusive)', textInput('before', rule?.before, {type: 'date'}))),
      el('p', {class: 'field-hint'}, `Bounds use local dates in ${state.policy.timezone}. Leave a bound empty for no limit.`),
    ],
    build(data) {
      const after = data.get('after');
      const before = data.get('before');
      if (after && before && after >= before) throw new Error('The end date must be after the start date.');
      return {...recordKey(rule), task_id: data.get('task_id'), match: match.read(), ...(after && {after}), ...(before && {before})};
    },
    success: rule ? 'Rule updated.' : 'Rule created.', undo: undoEdit('rules', rule),
  });
}

function deleteRecord(edit, kind, record, label) {
  const item = kind === 'tasks' ? 'task' : 'rule';
  edit({kind, heading: `Delete ${item}`,
    intro: `Remove ${label} from reporting. This does not change any original journal observations.`,
    build: () => ({...recordKey(record), deleted: true}), success: `${item === 'task' ? 'Task' : 'Rule'} deleted.`,
  });
}

function recordActions(edit, kind, record, label, open, extra) {
  return el('div', {class: 'record-actions'}, extra,
    el('button', {class: 'small', type: 'button', onclick: open, 'aria-label': `Edit ${label}`}, 'Edit'),
    el('button', {class: 'small quiet-danger', type: 'button', onclick: () => deleteRecord(edit, kind, record, label), 'aria-label': `Delete ${label}`}, 'Delete'));
}

export function manage(state, edit, {catalog, scope}) {
  const tasks = tasksInScope(state.records.tasks, scope);
  const taskIds = new Set(tasks.map(task => task.id));
  const rules = state.records.rules.filter(rule => !scope || taskIds.has(rule.task_id));
  const counts = new Map();
  for (const rule of rules) counts.set(rule.task_id, (counts.get(rule.task_id) ?? 0) + 1);
  return [
    panel('Tasks', `${tasks.filter(task => !task.archived).length} active · ${tasks.filter(task => task.archived).length} archived`, tasks.length ?
      el('ul', {class: 'record-list'}, sorted(tasks).map(task => el('li', {class: 'record-row'},
        el('div', {class: 'record-title'}, taskLabel(state, task.id), task.archived && el('span', {class: 'badge'}, 'Archived')),
        el('span', {class: 'record-meta'}, task.project ?? 'No project', el('br'),
          `${counts.get(task.id) ?? 0} ${counts.get(task.id) === 1 ? 'rule' : 'rules'}`),
        recordActions(edit, 'tasks', task, task.name, () => taskEditor(edit, {catalog, task}),
          !task.archived && el('button', {class: 'small', type: 'button',
            onclick: () => ruleEditor(state, edit, {catalog, scope, taskId: task.id}), 'aria-label': `Add rule for ${task.name}`}, '+ Add rule')),
      ))) : empty(scope ? 'No tasks for this project scope' : 'No tasks yet', 'Use New task to give this work a name. You can also create a task and rule from a session in Review.')),
    panel('Matching rules', `${rules.length} ${rules.length === 1 ? 'rule' : 'rules'} · selectors within a rule are combined with AND`, rules.length ?
      el('ul', {class: 'record-list'}, rules.map((rule, index) => el('li', {class: 'record-row'},
        el('div', {class: 'record-detail'}, taskLabel(state, rule.task_id),
          el('div', {class: 'selector-chips'}, Object.entries(rule.match).map(([key, glob]) => el('code', null, `${key}: ${glob}`)))),
        el('span', {class: 'record-meta'}, rule.after || rule.before ? `${rule.after || 'Any start'} → ${rule.before || 'Any end'}` : 'No date bounds'),
        recordActions(edit, 'rules', rule, `rule ${index + 1}`, () => ruleEditor(state, edit, {catalog, scope, rule})),
      ))) : empty('No matching rules', 'Add a rule from a task above or from a session in Review.')),
  ];
}
