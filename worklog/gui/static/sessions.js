import {api} from './api.js';
import {shade} from './colors.js';
import {withCommits} from './commits.js';
import {el, external, svg} from './dom.js';
import {describeLoss, saveExclusions} from './exclude.js';
import {fieldName, hidden, newColor, patternName, rank} from './fields.js';
import {editLabel} from './labels.js';
import {dot, openPicker} from './picker.js';
import {newTaskId, saveTasks, taskChange} from './patterns.js';
import {regexText} from './rule-picker.js';
import {askRules} from './rules.js';
import {resetScroll, resumeScroll} from './scroll.js';
import {addSession, adjustTime, canMerge, mergeSessions, splitSession} from './session-edit.js';
import {edit, isProject, isUncounted, isWithin, link, nodeOf, pathName, pathOf, project, projectOf, projects, query, sortTasks, state, task, taskName, timezone, tint, update} from './state.js';
import {byName, countSessions, plural} from './text.js';
import {addDays, dayStart, formatDate, hours, localDate, sessionTimes, timeLabel} from './time.js';
import {heading, showDialog} from './ui.js';

const HOUR = 3_600_000;
const DAYS = 31;
const details = new WeakMap();
let showEverything = false;

const ms = value => Date.parse(value);
const names = ids => ids.map(id => id === 'excluded' ? 'Not work' : project(id)?.name ?? id).join(' or ');
const currentProjects = () => projects().filter(row => !row.archived).sort(byName);
const isShort = session => !session.rounded_seconds && session.status !== 'excluded';

/** Whether rules exclude all of a session, rather than a choice by hand. */
const isRuledOut = session => session.parts.every(part => part.project_id === 'excluded');

/** Match the selected project and task once before processing a list. */
function reportParts(params = query()) {
  // All of a session counts, unless only some of it is excluded.
  if (isUncounted()) return session => ['excluded', 'unclaimed'].includes(session.status) ? session.parts : session.parts.filter(part => part.project_id === 'excluded');
  const owner = project(params.get('project'))?.id ?? null;
  const label = task(params.get('task'));
  return session => session.parts.filter(part =>
    (!params.has('project') || owner === part.project_id) && (!params.has('task') || (label ? isWithin(nodeOf(part), label) : pathOf(nodeOf(part)).length < 2)) &&
    (!params.has('subtask') || nodeOf(part) === (label ?? projectOf(nodeOf(part)))));
}

const filtersParts = params => ['project', 'task', 'subtask'].some(key => params.has(key));

const change = (message, ...steps) => edit(message, ...steps).catch(() => {});

/**
 * Choose the task of whole sessions, or only of their parts in the project `owner` or which are `undecided`.
 *
 * This goes down from the projects, starting at the task `from` if there is one. No task stays where it is, which at the top means that it was not work.
 * A session is excluded if that leaves nothing in it.
 */
function pickTask(anchor, {sessions, owner, undecided = false, from, onpick}) {
  const parts = sessions.flatMap(item => item.parts).filter(part => undecided ? part.needs_review : owner === undefined || part.project_id === owner);
  const owners = new Set(parts.map(part => part.project_id));
  const scope = undecided ? {undecided} : owner === undefined ? {} : {project_id: owner ?? 'none'};
  const ids = sessions.map(item => item.id);
  const rows = sortTasks(state.report.tasks.filter(row => projectOf(row) && pathOf(row).every(({archived}) => !archived)));
  const below = parent => rows.filter(row => pathOf(row).at(-2) === parent);
  const assign = row => onpick ? onpick(row.id, pathName(row)) : change(`Assigned to ${pathName(row)}`, ['session', {op: 'label', ids, ...scope, task_id: row.id}]);
  /** Label with a task, which is saved as well if it is new or gets more patterns. */
  const label = row => askRules(anchor, {title: `Also detect ${row.name} by…`,
    action: count => count ? `Assign and add ${plural(count, 'rule', 'rules')}` : 'Assign only',
    patterns: row.patterns, parent: row.parent, over: row.over, ids, owner: scope.project_id, onsubmit: added => change(`Assigned to ${row.name}`, ({tasks}) => {
      const latest = tasks.find(({id}) => id === row.id) ?? row;
      return ['session', {op: 'label', ids, ...scope,
        ...(added || !row.config ? {task: taskChange({...latest, patterns: added ? added(latest.patterns) : latest.patterns})} : {task_id: row.id})}];
    })});
  const entry = (row, name = row.name, heading) => ({
    label: name, color: tint(row), heading, checked: parts.length > 0 && parts.every(part => isWithin(nodeOf(part), row)),
    ...(below(row).length ? {open: () => level(row)} : {pick: () => !isProject(row) && !onpick ? label(row) : assign(row)}),
  });
  const create = parent => name => ({label: `Create “${name}”${parent ? ` in ${parent.name}` : '…'}`, pick: () => {
    const row = {name, color: newColor(parent), over: [], parent: parent?.id};
    if (!parent) editLabel(row);
    else if (onpick) edit(`Created ${name}`, saveTasks({...row, id: newTaskId(name)})).then(([result]) => onpick(result.saved[0].id, name)).catch(() => {});
    else label({...row, id: newTaskId(name)});
  }});
  /** Show one level, but search in all of them. */
  const find = items => text => text ? rows.map(row => entry(row, pathName(row))).filter(item => item.label.toLowerCase().includes(text.toLowerCase())) : items;
  const level = row => ({title: pathName(row), create: create(row), items: find([
    {label: 'No task', below: `Stays on ${row.name}`, unlikely: true, checked: parts.length > 0 && parts.every(part => part.labelled && nodeOf(part) === row), pick: () => assign(row)},
    ...below(row).map(child => entry(child))])});
  const known = [...owners].filter(id => project(id));
  const name = [...new Set(parts.map(partName))].join(' or ');
  const outside = owners.size > 0 && [...owners].every(id => !id);
  const excluded = sessions.some(item => item.status === 'excluded');
  const whole = parts.length > 0 && sessions.flatMap(item => item.parts).every(part => part.project_id === 'excluded' || parts.includes(part));
  const none = !onpick && !excluded && parts.length > 0 && {label: 'No task', unlikely: true,
    below: outside || whole ? 'This was not work' : known.length === owners.size ? `This was not work on ${name}` : 'This was not work on any of these tasks',
    pick: () => outside || whole ? notWork(anchor, ids, whole) : change(known.length === owners.size ? `Not counted as ${name}` : 'Not counted for these tasks',
      ['session', {op: 'ignore', ids, ...scope}])};
  const candidates = sessions.length === 1 ? parts.flatMap(part => part.candidates).map(task).filter(Boolean) : [];
  openPicker(anchor, {
    path: from && below(from).length ? pathOf(from).map(level) : [],
    label: 'Task', placeholder: 'Find or create a task…', create: create(known.length === 1 ? project(known[0]) : null),
    items: find([none,
      none && !whole && !undecided && {label: 'No task at all', unlikely: true, below: 'Nothing in this session was work', pick: () => notWork(anchor, ids)},
      excluded && {label: 'Count again', unlikely: true, below: 'This was work after all', pick: () => change('Counted the session again', ['session', {op: 'exclude', ids, excluded: false}])},
      ...candidates.map(row => ({...entry(row, pathName(row), 'Detected'), checked: false})),
      ...below(undefined).map(row => entry(row, row.name, candidates.length ? 'All tasks' : undefined)),
      !onpick && sessions.length === 1 && (excluded || parts.some(part => part.labelled)) && {label: 'Back to automatic', heading: 'Change', unlikely: true, pick: () => reset(sessions[0])},
    ].filter(Boolean)),
  });
}

