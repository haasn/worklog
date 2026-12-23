import {api} from './api.js';
import {shade} from './colors.js';
import {el, external} from './dom.js';
import {describeLoss, saveExclusions} from './exclude.js';
import {fieldName, hidden, nextColor, rank} from './fields.js';
import {closePopover, dot, openPicker, openPopover} from './picker.js';
import {taskRecord} from './patterns.js';
import {askRules} from './rules.js';
import {edit, link, project, query, state, task, timezone, update} from './state.js';
import {addDays, dayStart, formatDate, hours, localDate, localTime, sessionTimes, timeLabel} from './time.js';

const MINUTE = 60_000;
const SNAP = 5 * MINUTE;
const DAYS = 31;
const expanded = new Set();
const details = new WeakMap();
let shownDays = DAYS;
let shownFor;
let showShort = false;
let showEverything = false;

const iso = value => new Date(value).toISOString();
const ms = value => Date.parse(value);
const names = ids => ids.map(id => id === 'excluded' ? 'Excluded' : project(id)?.name ?? id).join(' or ');
const byName = (a, b) => a.name.localeCompare(b.name);
const current = kind => state.report[kind].filter(row => !row.archived).sort(byName);
export const isShort = session => !session.rounded_seconds && session.status !== 'excluded';

/** Whether rules exclude all of a session, rather than a choice by hand. */
const isRuledOut = session => session.parts.every(part => part.project_id === 'excluded');

const projectsOf = session => [...new Set(session.parts.map(part => part.project_id))];

/** The parts of a session which match the project and task filters. */
function covered(session) {
  const params = query();
  if (params.get('project') === 'excluded' && session.status === 'excluded') return session.parts;
  const covers = (key, find, id) => !params.has(key) || (params.get(key) === 'excluded' ? 'excluded' : find(params.get(key))?.id ?? null) === id;
  return session.parts.filter(part => covers('project', project, part.project_id) && covers('task', task, part.task_id));
}

/** The rounded time of the parts of a session which the report covers. */
export const share = session => covered(session).reduce((sum, part) => sum + part.rounded_seconds, 0);

/** Edit a session, and keep showing its details if they were open. */
function change(session, message, ...steps) {
  return edit(message, ...steps).then(() => {
    if (!expanded.delete(session.id)) return;
    const start = ms(session.start) + 1;
    const now = state.report.sessions.find(item => ms(item.start) <= start && start < ms(item.end)) ??
      state.report.sessions.find(item => ms(item.start) >= ms(session.start));
    if (now) expanded.add(now.id);
    update();
  }).catch(() => {});  // Already shown.
}

