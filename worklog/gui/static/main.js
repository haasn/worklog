import {chart} from './chart.js';
import {shade} from './colors.js';
import {el} from './dom.js';
import {exclusionList} from './exclude.js';
import {fieldName, pickAttribute, pickValue} from './fields.js';
import {ambiguityButton, branchPanel, editLabel, firstRun, labelPage, suggestionPanel} from './labels.js';
import {periodBar} from './period.js';
import {closePopover, dot, openPicker, openPopover, popoverOpen} from './picker.js';
import {sessionDays} from './sessions.js';
import {sourceList} from './sources.js';
import {currentToast, defaultGroup, depthOf, dismiss, edit, isWithin, link, load, navigate, onChange, page, project, query, refresh, sortTasks, state, subtasks, task, taskName} from './state.js';
import {byName, countSessions} from './text.js';
import {formatDate, hours} from './time.js';

const pages = {report: 'Overview', projects: 'Projects', tasks: 'Tasks', settings: 'Settings'};
const groupings = {project: 'Project', task: 'Task', subtask: 'Subtask', day: 'Day', month: 'Month', year: 'Year', source: 'Source', machine: 'Machine', repository: 'Repository', branch: 'Branch'};
const kept = ['date', 'after', 'before', 'group_by'];
const reserved = [...kept, 'project', 'task', 'subtask'];
const filters = () => [...query().keys()].filter(key => !kept.includes(key));
const unfiltered = () => Object.fromEntries(filters().map(key => [key, null]));
const byId = id => document.getElementById(id);

function filterBar() {
  const params = query();
  const owner = params.get('project');
  const label = params.get('task');
  const chip = (key, content, text) => el('span', {class: 'chip'}, content,
    el('button', {type: 'button', 'data-focus': 'filter', 'aria-label': `Remove filter ${text}`, onclick: () => navigate({[key]: null})}, '×'));
  const find = {project, task};
  const named = (key, value, none) => {
    const row = find[key](value);
    const text = value === 'none' ? none : (key === 'task' ? taskName(row) : row?.name) ?? value;
    return chip(key, [row && dot(row.color), text], text);
  };
  const choose = (anchor, key, none, ...others) => openPicker(anchor, {label: groupings[key], placeholder: `${groupings[key]}…`, items: [
    ...(key === 'task' ? sortTasks(state.report.tasks) : [...state.report.projects].sort(byName)).map(row => ({label: key === 'task' ? taskName(row) : row.name, color: row.color, checked: row.id === query().get(key), pick: () => navigate({[key]: row.id})})),
    {label: none, pick: () => navigate({[key]: 'none'})}, ...others]});
  return el('div', {class: 'filters'},
    owner && (owner === 'excluded' ? chip('project', 'Excluded', 'Excluded') : named('project', owner, 'Outside your projects')), label && named('task', label, 'No task'),
    params.has('subtask') && chip('subtask', 'No subtask', 'No subtask'),
    [...params].filter(([key]) => !reserved.includes(key)).map(([key, value]) =>
      chip(key, [el('span', {class: 'muted'}, fieldName(key)), ` ${value}`], `${fieldName(key)} ${value}`)),
    el('button', {type: 'button', class: 'add', 'data-focus': 'filter', 'aria-haspopup': 'listbox', onclick: event => {
      const anchor = event.currentTarget;
      const projects = project(owner)?.id ?? '';
      const onpick = (field, value) => navigate({[field]: value});
      pickAttribute(anchor, {
        // A project by its detected name is not what the `project` filter means.
        exclude: ['project', 'branch'], projects, placeholder: 'Filter by…',
        extra: [{label: 'Project', pick: () => choose(anchor, 'project', 'Outside your projects', {label: 'Excluded', pick: () => navigate({project: 'excluded'})})},
          {label: 'Task', pick: () => choose(anchor, 'task', 'No task')},
          {label: 'Branch', pick: () => pickValue(anchor, {field: 'branch', projects, onpick})}],
        onpick,
      });
    }}, '+ Filter'),
    filters().length > 0 && el('button', {type: 'button', class: 'quiet', onclick: () => navigate(unfiltered())}, 'Clear'));
}