/** Settle sessions as not work, or only what is outside all tasks in them, and ask what to never count from now on. */
const notWork = (anchor, ids, whole = true) => askRules(anchor, {
  title: 'Never count by…', describe: describeLoss, patterns: state.report.exclude, ids, owner: whole ? undefined : 'none',
  action: count => count ? 'Never count' : ids.length > 1 ? 'Only these sessions' : 'Only this session',
  // The rules might not match everything in these sessions.
  onsubmit: added => settle(ids, whole, added),
});

const settle = (ids, whole, added) => change(added ? 'Added to what is never counted' : 'Not counted as work',
  ['session', {ids, ...(whole ? {op: 'exclude', excluded: true} : {op: 'ignore', project_id: 'none'})}], ...(added ? [saveExclusions(added)] : []));

const reset = session => change('Back to automatic', ['session', {op: 'reset', ids: [session.id]}]);

function preferProject(winner, ids) {
  return edit(`${project(winner).name} takes precedence`, ['prefer', {project_id: winner, over: ids.filter(id => id !== winner)}]).catch(() => {});
}

function pickOwner(anchor, session, ids) {
  const owners = ids.map(project).filter(Boolean);
  openPicker(anchor, {
    label: 'Task', placeholder: 'Which task is this?',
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

const shareColor = id => id === 'excluded' ? 'var(--stripe)' : shade(project(id)?.color);

function fill(session) {
  if (session.status === 'unclaimed') return 'var(--unclaimed)';
  const total = session.parts.reduce((sum, part) => sum + part.actual_seconds, 0);
  if (!total) return 'var(--several)';
  let position = 0;
  const stops = session.parts.map(part => {
    const from = position;
    position += 100 * part.actual_seconds / total;
    return `${shareColor(part.project_id)} ${from}% ${position}%`;
  });
  return `linear-gradient(90deg, ${stops})`;
}

/** Stack the projects worked on at the same time, from one time to another. */
function lanes(session, from, to) {
  const offset = (from - ms(session.start)) / 1000;
  return svg('svg', {class: 'session-lanes', viewBox: `${offset} 0 ${(to - from) / 1000} 1`, preserveAspectRatio: 'none', 'aria-hidden': 'true'},
    ...session.lanes.flatMap(({start, end, projects}) => projects.map((id, index) =>
      svg('rect', {x: start, width: end - start, y: index / projects.length, height: 1 / projects.length, fill: shareColor(id)}))));
}

const describe = session => [
  sessionTimes(session, timezone()), hours(session.actual_seconds), taskName(task(session.task_id)),
  session.status === 'unclaimed' ? 'No task' : session.parts.map(partName).filter((name, index, all) => all.indexOf(name) === index).join(', '),
].filter(Boolean).join(' · ');

/** Choose a task, or say that it was not work on the detected one until that is settled. */
function taskButtons(session, part, focusPrefix) {
  const chosen = task(part.task_id);
  const names = candidateNames(part);
  const label = taskName(chosen) ?? (names ? `${names}?` : part.labelled ? 'No task' : '+ Task');
  const style = `label ${names || part.needs_review ? 'warning' : chosen || part.labelled ? '' : 'empty-label'}`;
  const disabled = session.start === session.end;
  const key = `${session.start}-${part.project_id}-${part.task_id}`;
  const settled = !part.needs_review && !names && (chosen || part.labelled);
  return [!settled && action('Exclude', () => exclude(session, part), {class: `${style} exclude`, disabled, title: excludes(session, part), 'data-focus': `${focusPrefix}exclude-${key}`}),
    el('button', {type: 'button', 'data-focus': `${focusPrefix}task-${key}`,
      'aria-label': session.parts.length > 1 ? `${label}, ${partName(part)}` : null, 'aria-haspopup': 'listbox',
      title: chosen && part.needs_review ? 'Choose which part of this it was' : null, class: style, disabled,
      onclick: event => pickTask(event.currentTarget, {sessions: [session], owner: part.project_id, from: part.needs_review && !names ? nodeOf(part) : undefined})},
    chosen && dot(tint(chosen)), label)].filter(Boolean);
}

/** Whether nothing else in a session is work. Choices apply to all work on a project. */
const isOnly = (session, part) => session.parts.every(other => ['excluded', part.project_id].includes(other.project_id));

function excludes(session, part) {
  if (isOnly(session, part) || part.project_id == null) return 'This was not work';
  return project(part.project_id) ? `This was not work on ${partName(part)}` : 'This was not work on any of these tasks';
}

/** Remove the work on a project from a session, which is not work if that was all of it. */
function exclude(session, part) {
  if (isOnly(session, part) || part.project_id == null) return settle([session.id], isOnly(session, part));
  return change(project(part.project_id) ? `Not counted as ${partName(part)}` : 'Not counted for these tasks',
    ['session', {op: 'ignore', ids: [session.id], project_id: part.project_id}]);
}

const partName = part => part.project_id === 'excluded' ? 'Not work' : project(part.project_id)?.name ?? (part.project_id ? 'Several tasks' : 'No task');

function projectName(session, part) {
  if (session.status === 'unclaimed') return el('span', {class: 'muted'}, session.hints.map(hint => hint.replace(/^(org|com|dev)\.([^.]+\.)*/, '')).join(', ') || 'No task');
  const row = project(part.project_id);
  return row ? el('span', {class: 'project-name'}, dot(row.color), row.name) : el('span', {class: 'muted'}, partName(part));
}

const ownerButtons = (session, focusPrefix) => session.ambiguous.map(ids => el('button', {type: 'button', class: 'label warning', 'data-focus': `${focusPrefix}owner-${session.start}-${ids}`, 'aria-haspopup': 'listbox',
  onclick: event => pickOwner(event.currentTarget, session, ids)}, `${names(ids)}?`));

function tagLink({title, visited, ...tag}) {
  const number = tag['data.item_number'];
  const node = link(tag, 'report', number ? `${tag.repository?.split('/').at(-1) ?? ''}#${number}` : tag.branch);
  node.className = 'tag';
  node.title = number ? [tag.repository, `#${number}`, title].filter(Boolean).join(' · ') : `Branch ${tag.branch}`;
  return node;
}

const shownFields = ['data.title_matches', 'data.program', 'data.args', 'data.command', 'data.file', 'data.app', 'repository', 'data.item_number', 'data.item_title',
  'data.page_title', 'data.subject', 'data.cwd', 'data.text', 'data.category'];
// Different for each entry, so there is no use in a summary.
const prose = ['data.args', 'data.text', 'data.subject', 'data.item_title', 'data.page_title', 'data.url'];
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
    label: 'Task', placeholder: `Task of ${refs.length === 1 ? 'this entry' : `these ${refs.length} entries`}…`,
    items: [
      ...currentProjects().map(row => ({label: row.name, color: row.color, checked: projects.includes(row.id),
        pick: () => change(`Moved to ${row.name}`, ['entries', {refs, project_id: row.id}])})),
      {label: 'No task', heading: 'Change', pick: () => change('Removed the task', ['entries', {refs, project_id: null}])},
      ...(overridden ? [{label: 'Back to automatic', heading: 'Change', pick: () => change('Back to automatic', ['entries', {refs}])}] : []),
    ],
  });
}

