import {chart} from './chart.js';
import {el} from './dom.js';
import {exclusionList} from './exclude.js';
import {fieldName, pickAttribute, pickValue} from './fields.js';
import {ambiguityButton, branchPanel, editLabel, firstRun, suggestionPanel} from './labels.js';
import {moveTasks} from './move.js';
import {periodBar} from './period.js';
import {closePopover, dot, openPicker, openPopover, popoverOpen} from './picker.js';
import {pie} from './pie.js';
import {keepScroll, restoreScroll} from './scroll.js';
import {sessionDays} from './sessions.js';
import './sidebar.js';
import {sourceList} from './sources.js';
import {currentToast, dismiss, edit, filters, groupBy, isProject, isUncounted, isWithin, link, load, navigate, onChange, page, pathOf, projectOf, query, refresh, select, selected, setShown, sortTasks, state, subtasks, tint, uncounted} from './state.js';
import {countSessions} from './text.js';
import {hours} from './time.js';

const pages = {report: 'All tasks', settings: 'Settings'};
const byId = id => document.getElementById(id);

function filterBar() {
  const chip = (key, value) => el('span', {class: 'chip'}, el('span', {class: 'muted'}, fieldName(key)), ` ${value}`,
    el('button', {type: 'button', 'data-focus': 'filter', 'aria-label': `Remove filter ${fieldName(key)} ${value}`, onclick: () => navigate({[key]: null})}, '×'));
  return el('div', {class: 'filters'}, filters().map(([key, value]) => chip(key, value)),
    el('button', {type: 'button', class: 'add', 'data-focus': 'filter', 'aria-haspopup': 'listbox', onclick: event => {
      const anchor = event.currentTarget;
      const row = selected();
      const projects = (row && projectOf(row)?.id) ?? '';
      const onpick = (field, value) => navigate({[field]: value});
      pickAttribute(anchor, {
        // A project by its detected name is not what the `project` filter means.
        exclude: ['project', 'branch'], projects, placeholder: 'Filter by…',
        extra: [{label: 'Branch', pick: () => pickValue(anchor, {field: 'branch', projects, onpick})}],
        onpick,
      });
    }}, '+ Filter'),
    filters().length > 0 && el('button', {type: 'button', class: 'quiet', onclick: () => navigate(Object.fromEntries(filters().map(([key]) => [key, null])))}, 'Clear'));
}

function totals() {
  const {totals: sums} = state.report.summary;
  const outside = isUncounted();
  const other = sums.unclaimed_seconds + sums.excluded_seconds;
  const tile = (label, value, detail) => [el('small', null, label), el('strong', null, value), detail && el('small', null, detail)];
  const tileLink = (...args) => {
    const node = link(...args);
    node.className = 'stat';
    return node;
  };
  return el('section', {class: 'stats', 'aria-label': 'Work totals'},
    el('div', {class: 'stat', title: 'Work on several tasks at once counts for each of them. The elapsed time counts it once, before rounding.'}, tile('Total time', hours(sums.rounded_seconds), `${hours(sums.elapsed_seconds)} elapsed`)),
    !outside && other > 0 && tileLink({...select(), project: 'none'}, 'report', tile('No task', hours(other), 'Not in the total')));
}

/** Name what the report is about, one entry for each level, or nothing if that is everything. */
function subject() {
  const params = query();
  const row = selected();
  // Only work on none of the tasks below.
  const own = row && (params.has('subtask') || params.get('task') === 'none');
  if (row) return [...pathOf(row), ...(own ? ['No task'] : [])];
  const kind = uncounted[params.get('project')];
  return kind ? ['No task', kind] : params.has('project') || params.has('task') ? ['No task'] : [];
}

/** Click a task in the title to open it, or the last one to edit it. */
function reportTitle() {
  const path = subject();
  const last = path.at(-1);
  if (typeof last === 'string' && path.length === 1) return last;
  const add = (!last || last.name && projectOf(last)) && el('button', {type: 'button', class: 'add title-add', 'data-focus': 'new', 'aria-haspopup': 'dialog',
    title: last ? `New task in ${last.name}` : 'New task', 'aria-label': last ? `New task in ${last.name}` : 'New task',
    onclick: () => last ? editLabel({parent: last.id}) : editLabel()}, '+');
  if (!last) return [pages.report, add];
  return [path.map((row, index) => typeof row === 'string' ? index < path.length - 1 ? link({...select(), project: 'none'}, 'report', dot('var(--stripe)'), row) : [dot('var(--stripe)'), row] : row !== last ? link(select(row), 'report', dot(tint(row)), row.name) :
    el('button', {type: 'button', class: 'title-edit', 'data-focus': 'edit', 'aria-haspopup': 'dialog', title: `Edit ${row.name}`,
      onclick: () => editLabel(row)}, dot(tint(row)), row.name)), add];
}