function totals() {
  const {totals: sums} = state.report.summary;
  const outside = query().get('project') === 'none';
  const tile = (label, value, detail) => [el('small', null, label), el('strong', null, value), detail && el('small', null, detail)];
  const tileLink = (...args) => {
    const node = link(...args);
    node.className = 'stat';
    return node;
  };
  return el('section', {class: 'stats', 'aria-label': 'Work totals'},
    el('div', {class: 'stat', title: 'Work on several projects or tasks at once counts for each of them. The elapsed time counts it once, before rounding.'}, tile('Total time', hours(sums.rounded_seconds), `${hours(sums.elapsed_seconds)} elapsed`)),
    !outside && sums.unclaimed_seconds > 0 && tileLink({project: 'none', task: null}, 'report', tile('Outside your projects', hours(sums.unclaimed_seconds), 'Not in the total')),
    sums.excluded_seconds > 0 && tileLink({project: 'excluded', task: null}, 'report', tile('Excluded', hours(sums.excluded_seconds), 'Not in the total')));
}

const BREAKDOWN_ROWS = 10;
// The grouping whose rows are all shown, kept when an edit renders the page again.
let allRows = null;

function breakdown() {
  const {summary} = state.report;
  const groups = summary.group_by;
  const choose = position => el('button', {type: 'button', 'data-focus': `group-${position}`, 'aria-haspopup': 'listbox', class: 'report-select',
    'aria-label': `${position ? 'Then by' : 'Group by'}${groups[position] ? `: ${groupings[groups[position]]}` : '…'}`, onclick: event => {
    const set = name => {
      const next = [...groups];
      if (name) next[position] = name;
      else next.splice(position, 1);
      navigate({group_by: next.join() === defaultGroup() ? null : next.join()});
    };
    openPicker(event.currentTarget, {label: 'Group by', placeholder: 'Group by…', items: [
      ...Object.entries(groupings).filter(([key]) => key === groups[position] || !groups.includes(key))
        .map(([key, label]) => ({label, checked: key === groups[position], pick: () => set(key)})),
      ...(position > 0 && groups[position] ? [{label: 'Nothing else', pick: () => set(null)}] : [])]});
  }}, groupings[groups[position]] ?? 'Then by…');
  const cell = (row, key) => {
    const value = row.group[key];
    const record = {project, task, subtask: task}[key]?.(row[`${key}_id`]);
    if (key === 'subtask') {
      if (value != null) return link({task: record?.id ?? value, subtask: null}, 'report', record && dot(record.color), value);
      const divided = 'task_id' in row ? row.task_id && subtasks(row.task_id).length : state.report.tasks.some(item => task(item.parent));
      return divided ? link({subtask: 'none', ...(row.task_id && {task: row.task_id})}, 'report', 'No subtask') : el('span', {class: 'muted'}, '—');
    }
    if (row.project_id === 'several' && key === 'project') return el('span', null, value);
    if (key === 'day') return link({date: value, after: null, before: null}, 'report', formatDate(value, {weekday: 'short', day: 'numeric', month: 'short'}));
    if (key === 'month' || key === 'year') return link({date: value, after: null, before: null}, 'report', key === 'year' ? value : formatDate(value, {month: 'long', year: 'numeric'}));
    if (value == null) return key === 'task' ? link({task: 'none', subtask: null}, 'report', 'No task') : el('span', {class: 'muted'}, key === 'project' ? 'No project' : '—');
    if (value === '(multiple)') return el('span', {class: 'muted'}, 'Several');
    return link({[key]: record?.id ?? value, ...(key === 'task' && {subtask: null})}, 'report', record && dot(record.color), value);
  };
  const calendar = groups.some(key => ['day', 'month', 'year'].includes(key));
  const rows = calendar ? summary.rows : [...summary.rows].sort((a, b) => b.rounded_seconds - a.rounded_seconds);
  const longest = rows.reduce((max, row) => Math.max(max, row.rounded_seconds), 1);
  const colorBy = groups.findLast(key => ['project', 'task', 'subtask'].includes(key));
  const bar = row => {
    if (!row.rounded_seconds) return null;
    const node = el('span', {class: 'bar'});
    node.style.width = `${100 * row.rounded_seconds / longest}%`;
    const color = colorBy === 'subtask' ? task(row.subtask_id ?? row.task_id ?? query().get('task'))?.color : {project, task}[colorBy]?.(row[`${colorBy}_id`])?.color;
    node.style.background = color ? shade(color) : 'var(--primary)';
    return node;
  };
  // Hiding only a few would not save any space.
  const long = rows.length > BREAKDOWN_ROWS + 2;
  const body = el('tbody', null, rows.map(row => el('tr', null, groups.map(key => el('td', null, cell(row, key))),
    el('td', {class: 'bar-cell', 'aria-hidden': 'true'}, bar(row)), el('td', {class: 'number'}, el('strong', null, hours(row.rounded_seconds))),
    el('td', {class: 'number muted'}, hours(row.actual_seconds)), el('td', {class: 'number muted'}, row.session_count))));
  const more = long && el('button', {type: 'button', class: 'accent breakdown-more', 'data-focus': 'breakdown-more', onclick: () => {
    allRows = allRows === groups.join() ? null : groups.join();
    showRows();
  }});
  function showRows() {
    const all = allRows === groups.join();
    [...body.children].forEach((row, index) => { row.hidden = !all && index >= BREAKDOWN_ROWS; });
    more.textContent = all ? 'Show fewer' : `Show ${(rows.length - BREAKDOWN_ROWS).toLocaleString()} more`;
    more.setAttribute('aria-expanded', String(all));
  }
  if (long) showRows();
  return el('section', {class: 'card breakdown', 'aria-labelledby': 'breakdown-title'},
    el('header', {class: 'breakdown-header'}, el('h2', {id: 'breakdown-title'}, 'Time breakdown'),
      el('div', {class: 'actions', role: 'group', 'aria-label': 'Group by'}, el('span', {class: 'muted'}, 'Group by'),
        Array.from({length: Math.max(groups.length, 2)}, (_, position) => choose(position)))),
    el('div', {class: 'breakdown-scroll'}, el('table', null,
      el('thead', null, el('tr', null, groups.map(key => el('th', {scope: 'col'}, groupings[key])),
        el('th', {class: 'bar-cell', 'aria-hidden': 'true'}), el('th', {scope: 'col', class: 'number'}, 'Rounded'), el('th', {scope: 'col', class: 'number'}, 'Actual'),
        el('th', {scope: 'col', class: 'number'}, 'Sessions'))),
      body)), more);
}