const action = (label, run, attrs) => el('button', {type: 'button', onclick: event => run(event.currentTarget), ...attrs}, label);
const time = value => el('time', {datetime: value}, timeLabel(value, timezone()));
const hasDuration = session => session.start !== session.end;

/** What to show instead of the tasks of a session which is not work. */
function excludedButton(session, focusPrefix) {
  if (isRuledOut(session)) return link({}, 'settings', 'Not work by your rules');
  return session.status === 'excluded' && action('No task', anchor => pickTask(anchor, {sessions: [session]}),
    {class: 'label', 'aria-haspopup': 'listbox', 'data-focus': `${focusPrefix}excluded-${session.start}`});
}

// Kept when an edit renders the page again.
const expandedParts = new Set();

/** Show the evidence of a session, starting with what is `known` from an earlier report. */
function sessionPanel({session, parts}, owner, showDate, focusPrefix, known) {
  const zone = timezone();
  const inProject = session.parts.some(part => part.project_id != null && part.project_id !== 'excluded');
  const panel = el('article', {class: 'session-evidence', 'aria-label': `Evidence for ${timeLabel(session.start, zone, true)}`});
  const tasks = el('div', {class: 'actions'});
  const partList = el('div', {class: 'session-parts'});
  const excluded = excludedButton(session, focusPrefix);
  const partTask = part => !excluded && part.project_id !== 'excluded' && taskButtons(session, part, focusPrefix);
  function showParts() {
    const expanded = expandedParts.has(session.id), others = session.parts.length - 1;
    const toggle = others > 0 && action(expanded ? 'Show less' : `+${others} more`, () => {
      if (!expandedParts.delete(session.id)) expandedParts.add(session.id);
      showParts();
      tasks.lastChild.focus();
    }, {class: 'quiet', 'aria-expanded': String(expanded), title: expanded ? null : 'Show all tasks of this session', 'data-focus': `${focusPrefix}parts-${session.start}`});
    tasks.replaceChildren(...[excluded, !(expanded && toggle) && partTask(mainPart(parts)), toggle].flat().filter(Boolean));
    partList.replaceChildren(...(expanded && toggle ? session.parts.map(part => el('div', {class: 'session-part'}, projectName(session, part),
      el('small', {title: `${hours(part.rounded_seconds)} rounded`}, hours(part.actual_seconds)), el('div', {class: 'actions'}, partTask(part)))) : []));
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
  let shown = known;
  function showEntries({entries, task_rules: rules}) {
    const own = owner ? entries.filter(entry => entry.projects.includes(owner)) : [];
    const scoped = own.length > 0 && own.length !== entries.length;
    const view = el('div');
    let highlighted = nodeIds(mainPart(parts));
    const scope = scoped && el('div', {class: 'segmented', role: 'group', 'aria-label': 'Activity scope'},
      [project(owner)?.name, 'All tasks'].map((label, index) => action(label, () => { showEverything = !!index; render(); })));
    function render() {
      const shown = !scoped || showEverything ? entries : own;
      if (scope) [...scope.children].forEach((button, index) => button.setAttribute('aria-pressed', String(showEverything === !!index)));
      view.style.setProperty('--match', highlighted.length === 1 ? tint(task(highlighted[0])) : 'var(--warn)');
      view.replaceChildren(...[inProject && transcript(session, shown, highlighted)].filter(Boolean),
        el('div', {class: 'row session-activity-heading'}, el('h3', null, 'Activity'), scope),
        activityList(session, inProject ? shown.filter(entry => !messageText(entry)) : shown, highlighted), timeline(session, shown, inProject, highlighted),
        sessionDetails(session, shown, () => taskReasons(scoped && !showEverything ? parts : session.parts, rules, highlighted, ids => {
          highlighted = ids;
          render();
          view.querySelector('.session-reason [aria-pressed=true]')?.focus({preventScroll: true});
        })));
    }
    evidence.replaceChildren(view);
    render();
  }
  const load = () => {
    if (!shown) evidence.replaceChildren(el('p', {class: 'hint'}, 'Loading evidence…'));
    detail(session).then(result => {
      if (shown && JSON.stringify(result) === JSON.stringify(shown)) return;
      shown = result;
      showEntries(result);
      const list = panel.closest('[data-scroll]');
      if (list) resumeScroll(list);
    }, error => evidence.replaceChildren(el('p', {class: 'hint'}, error.message), action('Retry', load, {class: 'quiet'})));
  };
  if (shown) showEntries(shown);
  queueMicrotask(load);
  return {panel, load, known: () => shown};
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
      get(entry, 'data.cwd') && el('small', null, [get(entry, 'data.cwd'), get(entry, 'branch')].filter(Boolean).join(' · ')),
      el('p', null, text.split(/`([^`\r\n]+)`/).map((part, index) => {
        const content = withCommits(part, get(entry, 'project'));
        return index % 2 ? el('code', null, content) : content;
      }))),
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

/** Like appendPages(), but fold long runs of other groups if some of them are highlighted. */
function appendMatches(container, groups, highlighted, render, first, batch) {
  const matching = groups.map(({entries: [entry]}) => matches(entry, highlighted));
  const items = [];
  for (let start = 0, end; start < groups.length; start = end) {
    end = start + 1;
    while (end < groups.length && matching[end] === matching[start]) end++;
    const run = groups.slice(start, end);
    const fold = matching.includes(true) && !matching[start] && run.length > 6;
    items.push(...(fold ? [...run.slice(0, 2), {folded: run.slice(2, -1)}, run.at(-1)] : run));
  }
  return appendPages(container, items, item => item.folded ? action(`Show ${item.folded.length.toLocaleString()} others`, button => {
    const rest = el('div');
    const more = appendPages(rest, item.folded, render, batch);
    if (more) rest.append(more);
    button.replaceWith(rest);
  }, {class: 'quiet session-fold'}) : render(item), first, batch);
}

/** The text to read of an entry, unlike a command without arguments. */
function messageText(entry) {
  const text = get(entry, 'data.text')?.trim();
  return text && (entry.type !== 'agent.command' || /\s/.test(text)) ? text : null;
}

/** Show the first few items, and the others on request. */
function expandable(session, name, items, render, limit, isHighlighted) {
  const key = `${session.id} ${name}`, open = openSections.has(key);
  const rest = el('div');
  const hiddenMatches = items.slice(limit).filter(isHighlighted).length;
  const fill = () => {
    const next = appendPages(rest, items.slice(limit), render, 50);
    if (next) rest.after(next);
  };
  const more = items.length > limit && el('details', {class: 'session-rest', open, ontoggle: event => {
    if (!event.currentTarget.open) return openSections.delete(key);
    openSections.add(key);
    if (!rest.hasChildNodes()) fill();
  }}, el('summary', {class: 'accent'}, el('span', {class: 'session-show-more'}, `Show ${(items.length - limit).toLocaleString()} more…`, hiddenMatches > 0 && el('small', null, ` ${hiddenMatches} highlighted`)),
    el('span', {class: 'session-show-fewer'}, 'Show fewer')), rest);
  if (more && open) fill();
  return [items.slice(0, limit).map(render), more];
}

function transcript(session, entries, highlighted) {
  const items = entries.map(entry => ({entry, text: messageText(entry)})).filter(({text}) => text);
  if (!items.length) return null;
  const row = ({entry, text}) => action([time(entry.start), el('span', null, text)], () => readMessage(entry, text),
    {class: `session-preview ${matchClass(entry, highlighted)}`, 'aria-haspopup': 'dialog', title: `Read ${entrySource(entry)} · ${timeLabel(entry.start, timezone(), true)}`});
  const sources = [...new Set(items.map(({entry}) => entrySource(entry)))].join(', ');
  return el('section', {class: 'session-transcript'}, el('h3', null, 'Messages', el('small', {class: 'count'}, `${sources} · ${items.length.toLocaleString()}`)),
    expandable(session, 'messages', items, row, 5, ({entry}) => matches(entry, highlighted)));
}

/** The tasks which a part can be on, or else its project. */
const nodeIds = part => part.task_id ? [part.task_id] : part.candidates.length ? part.candidates : project(part.project_id) ? [part.project_id] : [];

/** Whether an entry is on one of some tasks, or on a project but none of its tasks. */
const matches = ({tasks, projects}, ids) => (tasks.length ? tasks : projects).some(id => ids.includes(id));
const matchClass = (entry, ids) => matches(entry, ids) ? 'session-match' : '';

function groupEntries(entries) {
  const groups = [];
  for (const entry of entries) {
    const fields = new Map();
    for (const [field, value] of entry.attributes) {
      if (!fields.has(field)) fields.set(field, []);
      fields.get(field).push(value);
    }
    const values = field => fields.get(field) ?? [];
    const text = entry.title ?? (shownFields.flatMap(field => values(field).map(value => field === 'data.item_number' ? `#${value}` : shorten(value))).join(' · ')
      || values('data.page')[0] || values('project').join());
    const [url] = values('data.url');
    const [source = entry.type] = values('source');
    const place = [values('branch')[0], values('data.worktree')[0]].filter(Boolean).join(' · ');
    const key = [entry.type, source, place, text, url, entry.projects, entry.tasks, entry.overridden].join('\0');
    const last = groups.at(-1);
    if (last?.key === key) last.entries.push(entry);
    else groups.push({key, text, place, url, entries: [entry]});
  }
  return groups;
}

