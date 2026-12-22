import {field, recordKey} from './editor.js';
import {dimensions, el, empty, option, panel, taskLabel, taskOptions} from './report.js';

const selectors = ['project', 'branch', 'repository', 'source', 'machine', 'type'];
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

export function taskEditor(edit, task) {
  const color = el('input', {type: 'color', name: 'color', value: task?.color ?? '#5545bc', disabled: !!task && !task.color, 'aria-label': 'Task color'});
  return edit({
    kind: 'tasks', heading: task ? 'Edit task' : 'New task',
    intro: 'Tasks give work a stable identity across projects, rules and reports.',
    fields: [
      field('Name', textInput('task_name', task?.name, {required: true, autocomplete: 'off', placeholder: 'e.g. Dashboard maintenance'})),
      el('div', {class: 'color-row'}, el('label', {class: 'check'}, el('input', {type: 'checkbox', name: 'use_color', checked: !task || !!task.color,
        onchange: event => { color.disabled = !event.target.checked; }}), 'Use a task color'), color),
      el('label', {class: 'check'}, el('input', {type: 'checkbox', name: 'archived', checked: task?.archived}), 'Archive this task'),
      el('p', {class: 'field-hint'}, 'Archived tasks remain in the catalog. Existing rules still apply until their end date or removal.'),
    ],
    build(data) {
      const name = data.get('task_name').trim();
      if (!name) throw new Error('Enter a task name.');
      return {...recordKey(task), name, color: data.get('color'), archived: data.has('archived')};
    },
    success: task ? 'Task updated.' : 'Task created.', undo: undoEdit('tasks', task),
  });
}

function matchEditor(match) {
  const rows = el('div', {class: 'selector-rows'});
  const add = (name = 'project', glob = '') => {
    const custom = !selectors.includes(name);
    const customField = field('Event data key', textInput('data_key', custom ? name : '', {required: true, disabled: !custom, placeholder: 'data.directory'}));
    customField.hidden = !custom;
    const select = el('select', {name: 'selector', onchange: () => {
      customField.hidden = select.value !== 'data';
      customField.querySelector('input').disabled = customField.hidden;
    }}, selectors.map(key => option(key, dimensions[key] || 'Event type', key === name)), option('data', 'Event data key…', custom));
    const row = el('div', {class: 'selector-row'}, field('Selector', select), customField,
      field('Pattern', textInput('glob', glob, {required: true, placeholder: 'e.g. demo-*'})),
      el('button', {class: 'small', type: 'button', onclick: () => {
        row.remove();
        addButton.focus();
      }}, 'Remove'));
    rows.append(row);
    return select;
  };
  const addButton = el('button', {class: 'small', type: 'button', onclick: () => add().focus()}, '+ Add selector');
  for (const [name, glob] of Object.entries(match ?? {project: ''})) add(name, glob);
  return {
    fields: el('div', {class: 'selector-editor'}, el('h3', null, 'Match all selectors'), rows, addButton,
      el('p', {class: 'field-hint'}, 'Use exact values or case-sensitive globs such as demo-*; all selectors must match.')),
    read() {
      const entries = [];
      for (const row of rows.children) {
        const selector = row.querySelector('[name="selector"]').value;
        const key = selector === 'data' ? row.querySelector('[name="data_key"]').value.trim() : selector;
        const glob = row.querySelector('[name="glob"]').value.trim();
        if (selector === 'data' && !(key.startsWith('data.') && key.split('.').slice(1).every(part => part.trim()))) {
          throw new Error('Use an event data key like data.directory or data.forge.item.');
        }
        if (!glob) throw new Error('Every selector needs a pattern.');
        if (entries.some(([previous]) => key === previous)) throw new Error(`Use ${key} only once in a rule.`);
        entries.push([key, glob]);
      }
      if (!entries.length) throw new Error('Add at least one selector.');
      return Object.fromEntries(entries);
    },
  };
}

export function ruleEditor(state, edit, rule) {
  const tasks = sorted(state.records.tasks.filter(task => !task.archived || task.id === rule?.task_id));
  const match = matchEditor(rule?.match);
  return edit({
    kind: 'rules', heading: rule ? 'Edit rule' : 'New rule',
    intro: 'A rule proposes a task for matching evidence. Manual review decisions take precedence.',
    fields: [field('Task', el('select', {name: 'task_id', required: true}, taskOptions(tasks, rule?.task_id))), match.fields,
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

function recordActions(edit, kind, record, label, open) {
  return el('div', {class: 'record-actions'},
    el('button', {class: 'small', type: 'button', onclick: open, 'aria-label': `Edit ${label}`}, 'Edit'),
    el('button', {class: 'small quiet-danger', type: 'button', onclick: () => deleteRecord(edit, kind, record, label), 'aria-label': `Delete ${label}`}, 'Delete'));
}

export function manage(state, edit) {
  const {tasks, rules} = state.records;
  const counts = new Map();
  for (const rule of rules) counts.set(rule.task_id, (counts.get(rule.task_id) ?? 0) + 1);
  return [
    panel('Tasks', `${tasks.filter(task => !task.archived).length} active · ${tasks.filter(task => task.archived).length} archived`, tasks.length ?
      el('ul', {class: 'record-list'}, sorted(tasks).map(task => el('li', {class: 'record-row'},
        el('div', {class: 'record-title'}, taskLabel(state, task.id), task.archived ? el('span', {class: 'badge'}, 'Archived') : el('span', {class: 'badge assigned'}, 'Active')),
        el('span', {class: 'record-meta'}, `${counts.get(task.id) ?? 0} matching rules`),
        recordActions(edit, 'tasks', task, task.name, () => taskEditor(edit, task)),
      ))) : empty('No tasks yet', 'Create a task before assigning sessions or writing matching rules.')),
    panel('Matching rules', `${rules.length} ${rules.length === 1 ? 'rule' : 'rules'} · selectors within a rule are combined with AND`, rules.length ?
      el('ul', {class: 'record-list'}, rules.map((rule, index) => el('li', {class: 'record-row'},
        el('div', {class: 'record-detail'}, taskLabel(state, rule.task_id),
          el('div', {class: 'selector-chips'}, Object.entries(rule.match).map(([key, glob]) => el('code', null, `${key}: ${glob}`)))),
        el('span', {class: 'record-meta'}, rule.after || rule.before ? `${rule.after || 'Any start'} → ${rule.before || 'Any end'}` : 'No date bounds'),
        recordActions(edit, 'rules', rule, `rule ${index + 1}`, () => ruleEditor(state, edit, rule)),
      ))) : empty('No matching rules', 'Add a rule to classify matching activity across sessions.')),
  ];
}