/** The project and task on screen, which a report is named after. */
function reportSubjects() {
  const none = {project: 'Outside your projects', task: 'No task'};
  return Object.entries({project, task}).filter(([key]) => query().get(key)).map(([key, find]) => {
    const value = query().get(key);
    const row = find(value);
    const name = (key === 'task' ? taskName(row) : row?.name) ?? (value === 'none' ? none[key] : key === 'project' && value === 'excluded' ? 'Excluded' : value);
    return {key, row, name};
  });
}

/** Click a project or task in the title to edit it. */
function reportTitle() {
  const subjects = reportSubjects();
  if (!subjects.length) return pages.report;
  return subjects.map(({key, row, name}, index) => [index > 0 && el('span', {class: 'muted'}, ' · '),
    row ? el('button', {type: 'button', class: 'title-edit', 'data-focus': `edit-${key}`, 'aria-haspopup': 'dialog', title: `Edit ${key}`,
      onclick: () => editLabel(`${key}s`, row)}, dot(row.color), name) : name]);
}

function reportPage() {
  const {projects, summary, sessions} = state.report;
  if (!projects.length) return [toolbar(reportTitle()), summary.totals.unclaimed_seconds || !sessions.length ? firstRun(hours(summary.totals.unclaimed_seconds)) : null, sessions.length > 0 && sessionDays()];
  const outside = query().get('project') === 'none';
  const label = task(query().get('task'));
  const divided = label ? subtasks(label.id).length > 0 && label : !query().has('task') && project(query().get('project'));
  const visible = outside || sessions.some(item => item.status !== 'unclaimed' || item.needs_review);
  return [toolbar(reportTitle()), totals(),
    outside && suggestionPanel(), visible && el('div', {class: 'report-overview'}, chart(), summary.rows.length > 0 && breakdown()),
    divided && branchPanel(divided),
    visible ? sessionDays() : el('p', {class: 'card empty'}, 'Nothing here. Try another period or remove a filter.')];
}

const toolbar = title => el('header', {class: 'report-toolbar'},
  el('div', {class: 'report-toolbar-heading'}, periodBar(), el('h1', null, title)), filterBar());

const sectionIntro = (title, hint) => el('header', {class: 'report-section-intro'}, el('h2', null, title), el('p', {class: 'muted'}, hint));