const operations = {
  'git.branch': 'Created', 'git.checkout': 'Checked out', 'git.clone': 'Cloned', 'git.pull': 'Pulled', 'git.push': 'Pushed',
  'git.rebase': 'Rebased', 'git.rebase.abort': 'Aborted rebasing', 'git.rebase.finish': 'Finished rebasing',
  'git.rebase.start': 'Started rebasing', 'git.reset': 'Reset', 'git.update': 'Updated',
};

/** Say what an entry is about in one line, with enough context to stand on its own. */
function headline(entry) {
  const first = fields => fields.map(field => get(entry, field)).find(Boolean);
  const title = entry.title || first(['data.subject', 'data.item_title', 'data.page_title', 'data.title_matches', 'data.command']);
  if (title) return title;
  if (operations[entry.type]) return `${operations[entry.type]} ${first(['branch', 'data.worktree', 'repository', 'project']) ?? ''}`;
  const program = get(entry, 'data.program'), directory = get(entry, 'data.directory');
  if (program) return directory ? `${program} in ${directory}` : [program, get(entry, 'data.args')].filter(Boolean).join(' ');
  return first(['data.file', 'data.cwd', 'data.app', 'data.page', 'branch', 'repository', 'project']) ?? entry.type;
}

const richness = entry => new Set(entry.attributes.map(([field]) => field).filter(field => !hidden.includes(field))).size + !!entry.title;

