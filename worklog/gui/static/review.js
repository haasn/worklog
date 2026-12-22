import {field, recordKey} from './editor.js';
import {ruleEditor, taskEditor, tasksInScope} from './manage.js';
import {el, empty, option} from './dom.js';
import {evidenceProject, negligible, paged, panel, sessionList, statuses, taskLabel, taskOptions} from './report.js';
import {duration, localDate, sessionTimes, timeLabel} from './time.js';

const actions = {assign: 'Assign to a task', exclude: 'Exclude work', split: 'Split session', adjust: 'Adjust boundaries', merge: 'Merge sessions'};
const unresolved = session => session.status === 'conflict' || session.status === 'unassigned';
const utcHint = 'Use an ISO timestamp in UTC, e.g. 2025-03-30T01:15:00Z.';

function utcTimestamp(text) {
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(?:Z|\+00:00)$/.exec(text.trim());
  if (match) {
    const seconds = `${match[1]}:${match[2] ?? '00'}`;
    const date = new Date(`${seconds}Z`);
    if (!seconds.startsWith('0000-') && !Number.isNaN(date.valueOf()) && date.toISOString().slice(0, 19) === seconds) {
      return `${seconds}.${(match[3] ?? '').padEnd(6, '0')}Z`;
    }
  }
  throw new Error(utcHint);
}

function utcInput(name, label, value, hint) {
  return field(label, el('input', {name, value, type: 'text', required: true, spellcheck: 'false', autocomplete: 'off', class: 'timestamp-input'}), hint);
}

function refsFor(sessions) {
  const refs = new Map();
  for (const session of sessions) {
    for (const event of session.evidence) {
      const ref = [event.source, event.id];
      refs.set(JSON.stringify(ref), ref);
    }
  }
  if (!refs.size) throw new Error('No journal observations are available to anchor this change.');
  return [...refs.values()];
}

function mergeFields(state, seed) {
  const timezone = state.policy.timezone;
  const sessions = state.sessions.filter(session => session.evidence.length).sort((a, b) => Date.parse(a.start) - Date.parse(b.start));
  const selected = new Set([seed]);
  function limits() {
    let from = utcTimestamp(seed.start);
    let until = utcTimestamp(seed.end);
    for (const session of selected) {
      const start = utcTimestamp(session.start);
      const end = utcTimestamp(session.end);
      if (start < from) from = start;
      if (end > until) until = end;
    }
    return [from, until];
  }
  const start = utcInput('merge_start', 'Merge start (UTC)', seed.start);
  const end = utcInput('merge_end', 'Merge end (UTC)', seed.end);
  const count = el('p', {class: 'field-hint', role: 'status'}, '1 session selected');
  const choices = page => el('div', {class: 'merge-options'}, page.map(session => el('label', {class: 'check merge-option'},
    el('input', {type: 'checkbox', checked: selected.has(session), disabled: seed === session, onchange: event => {
      if (event.target.checked) selected.add(session);
      else selected.delete(session);
      count.textContent = `${selected.size.toLocaleString()} ${selected.size === 1 ? 'session' : 'sessions'} selected`;
      const [from, until] = limits();
      start.querySelector('input').value = from;
      end.querySelector('input').value = until;
    }}),
    el('span', null, el('strong', null, `${timeLabel(session.start, timezone, true)} · ${duration(session.actual_seconds)}`),
      el('small', null, session.task_id ? taskLabel(state, session.task_id) : statuses[session.status])),
  )));
  const candidates = el('fieldset', {class: 'merge-candidates'}, el('legend', null, 'Sessions to merge'),
    paged(sessions, choices, {label: 'sessions', initialIndex: sessions.indexOf(seed)}), count);
  return {
    fields: [candidates, start, end, el('p', {class: 'field-hint'}, 'Select at least two sessions. The requested range can fill time between them; preview the effect before saving.')],
    build(data) {
      if (selected.size < 2) throw new Error('Select at least two sessions to merge.');
      const start = utcTimestamp(data.get('merge_start'));
      const end = utcTimestamp(data.get('merge_end'));
      const [from, until] = limits();
      if (start >= end || start > from || end < until) throw new Error('Enter a nonempty merge range covering the selected sessions.');
      return {start, end, refs: refsFor(selected)};
    },
  };
}