/** Choose the task of whole sessions, or only of their parts in the project `owner`. */
export function pickTask(anchor, {sessions, owner, onpick}) {
  const [session] = sessions;
  const parts = sessions.flatMap(item => item.parts).filter(part => owner === undefined || part.project_id === owner);
  const owners = new Set(parts.map(part => part.project_id));
  const candidates = sessions.length === 1 ? parts.flatMap(part => part.candidates) : [];
  const scope = owner === undefined ? {} : {project_id: owner ?? 'none'};
  const ids = sessions.map(item => item.id);
  const clear = () => change(session, 'Removed the task', ['session', {op: 'label', ids, ...scope, task_id: null}]);
  /** Label with a task, which is saved as well if it is new or gets more patterns. */
  const label = row => askRules(anchor, {title: `Also detect ${row.name} by…`,
    action: count => count ? `Label and add ${count} ${count === 1 ? 'rule' : 'rules'}` : 'Label only',
    patterns: row.patterns, projects: row.projects, ids, owner: scope.project_id, onsubmit: patterns => change(session, `Labelled ${row.name}`, ['session',
    {op: 'label', ids, ...scope, ...(patterns || !row.id ? {task: taskRecord({...row, ...(patterns && {patterns})})} : {task_id: row.id})}])});
  const tasks = current('tasks');
  const linked = tasks.filter(row => row.projects.some(id => owners.has(id)));
  const entry = heading => row => ({
    label: row.name, color: row.color, heading, checked: sessions.length === 1 && parts.some(part => part.task_id === row.id),
    detail: row.projects.map(id => project(id)?.name).filter(Boolean).join(', '), pick: () => onpick ? onpick(row.id, row.name) : label(row),
  });
  const suggested = tasks.filter(row => candidates.includes(row.id));
  const first = linked.filter(row => !suggested.includes(row));
  const rest = tasks.filter(row => !suggested.includes(row) && !linked.includes(row));
  const items = [...suggested.map(entry('Detected')), ...first.map(entry('Tasks')), ...rest.map(entry(first.length ? 'Other tasks' : 'Tasks'))];
  if (!onpick && parts.some(part => part.task_id || part.candidates.length)) items.push({label: 'No task', heading: 'Change', pick: clear});
  if (!onpick && sessions.length === 1 && parts.some(part => part.labelled)) items.push({label: 'Back to automatic', heading: 'Change', pick: () => reset(session)});
  openPicker(anchor, {
    items, label: 'Task', placeholder: tasks.length ? 'Find or create a task…' : 'Name a new task…',
    create: name => ({label: `Create “${name}”`, pick: () => {
      const known = [...owners].filter(id => project(id));
      const row = {name, color: nextColor(state.report.tasks), projects: known.length === 1 ? known : []};
      if (onpick) edit(`Created ${name}`, ['tasks', row]).then(([result]) => onpick(result.saved[0].id, name)).catch(() => {});
      else label(row);
    }}),
  });
}

/** Exclude a session, or whatever explains why it is not work. */
const exclude = (anchor, session) => askRules(anchor, {
  title: 'Always exclude by…', action: count => count ? 'Always exclude' : 'Only this session', describe: describeLoss,
  patterns: state.report.exclude, ids: [session.id],
  onsubmit: patterns => change(session, patterns ? 'Added to what is always excluded' : 'Excluded the session',
    patterns ? saveExclusions(patterns) : ['session', {op: 'exclude', ids: [session.id], excluded: true}]),
});

const reset = session => change(session, 'Back to automatic', ['session', {op: 'reset', ids: [session.id]}]);

export function preferProject(winner, ids) {
  return edit(`${project(winner).name} takes precedence`, ['prefer', {project_id: winner, over: ids.filter(id => id !== winner)}]).catch(() => {});
}

function pickOwner(anchor, session, ids) {
  const owners = ids.map(project).filter(Boolean);
  openPicker(anchor, {
    label: 'Project', placeholder: 'Which project is this?',
    items: [
      ...owners.map(row => ({label: row.name, color: row.color, heading: 'Whenever both match', pick: () => preferProject(row.id, ids)})),
      ...owners.map(row => ({label: row.name, color: row.color, heading: 'Only in this session', pick: async () => {
        const {entries} = await detail(session);
        const refs = entries.filter(entry => entry.projects.join() === ids.join()).map(entry => entry.ref);
        change(session, `Moved to ${row.name}`, ['entries', {refs, project_id: row.id}]);
      }})),
    ],
  });
}

function detail(session) {
  if (!details.has(state.report)) details.set(state.report, new Map());
  const cache = details.get(state.report);
  if (!cache.has(session.id)) cache.set(session.id, api(`/api/session?${new URLSearchParams({id: session.id})}`));
  return cache.get(session.id);
}

function fill(session) {
  if (session.status === 'unclaimed') return 'var(--unclaimed)';
  const total = session.parts.reduce((sum, part) => sum + part.actual_seconds, 0);
  if (!total) return 'var(--several)';
  let position = 0;
  const stops = session.parts.map(part => {
    const from = position;
    position += 100 * part.actual_seconds / total;
    return `${part.project_id === 'excluded' ? 'var(--stripe)' : shade(project(part.project_id)?.color)} ${from}% ${position}%`;
  });
  return `linear-gradient(90deg, ${stops})`;
}