const strengths = ['strong', 'weak', 'circumstantial', 'noise'];

/** Combine what looks the same. The strongest comes first, then what is highlighted, then other matches, then what has the most metadata. */
function rankEntries(entries, highlighted) {
  const groups = new Map();
  for (const entry of entries) {
    const text = headline(entry), branch = get(entry, 'branch');
    const forge = !/^(git|agent|window|web|shell|editor)\./.test(entry.type) && entry.type.replace(/[._]/g, ' ');
    const repository = get(entry, 'repository') ?? get(entry, 'project');
    const url = get(entry, 'data.url');
    // Pages with the same title are usually parts of the same thing, so link to the first. Copies of a commit can be on several branches, or on none during a rebase.
    const key = JSON.stringify([entry.strength, entrySource(entry), forge, text, repository, entry.projects, entry.tasks, !get(entry, 'data.subject') && branch]);
    if (!groups.has(key)) groups.set(key, {text, forge, repository, url, entries: [], branches: new Set(), richness: 0});
    const group = groups.get(key);
    group.entries.push(entry);
    if (branch) group.branches.add(branch);
    group.richness = Math.max(group.richness, richness(entry));
  }
  const matched = ({entries: [entry]}) => matches(entry, highlighted) ? 2 : entry.projects.length + entry.tasks.length > 0 ? 1 : 0;
  // The sort is stable, so the earliest comes first otherwise.
  const order = ({entries: [entry]}) => strengths.indexOf(entry.strength);
  return [...groups.values()].sort((a, b) => order(a) - order(b) || matched(b) - matched(a) || b.richness - a.richness || b.entries.length - a.entries.length);
}

/** List when something happened, by the minute. */
function times(entries) {
  const counts = new Map();
  for (const {start} of entries) {
    const label = timeLabel(start, timezone());
    if (!counts.has(label)) counts.set(label, {start, count: 0});
    counts.get(label).count++;
  }
  const items = [...counts.values()].map(({start, count}) => el('span', null, time(start), count > 1 && ` ×${count}`));
  // One more would take as much space as the button.
  const limit = items.length > 7 ? 6 : items.length;
  return el('small', {class: 'session-times'}, items.slice(0, limit), limit < items.length && action(`+${items.length - limit} more`,
    button => button.replaceWith(...items.slice(limit)), {class: 'quiet'}));
}

function activityList(session, entries, highlighted) {
  if (!entries.length) return el('p', {class: 'hint session-activity-list'}, 'No other activity in this interval');
  const row = ({entries: [entry], entries: all, text, forge, repository, url, branches}) => {
    const context = [entrySource(entry), forge, repository, ...branches].filter(value => value && !text.endsWith(` ${value}`));
    return el('div', {class: `session-activity ${matchClass(entry, highlighted)}`},
      el('b', null, external(url, shorten(text))), el('small', null, context.join(' · ')), times(all));
  };
  return el('div', {class: 'session-activity-list'},
    expandable(session, 'activity', rankEntries(entries, highlighted), row, 10, ({entries: [entry]}) => matches(entry, highlighted)));
}

/** Explain why a session has its tasks: the rules which matched, or a choice by hand. */
function taskReasons(parts, rules, highlighted, highlight) {
  const chosen = new Map();
  for (const part of parts) for (const id of nodeIds(part)) chosen.set(id, (chosen.get(id) ?? true) && part.labelled);
  if (!chosen.size) return null;
  return el('section', {class: 'session-reasons'}, el('h3', null, chosen.size === 1 ? 'Why this task' : 'Why these tasks'),
    [...chosen].map(([id, byHand]) => {
      const row = task(id), found = byHand ? [] : rules.filter(rule => rule.task_id === id);
      const shown = highlighted.length === 1 && highlighted[0] === id;
      return el('div', {class: 'session-reason'}, chosen.size > 1 && found.length > 0 && action('Highlight', () => highlight([id]),
        {class: 'quiet session-reason-highlight', 'aria-pressed': String(shown), 'aria-label': `Highlight ${row?.name ?? id}`}),
        action([dot(tint(row)), taskName(row) ?? id], () => editLabel(row),
          {class: 'quiet', title: 'Edit the task and its rules', 'aria-haspopup': 'dialog', disabled: !row}),
        found.length ? el('ul', null, found.map(({key, regex, values, distinct, count, start}) => el('li', null,
          key === 'conversation' ? el('div', null, 'Same conversation as other work on it') : el('div', null, el('small', null, patternName(key)), ' ', regexText(regex)),
          el('small', null, values.length > 0 && ['matched ', values.map(([field, value], index) => [index > 0 && ', ',
            el('q', {title: fieldName(field)}, shorten(value))]), distinct > values.length && ` and ${distinct - values.length} more`, ' · '],
          plural(count, 'entry', 'entries'), count > 1 ? ', first at ' : ' at ', time(start)))))
          : el('small', null, byHand ? 'Chosen by hand' : 'No rule matched in this session'));
    }));
}

