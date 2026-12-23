import {api} from './api.js';
import {shade} from './colors.js';
import {el, external} from './dom.js';
import {describeLoss, saveExclusions} from './exclude.js';
import {fieldName, hidden, nextColor, rank} from './fields.js';
import {dot, openPicker} from './picker.js';
import {taskRecord} from './patterns.js';
import {askRules} from './rules.js';
import {addSession, adjustTime, canMerge, excludeSessions, mergeSessions, splitSession} from './session-edit.js';
import {edit, link, onChange, project, query, state, task, timezone, update} from './state.js';
import {byName, countSessions, plural} from './text.js';
import {addDays, dayStart, formatDate, hours, localDate, sessionTimes, timeLabel} from './time.js';
import {heading, showDialog} from './ui.js';

const HOUR = 3_600_000;
const DAYS = 31;
const details = new WeakMap();
let showEverything = false;

const ms = value => Date.parse(value);
const names = ids => ids.map(id => id === 'excluded' ? 'Excluded' : project(id)?.name ?? id).join(' or ');
const current = kind => state.report[kind].filter(row => !row.archived).sort(byName);
export const isShort = session => !session.rounded_seconds && session.status !== 'excluded';

/** Whether rules exclude all of a session, rather than a choice by hand. */
const isRuledOut = session => session.parts.every(part => part.project_id === 'excluded');

/** Match the selected project and task once before processing a list. */
function reportParts(params = query()) {
  const owner = params.get('project') === 'excluded' ? 'excluded' : project(params.get('project'))?.id ?? null;
  const label = task(params.get('task'))?.id ?? null;
  return session => owner === 'excluded' && session.status === 'excluded' ? session.parts : session.parts.filter(part =>
    (!params.has('project') || owner === part.project_id) && (!params.has('task') || label === part.task_id));
}

const rounded = parts => parts.reduce((sum, part) => sum + part.rounded_seconds, 0);
const actualTime = (session, parts, scoped) => scoped ? parts.reduce((sum, part) => sum + part.actual_seconds, 0) : session.actual_seconds;
const filtersParts = params => params.has('project') || params.has('task');

const change = (message, ...steps) => edit(message, ...steps).catch(() => {});

/** Choose the task of whole sessions, or only of their parts in the project `owner`. */
export function pickTask(anchor, {sessions, owner, onpick}) {
  const parts = sessions.flatMap(item => item.parts).filter(part => owner === undefined || part.project_id === owner);
  const owners = new Set(parts.map(part => part.project_id));
  const candidates = sessions.length === 1 ? parts.flatMap(part => part.candidates) : [];
  const scope = owner === undefined ? {} : {project_id: owner ?? 'none'};
  const ids = sessions.map(item => item.id);
  const clear = () => change('Removed the task', ['session', {op: 'label', ids, ...scope, task_id: null}]);
  /** Label with a task, which is saved as well if it is new or gets more patterns. */
  const label = row => askRules(anchor, {title: `Also detect ${row.name} by…`,
    action: count => count ? `Assign and add ${plural(count, 'rule', 'rules')}` : 'Assign only',
    patterns: row.patterns, projects: row.projects, ids, owner: scope.project_id, onsubmit: patterns => change(`Assigned to ${row.name}`, ['session',
    {op: 'label', ids, ...scope, ...(patterns || !row.id ? {task: taskRecord({...row, ...(patterns && {patterns})})} : {task_id: row.id})}])});
  const tasks = current('tasks');
  const linked = tasks.filter(row => row.projects.some(id => owners.has(id)));
  const entry = heading => row => ({
    label: row.name, color: row.color, heading, checked: sessions.length === 1 && parts.some(part => part.task_id === row.id),
    below: row.projects.map(id => project(id)?.name).filter(Boolean).join(', '), pick: () => onpick ? onpick(row.id, row.name) : label(row),
  });
  const suggested = tasks.filter(row => candidates.includes(row.id));
  const first = linked.filter(row => !suggested.includes(row));
  const rest = tasks.filter(row => !suggested.includes(row) && !linked.includes(row));
  const name = parts.length > 0 && partName(parts[0]);
  const none = !onpick && owner && {label: 'None', below: project(owner) ? `This was not work on ${name}` : 'This was not work on any of these projects',
    pick: () => change(project(owner) ? `Not counted as ${name}` : 'Not counted for these projects', ['session', {op: 'ignore', ids, project_id: owner}])};
  const items = [none, ...suggested.map(entry('Detected')), ...first.map(entry('Tasks')), ...rest.map(entry(first.length ? 'Other tasks' : 'Tasks'))].filter(Boolean);
  if (!onpick && parts.some(part => part.task_id || part.candidates.length)) items.push({label: 'No task', below: owner ? `Still counts as ${name}` : null, heading: 'Change', pick: clear});
  if (!onpick && sessions.length === 1 && parts.some(part => part.labelled)) items.push({label: 'Back to automatic', heading: 'Change', pick: () => reset(sessions[0])});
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
  onsubmit: patterns => change(patterns ? 'Added to what is always excluded' : 'Excluded the session',
    patterns ? saveExclusions(patterns) : ['session', {op: 'exclude', ids: [session.id], excluded: true}]),
});

const reset = session => change('Back to automatic', ['session', {op: 'reset', ids: [session.id]}]);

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
        change(`Moved to ${row.name}`, ['entries', {refs, project_id: row.id}]);
      }})),
    ],
  });
}