const describe = session => [
  sessionTimes(session, timezone()), hours(session.actual_seconds), task(session.task_id)?.name,
  session.status === 'unclaimed' ? 'Outside your projects' : session.parts.map(partName).filter((name, index, all) => all.indexOf(name) === index).join(', '),
].filter(Boolean).join(' · ');

const starts = new Map();
function midnight(date) {
  const key = `${timezone()} ${date}`;
  if (!starts.has(key)) starts.set(key, dayStart(ms(date), timezone()));
  return starts.get(key);
}

/** Divide sessions which cross midnight in the same way as the report does. */
function dayTotal(date, sessions) {
  const start = midnight(date);
  const end = midnight(addDays(date, 1));
  return sessions.reduce((sum, item) => {
    const overlap = Math.min(ms(item.end), end) - Math.max(ms(item.start), start);
    return overlap > 0 ? sum + share(item) * overlap / (ms(item.end) - ms(item.start)) : sum;
  }, 0);
}

function dayTrack(date, sessions) {
  const start = midnight(date);
  const end = midnight(addDays(date, 1));
  const position = value => 100 * (Math.min(Math.max(value, start), end) - start) / (end - start);
  const ticks = [];
  for (let at = start; at < end; at += 60 * MINUTE) {
    const hour = Number(localTime(at, timezone()).slice(11, 13));
    if (at > start && hour % 6 === 0) ticks.push([position(at), hour]);
  }
  const place = (node, left, right) => {
    node.style.left = `${left}%`;
    if (right !== undefined) node.style.width = `${right - left}%`;
    return node;
  };
  return el('div', {class: 'track'},
    ticks.map(([at, hour]) => place(el('span', {class: 'tick', 'aria-hidden': 'true'}, hour), at)),
    sessions.filter(item => item.start !== item.end && ms(item.start) < end && ms(item.end) > start).map(item => {
      const node = place(el('button', {type: 'button', tabindex: -1, title: describe(item), 'aria-label': describe(item),
        class: `segment ${item.status}${expanded.has(item.id) ? ' open' : ''}`,
        onclick: () => {
          expanded.add(item.id);
          update();
          document.getElementById(`session-${item.id}`)?.scrollIntoView({block: 'nearest', behavior: 'smooth'});
        }}), position(ms(item.start)), position(ms(item.end)));
      if (item.status !== 'excluded') node.style.background = fill(item);
      return node;
    }));
}

function taskButton(session, part) {
  const chosen = task(part.task_id);
  const names = part.candidates.map(id => task(id)?.name).filter(Boolean).join(' or ');
  const label = chosen?.name ?? (names ? `${names}?` : '+ Task');
  return el('button', {type: 'button', 'data-focus': `task-${session.start}-${part.project_id}-${part.task_id}`,
    'aria-label': session.parts.length > 1 ? `${label}, ${partName(part)}` : null, 'aria-haspopup': 'listbox',
    class: `label ${chosen ? '' : names ? 'warning' : 'empty-label'}`, disabled: session.start === session.end,
    onclick: event => pickTask(event.currentTarget, {sessions: [session], owner: part.project_id})},
  chosen && dot(chosen.color), label);
}

const partName = part => part.project_id === 'excluded' ? 'Excluded' : project(part.project_id)?.name ?? (part.project_id ? 'Several projects' : 'No project');

function projectName(session, part) {
  if (session.status === 'unclaimed') return el('span', {class: 'muted'}, session.hints.map(hint => hint.replace(/^(org|com|dev)\.([^.]+\.)*/, '')).join(', ') || 'No project');
  const row = project(part.project_id);
  return row ? el('span', {class: 'project-name'}, dot(row.color), row.name) : el('span', {class: 'muted'}, partName(part));
}