// Kept when an edit or another highlight renders the evidence again.
const openSections = new Set();

/** A closed section, which only runs fill() once it is opened. */
function section(session, name, summary, fill) {
  const key = `${session.id} ${name}`;
  const open = openSections.has(key);
  const body = el('div', null, open && fill());
  return el('details', {class: 'session-section', open, ontoggle: event => {
    if (!event.currentTarget.open) return openSections.delete(key);
    openSections.add(key);
    if (!body.hasChildNodes()) body.append(...[fill()].flat().filter(Boolean));
  }}, el('summary', null, summary), body);
}

function timeline(session, entries, inProject, highlighted) {
  return section(session, 'timeline', `Timeline · ${plural(entries.length, 'entry', 'entries')}`, () => {
    const list = el('div');
    const more = appendMatches(list, groupEntries(entries), highlighted, group => {
      const [entry] = group.entries;
      const owner = entry.projects.length === 1 ? project(entry.projects[0]) : null;
      const title = entry.attributes.map(([field, value]) => `${fieldName(field)}: ${!inProject && field === 'data.text' ? shorten(value) : value}`).join('\n');
      return el('div', {class: `session-recorded-entry ${matchClass(entry, highlighted)}`},
        el('div', null, el('small', null, time(entry.start), ` · ${entry.type}`, group.place && ` · ${group.place}`, group.entries.length > 1 && ` ×${group.entries.length}`),
          el('div', {title}, group.url ? external(group.url, group.text) : withCommits(group.text, get(entry, 'project')))),
        action([owner && dot(owner.color), owner?.name ?? (entry.projects.length ? names(entry.projects) : '+ Task')],
          anchor => pickEntryProject(anchor, group.entries), {class: 'label', 'aria-label': 'Change the task of this activity', 'aria-haspopup': 'listbox'}));
    }, 100, 100);
    return [list, more];
  });
}

const sessionDetails = (session, entries, reasons) => section(session, 'details', 'Details', () => [reasons(),
  el('div', {class: 'row session-recorded-tags'}, session.tags.map(tagLink),
    session.edited && action('Back to automatic', () => reset(session), {class: 'quiet'})), attributeList(entries)]);

const dayLabel = date => formatDate(date, {weekday: 'long', day: 'numeric', month: 'long'});
/** What is selected and how many days are shown, for each query to go back to. */
const browser = {showShort: false, pages: new Map()};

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

const candidateNames = part => part.candidates.map(id => taskName(task(id))).filter(Boolean).join(' or ');
const more = (values, shown = 1) => new Set(values).size > shown && el('small', {class: 'session-row-more'}, ` +${new Set(values).size - shown}`);

function rowButton(slot, focusPrefix) {
  const {session, parts, actual} = slot;
  const main = mainPart(parts);
  const suggested = candidateNames(main);
  // Reading about something says less than working on it.
  const order = tag => tag.visited ? 2 : tag['data.item_number'] ? 0 : 1;
  const tags = session.tags.toSorted((a, b) => order(a) - order(b))
    .map(tag => tag['data.item_number'] ? `${tag['data.item_kind'] === 'pull_request' ? '!' : '#'}${tag['data.item_number']}` : tag.branch).filter(Boolean);
  const context = tags.length > 0 && [tags.slice(0, 2).join(' · '), more(tags, 2)];
  const unclaimed = session.parts.every(part => part.labelled) ? 'Not work' : 'Unassigned';
  const decision = slot.pending && (session.ambiguous.length ? session.ambiguous.map(names).join(', ') + '?' : suggested ? `${suggested}?` : main.task_id ? `${taskName(task(main.task_id))} › …` : session.status === 'unclaimed' ? unclaimed : 'No task');
  const assigned = session.status === 'excluded' ? 'Not work' : taskName(task(main.task_id));
  const title = [...parts.map(part => [partName(part), taskName(task(part.task_id)), `${hours(part.actual_seconds)} (${hours(part.rounded_seconds)} rounded)`].filter(Boolean).join(' · ')),
    tags.join(' · ')].filter(Boolean).join('\n');
  return el('button', {type: 'button', class: `session-select ${slot.pending ? 'pending' : ''}`, title, 'data-session': session.id, 'data-focus': `${focusPrefix}session-${session.start}`, 'aria-pressed': 'false'},
    el('span', null, el('span', {class: 'session-clock'}, sessionTimes(session, timezone())),
      el('small', {class: 'session-row-line'}, projectName(session, main), more(parts.map(part => part.project_id)))),
    el('span', {class: 'session-row-context'},
      decision ? el('span', {class: 'session-row-line session-decision'}, decision) : el('span', {class: 'session-row-line'}, assigned || suggested && `${suggested}?` || context || (session.status === 'unclaimed' ? unclaimed : 'No task'),
        assigned && session.status !== 'excluded' && more(parts.map(part => part.task_id).filter(Boolean))),
      context && el('small', {class: 'session-row-line'}, decision || assigned || suggested ? context : session.status === 'unclaimed' ? unclaimed : 'No task'),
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
    if (session.status !== 'excluded') {
      if (session.lanes.length && to > from) button.append(lanes(session, from, to));
      else button.style.background = fill(session);
    }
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

function selectionActions(selected, focusPrefix, add) {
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
    !one && action('No task', anchor => notWork(anchor, sessions.map(({id}) => id)),
      {class: 'quiet', disabled: !batch, title: batch ? null : 'Select sessions with duration that are not already excluded'})] : [add && el('span', {class: 'spacer'}), add])].filter(Boolean);
}