function settingsPage() {
  const {policy, config} = state.report;
  const minutes = {'0m': 'Off', '5m': '5 minutes', '10m': '10 minutes', '15m': '15 minutes', '20m': '20 minutes', '30m': '30 minutes', '45m': '45 minutes', '60m': '1 hour'};
  const row = (key, title, hint, values, name = value => value) => el('div', {class: 'setting'},
    el('div', null, el('strong', null, title), el('p', {class: 'muted'}, hint)),
    el('button', {type: 'button', class: 'report-select', 'data-focus': key, 'aria-label': `${title}: ${name(policy[key])}`, 'aria-haspopup': 'listbox', onclick: event => openPicker(event.currentTarget, {
      label: title, placeholder: `${title}…`,
      items: [...new Set([...values, policy[key]])].map(value => ({label: name(value), checked: value === policy[key],
        pick: () => edit(`${title}: ${name(value)}`, ['config', {changes: [{table: ['report'], value: {...config.report, [key]: value}, expected: config.report}]}]).catch(() => {})})),
    })}, name(policy[key])));
  const label = value => minutes[value] ?? value;
  const section = (title, hint, content) => el('section', {class: 'settings-section'}, sectionIntro(title, hint), content);
  return [el('header', {class: 'page-header'}, el('h1', null, 'Settings')),
    section('Time and sessions', 'Choose how activity becomes time in a report.', el('div', {class: 'card'},
      row('timezone', 'Timezone', 'Used for all times, and for where a day begins.', ['UTC', ...(Intl.supportedValuesOf?.('timeZone') ?? [])]),
      row('rounding', 'Round to', 'Each project and task in a session is rounded to the nearest multiple.', ['0m', '5m', '10m', '15m', '30m', '60m'], label),
      row('block', 'Count parallel work in blocks of', 'Everything matching within a block gets all of it. Longer blocks count more time for work done in parallel.', ['5m', '10m', '15m', '30m'], label),
      row('lead_in', 'Start a session early by', 'Work begins before it leaves a trace, such as a commit or a page visit. Never overlaps other sessions or idle time.', ['0m', '5m', '10m', '15m', '20m', '30m'], label),
      row('inactivity_grace', 'End a session after', 'A longer gap without activity starts a new session.', ['5m', '10m', '15m', '20m', '30m', '45m', '60m'], label))),
    section('Never count', 'Activity matching any of these is left out of all totals.', exclusionList()),
    section('Sources', 'What the scheduled import records on every machine using this config. Changes apply from the next import.', sourceList())];
}

const render = {report: reportPage, projects: () => labelPage('projects'), tasks: () => labelPage('tasks'), settings: settingsPage};

/** Navigation replaces the filters, but keeps period and grouping. */
function navLink(key, active, changes, target, ...content) {
  const node = link({...unfiltered(), ...changes}, target, content);
  node.className = 'nav-item';
  node.dataset.focus = `page-${key}`;
  if (active) node.setAttribute('aria-current', 'page');
  return node;
}

function selectedShortcut(key, find) {
  const value = page() === 'report' && filters().length === 1 && query().get(key);
  return value && state.report ? find(value)?.id ?? value : value;
}

const reviewCount = count => count > 0 && el('span', {class: 'nav-count', title: `${countSessions(count)} to review`}, count);

function navigation(current) {
  const count = reviewCount(state.report?.review_count);
  const owner = selectedShortcut('project', project);
  const scoped = (owner && owner !== 'excluded') || selectedShortcut('task', task);
  const pageItem = (key, title = pages[key], ...extra) => navLink(key, key === current && !(key === 'report' && scoped), {}, key, title, extra);
  const report = pageItem('report', pages.report, count);
  if (current === 'report' && scoped) report.classList.add('nav-scoped');
  const manage = kind => {
    const node = pageItem(kind, [el('span', {class: 'nav-wide'}, kind === 'projects' ? 'Project list' : 'Task list'), el('span', {class: 'nav-narrow'}, pages[kind])]);
    node.classList.add('nav-manage');
    return node;
  };
  return [el('div', {class: 'nav-pages'}, report),
    el('div', {class: 'sidebar-shortcuts'}, shortcutGroups(manage)),
    el('div', {class: 'nav-settings'}, pageItem('settings'))];
}