function detail(session) {
  if (!details.has(state.report)) details.set(state.report, new Map());
  const cache = details.get(state.report);
  if (!cache.has(session.id)) cache.set(session.id, api(`/api/session?${new URLSearchParams({id: session.id})}`).catch(error => {
    cache.delete(session.id);
    throw error;
  }));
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

function taskButton(session, part, focusPrefix) {
  const chosen = task(part.task_id);
  const names = candidateNames(part);
  const label = chosen?.name ?? (names ? `${names}?` : '+ Task');
  return el('button', {type: 'button', 'data-focus': `${focusPrefix}task-${session.start}-${part.project_id}-${part.task_id}`,
    'aria-label': session.parts.length > 1 ? `${label}, ${partName(part)}` : null, 'aria-haspopup': 'listbox',
    class: `label ${chosen ? '' : names || part.needs_review ? 'warning' : 'empty-label'}`, disabled: session.start === session.end,
    onclick: event => pickTask(event.currentTarget, {sessions: [session], owner: part.project_id})},
  chosen && dot(chosen.color), label);
}

const partName = part => part.project_id === 'excluded' ? 'Excluded' : project(part.project_id)?.name ?? (part.project_id ? 'Several projects' : 'No project');

function projectName(session, part) {
  if (session.status === 'unclaimed') return el('span', {class: 'muted'}, session.hints.map(hint => hint.replace(/^(org|com|dev)\.([^.]+\.)*/, '')).join(', ') || 'No project');
  const row = project(part.project_id);
  return row ? el('span', {class: 'project-name'}, dot(row.color), row.name) : el('span', {class: 'muted'}, partName(part));
}

const ownerButtons = (session, focusPrefix) => session.ambiguous.map(ids => el('button', {type: 'button', class: 'label warning', 'data-focus': `${focusPrefix}owner-${session.start}-${ids}`, 'aria-haspopup': 'listbox',
  onclick: event => pickOwner(event.currentTarget, session, ids)}, `${names(ids)}?`));

function tagLink({title, ...tag}) {
  const number = tag['data.item_number'];
  const node = link(tag, 'report', number ? `${tag.repository?.split('/').at(-1) ?? ''}#${number}` : tag.branch);
  node.className = 'tag';
  node.title = number ? [tag.repository, `#${number}`, title].filter(Boolean).join(' · ') : `Branch ${tag.branch}`;
  return node;
}

const shownFields = ['data.title_matches', 'data.program', 'data.args', 'data.command', 'data.file', 'data.app', 'repository', 'data.item_number', 'data.item_title',
  'data.subject', 'data.cwd', 'data.text', 'data.category'];
// Different for each entry, so there is no use in a summary.
const prose = ['data.args', 'data.text', 'data.subject', 'data.item_title', 'data.url'];
const shorten = text => text.length > 200 ? `${text.slice(0, 200)}…` : text;

/** Everything recorded during a session, and how often. */
function attributeList(entries) {
  const fields = new Map();
  for (const entry of entries) for (const [field, value] of entry.attributes) {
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

function pickEntryProject(anchor, entries) {
  const refs = entries.map(entry => entry.ref);
  const [{projects, overridden}] = entries;
  openPicker(anchor, {
    label: 'Project', placeholder: `Project of ${refs.length === 1 ? 'this entry' : `these ${refs.length} entries`}…`,
    items: [
      ...current('projects').map(row => ({label: row.name, color: row.color, checked: projects.includes(row.id),
        pick: () => change(`Moved to ${row.name}`, ['entries', {refs, project_id: row.id}])})),
      {label: 'No project', heading: 'Change', pick: () => change('Removed the project', ['entries', {refs, project_id: null}])},
      ...(overridden ? [{label: 'Back to automatic', heading: 'Change', pick: () => change('Back to automatic', ['entries', {refs}])}] : []),
    ],
  });
}

const action = (label, run, attrs) => el('button', {type: 'button', onclick: event => run(event.currentTarget), ...attrs}, label);
const time = value => el('time', {datetime: value}, timeLabel(value, timezone()));
const hasDuration = session => session.start !== session.end;

function excludeAction(session, focusPrefix) {
  if (isRuledOut(session)) return link({}, 'settings', 'Excluded by your rules');
  if (!hasDuration(session)) return null;
  const excluded = session.status === 'excluded';
  return action(excluded ? 'Include' : 'Exclude', anchor => excluded ?
    change('Included the session', ['session', {op: 'exclude', ids: [session.id], excluded: false}]) : exclude(anchor, session),
  {class: 'quiet', 'data-focus': `${focusPrefix}exclude-${session.start}`});
}

// Kept when an edit renders the page again.
const expandedParts = new Set();

function sessionPanel({session, parts}, owner, showDate, focusPrefix) {
  const zone = timezone();
  const inProject = session.parts.some(part => part.project_id != null && part.project_id !== 'excluded');
  const panel = el('article', {class: 'session-evidence', 'aria-label': `Evidence for ${timeLabel(session.start, zone, true)}`});
  const tasks = el('div', {class: 'actions'});
  const partList = el('div', {class: 'session-parts'});
  const partTask = part => session.status !== 'excluded' && part.project_id !== 'excluded' && taskButton(session, part, focusPrefix);
  function showParts() {
    const expanded = expandedParts.has(session.id), others = session.parts.length - 1;
    const toggle = others > 0 && action(expanded ? 'Show less' : `+${others} more`, () => {
      if (!expandedParts.delete(session.id)) expandedParts.add(session.id);
      showParts();
      tasks.lastChild.focus();
    }, {class: 'quiet', 'aria-expanded': String(expanded), title: expanded ? null : 'Show all projects of this session', 'data-focus': `${focusPrefix}parts-${session.start}`});
    tasks.replaceChildren(...[!(expanded && toggle) && partTask(mainPart(parts)), toggle].filter(Boolean));
    partList.replaceChildren(...(expanded && toggle ? session.parts.map(part => el('div', {class: 'session-part'}, projectName(session, part),
      el('small', {title: `${hours(part.rounded_seconds)} rounded`}, hours(part.actual_seconds)), partTask(part))) : []));
  }
  showParts();
  const controls = el('header', {class: 'session-evidence-header'},
    el('div', {class: 'row session-evidence-controls'},
      action([sessionTimes(session, zone), ' ', el('small', null, hours(session.actual_seconds)), el('span', {'aria-hidden': 'true'}, '✎')],
        anchor => adjustTime(anchor, session), {class: 'quiet session-adjust', title: 'Adjust start and end', 'data-focus': `${focusPrefix}time-${session.start}`}),
      el('span', {class: 'spacer'}), tasks),
    el('small', {class: 'session-evidence-date', hidden: !showDate}, formatDate(localDate(new Date(session.start), zone), {weekday: 'short', day: 'numeric', month: 'short'})),
    partList, el('div', {class: 'row session-evidence-context'}, ownerButtons(session, focusPrefix)));
  const evidence = el('section', {class: 'session-evidence-body'});
  panel.append(controls, evidence);
  const load = () => {
    evidence.replaceChildren(el('p', {class: 'hint'}, 'Loading evidence…'));
    detail(session).then(({entries}) => {
      if (!panel.isConnected) return;
      const own = owner ? entries.filter(entry => entry.projects.includes(owner)) : [];
      const scoped = own.length > 0 && own.length !== entries.length;
      const view = el('div');
      const scope = scoped && el('div', {class: 'segmented', role: 'group', 'aria-label': 'Activity scope'},
        [project(owner)?.name, 'All projects'].map((label, index) => action(label, () => { showEverything = !!index; render(); })));
      function render() {
        const shown = !scoped || showEverything ? entries : own;
        if (scope) [...scope.children].forEach((button, index) => button.setAttribute('aria-pressed', String(showEverything === !!index)));
        const groups = groupEntries(shown);
        view.replaceChildren(...[inProject && transcript(shown)].filter(Boolean),
          el('div', {class: 'row session-activity-heading'}, el('h3', null, 'Activity'), scope),
          activityList(groups), recordedDetails(session, shown, groups, inProject));
      }
      evidence.replaceChildren(view);
      render();
    }, error => evidence.replaceChildren(el('p', {class: 'hint'}, error.message), action('Retry', load, {class: 'quiet'})));
  };
  queueMicrotask(() => { if (panel.isConnected) load(); });
  return panel;
}

const get = (entry, field) => entry.attributes.find(([name]) => name === field)?.[1];
const entrySource = entry => get(entry, 'source') ?? entry.type;

function readMessage(entry, text) {
  const title = `${entrySource(entry)} · ${timeLabel(entry.start, timezone(), true)}`;
  const url = get(entry, 'data.url');
  const number = get(entry, 'data.item_number');
  const item = [get(entry, 'repository'), number && `#${number}`, get(entry, 'data.item_title')].filter(Boolean).join(' · ');
  showDialog({label: title, className: 'session-reader sheet', content: [
    el('header', {class: 'dialog-header row'}, el('h2', null, title), el('span', {class: 'spacer'}),
      action('Close', anchor => anchor.closest('dialog').close(), {class: 'quiet', autofocus: true})),
    el('div', {class: 'dialog-body'}, url && el('small', null, external(url, item || url)),
      get(entry, 'data.cwd') && el('small', null, get(entry, 'data.cwd')),
      el('p', null, text.split(/`([^`\r\n]+)`/).map((part, index) => index % 2 ? el('code', null, part) : part))),
  ]});
}

/** render() runs only for the rows about to become visible. */
function appendPages(container, items, render, first, batch = first) {
  container.append(...items.slice(0, first).map(render));
  let shown = first;
  if (shown >= items.length) return;
  const more = action('Show more', () => {
    const page = items.slice(shown, shown + batch).map(render);
    for (const row of page) container.append(row);
    shown += page.length;
    if (shown === items.length) more.remove();
    if (page[0]) {
      const next = page[0].matches('button') ? page[0] : page[0].querySelector('button');
      next?.focus({preventScroll: true});
    }
  }, {class: 'accent session-more'});
  return more;
}

function transcript(entries) {
  const items = entries.map(entry => ({entry, text: get(entry, 'data.text')?.trim()}))
    .filter(({entry, text}) => text && (entry.type !== 'agent.command' || /\s/.test(text)));
  if (!items.length) return null;
  const row = ({entry, text}) => action([time(entry.start), el('span', null, text)], () => readMessage(entry, text),
    {class: 'session-preview', 'aria-haspopup': 'dialog', title: `Read ${entrySource(entry)} · ${timeLabel(entry.start, timezone(), true)}`});
  const limit = 5;
  const rest = el('div');
  const more = items.length > limit && el('details', {class: 'session-transcript-more', ontoggle: event => {
    if (!event.currentTarget.open || rest.hasChildNodes()) return;
    const next = appendPages(rest, items.slice(limit), row, 50);
    if (next) event.currentTarget.append(next);
  }}, el('summary', {class: 'accent'}, el('span', {class: 'session-show-more'}, `Show ${items.length - limit} more…`),
    el('span', {class: 'session-show-fewer'}, 'Show fewer')), rest);
  const sources = [...new Set(items.map(({entry}) => entrySource(entry)))].join(', ');
  return el('section', {class: 'session-transcript'}, el('h3', null, 'Messages', el('small', {class: 'count'}, `${sources} · ${items.length.toLocaleString()}`)),
    items.slice(0, limit).map(row), more);
}

function groupEntries(entries) {
  const groups = [];
  for (const entry of entries) {
    const fields = new Map();
    for (const [field, value] of entry.attributes) {
      if (!fields.has(field)) fields.set(field, []);
      fields.get(field).push(value);
    }
    const values = field => fields.get(field) ?? [];
    const text = shownFields.flatMap(field => values(field).map(value => field === 'data.item_number' ? `#${value}` : shorten(value))).join(' · ')
      || values('project').join();
    const [url] = values('data.url');
    const [source = entry.type] = values('source');
    const headline = ['data.subject', 'data.item_title', 'data.title_matches', 'data.command', 'branch', 'repository'].map(field => values(field)[0]).find(Boolean) || text;
    const key = [entry.type, source, text, url, entry.projects, entry.overridden].join('\0');
    const last = groups.at(-1);
    if (last?.key === key) last.entries.push(entry);
    else groups.push({key, text, url, source, headline, entries: [entry]});
  }
  return groups;
}

function activityList(groups) {
  if (!groups.length) return el('p', {class: 'hint'}, 'No activity in this interval');
  const list = el('div');
  const more = appendPages(list, groups, ({entries, source, headline, url}) => {
    const [entry] = entries;
    return el('div', {class: 'session-activity'}, time(entry.start),
      el('div', null, el('b', null, external(url, headline || entry.type)), el('small', null,
        [source, get(entry, 'repository'), get(entry, 'branch')].filter(Boolean).join(' · '), entries.length > 1 && ` ×${entries.length}`)));
  }, 25, 50);
  return el('div', null, list, more);
}

function recordedDetails(session, entries, groups, inProject) {
  const body = el('div');
  return el('details', {class: 'session-recorded', ontoggle: event => {
    if (!event.currentTarget.open || body.hasChildNodes()) return;
    const list = el('div');
    const more = appendPages(list, groups, group => {
      const [entry] = group.entries;
      const owner = entry.projects.length === 1 ? project(entry.projects[0]) : null;
      const title = entry.attributes.map(([field, value]) => `${fieldName(field)}: ${!inProject && field === 'data.text' ? shorten(value) : value}`).join('\n');
      return el('div', {class: 'session-recorded-entry'},
        el('div', null, el('small', null, time(entry.start), ` · ${entry.type}`, group.entries.length > 1 && ` ×${group.entries.length}`),
          el('div', {title}, external(group.url, group.text))),
        action([owner && dot(owner.color), owner?.name ?? (entry.projects.length ? names(entry.projects) : '+ Project')],
          anchor => pickEntryProject(anchor, group.entries), {class: 'label', 'aria-label': 'Change the project of this activity', 'aria-haspopup': 'listbox'}));
    }, 100, 100);
    body.append(el('div', {class: 'row session-recorded-tags'}, session.tags.map(tagLink),
      session.edited && action('Back to automatic', () => reset(session), {class: 'quiet'})), attributeList(entries), list);
    if (more) body.append(more);
  }}, el('summary', null, `Recorded details · ${plural(entries.length, 'entry', 'entries')}`), body);
}

const dayLabel = date => formatDate(date, {weekday: 'long', day: 'numeric', month: 'long'});
const browser = {shownDays: DAYS, showShort: false, selections: new Map()};

// The report is chronologically ordered. Seek to each displayed day rather than scanning the report per day.
function firstAtEnd(slots, time) {
  let left = 0, right = slots.length;
  while (left < right) {
    const middle = (left + right) >>> 1;
    if (slots[middle].end < time) left = middle + 1;
    else right = middle;
  }
  return left;
}

/** A time edit can replace the ID of an automatically detected session. */
function retainedSelection(previous, byId, inTimeOrder) {
  const ids = new Set();
  let slots;
  for (const session of previous) {
    if (byId.has(session.id)) {
      ids.add(session.id);
      continue;
    }
    slots ??= inTimeOrder();
    const start = ms(session.start), end = ms(session.end);
    for (let i = firstAtEnd(slots, start); i < slots.length && slots[i].start <= end; i++) {
      const slot = slots[i];
      if (slot.start < end && slot.end > start || slot.start === start && slot.end === end) ids.add(slot.session.id);
    }
  }
  return ids;
}

/** The part to show for a session: one which needs a decision, or else the longest. */
function mainPart(parts) {
  const undecided = parts.filter(part => part.needs_review);
  const counted = parts.filter(part => part.project_id !== 'excluded');
  return [undecided, counted, parts].find(list => list.length).reduce((longest, part) => part.actual_seconds > longest.actual_seconds ? part : longest);
}

const candidateNames = part => part.candidates.map(id => task(id)?.name).filter(Boolean).join(' or ');
const more = (values, shown = 1) => new Set(values).size > shown && el('small', {class: 'session-row-more'}, ` +${new Set(values).size - shown}`);

function rowButton(slot, focusPrefix = '') {
  const {session, parts, actual} = slot;
  const main = mainPart(parts);
  const suggested = candidateNames(main);
  const items = Map.groupBy(session.tags, tag => !!tag['data.item_number']);
  const tags = [...(items.get(true) ?? []).map(tag => `${tag['data.item_kind'] === 'pull_request' ? '!' : '#'}${tag['data.item_number']}`),
    ...(items.get(false) ?? []).map(tag => tag.branch)].filter(Boolean);
  const context = tags.length > 0 && [tags.slice(0, 2).join(' · '), more(tags, 2)];
  const decision = slot.pending && (session.ambiguous.length ? session.ambiguous.map(names).join(', ') + '?' : suggested ? `${suggested}?` : 'No task');
  const assigned = session.status === 'excluded' ? 'Excluded' : task(main.task_id)?.name;
  const title = [...parts.map(part => [partName(part), task(part.task_id)?.name, `${hours(part.actual_seconds)} (${hours(part.rounded_seconds)} rounded)`].filter(Boolean).join(' · ')),
    tags.join(' · ')].filter(Boolean).join('\n');
  return el('button', {type: 'button', class: `session-select ${slot.pending ? 'pending' : ''}`, title, 'data-session': session.id, 'data-focus': `${focusPrefix}session-${session.start}`, 'aria-pressed': 'false'},
    el('span', null, el('span', {class: 'session-clock'}, sessionTimes(session, timezone())),
      el('small', {class: 'session-row-line'}, projectName(session, main), more(parts.map(part => part.project_id)))),
    el('span', {class: 'session-row-context'},
      decision ? el('span', {class: 'session-row-line session-decision'}, decision) : el('span', {class: 'session-row-line'}, assigned || suggested && `${suggested}?` || context || (session.status === 'unclaimed' ? 'Outside your projects' : 'Unassigned'),
        assigned && session.status !== 'excluded' && more(parts.map(part => part.task_id).filter(Boolean))),
      context && el('small', {class: 'session-row-line'}, decision || assigned || suggested ? context : 'Unassigned'),
      session.message_count > 0 && el('small', {class: 'session-row-line session-message-count'}, `◫  ${plural(session.message_count, 'message', 'messages')}`)),
    el('small', {class: 'session-row-duration'}, hours(actual)));
}

function dayTimeline({slots, start, end, zone}, register, focusPrefix) {
  if (!slots.length) return null;
  const first = Math.max(start, slots[0].start), last = Math.min(end, slots.at(-1).end);
  const min = start + Math.floor((first - start) / HOUR) * HOUR;
  const max = Math.min(end, Math.max(min + HOUR, start + Math.ceil((last - start) / HOUR) * HOUR));
  const pct = elapsed => `${100 * elapsed / (max - min)}%`;
  const rail = el('div', {class: 'session-rail', role: 'group', 'aria-label': 'Session timeline'});
  for (const slot of slots) {
    const {session} = slot;
    const from = Math.max(start, slot.start), to = Math.min(end, slot.end);
    const title = describe(session);
    const button = el('button', {type: 'button', class: `session-segment ${session.status} ${slot.pending ? 'pending' : ''}`, 'data-session': session.id,
      title, 'data-focus': `${focusPrefix}segment-${session.start}`, 'aria-label': `Select ${title}`, 'aria-pressed': 'false'});
    button.style.left = pct(from - min);
    button.style.width = pct(to - from);
    if (session.status !== 'excluded') button.style.background = fill(session);
    register(session.id, button);
    rail.append(button);
  }
  const axis = el('div', {class: 'row session-axis'}, el('small', null, timeLabel(min, zone)));
  if (max - min >= 4 * HOUR) {
    for (const fraction of [.25, .5, .75]) {
      const offset = Math.round((max - min) * fraction / HOUR) * HOUR;
      const tick = el('small', {class: 'session-tick'}, timeLabel(min + offset, zone));
      tick.style.left = pct(offset);
      axis.append(tick);
    }
  }
  axis.append(el('small', null, timeLabel(max, zone)));
  const node = el('div', {class: 'session-timeline'}, rail, axis);
  return {node, min, max, slots};
}

function openInReport(session) {
  const node = link({}, 'report', 'Open in Report');
  node.addEventListener('click', event => {
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    browser.jumpTo = session.id;
  }, {capture: true});
  return node;
}

/** Assign the part which all of the sessions show, so that their other projects keep their tasks. */
function assignAction(selected, owner, focusPrefix, enabled) {
  const sessions = selected.map(({session}) => session);
  const owners = new Set(owner ? [owner] : selected.map(({parts}) => mainPart(parts).project_id));
  const [target] = owners;
  const shared = owners.size === 1 && target && sessions.every(item => item.parts.some(part => part.project_id === target));
  return action('Assign…', anchor => pickTask(anchor, {sessions, owner: target}), {class: 'accent', disabled: !enabled || !shared,
    'aria-haspopup': 'listbox', 'data-focus': `${focusPrefix}assign`,
    title: !enabled ? 'Select sessions with duration that are not excluded' : shared ? null : 'Select sessions of the same project to assign them together'});
}

function selectionActions(selected, review, focusPrefix, add, owner) {
  const sessions = selected.map(({session}) => session);
  const [session] = sessions;
  const total = sessions.reduce((sum, item) => sum + item.actual_seconds, 0);
  const one = sessions.length === 1;
  const merge = !one && canMerge(sessions);
  const batch = !one && sessions.every(item => hasDuration(item) && !isRuledOut(item) && item.status !== 'excluded');
  return [...(sessions.length ? [el('b', null, `${sessions.length.toLocaleString()} selected `, el('small', null, `· ${hours(total)}`)),
    el('span', {class: 'spacer'}), add,
    one ? action('Split', anchor => splitSession(anchor, session), {class: 'accent', disabled: !hasDuration(session)}) :
      action('Merge', anchor => mergeSessions(anchor, sessions), {class: 'accent', disabled: !merge, title: merge ? null : 'Select consecutive sessions to merge'}),
    !one && assignAction(selected, owner, focusPrefix, batch),
    one ? excludeAction(session, focusPrefix) : action('Exclude', anchor => excludeSessions(anchor, sessions),
      {class: 'quiet', disabled: !batch, title: batch ? null : 'Select sessions with duration that are not already excluded'}),
    review && one && openInReport(session)] : [add && el('span', {class: 'spacer'}), add])].filter(Boolean);
}

function observeEvidence(root = null) {
  const renderers = new WeakMap();
  const observer = new IntersectionObserver(records => {
    for (const {target, isIntersecting} of records) {
      if (!isIntersecting || !target.isConnected) continue;
      observer.unobserve(target);
      renderers.get(target)?.();
      renderers.delete(target);
    }
  }, {root});
  return {
    observe(holder, render) {
      renderers.set(holder, render);
      observer.observe(holder);
    },
    unobserve(holder) {
      observer.unobserve(holder);
      renderers.delete(holder);
    },
    disconnect: () => observer.disconnect(),
  };
}

function sessionSelection(slotById, slots, selection, selectedIds, owner, {review = false, focusPrefix = '', timeline, observer, add, onSelect} = {}) {
  const scroll = el('div', {class: 'session-list-scroll', tabindex: 0, 'aria-label': 'Session list'});
  const bar = el('div', {class: 'row session-actions'});
  const evidence = el('div', {class: 'session-evidence-scroll', tabindex: 0, 'aria-label': 'Selected session evidence'});
  observer ??= observeEvidence(evidence);
  const holders = new Map();
  const list = el('ul');
  scroll.append(list);
  const evidenceFocus = review ? '' : focusPrefix;
  const listed = new Set(slots.map(slot => slot.session.id));
  const buttons = new Map();
  const rows = new Map();
  function register(id, button) {
    if (!buttons.has(id)) buttons.set(id, new Set());
    buttons.get(id).add(button);
  }
  function addRow(slot) {
    const id = slot.session.id;
    const button = rowButton(slot, focusPrefix);
    const row = el('li', {class: 'session-browser-row'}, button);
    rows.set(id, {row, button});
    register(id, button);
    const after = !listed.has(id) && [...list.children].find(child => slotById.get(child.firstChild.dataset.session).index > slot.index);
    list.insertBefore(row, after || null);
  }
  for (const slot of slots) addRow(slot);
  const track = timeline && dayTimeline(timeline, register, focusPrefix);
  const node = el('div', {class: 'session-browser-layout'}, el('div', {class: 'session-browser-list'}, track?.node, scroll, bar), evidence);
  let painted = new Set();
  let ordered = [];
  let positions = new Map();
  let drag;
  let suppressClick = false;
  function paint(ids) {
    let changed = false;
    for (const [from, to, pressed] of [[painted, ids, false], [ids, painted, true]]) {
      for (const id of from) if (!to.has(id)) {
        changed = true;
        for (const button of buttons.get(id) ?? []) button.setAttribute('aria-pressed', String(pressed));
      }
    }
    painted = ids;
    return changed;
  }
  const chronological = ids => [...ids].map(id => slotById.get(id)).sort((a, b) => a.index - b.index);
  function actions(selected) {
    bar.replaceChildren(...selectionActions(selected, review, evidenceFocus, add, owner));
    bar.hidden = !bar.hasChildNodes();
  }
  function select(ids, resetScroll = true) {
    const selected = chronological(ids);
    selection.selected = selected.map(({session}) => session);
    for (const id of selectedIds) {
      if (ids.has(id)) continue;
      const holder = holders.get(id);
      if (holder) observer.unobserve(holder);
      holders.delete(id);
      if (listed.has(id)) continue;
      const {row, button} = rows.get(id);
      buttons.get(id).delete(button);
      row.remove();
      rows.delete(id);
    }
    selectedIds = ids;
    for (const slot of selected) {
      const id = slot.session.id;
      if (!rows.has(id)) {
        addRow(slot);
        rows.get(id).button.setAttribute('aria-pressed', 'true');
      }
    }
    ordered = [...list.children].map(row => row.firstChild.dataset.session);
    positions = new Map(ordered.map((id, index) => [id, index]));
    paint(ids);
    actions(selected);
    const stack = document.createDocumentFragment();
    for (const slot of selected) {
      const {session} = slot;
      if (!holders.has(session.id)) {
        const holder = el('div', {class: 'session-evidence-slot'});
        holders.set(session.id, holder);
        observer.observe(holder, () => holder.replaceChildren(sessionPanel(slot, owner, selectedIds.size > 1, evidenceFocus)));
      }
      const holder = holders.get(session.id);
      if (holder.hasChildNodes()) holder.querySelector('.session-evidence-date').hidden = ids.size === 1;
      stack.append(holder);
    }
    evidence.replaceChildren(stack);
    if (!ids.size) evidence.append(el('p', {class: 'hint session-empty'}, 'Select a session to see its evidence.'));
    if (resetScroll) evidence.scrollTop = 0;
  }
  function rowRange(from, to) {
    const first = positions.get(from), last = positions.get(to);
    if (first === undefined || last === undefined) return new Set([to]);
    return new Set(ordered.slice(Math.min(first, last), Math.max(first, last) + 1));
  }
  function setSelection(ids) {
    onSelect?.();
    select(ids);
  }
  function selectTarget(event) {
    const button = event.target.closest('[data-session]');
    if (!button) return;
    const id = button.dataset.session;
    let ids = new Set([id]);
    if (event.shiftKey && selection.anchor !== null) ids = rowRange(selection.anchor, id);
    else {
      selection.anchor = id;
      if (event.ctrlKey || event.metaKey) {
        ids = new Set(selectedIds);
        if (!ids.delete(id)) ids.add(id);
      }
    }
    setSelection(ids);
    if (button.matches('.session-segment')) rows.get(id)?.row.scrollIntoView({block: 'nearest'});
  }
  node.addEventListener('click', event => {
    if (!suppressClick || event.detail === 0) selectTarget(event);
  });
  node.addEventListener('keydown', event => {
    if (!event.target.matches('[data-session]') || !['Enter', ' '].includes(event.key) || !(event.shiftKey || event.ctrlKey || event.metaKey)) return;
    event.preventDefault();
    if (!event.repeat) selectTarget(event);
  });
  const at = (rail, x) => {
    const {left, width} = rail.getBoundingClientRect();
    return track.min + Math.max(0, Math.min(1, (x - left) / width)) * (track.max - track.min);
  };
  node.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    suppressClick = false;
    const rail = event.target.closest('.session-rail');
    const row = event.target.closest('.session-select');
    if (!rail && (!row || event.pointerType === 'touch')) return;
    const capture = event.target.closest('button') ?? rail;
    capture.setPointerCapture(event.pointerId);
    drag = {pointer: event.pointerId, rail, id: row?.dataset.session, x: event.clientX, y: event.clientY,
      start: rail && at(rail, event.clientX)};
  });
  node.addEventListener('pointermove', event => {
    if (event.pointerId !== drag?.pointer) return;
    const distance = drag.rail ? Math.abs(event.clientX - drag.x) : Math.hypot(event.clientX - drag.x, event.clientY - drag.y);
    if (!drag.ids && distance < 5) return;
    if (drag.rail) {
      const end = at(drag.rail, event.clientX);
      const left = Math.min(drag.start, end), right = Math.max(drag.start, end);
      drag.ids = new Set(track.slots.filter(slot => slot.start < right && slot.end > left).map(slot => slot.session.id));
    } else {
      const under = document.elementFromPoint(event.clientX, event.clientY)?.closest('.session-select');
      if (!under || !scroll.contains(under) || under.dataset.session === drag.end) return;
      drag.end = under.dataset.session;
      drag.ids = rowRange(drag.id, drag.end);
    }
    if (paint(drag.ids)) actions(chronological(drag.ids));
  });
  node.addEventListener('pointerup', event => {
    if (event.pointerId !== drag?.pointer) return;
    if (drag.ids) {
      suppressClick = true;
      selection.anchor = drag.id ?? drag.ids.values().next().value ?? null;
      setSelection(drag.ids);
    }
    drag = null;
  });
  const cancel = event => {
    if (event.pointerId !== drag?.pointer) return;
    drag = null;
    if (paint(new Set(selectedIds))) actions(chronological(selectedIds));
  };
  node.addEventListener('pointercancel', cancel);
  node.addEventListener('lostpointercapture', cancel);
  select(selectedIds, false);
  if (!positions.has(selection.anchor)) selection.anchor = selectedIds.values().next().value ?? null;
  return {node, scroll, evidence, observer, rows};
}

const reviewSelections = new Map();
const reviewObservers = new Set();
let reviewQuery;
onChange(() => {
  for (const observer of reviewObservers) observer.disconnect();
  reviewObservers.clear();
});

/** Reuse the browser selection and actions within a Review group, in its display order. */
export function sessionRows(sessions, owner, key) {
  if (reviewQuery !== location.search) {
    reviewSelections.clear();
    reviewQuery = location.search;
  }
  const selection = reviewSelections.get(key) ?? {key, selected: [], anchor: null};
  if (key !== undefined) reviewSelections.set(key, selection);
  const params = query();
  const scoped = filtersParts(params) || owner !== undefined;
  const partsFor = reportParts(params);
  const slots = [...new Map(sessions.map(session => [session.id, session])).values()].map(session => {
    const parts = partsFor(session).filter(part => owner === undefined || part.project_id === owner);
    const start = ms(session.start), end = ms(session.end);
    return {session, start, end, index: session.order ?? start, parts: parts.length ? parts : session.parts.slice(0, 1),
      actual: actualTime(session, parts, scoped), rounded: rounded(parts)};
  });
  const byId = new Map(slots.map(slot => [slot.session.id, slot]));
  const selectedIds = retainedSelection(selection.selected, byId, () => [...slots].sort((a, b) => a.index - b.index));
  // Also after a decision, which takes the selected session out of the group.
  if (!selectedIds.size && slots.length) selectedIds.add(slots[0].session.id);
  const {node: layout, observer} = sessionSelection(byId, slots, selection, selectedIds, owner,
    {review: true, focusPrefix: `review-${key ?? ''}-`});
  const node = el('div', {class: 'session-browser session-review-browser'}, layout);
  queueMicrotask(() => {
    if (!node.isConnected) return observer.disconnect();
    reviewObservers.add(observer);
    const group = node.closest('details');
    group?.addEventListener('toggle', function release() {
      if (group.open) return;
      observer.disconnect();
      reviewObservers.delete(observer);
      group.removeEventListener('toggle', release);
    });
  });
  return node;
}

/** All sessions of the report by day, the latest day first. */
export function sessionDays() {
  const previous = browser.view;
  if (browser.query !== location.search) Object.assign(browser, {
    query: location.search, shownDays: DAYS, selections: new Map(),
  });
  const sameQuery = previous?.query === browser.query;
  const scrollPositions = sameQuery && new Map([...previous.cards].map(([date, {scroll, evidence}]) => [date, [scroll.scrollTop, evidence.scrollTop]]));
  const restoreScroll = ({cards}, skip) => {
    if (!scrollPositions) return;
    queueMicrotask(() => {
      for (const [date, [listTop, evidenceTop]] of scrollPositions) {
        if (date === skip || !cards.has(date)) continue;
        const {scroll, evidence} = cards.get(date);
        scroll.scrollTop = listTop;
        evidence.scrollTop = evidenceTop;
      }
    });
  };
  if (sameQuery && previous.node.isConnected && !browser.jumpTo && previous.report === state.report &&
      previous.days === browser.shownDays && previous.short === browser.showShort) {
    restoreScroll(previous);
    return previous.node;
  }
  previous?.observer.disconnect();
  const zone = timezone();
  const params = query();
  const owner = project(params.get('project'));
  const outside = ['none', 'excluded'].includes(params.get('project'));
  const {sessions, summary: {period}} = state.report;
  const scoped = filtersParts(params);
  const shownParts = reportParts(params);
  const slots = sessions.map((session, index) => {
    const start = ms(session.start);
    const date = localDate(start, zone);
    const relevant = outside || (session.status !== 'unclaimed' && !isRuledOut(session));
    const parts = shownParts(session);
    const short = relevant && isShort(session);
    const pending = session.needs_review && (parts.some(part => part.needs_review) || session.ambiguous.some(ids => !owner || ids.includes(owner.id)));
    return {session, index, pending, start, end: ms(session.end), date: period.start && date < period.start ? period.start : date,
      relevant, short, parts: parts.length ? parts : session.parts.slice(0, 1), actual: actualTime(session, parts, scoped),
      rounded: rounded(parts), listed: relevant && (browser.showShort || !short)};
  });
  const slotById = new Map(slots.map(slot => [slot.session.id, slot]));
  const groups = new Map();
  let shortCount = 0;
  for (const slot of slots) {
    if (slot.short) shortCount++;
    if (!slot.listed) continue;
    if (!groups.has(slot.date)) groups.set(slot.date, []);
    groups.get(slot.date).push(slot);
  }
  const dates = [...groups.keys()].reverse();
  const bounds = new Map();
  function dayBounds(date) {
    if (!bounds.has(date)) bounds.set(date, [dayStart(ms(date), zone), dayStart(ms(addDays(date, 1)), zone)]);
    return bounds.get(date);
  }
  const retained = new Map();
  for (const [date, selection] of browser.selections) {
    if (!selection.selected.length) continue;
    const [start, end] = dayBounds(date);
    const ids = retainedSelection(selection.selected, slotById, () => slots);
    for (const id of ids) {
      const slot = slotById.get(id);
      if (slot.date !== date && !(slot.start < end && slot.end > start && slot.end > slot.start)) ids.delete(id);
    }
    if (ids.size) retained.set(date, ids);
  }
  const jump = slotById.get(browser.jumpTo);
  browser.jumpTo = null;
  if (jump) {
    browser.selections.set(jump.date, {selected: [], anchor: jump.session.id});
    retained.set(jump.date, new Set([jump.session.id]));
  }
  const shownDates = [...new Set([...dates.slice(0, browser.shownDays), ...retained.keys()])].sort().reverse();
  const observer = observeEvidence();
  const cards = new Map();
  const title = el('header', {class: 'session-browser-header'},
    heading('Sessions', null,
      shortCount > 0 && action(browser.showShort ? 'Hide sessions that round to zero' : `Show ${countSessions(shortCount)} that round to zero`, () => {
        browser.showShort = !browser.showShort;
        update();
      }, {class: 'quiet session-more', 'data-focus': 'short'})));
  const addButton = date => action('New', anchor => addSession(anchor, date, pickTask),
    {class: 'accent', title: 'Add a session', 'aria-haspopup': 'dialog', 'data-focus': `add-${date}`});
  const node = el('section', {class: 'session-days'}, title);
  for (const date of shownDates) {
    const items = groups.get(date) ?? [];
    const previousSelection = browser.selections.get(date);
    const selection = previousSelection ?? {selected: [], anchor: null};
    const selectedIds = retained.get(date) ?? new Set();
    if (!selectedIds.size && items.length && (!previousSelection || selection.selected.length)) {
      selectedIds.add((items.find(slot => slot.pending) ?? items[0]).session.id);
      // Stay there after a decision, rather than moving on to the next one.
      browser.selections.set(date, selection);
    }
    const [start, end] = dayBounds(date);
    const segments = [];
    let total = 0;
    for (let i = firstAtEnd(slots, start); i < slots.length && slots[i].start < end; i++) {
      const slot = slots[i];
      if (slot.end <= start || !hasDuration(slot.session)) continue;
      segments.push(slot);
      if (slot.relevant) total += slot.rounded * (Math.min(slot.end, end) - Math.max(slot.start, start)) / (slot.end - slot.start);
    }
    const view = sessionSelection(slotById, items, selection, selectedIds, owner?.id, {
      focusPrefix: `${date}-`, timeline: {slots: segments, start, end, zone}, observer, add: addButton(date),
      onSelect: () => browser.selections.set(date, selection),
    });
    cards.set(date, view);
    node.append(el('section', {class: 'card session-browser session-browser-day', 'data-date': date},
      el('header', {class: 'session-day-header'}, heading(dayLabel(date), hours(total))),
      view.node));
  }
  if (!shownDates.length) node.append(el('div', {class: 'card row session-empty'}, el('span', {class: 'hint spacer'}, 'No sessions to show.'), addButton(localDate(Date.now(), zone))));
  if (dates.length > browser.shownDays) node.append(action(`Show ${dates.length - browser.shownDays} more days`, () => {
    browser.shownDays += DAYS;
    update();
  }, {class: 'accent session-more', 'data-focus': 'more-days'}));

  browser.view = {query: browser.query, report: state.report, days: browser.shownDays, short: browser.showShort, observer, cards, node};
  restoreScroll(browser.view, jump?.date);
  if (jump) queueMicrotask(() => {
    const target = cards.get(jump.date)?.rows.get(jump.session.id)?.button;
    target?.focus({preventScroll: true});
    target?.closest('.session-browser-day').scrollIntoView({block: 'start'});
    target?.scrollIntoView({block: 'nearest'});
  });
  return node;
}