export function correctSession(state, edit, session, scope) {
  const isPoint = utcTimestamp(session.start) === utcTimestamp(session.end);
  const available = Object.entries(actions).filter(([key]) => (key !== 'split' || !isPoint) &&
    (key !== 'merge' || state.sessions.some(other => other !== session && other.evidence.length)));
  const activeTasks = tasksInScope(state.records.tasks, scope).filter(task => !task.archived);
  const defaultAction = unresolved(session) ? 'assign' : 'adjust';
  const task = field('Task', el('select', {name: 'task_id', required: true}, taskOptions(activeTasks)),
    !activeTasks.length && 'Create an active task in Tasks & rules to use this action.');
  const start = utcInput('start', 'Start (UTC)', session.start);
  const end = utcInput('end', 'End (UTC)', session.end, utcHint);
  const split = utcInput('split', 'Split at (UTC)', '', 'Enter a UTC time strictly inside this session.');
  const newStart = utcInput('new_start', 'New start (UTC)', session.start);
  const newEnd = utcInput('new_end', 'New end (UTC)', session.end, utcHint);
  const inputs = el('div', {class: 'correction-fields'});
  let merge;
  function showFields(action) {
    if (action === 'merge' && !merge) merge = mergeFields(state, session);
    const specific = {assign: [task, start, end], exclude: [start, end], split: [split], adjust: [newStart, newEnd], merge: merge?.fields};
    inputs.replaceChildren(...specific[action]);
  }
  showFields(defaultAction);
  const timezone = state.policy.timezone;
  edit({
    kind: 'decisions', heading: 'Correct session',
    intro: `${localDate(new Date(session.start), timezone)} · ${sessionTimes(session, timezone)} · ${timezone}. Corrections never edit the journal.`,
    fields: [field('Action', el('select', {name: 'action', onchange: event => showFields(event.target.value)},
      available.map(([key, label]) => option(key, label, key === defaultAction)))), inputs],
    build(data) {
      const action = data.get('action');
      if (action === 'merge') return {action, ...merge.build(data)};
      const start = utcTimestamp(session.start);
      const end = utcTimestamp(session.end);
      const body = {action, start, end, refs: refsFor([session])};
      if (action === 'split') {
        body.start = utcTimestamp(data.get('split'));
        if (body.start <= start || body.start >= end) throw new Error('The split time must be strictly inside the session.');
      } else if (action === 'adjust') {
        const newStart = utcTimestamp(data.get('new_start'));
        const newEnd = utcTimestamp(data.get('new_end'));
        if (newEnd < newStart) throw new Error('The new end cannot precede the new start.');
        if (newStart === start && newEnd === end) throw new Error('Change at least one boundary.');
        if (newStart !== start) body.new_start = newStart;
        if (newEnd !== end) body.new_end = newEnd;
      } else {
        body.start = utcTimestamp(data.get('start'));
        body.end = utcTimestamp(data.get('end'));
        if (body.start < start || body.end > end || body.end < body.start) throw new Error('Choose an ordered range inside the session.');
        if (action === 'assign') body.task_id = data.get('task_id');
      }
      return body;
    },
    success: 'Decision saved. You can undo it in Review.',
  });
}

function undoDecision(edit, decision) {
  edit({kind: 'decisions', heading: 'Undo decision',
    intro: `Remove this “${actions[decision.action]}” decision and let the current evidence and rules account for the range again.`,
    build: () => ({...recordKey(decision), deleted: true}), success: 'Decision undone.',
  });
}