function shortcutGroups(manage) {
  const section = (kind, key, none) => {
    const active = selectedShortcut(key, {project, task}[key]);
    const times = state.report?.[`${key}_seconds`] ?? {};
    const shown = row => row.id === active || !row.archived;
    const all = state.report?.[kind] ?? [];
    const rows = key === 'task' ? sortTasks(all.filter(row => all.some(other => shown(other) && isWithin(other, row)))) : all.filter(shown).sort(byName);
    const item = (id, row) => {
      const node = navLink(`${key}-${id}`, id === active, {[key]: id}, 'report', row && dot(row.color),
        el('span', {class: 'nav-name'}, row?.name ?? none), (row || key === 'project') && reviewCount(state.report.review_counts[id]), times[id] > 0 && el('span', {class: 'sum'}, hours(times[id])));
      if (key === 'task' && row) node.style.setProperty('--depth', depthOf(row));
      const warning = key === 'project' && row && ambiguityButton(row);
      if (!warning) return node;
      if (manage) warning.dataset.focus = `nav-${warning.dataset.focus}`;
      return el('div', {class: 'nav-ambiguous'}, node, warning);
    };
    const add = el('button', {type: 'button', class: 'nav-item nav-add', 'data-focus': `nav-new-${key}`,
      'aria-haspopup': 'dialog', disabled: !state.report, onclick: () => editLabel(kind)}, `+ New ${key}`);
    return el('section', {class: 'nav-group'}, el('h2', null, pages[kind]), rows.map(row => item(row.id, row)),
      rows.length > 0 && (times.none > 0 || active === 'none') && item('none'), el('div', {class: 'nav-list-actions'}, add, manage?.(kind)));
  };
  return [section('projects', 'project', 'Outside your projects'), section('tasks', 'task', 'No task')];
}

function openShortcuts(event) {
  const anchor = event.currentTarget;
  if (anchor.getAttribute('aria-expanded') === 'true') return closePopover();
  const content = el('div', {class: 'quick-links'}, shortcutGroups());
  content.addEventListener('click', event => {
    if (!event.target.closest('button, a') || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    closePopover();
    anchor.focus({preventScroll: true});
  }, true);
  openPopover(anchor, content, {label: 'Jump to a project or task', onclose: () => anchor.setAttribute('aria-expanded', 'false')});
  anchor.setAttribute('aria-expanded', 'true');
  (content.querySelector('[aria-current]') ?? content.querySelector('.nav-item')).focus();
}

const quickNavigation = el('button', {type: 'button', class: 'report-select', 'aria-haspopup': 'dialog', 'aria-expanded': 'false', onclick: openShortcuts}, 'Jump to…');
byId('quick-navigation').append(quickNavigation);

function show() {
  postponed = false;
  const name = Object.hasOwn(pages, page()) ? page() : 'report';
  const focus = document.activeElement?.closest?.('#content, #navigation') && document.activeElement.dataset.focus;
  const subjects = name === 'report' && state.report ? reportSubjects().map(subject => subject.name) : [];
  document.title = `${subjects.join(' · ') || pages[name]} · Worklog`;
  const nav = byId('navigation');
  const scroll = nav.querySelector('.sidebar-shortcuts')?.scrollTop ?? 0;
  nav.replaceChildren(...navigation(name));
  if (scroll) nav.querySelector('.sidebar-shortcuts').scrollTop = scroll;
  quickNavigation.disabled = !state.report;
  byId('content').setAttribute('aria-busy', String(state.busy));
  byId('error').replaceChildren(...(state.error ? [el('p', null, state.error), el('button', {type: 'button', onclick: load}, 'Retry'),
    location.search && el('button', {type: 'button', onclick: () => { history.pushState(null, '', location.pathname + location.hash); load(); }}, 'Clear filters')].filter(Boolean) : []));
  if (state.report) byId('content').replaceChildren(...render[name]().flat().filter(Boolean));
  if (focus) document.querySelector(`[data-focus="${CSS.escape(focus)}"]`)?.focus({preventScroll: true});
  const toast = currentToast();
  byId('toast').className = toast?.error ? 'error' : '';
  byId('toast').replaceChildren(...(toast ? [el('span', null, toast.message), toast.undo && el('button', {type: 'button', onclick: toast.undo}, 'Undo'),
    el('button', {type: 'button', class: 'quiet', 'aria-label': 'Dismiss', onclick: dismiss}, '×')].filter(Boolean) : []));
}

// Replacing an element while it is being clicked would lose the click.
let pressed = false;
let postponed = false;
const release = () => setTimeout(() => {
  pressed = false;
  if (postponed) show();
});
window.addEventListener('pointerdown', () => { pressed = true; }, true);
window.addEventListener('pointerup', release, true);
window.addEventListener('pointercancel', release, true);

onChange(() => {
  if (pressed) postponed = true;
  else show();
});
window.addEventListener('popstate', () => { closePopover(); load(); });
window.addEventListener('focus', () => {
  // Do not replace anything that is being edited.
  if (!popoverOpen() && !document.querySelector('dialog[open]')) refresh();
});
load();