const ownerButtons = session => session.ambiguous.map(ids => el('button', {type: 'button', class: 'label warning', 'data-focus': `owner-${session.start}-${ids}`, 'aria-haspopup': 'listbox',
  onclick: event => pickOwner(event.currentTarget, session, ids)}, `${names(ids)}?`));

function tagLink({title, ...tag}) {
  const number = tag['data.item_number'];
  const node = link(tag, 'report', number ? `${tag.repository?.split('/').at(-1) ?? ''}#${number}` : tag.branch);
  node.className = 'tag';
  node.title = number ? [tag.repository, `#${number}`, title].filter(Boolean).join(' · ') : `Branch ${tag.branch}`;
  return node;
}

/** With `owner`, only show the details of that project at first. */
function sessionRow(session, siblings, owner) {
  const open = expanded.has(session.id);
  const toggle = () => { if (!expanded.delete(session.id)) expanded.add(session.id); update(); };
  const selected = covered(session);
  const counted = selected.filter(part => part.rounded_seconds);
  // The parts which round to zero are only worth showing among the details.
  const parts = open ? session.parts : counted.length ? counted : selected.slice(0, 1);
  const duration = (rounded, actual) => el('div', {class: 'session-duration'}, el('strong', null, hours(rounded)), el('small', null, hours(actual)));
  const taskCell = part => el('div', {class: 'session-task'}, session.status === 'excluded' || part.project_id === 'excluded' ? el('span', {class: 'badge'}, 'Excluded') : taskButton(session, part));
  const single = parts.length === 1 || session.status === 'excluded';
  const [part] = parts;
  const details = [ownerButtons(session), session.tags.map(tagLink)];
  return el('li', {id: `session-${session.id}`, class: `session ${session.status}${open ? ' open' : ''}`},
    el('div', {class: 'session-row', onclick: event => { if (!event.target.closest('button, a')) toggle(); }},
      el('button', {type: 'button', class: 'session-time', 'aria-expanded': String(open), 'data-focus': `session-${session.start}`, onclick: toggle},
        el('span', {class: 'chevron', 'aria-hidden': 'true'}, '›'), sessionTimes(session, timezone())),
      single ? [taskCell(part), el('div', {class: 'session-projects'}, projectName(session, part), details),
        duration(part.rounded_seconds, session.parts.length > 1 ? part.actual_seconds : session.actual_seconds)] : [
        parts.map(item => el('div', {class: 'session-part'}, taskCell(item), el('div', {class: 'session-projects'}, projectName(session, item)),
          duration(item.rounded_seconds, item.actual_seconds))),
        details.flat().length > 0 && el('div', {class: 'session-projects session-details'}, details)]),
    open && sessionPanel(session, siblings, owner));
}