/** Render evidence once it is on screen. */
const observer = (() => {
  const renderers = new WeakMap();
  const observer = new IntersectionObserver(records => {
    for (const {target, isIntersecting} of records) {
      if (!isIntersecting || !target.isConnected) continue;
      observer.unobserve(target);
      renderers.get(target)?.();
      renderers.delete(target);
    }
  });
  return {
    observe(holder, render) {
      renderers.set(holder, render);
      observer.observe(holder);
    },
    unobserve(holder) {
      observer.unobserve(holder);
      renderers.delete(holder);
    },
  };
})();

function sessionSelection(slotById, slots, selection, selectedIds, owner, {focusPrefix, timeline, add, onSelect, known}) {
  const scroll = el('div', {class: 'session-list-scroll', 'data-scroll': `${focusPrefix}list`, tabindex: 0, 'aria-label': 'Session list'});
  const bar = el('div', {class: 'row session-actions'});
  const evidence = el('div', {class: 'session-evidence-scroll', 'data-scroll': `${focusPrefix}evidence`, tabindex: 0, 'aria-label': 'Selected session evidence'});
  const holders = new Map();
  const panels = new Map();
  const list = el('ul');
  scroll.append(list);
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
  const track = dayTimeline(timeline, register, focusPrefix);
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
    bar.replaceChildren(...selectionActions(selected, focusPrefix, add));
    bar.hidden = !bar.hasChildNodes();
  }
  function select(ids, changed = true) {
    const selected = chronological(ids);
    selection.selected = selected.map(({session}) => session);
    for (const id of selectedIds) {
      if (ids.has(id)) continue;
      if (holders.has(id)) observer.unobserve(holders.get(id));
      holders.delete(id);
      panels.delete(id);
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
        const fill = () => {
          panels.set(session.id, sessionPanel(slot, owner, selectedIds.size > 1, focusPrefix, known?.(session.id)));
          holder.replaceChildren(panels.get(session.id).panel);
        };
        if (known?.(session.id)) fill();
        else observer.observe(holder, fill);
      }
      const holder = holders.get(session.id);
      if (holder.hasChildNodes()) holder.querySelector('.session-evidence-date').hidden = ids.size === 1;
      stack.append(holder);
    }
    evidence.replaceChildren(stack);
    if (!ids.size) evidence.append(el('p', {class: 'hint session-empty'}, 'Select a session to see its evidence.'));
    if (changed) resetScroll(evidence);
  }
  function rowRange(from, to) {
    const first = positions.get(from), last = positions.get(to);
    if (first === undefined || last === undefined) return new Set([to]);
    return new Set(ordered.slice(Math.min(first, last), Math.max(first, last) + 1));
  }
  function setSelection(ids) {
    select(ids);
    onSelect();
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
  /** Scroll only the list, and only if needed. */
  function reveal() {
    const row = rows.get(selectedIds.values().next().value)?.row;
    if (!row) return;
    const {top, bottom} = row.getBoundingClientRect(), view = scroll.getBoundingClientRect();
    if (top < view.top || bottom > view.bottom) scroll.scrollTop += (top + bottom - view.top - view.bottom) / 2;
  }
  function open(id) {
    selection.anchor = id;
    setSelection(new Set([id]));
    reveal();
  }
  return {node, reveal, open, known: id => panels.get(id)?.known(),
    refresh: () => panels.forEach(({load}) => load()), close: () => holders.forEach(holder => observer.unobserve(holder))};
}

/** Find the closest session to review above or below what is selected on a day, or else its header. */
function nextReview(date, down) {
  const {slotById, toReview} = browser.view;
  const chosen = browser.selections.get(date)?.selected.map(({id}) => slotById.get(id)?.index).filter(index => index !== undefined) ?? [];
  const edge = chosen.length ? (down ? Math.max : Math.min)(...chosen) : -1;
  // Days are listed latest first, but the sessions of each in order of time.
  const matches = slot => slot.date === date ? (down ? slot.index > edge : slot.index < edge) : down === slot.date < date;
  return down ? toReview.find(matches) : toReview.findLast(matches);
}

function updateArrows(date) {
  for (const {button, down} of browser.view.cards.get(date).arrows) button.disabled = !nextReview(date, down);
}

function goToReview(date, down) {
  const slot = nextReview(date, down);
  if (!slot) return;
  const {cards} = browser.view;
  const [from, to] = [date, slot.date].map(day => cards.get(day).node);
  const {top} = from.getBoundingClientRect();
  cards.get(slot.date).view.open(slot.session.id);
  if (from !== to) {
    // Keep the arrows under the pointer, as long as all of the day fits below them.
    const target = to.getBoundingClientRect();
    window.scrollBy(0, target.top - Math.max(0, Math.min(top, window.innerHeight - target.height)));
  }
  const buttons = cards.get(slot.date).arrows;
  (buttons.find(item => item.down === down && !item.button.disabled) ?? buttons.find(({button}) => !button.disabled))?.button.focus({preventScroll: true});
}

const reviewArrows = date => [false, true].map(down => {
  const label = `${down ? 'Next' : 'Previous'} session to review`;
  return {down, button: action(down ? '↓' : '↑', () => goToReview(date, down), {title: label, 'aria-label': label, 'data-focus': `review-${down ? 'next' : 'previous'}-${date}`})};
});