function createSessionRule(state, edit, catalog, scope, session) {
  const evidence = session.evidence.map((event, index) => ({event, project: evidenceProject(session, index)}));
  const inScope = scope ? evidence.filter(({project}) => scope.matches(project)) : evidence;
  const options = inScope.length ? inScope : evidence;
  const {event, project} = options.find(item => item.project && item.event.branch) ?? options.find(item => item.project) ??
    options.find(item => item.event.branch) ?? options[0];
  const seed = {};
  if (project) seed.project = project;
  if (event.branch) seed.branch = event.branch;
  else if (typeof event.data?.repository === 'string' && event.data.repository) seed.repository = event.data.repository;
  else if (typeof event.data?.cwd === 'string' && event.data.cwd) seed['data.cwd'] = event.data.cwd;
  else if (!project) Object.assign(seed, {source: event.source, type: event.type});
  const taskScope = {exact: project ?? undefined, matches: value => (value ?? null) === (project ?? null)};
  const tasks = tasksInScope(state.records.tasks, taskScope).filter(task => !task.archived);
  const fromSession = {catalog, scope: taskScope, seed};
  const createTask = () => taskEditor(edit, {catalog, project, name: event.branch, onSaved: task => {
    const records = {...state.records, tasks: [...state.records.tasks, task]};
    ruleEditor({...state, records}, edit, {...fromSession, taskId: task.id});
  }});
  if (tasks.length) ruleEditor(state, edit, {...fromSession, taskId: tasks.length === 1 ? tasks[0].id : undefined, onNewTask: createTask});
  else createTask();
}

export function review(state, inspect, correct, edit, {visibility, scope, catalog, widenPeriod}) {
  const staleIds = new Set(state.stale);
  const visibleRefs = scope ? new Set(state.sessions.flatMap(session => session.evidence.map(event => JSON.stringify([event.source, event.id])))) : null;
  const decisions = state.records.decisions.filter(decision => !visibleRefs || decision.refs.some(ref => visibleRefs.has(JSON.stringify(ref))))
    .sort((a, b) => Number(staleIds.has(b.id)) - Number(staleIds.has(a.id)) || b.start.localeCompare(a.start));
  const stale = new Set(decisions.filter(decision => staleIds.has(decision.id)).map(decision => decision.id));
  const queue = state.sessions.filter(unresolved);
  const pending = queue.filter(session => !negligible(session));
  return [
    panel('Review queue', `${pending.filter(session => session.status === 'unassigned').length} unassigned · ${pending.filter(session => session.status === 'conflict').length} in conflict`,
      queue.length ? sessionList(state, queue, inspect, {visibility, action: session => [
        el('button', {class: 'small', type: 'button', disabled: !session.evidence.length, onclick: () => correct(session)}, 'Resolve'),
        el('button', {class: 'small primary', type: 'button', disabled: !session.evidence.length,
          onclick: () => createSessionRule(state, edit, catalog, scope, session)}, 'Create rule'),
      ]}) : el('div', {class: 'empty'}, el('strong', null, 'No unresolved sessions in this report'),
        el('p', null, 'Change the period or filters to review more activity.'), !state.sessions.length && widenPeriod)),
    panel('Decision history', `${decisions.length} saved · ${stale.size} stale · ${scope ? 'anchored to sessions in this report' : 'includes decisions outside the current report'}`, decisions.length ?
      paged(decisions, page => el('ul', {class: 'record-list'}, page.map(decision => el('li', {class: 'record-row'},
        el('div', {class: 'record-detail'}, el('span', {class: 'record-title'}, el('strong', null, actions[decision.action]),
          stale.has(decision.id) && el('span', {class: 'badge conflict'}, 'Stale')),
          el('details', {class: 'decision-anchors'}, el('summary', null, `${decision.refs.length} evidence anchors`),
            el('p', {class: 'exact-range'}, `UTC · ${decision.start} → ${decision.end}`),
            (decision.new_start || decision.new_end) && el('p', {class: 'exact-range'}, `Adjusted · ${decision.new_start ?? decision.start} → ${decision.new_end ?? decision.end}`),
            paged(decision.refs, refs => el('ul', null, refs.map(([source, id]) => el('li', null, `${source} · ${id}`))), {label: 'anchors'}))),
        el('span', {class: 'record-meta'}, timeLabel(decision.start, state.policy.timezone, true), decision.task_id && el('br'), decision.task_id && taskLabel(state, decision.task_id)),
        el('div', {class: 'record-actions'}, el('button', {class: 'small', type: 'button', onclick: () => undoDecision(edit, decision)}, 'Undo')),
      ))), {label: 'decisions'}) : empty('No manual decisions', 'Decisions start from a session in the review queue or evidence inspector.'),
      stale.size ? el('p', {class: 'panel-note'}, 'Stale decisions no longer match their evidence, range or task. Undo the stale decision and inspect the current evidence before making a replacement.') : null),
  ];
}