/** A zoomed track to split a session, or drag its edges. */
function editTrack(session, spans) {
  const start = ms(session.start);
  const end = ms(session.end);
  const margin = Math.max(30 * MINUTE, (end - start) * .15);
  const [left, right] = [start - margin, end + margin];
  const position = value => 100 * (value - left) / (right - left);
  let [from, to] = [start, end];
  const range = el('div', {class: 'range'});
  const readout = el('output', {class: 'readout'});
  const node = el('div', {class: 'edit-track'});
  const at = event => {
    const box = node.getBoundingClientRect();
    return Math.round((left + (event.clientX - box.left) / box.width * (right - left)) / SNAP) * SNAP;
  };
  const show = () => {
    range.style.left = `${position(from)}%`;
    range.style.width = `${position(to) - position(from)}%`;
    readout.textContent = `${timeLabel(from, timezone())} – ${timeLabel(to, timezone())} · ${hours((to - from) / 1000)}`;
  };
  const move = () => {
    if (from === start && to === end) return;
    change(session, 'Changed the times', ['session', {op: 'move', id: session.id,
      start: from === start ? session.start : iso(from), end: to === end ? session.end : iso(to)}]);
  };
  const place = (edge, value) => {
    if (edge === 'start') from = Math.min(Math.max(value, left), to - SNAP);
    else to = Math.max(Math.min(value, right), from + SNAP);
    show();
  };
  const handle = edge => {
    const grip = el('button', {type: 'button', class: `handle ${edge}`, 'data-focus': `${edge}-edge`,
      'aria-label': `${edge === 'start' ? 'Start' : 'End'} of the session. Use the arrow keys to move it by 5 minutes, then Enter.`,
      onpointerdown: event => { grip.setPointerCapture(event.pointerId); },
      onpointermove: event => { if (grip.hasPointerCapture(event.pointerId)) place(edge, at(event)); },
      onpointerup: () => move(),
      onpointercancel: () => { [from, to] = [start, end]; show(); },
      onkeydown: event => {
        const step = {ArrowLeft: -SNAP, ArrowRight: SNAP}[event.key];
        if (step) place(edge, (edge === 'start' ? from : to) + step);
        else if (event.key === 'Enter') move();
        else if (event.key === 'Escape') { [from, to] = [start, end]; show(); } else return;
        event.preventDefault();
      }});
    return grip;
  };
  const others = state.report.sessions.filter(item => item !== session && item.start !== item.end && ms(item.start) < right && ms(item.end) > left);
  const block = (kind, a, b, background, title) => {
    const part = el('span', {class: kind, title});
    part.style.left = `${Math.max(position(a), 0)}%`;
    part.style.width = `${Math.min(position(b), 100) - Math.max(position(a), 0)}%`;
    if (background) part.style.background = background;
    return part;
  };
  range.append(handle('start'), handle('end'));
  node.append(
    ...others.map(item => block('neighbor', ms(item.start), ms(item.end), null, describe(item))),
    ...spans.map(span => block('span', ms(span.start), ms(span.end),
      span.projects[0] === 'excluded' ? 'var(--stripe)' : span.projects.length ? shade(span.projects.length === 1 ? project(span.projects[0])?.color : null) : 'var(--unclaimed)',
      `${timeLabel(span.start, timezone())} – ${timeLabel(span.end, timezone())} · ${names(span.projects) || 'No project'}`)),
    range);
  const cursor = el('span', {class: 'cursor', hidden: true});
  node.append(cursor);
  node.addEventListener('pointermove', event => {
    const value = at(event);
    cursor.hidden = event.target.closest('.handle') || value <= start || value >= end || event.buttons;
    cursor.style.left = `${position(value)}%`;
    if (!event.buttons) readout.textContent = cursor.hidden ? '' : `Split at ${timeLabel(value, timezone())}`;
    if (cursor.hidden && !event.buttons) show();
  });
  node.addEventListener('pointerleave', () => { cursor.hidden = true; show(); });
  node.addEventListener('click', event => {
    const value = at(event);
    if (event.target.closest('.handle') || value <= start || value >= end) return;
    splitForm(cursor, session, value);
  });
  show();
  return el('div', null, node, readout);
}

const timeInput = (value, attrs) => el('input', {type: 'datetime-local', required: true, value: localTime(value, timezone()), ...attrs});
// An untouched field must keep its seconds, and which 2:30 it is when clocks change.
const read = (input, original) => input.value === localTime(original, timezone()) ? iso(original) : input.value;

function form(onsubmit, ...content) {
  return el('form', {class: 'inline-form', onsubmit: event => { event.preventDefault(); onsubmit(); }}, content);
}

const field = (label, control) => el('label', {class: 'field'}, el('span', null, label), control);

function splitForm(anchor, session, value) {
  const input = timeInput(value, {min: localTime(session.start, timezone()), max: localTime(session.end, timezone())});
  openPopover(anchor, form(() => {
    closePopover();
    change(session, 'Split the session', ['session', {op: 'split', id: session.id, at: read(input, value)}]);
  }, field('Split at', input), el('button', {class: 'primary'}, 'Split')), {label: 'Split the session'});
  input.focus();
}