/** All sessions of the report by day, the latest day first. Days which did not change stay as they are. */
export function sessionDays() {
  const previous = browser.view;
  if (browser.query !== location.search) {
    browser.query = location.search;
    if (!browser.pages.has(browser.query)) browser.pages.set(browser.query, {shownDays: DAYS, selections: new Map()});
    Object.assign(browser, browser.pages.get(browser.query));
  }
  if (previous?.query === browser.query && previous.report === state.report &&
      previous.days === browser.shownDays && previous.short === browser.showShort) return previous.node;
  const zone = timezone();
  const params = query();
  const owner = project(params.get('project'));
  const outside = isUncounted();
  const {sessions, summary: {period}} = state.report;
  const scoped = filtersParts(params);
  const shownParts = reportParts(params);
  const slots = sessions.map((session, index) => {
    const start = ms(session.start);
    const date = localDate(start, zone);
    // What is outside any project is only listed elsewhere until it is decided.
    const relevant = outside || (session.status === 'unclaimed' ? session.needs_review : !isRuledOut(session));
    const parts = shownParts(session);
    const short = relevant && isShort(session);
    const pending = session.needs_review && (parts.some(part => part.needs_review) || session.ambiguous.some(ids => !owner || ids.includes(owner.id)));
    return {session, index, pending, start, end: ms(session.end), date: period.start && date < period.start ? period.start : date,
      relevant, short, parts: parts.length ? parts : session.parts.slice(0, 1), actual: scoped ? session.selected_actual_seconds : session.actual_seconds,
      rounded: session.selected_rounded_seconds, listed: relevant && (browser.showShort || !short)};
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
  const shownDates = [...new Set([...dates.slice(0, browser.shownDays), ...retained.keys()])].sort().reverse();
  const cards = new Map();
  const chosen = [];
  const title = el('header', {class: 'session-browser-header'},
    heading('Sessions', null,
      shortCount > 0 && action(browser.showShort ? 'Hide sessions that round to zero' : `Show ${countSessions(shortCount)} that round to zero`, () => {
        browser.showShort = !browser.showShort;
        update();
      }, {class: 'quiet session-more', 'data-focus': 'short'})));
  const addButton = date => action('New', anchor => addSession(anchor, date, pickTask),
    {class: 'accent', title: 'Add a session', 'aria-haspopup': 'dialog', 'data-focus': `add-${date}`});
  /** Decide everything which needs a task on a day, or only for the project on screen. */
  const reviewActions = (date, items) => {
    const pending = items.filter(slot => slot.pending);
    const sessions = pending.filter(slot => slot.parts.some(part => part.needs_review)).map(({session}) => session);
    return [pending.length > 0 && el('span', {class: 'nav-count', title: `${countSessions(pending.length)} to review`}, pending.length),
      sessions.length > 0 && action('Assign all…', anchor => pickTask(anchor, {sessions, owner: owner?.id, undecided: !owner}),
        {class: 'add', 'data-focus': `assign-${date}`, 'aria-haspopup': 'listbox'})].filter(Boolean);
  };
  const toReview = shownDates.flatMap(date => (groups.get(date) ?? []).filter(slot => slot.pending));
  // Everything else which is shown for a day.
  const context = JSON.stringify([browser.query, state.report.tasks, state.report.policy, period, browser.showShort, toReview.length > 0]);
  const reusable = previous?.context === context ? previous.cards : new Map();
  const node = el('section', {class: 'session-days'}, title);
  for (const date of shownDates) {
    const items = groups.get(date) ?? [];
    const previousSelection = browser.selections.get(date);
    const selection = previousSelection ?? {selected: [], anchor: null};
    const selectedIds = retained.get(date) ?? new Set();
    const preselected = !selectedIds.size && items.length > 0 && (!previousSelection || selection.selected.length > 0);
    if (preselected) {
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
      if (slot.relevant && (outside || slot.session.status !== 'unclaimed')) total += slot.rounded * (Math.min(slot.end, end) - Math.max(slot.start, start)) / (slot.end - slot.start);
    }
    // Positions also count what is on other days.
    const positions = [...items, ...segments].map(({session}, _, [first]) => session.order - first.session.order);
    const key = JSON.stringify([positions, items, segments], (name, value) => ['index', 'order'].includes(name) ? undefined : value);
    const earlier = reusable.get(date);
    if (earlier?.key === key && earlier.selection === selection && !preselected && selectedIds.size === selection.selected.length) {
      cards.set(date, earlier);
      node.append(earlier.node);
      earlier.view.refresh();
      continue;
    }
    const view = sessionSelection(slotById, items, selection, selectedIds, owner?.id, {
      focusPrefix: `${date}-`, timeline: {slots: segments, start, end, zone}, add: addButton(date), known: earlier?.view.known,
      onSelect: () => {
        browser.selections.set(date, selection);
        updateArrows(date);
      },
    });
    if (preselected) chosen.push(view);
    const arrows = toReview.length ? reviewArrows(date) : [];
    const card = el('section', {class: 'card session-browser session-browser-day', 'data-date': date},
      el('header', {class: 'row session-day-header'}, heading(dayLabel(date), hours(total)),
        arrows.length > 0 && el('div', {class: 'segmented session-review-arrows'}, arrows.map(({button}) => button)), reviewActions(date, items)),
      view.node);
    cards.set(date, {key, selection, view, arrows, node: card});
    node.append(card);
  }
  for (const [date, card] of previous?.cards ?? []) if (cards.get(date) !== card) card.view.close();
  if (!shownDates.length) node.append(el('div', {class: 'card row session-empty'}, el('span', {class: 'hint spacer'}, 'No sessions to show.'), addButton(localDate(Date.now(), zone))));
  if (dates.length > browser.shownDays) node.append(action(`Show ${dates.length - browser.shownDays} more days`, () => {
    browser.shownDays += DAYS;
    browser.pages.get(browser.query).shownDays = browser.shownDays;
    update();
  }, {class: 'accent session-more', 'data-focus': 'more-days'}));

  browser.view = {query: browser.query, report: state.report, days: browser.shownDays, short: browser.showShort, context, slotById, toReview, cards, node};
  for (const date of cards.keys()) updateArrows(date);
  queueMicrotask(() => chosen.forEach(view => view.reveal()));
  return node;
}