function reportPage() {
  const {tasks, summary, sessions} = state.report;
  if (!tasks.length) return [toolbar(reportTitle()), summary.totals.unclaimed_seconds || !sessions.length ? firstRun(hours(summary.totals.unclaimed_seconds)) : null, sessions.length > 0 && sessionDays()];
  const outside = isUncounted();
  const row = selected();
  const divided = row && (isProject(row) || subtasks(row.id).length > 0) && row;
  const visible = outside || sessions.some(item => item.status !== 'unclaimed' || item.needs_review);
  return [toolbar(reportTitle()), totals(),
    outside && query().get('project') !== 'excluded' && suggestionPanel(), visible && el('div', {class: 'report-overview'}, chart(groupBy() !== 'task'), pie()),
    divided && branchPanel(divided), query().get('project') === 'excluded' && exclusionList(),
    visible ? sessionDays() : el('p', {class: 'card empty'}, 'Nothing here. Try another period or remove a filter.')];
}

const toolbar = title => el('header', {class: 'report-toolbar'},
  el('div', {class: 'report-toolbar-heading'}, periodBar(), el('h1', {class: 'title-path'}, title)), filterBar());

const sectionIntro = (title, hint) => el('header', {class: 'report-section-intro'}, el('h2', null, title), el('p', {class: 'muted'}, hint));

function settingsPage() {
  const {policy} = state.report;
  const minutes = {'0m': 'Off', '5m': '5 minutes', '10m': '10 minutes', '15m': '15 minutes', '20m': '20 minutes', '30m': '30 minutes', '45m': '45 minutes', '60m': '1 hour'};
  const row = (key, title, hint, values, name = value => value) => el('div', {class: 'setting'},
    el('div', null, el('strong', null, title), el('p', {class: 'muted'}, hint)),
    el('button', {type: 'button', class: 'report-select', 'data-focus': key, 'aria-label': `${title}: ${name(policy[key])}`, 'aria-haspopup': 'listbox', onclick: event => openPicker(event.currentTarget, {
      label: title, placeholder: `${title}…`,
      items: [...new Set([...values, policy[key]])].map(value => ({label: name(value), checked: value === policy[key],
        pick: () => edit(`${title}: ${name(value)}`, latest => ['config', {changes: [{table: ['report'], value: {...latest.config.report, [key]: value}, expected: latest.config.report}]}]).catch(() => {})})),
    })}, name(policy[key])));
  const label = value => minutes[value] ?? value;
  const section = (title, hint, content) => el('section', {class: 'settings-section'}, sectionIntro(title, hint), content);
  return [el('header', {class: 'page-header'}, el('h1', null, 'Settings')),
    section('Time and sessions', 'Choose how activity becomes time in a report.', el('div', {class: 'card'},
      row('timezone', 'Timezone', 'Used for all times, and for where a day begins.', ['UTC', ...(Intl.supportedValuesOf?.('timeZone') ?? [])]),
      row('rounding', 'Round to', 'Each task in a session is rounded to the nearest multiple.', ['0m', '5m', '10m', '15m', '30m', '60m'], label),
      row('block', 'Count parallel work in blocks of', 'Everything matching within a block gets all of it. Longer blocks count more time for work done in parallel.', ['5m', '10m', '15m', '30m'], label),
      row('lead_in', 'Start a session early by', 'Work begins before it leaves a trace, such as a commit or a page visit. Never overlaps other sessions or idle time.', ['0m', '5m', '10m', '15m', '20m', '30m'], label),
      row('inactivity_grace', 'End a session after', 'A longer gap without activity starts a new session. For the same work, the lead-in is added to this.', ['5m', '10m', '15m', '20m', '30m', '45m', '60m'], label))),
    section('Never count', 'Activity matching any of these is left out of all totals.', exclusionList()),
    section('Sources', 'What the scheduled import records on every machine using this config. Changes apply from the next import.', sourceList())];
}

const render = {report: reportPage, settings: settingsPage};

function navLink(key, active, changes, target, ...content) {
  const node = link(changes, target, content);
  node.className = 'nav-item';
  node.dataset.focus = `page-${key}`;
  if (active) node.setAttribute('aria-current', 'page');
  return node;
}

/** What the report is about, unless that is everything. */
const selectedShortcut = () => page() === 'report' && ((state.report && selected()?.id) ?? query().get('project') ?? query().get('task'));

const reviewCount = count => count > 0 && el('span', {class: 'nav-count', title: `${countSessions(count)} to review`}, count);

const navigation = current => [
  el('div', {class: 'sidebar-shortcuts'}, shortcuts('nav')),
  el('div', {class: 'nav-settings'}, navLink('settings', current === 'settings', {}, 'settings', pages.settings))];