function addForm(anchor, date) {
  const start = timeInput(midnight(date) + 9 * 60 * MINUTE);
  const end = timeInput(midnight(date) + 10 * 60 * MINUTE);
  let chosen;
  const submit = el('button', {class: 'primary', disabled: true}, 'Add');
  const choose = el('button', {type: 'button', class: 'label empty-label', onclick: event => {
    // The task list replaces this form, so bring it back afterwards.
    pickTask(event.currentTarget, {sessions: [{parts: []}], onpick: (id, name) => {
      chosen = id;
      choose.textContent = name;
      choose.className = 'label';
      submit.disabled = false;
      show();
      submit.focus();
    }});
  }}, 'Choose a task');
  const content = form(() => {
    closePopover();
    edit('Added a session', ['session', {op: 'add', start: start.value, end: end.value, task_id: chosen}]).catch(() => {});
  }, field('From', start), field('To', end), choose, submit);
  const show = () => openPopover(anchor.isConnected ? anchor : document.querySelector(`[data-focus="add-${date}"]`), content, {label: 'Add a session'});
  show();
  start.focus();
}

function sessionPanel(session, siblings, owner) {
  const node = el('div', {class: 'session-panel'});
  const point = session.start === session.end;
  const index = siblings.indexOf(session);
  const start = timeInput(session.start);
  const end = timeInput(session.end);
  const save = el('button', {hidden: true}, 'Change times');
  const times = form(() => change(session, 'Changed the times', ['session',
    {op: 'move', id: session.id, start: read(start, session.start), end: read(end, session.end)}]),
  field('Start', start), field('End', end), save);
  times.addEventListener('input', () => { save.hidden = false; });
  const merge = other => other && !(point && other.start === other.end) && el('button', {type: 'button', onclick: () =>
    change(ms(other.start) < ms(session.start) ? {...session, start: other.start} : session, 'Merged the sessions',
      ['session', {op: 'merge', ids: [session.id, other.id]}])}, `Merge with ${sessionTimes(other, timezone())}`);
  const excluded = session.status === 'excluded';
  const track = el('div');
  const scope = el('div', {hidden: true});
  const prompts = el('div');
  const attributes = el('div');
  const entries = el('div', {class: 'entries'}, el('p', {class: 'hint'}, 'Loading…'));
  node.append(track, el('div', {class: 'session-tools'}, times,
    !point && el('button', {type: 'button', 'data-focus': 'split', onclick: event =>
      splitForm(event.currentTarget, session, Math.round((ms(session.start) + ms(session.end)) / 2 / SNAP) * SNAP)}, 'Split…'),
    merge(siblings[index - 1]), merge(siblings[index + 1]),
    isRuledOut(session) ? link({}, 'settings', 'Excluded by your rules') :
      !point && el('button', {type: 'button', 'data-focus': 'exclude', 'aria-haspopup': excluded ? null : 'dialog', onclick: event => excluded ?
        change(session, 'Included the session', ['session', {op: 'exclude', ids: [session.id], excluded: false}]) :
        exclude(event.currentTarget, session)}, excluded ? 'Include' : 'Exclude…'),
    session.edited && el('button', {type: 'button', onclick: () => reset(session)}, 'Back to automatic')), scope, prompts, attributes, entries);
  detail(session).then(result => {
    if (!point) track.replaceChildren(editTrack(session, result.spans));
    const own = result.entries.filter(entry => entry.projects.includes(owner));
    const choices = [[`Only ${project(owner)?.name}`, false], ['Everything', true]].map(([label, everything]) =>
      el('button', {type: 'button', onclick: () => { showEverything = everything; fillPanel(); }}, label));
    scope.append(el('div', {class: 'segmented', role: 'group', 'aria-label': 'Show'}, choices));
    scope.hidden = !own.length || own.length === result.entries.length;
    const fillPanel = () => {
      const shown = scope.hidden || showEverything ? result.entries : own;
      choices.forEach((button, number) => button.setAttribute('aria-pressed', String(showEverything === !!number)));
      if (projectsOf(session).some(Boolean)) prompts.replaceChildren(promptList(shown));
      attributes.replaceChildren(attributeList(shown));
      entries.replaceChildren(entryList(session, shown));
    };
    fillPanel();
  }, error => entries.replaceChildren(el('p', {class: 'hint'}, error.message)));
  return node;
}

const shownFields = ['data.title_matches', 'data.program', 'data.args', 'data.command', 'data.file', 'data.app', 'repository', 'data.item_number', 'data.item_title',
  'data.subject', 'data.cwd', 'data.text', 'data.category'];
// Different for each entry, so there is no use in a summary.
const prose = ['data.args', 'data.text', 'data.subject', 'data.item_title', 'data.url'];
const shorten = text => text.length > 200 ? `${text.slice(0, 200)}…` : text;

/** What was written to agents and on forges during a session, in full. */
function promptList(entries) {
  const rows = [];
  for (const entry of entries) {
    const value = name => entry.attributes.find(([field]) => field === name)?.[1];
    const text = value('data.text')?.trim();
    // Commands such as `/clear` say nothing about the work without arguments.
    if (!text || (entry.type === 'agent.command' && !/\s/.test(text))) continue;
    const owner = entry.projects.length === 1 ? project(entry.projects[0]) : null;
    const item = value('data.item_number') ? [value('repository'), `#${value('data.item_number')}`, value('data.item_title')] : [value('repository')];
    const url = value('data.url');
    rows.push(el('li', {title: value('data.cwd')},
      el('span', {class: 'prompt-time'}, timeLabel(entry.start, timezone()), owner && dot(owner.color)),
      el('div', null, url && el('p', {class: 'prompt-item'}, external(url, item.filter(Boolean).join(' · ') || url)), el('p', null, text))));
  }
  return rows.length ? el('ol', {class: 'prompts', 'aria-label': 'Prompts and comments'}, rows) : '';
}

/** Everything recorded during a session, and how often. */
function attributeList(entries) {
  const fields = new Map();
  for (const [field, value] of entries.flatMap(entry => entry.attributes)) {
    if (hidden.includes(field) || prose.includes(field)) continue;
    if (!fields.has(field)) fields.set(field, new Map());
    const values = fields.get(field);
    values.set(value, (values.get(value) ?? 0) + 1);
  }
  return el('dl', {class: 'attributes'}, [...fields].sort(([a], [b]) => rank(a) - rank(b)).map(([field, values]) => [
    el('dt', null, fieldName(field)),
    el('dd', null, [...values].sort(([, a], [, b]) => b - a).map(([value, count]) => el('span', null,
      // The `project` filter means one of the user's projects instead.
      field === 'project' ? value : link({[field]: value}, 'report', value), count > 1 && el('small', null, ` ×${count}`)))),
  ]));
}

function entryList(session, entries) {
  const groups = [];
  for (const entry of entries) {
    const values = field => entry.attributes.filter(([name]) => name === field).map(([, value]) => value);
    const text = shownFields.flatMap(field => values(field).map(value => field === 'data.item_number' ? `#${value}` : shorten(value))).join(' · ')
      || values('project').join();
    const [url] = values('data.url');
    const key = [entry.type, text, url, entry.projects, entry.overridden].join('\0');
    const last = groups.at(-1);
    if (last?.key === key) { last.entries.push(entry); last.end = entry.end; } else groups.push({key, text, url, entries: [entry], start: entry.start, end: entry.end});
  }
  const rows = groups.map(group => {
    const [entry] = group.entries;
    const owner = entry.projects.length === 1 ? project(entry.projects[0]) : null;
    const excluded = entry.projects[0] === 'excluded';
    return el('tr', null,
      el('td', null, timeLabel(group.start, timezone())),
      el('td', null, entry.type, group.entries.length > 1 && el('span', {class: 'muted'}, ` ×${group.entries.length}`)),
      el('td', {class: 'entry-text', title: entry.attributes.map(([field, value]) => `${fieldName(field)}: ${value}`).join('\n')}, external(group.url, group.text)),
      el('td', null, el('button', {type: 'button', class: `label ${owner || excluded ? '' : entry.projects.length ? 'warning' : 'empty-label'}`,
        onclick: event => pickEntryProject(event.currentTarget, session, group.entries)},
      owner && dot(owner.color), owner?.name ?? (excluded ? 'Excluded' : entry.projects.length ? `${names(entry.projects)}?` : '+ Project'))));
  });
  const table = el('tbody', null, rows.splice(0, 100));
  const more = rows.length > 0 && el('button', {type: 'button', class: 'quiet', onclick: event => {
    table.append(...rows.splice(0, 500));
    if (!rows.length) event.currentTarget.remove();
  }}, 'Show more');
  return el('div', null, el('table', null, table), more);
}