/** The logo leads to all tasks, but keeps period and filters. */
const logo = [...byId('home').childNodes];
function homeLink() {
  const node = link(select(), 'report', logo);
  node.className = 'brand';
  node.title = pages.report;
  node.dataset.focus = 'home';
  return node;
}

const COLLAPSED = 'collapsed-tasks';
const collapsed = new Set(JSON.parse(localStorage.getItem(COLLAPSED) ?? '[]'));

const saveCollapsed = () => localStorage.setItem(COLLAPSED, JSON.stringify([...collapsed]));

let showArchived = false;

/**
 * List all tasks. `changed` renders the list again, and
 * `prefix` tells apart what can be focused in the two places which show it.
 */
function shortcuts(prefix, changed = show) {
  const active = selectedShortcut();
  const {tasks: all = [], project_seconds: projectTimes = {}, task_seconds: taskTimes = {}, review_counts: reviews = {}} = state.report ?? {};
  const isArchived = row => pathOf(row).some(({archived}) => archived);
  const shown = all.filter(row => showArchived || row.id === active || !isArchived(row));
  const rows = sortTasks(all.filter(row => shown.some(other => isWithin(other, row))));
  const visible = rows.filter(row => pathOf(row).slice(0, -1).every(({id}) => !collapsed.has(id)));
  const line = (id, changes, time, row, name) => {
    const parent = row ? rows.some(other => other.parent === id) : id === 'none';
    const open = parent && !collapsed.has(id);
    const toggle = parent && el('button', {type: 'button', class: 'quiet nav-toggle', 'data-focus': `${prefix}-toggle-${id}`, 'aria-expanded': String(open),
      'aria-label': `Tasks of ${name}`, onclick: () => {
        if (!collapsed.delete(id)) collapsed.add(id);
        saveCollapsed();
        changed();
      }}, '›');
    const warning = row && ambiguityButton(row);
    if (warning) warning.dataset.focus = `${prefix}-${warning.dataset.focus}`;
    const node = el('div', {class: `nav-node ${warning ? 'nav-ambiguous' : ''} ${row && isArchived(row) ? 'nav-archived' : ''}`}, toggle || el('span', {class: 'nav-toggle'}),
      navLink(`task-${id}`, id === active, changes, 'report', row && dot(tint(row)), el('span', {class: 'nav-name'}, name),
        reviewCount(reviews[id === 'unclaimed' ? 'none' : id]), time > 0 && el('span', {class: 'sum'}, hours(time))), warning);
    if (Object.hasOwn(uncounted, id)) node.style.setProperty('--depth', 1);
    if (row) {
      node.dataset.task = id;
      node.style.setProperty('--depth', pathOf(row).length - 1);
      // Dragging moves the task, not its link.
      node.querySelector('a').draggable = false;
    }
    return node;
  };
  const add = parent => {
    const label = parent ? `New task in ${parent.name}` : 'New task';
    const node = el('div', {class: 'nav-node'}, el('span', {class: 'nav-toggle'}),
      el('button', {type: 'button', class: 'nav-item nav-add', 'data-focus': `${prefix}-new-${parent?.id ?? ''}`, 'aria-haspopup': 'dialog', 'aria-label': label, title: label,
        onclick: () => parent ? editLabel({parent: parent.id}) : editLabel()}, '+ New task'));
    node.dataset.add = parent?.id ?? '';
    if (parent) node.style.setProperty('--depth', pathOf(parent).length);
    return node;
  };
  /** List every task, and a button for a new one after the last of each section which is open. */
  const sections = () => {
    const nodes = [];
    const open = [];
    const close = () => {
      const row = open.pop();
      if (projectOf(row) && !isArchived(row)) nodes.push(add(row));
    };
    for (const row of visible) {
      while (open.length && !isWithin(row, open.at(-1))) close();
      nodes.push(line(row.id, select(row), (isProject(row) ? projectTimes : taskTimes)[row.id], row, row.name));
      if (visible.some(other => other.parent === row.id)) open.push(row);
    }
    while (open.length) close();
    return nodes;
  };
  return el('section', {class: 'nav-group', 'aria-label': 'Tasks'},
    rows.length > 0 && line('none', {...select(), project: 'none'}, projectTimes.none, null, 'No task'),
    rows.length > 0 && !collapsed.has('none') && Object.entries(uncounted).map(([id, name]) => line(id, {...select(), project: id}, projectTimes[id], null, name)),
    sections(), rows.length > 0 && add(),
    all.some(isArchived) && el('button', {type: 'button', class: 'quiet nav-archive', 'data-focus': `${prefix}-archived`, onclick: () => {
      showArchived = !showArchived;
      changed();
    }}, showArchived ? 'Hide archived' : 'Show archived'));
}