function pickEntryProject(anchor, session, entries) {
  const refs = entries.map(entry => entry.ref);
  const [{projects, overridden}] = entries;
  openPicker(anchor, {
    label: 'Project', placeholder: `Project of ${refs.length === 1 ? 'this entry' : `these ${refs.length} entries`}…`,
    items: [
      ...current('projects').map(row => ({label: row.name, color: row.color, checked: projects.includes(row.id),
        pick: () => change(session, `Moved to ${row.name}`, ['entries', {refs, project_id: row.id}])})),
      {label: 'No project', heading: 'Change', pick: () => change(session, 'Removed the project', ['entries', {refs, project_id: null}])},
      ...(overridden ? [{label: 'Back to automatic', heading: 'Change', pick: () => change(session, 'Back to automatic', ['entries', {refs}])}] : []),
    ],
  });
}

/** The sessions in the given order. The siblings are those they can be merged with, in order of time. */
export const sessionRows = (sessions, siblings, owner) => el('ul', {class: 'sessions'}, sessions.map(item => sessionRow(item, siblings, owner)));

/** All sessions of the report by day, the latest day first. */
export function sessionDays() {
  if (shownFor !== location.search) [shownFor, shownDays] = [location.search, DAYS];
  const {sessions} = state.report;
  const outside = ['none', 'excluded'].includes(query().get('project'));
  const relevant = sessions.filter(item => outside || (item.status !== 'unclaimed' && !isRuledOut(item)));
  const short = relevant.filter(isShort);
  const listed = sessions.filter(item => expanded.has(item.id) || (relevant.includes(item) && (showShort || !isShort(item))));
  const owner = project(query().get('project'))?.id;
  const {start: from} = state.report.summary.period;
  const days = Map.groupBy(listed, item => {
    const date = localDate(new Date(item.start), timezone());
    return from && date < from ? from : date;
  });
  const dates = [...days.keys()].sort().reverse();
  return el('section', {class: 'days'},
    dates.slice(0, shownDays).map(date => el('section', {class: 'card day'},
      el('header', {class: 'day-header'},
        el('h2', null, formatDate(date, {weekday: 'long', day: 'numeric', month: 'long'})),
        el('button', {type: 'button', class: 'quiet', 'data-focus': `add-${date}`, onclick: event => addForm(event.currentTarget, date)}, '+ Session'),
        el('strong', null, hours(dayTotal(date, relevant)))),
      dayTrack(date, sessions),
      el('ul', {class: 'sessions'}, days.get(date).map(item => sessionRow(item, listed, owner))))),
    dates.length > shownDays && el('button', {type: 'button', onclick: () => { shownDays += DAYS; update(); }}, `Show ${dates.length - shownDays} more days`),
    short.length > 0 && el('button', {type: 'button', class: 'quiet', 'data-focus': 'short', onclick: () => { showShort = !showShort; update(); }},
      showShort ? 'Hide sessions that round to zero' : `Show ${short.length} ${short.length === 1 ? 'session' : 'sessions'} that round to zero`));
}