function openShortcuts(event) {
  const anchor = event.currentTarget;
  if (anchor.getAttribute('aria-expanded') === 'true') return closePopover();
  const content = el('div', {class: 'quick-links'});
  const fill = () => content.replaceChildren(shortcuts('jump', fill));
  fill();
  content.addEventListener('click', event => {
    if (!event.target.closest('button, a') || event.target.closest('.nav-toggle, .nav-archive') || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    closePopover();
    anchor.focus({preventScroll: true});
  }, true);
  openPopover(anchor, content, {label: 'Jump to a task', onclose: () => anchor.setAttribute('aria-expanded', 'false')});
  anchor.setAttribute('aria-expanded', 'true');
  (content.querySelector('[aria-current]') ?? content.querySelector('.nav-item')).focus();
}

const quickNavigation = el('button', {type: 'button', class: 'report-select', 'aria-haspopup': 'dialog', 'aria-expanded': 'false', onclick: openShortcuts}, 'Jump to…');
byId('quick-navigation').append(quickNavigation);

/** The query of the report on screen, whose lists can be scrolled. */
let scrolled = null;
/** Where to go on the page once it is there, after going back to it. */
let pageTop = null;

function show() {
  postponed = false;
  showMessages();
  const name = page();
  // Keep the page until the report for the next one is there.
  if (name === 'report' && state.report && state.search !== location.search) return;
  const focus = document.activeElement?.closest?.('#content, #sidebar') && document.activeElement.dataset.focus;
  const path = name === 'report' && state.report ? subject().map(row => row.name ?? row) : [];
  document.title = `${path.join(' › ') || pages[name]} · Worklog`;
  byId('home').replaceChildren(homeLink());
  const nav = byId('navigation');
  const scroll = nav.querySelector('.sidebar-shortcuts')?.scrollTop ?? 0;
  nav.replaceChildren(...navigation(name));
  if (scroll) nav.querySelector('.sidebar-shortcuts').scrollTop = scroll;
  quickNavigation.disabled = !state.report;
  const content = byId('content');
  if (scrolled !== null) keepScroll(content, scrolled);
  if (state.report) content.replaceChildren(...render[name]().flat().filter(Boolean));
  scrolled = name === 'report' && state.report ? location.search : null;
  if (scrolled !== null) restoreScroll(content, scrolled);
  // The browser itself can't go further down than the page before allowed.
  if (pageTop !== null) window.scrollTo(0, pageTop);
  pageTop = null;
  setShown();
  if (focus) document.querySelector(`[data-focus="${CSS.escape(focus)}"]`)?.focus({preventScroll: true});
}

function showMessages() {
  byId('error').replaceChildren(...(state.error ? [el('p', null, state.error), el('button', {type: 'button', onclick: load}, 'Retry'),
    location.search && el('button', {type: 'button', onclick: () => { history.pushState(null, '', location.pathname + location.hash); load(); }}, 'Clear filters')].filter(Boolean) : []));
  const toast = currentToast();
  byId('toast').className = toast?.error ? 'error' : '';
  byId('toast').replaceChildren(...(toast ? [el('span', null, toast.message), toast.undo && el('button', {type: 'button', onclick: toast.undo}, 'Undo'),
    el('button', {type: 'button', class: 'quiet', 'aria-label': 'Dismiss', onclick: dismiss}, '×')].filter(Boolean) : []));
}

let pressed = false;
let postponed = false;
/** Whether replacing elements would lose a click, what a popover or dialog belongs to, or what is being typed. */
const inUse = () => pressed || popoverOpen() || !!document.querySelector('dialog[open]') || !!document.activeElement?.matches('#content input:not([type=checkbox])');
const resume = () => setTimeout(() => { if (postponed && !inUse()) show(); });
const release = () => setTimeout(() => {
  pressed = false;
  resume();
});
window.addEventListener('pointerdown', () => { pressed = true; }, true);
window.addEventListener('pointerup', release, true);
window.addEventListener('pointercancel', release, true);
for (const type of ['toggle', 'close', 'focusout']) window.addEventListener(type, resume, true);

moveTasks(byId('navigation'), id => {
  if (!collapsed.delete(id)) return;
  saveCollapsed();
  show();
});

onChange(() => {
  if (inUse()) {
    postponed = true;
    showMessages();
  } else show();
});
window.addEventListener('popstate', event => {
  closePopover();
  pageTop = event.state?.top ?? null;
  if (state.search === location.search) show();
  load();
});
window.addEventListener('focus', () => {
  // Do not replace anything that is being edited.
  if (!popoverOpen() && !document.querySelector('dialog[open]')) refresh();
});
load();
