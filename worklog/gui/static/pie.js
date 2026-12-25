import {seriesOf, taskEntry} from './chart.js';
import {el, svg} from './dom.js';
import {openPicker} from './picker.js';
import {defaultGroup, groupBy, groupings, isDivided, link, navigate, select, selected, state, task, uncounted} from './state.js';
import {countSessions} from './text.js';
import {hours} from './time.js';

const SIZE = 160;
const RADIUS = SIZE / 2 - 1;

/** Describe a row of the report, with the query which leads there if there is one. */
function entryOf(row, group, index) {
  const time = {seconds: row.rounded_seconds, actual: row.actual_seconds, sessions: row.session_count};
  if (group === 'task') {
    const above = selected();
    const id = row.task_id ?? row.project_id ?? above?.id;
    const found = task(id);
    return {...taskEntry(id, true), ...time, open: found ? found === above ? {subtask: 'none'} : select(found) : Object.hasOwn(uncounted, id) && {...select(), project: id}};
  }
  const value = row.group[group];
  if (value == null) return {id: '', label: 'None', color: 'var(--stripe)', ...time};
  if (value === '(multiple)') return {id: value, label: 'Several', color: 'var(--unclaimed)', ...time};
  return {id: value, label: value, color: `var(--shade-${index % 8 + 1})`, ...time, open: {[group]: value}};
}

function slice(from, to) {
  const at = share => `${SIZE / 2 + RADIUS * Math.sin(2 * Math.PI * share)},${SIZE / 2 - RADIUS * Math.cos(2 * Math.PI * share)}`;
  return `M${SIZE / 2},${SIZE / 2}L${at(from)}A${RADIUS},${RADIUS} 0 ${to - from > .5 ? 1 : 0} 1 ${at(to)}Z`;
}

function chooseGroup(event) {
  openPicker(event.currentTarget, {label: 'Divide by', placeholder: 'Divide by…', items: Object.entries(groupings)
    .filter(([key]) => key !== 'task' || isDivided())
    .map(([key, label]) => ({label, checked: key === groupBy(), pick: () => navigate({group_by: key === defaultGroup() ? null : key})}))});
}

/** Divide the time of the report by the tasks below the selected one, or by an attribute. */
export function pie() {
  const group = groupBy();
  const rows = state.report.summary.rows.filter(row => row.rounded_seconds > 0).sort((a, b) => b.rounded_seconds - a.rounded_seconds);
  if (!rows.length) return null;
  const entries = rows.map((row, index) => entryOf(row, group, index));
  const total = entries.reduce((sum, {seconds}) => sum + seconds, 0);
  const series = seriesOf(entries);
  const percent = seconds => {
    const value = 100 * seconds / total;
    return value < 1 ? '<1%' : `${Math.round(value)}%`;
  };
  const tip = el('div', {class: 'tip', hidden: true});
  const area = el('div', {class: 'pie-area'});
  const hide = () => { tip.hidden = true; };
  const show = (event, label, color, seconds, items) => {
    const key = el('span', {class: 'swatch'});
    key.style.background = color;
    tip.replaceChildren(el('div', {class: 'tip-row'}, key, el('span', null, label), el('strong', null, percent(seconds))),
      ...[['Rounded', hours(seconds)], ['Actual', hours(items.reduce((sum, {actual}) => sum + actual, 0))]]
        .map(([name, value]) => el('div', {class: 'tip-row muted'}, name, el('strong', null, value))),
      // Several rows can have the same session.
      ...(items.length === 1 ? [el('div', {class: 'tip-row muted'}, countSessions(items[0].sessions))] : []));
    tip.hidden = false;
    const box = area.getBoundingClientRect();
    tip.style.left = `${Math.max(0, Math.min(event.clientX - box.left + 14, box.width - tip.offsetWidth))}px`;
    tip.style.top = `${event.clientY - box.top + 16}px`;
  };
  const legend = el('ul', {class: 'pie-legend', 'data-scroll': 'pie'});
  const plot = svg('svg', {viewBox: `0 0 ${SIZE} ${SIZE}`, role: 'img', 'aria-label': `Time by ${groupings[group].toLowerCase()}`});
  let from = 0;
  for (const {label, color, items} of series) {
    const seconds = items.reduce((sum, item) => sum + item.seconds, 0);
    const to = from + seconds / total;
    const first = legend.children.length;
    // The rest is listed at the end of the legend.
    const onclick = items.length > 1 ? () => legend.children[first].scrollIntoView({block: 'nearest', behavior: 'smooth'}) :
      items[0].open && (() => navigate(items[0].open, 'report'));
    const attrs = {fill: color, class: onclick ? 'slice link' : 'slice', onpointermove: event => show(event, label, color, seconds, items), onpointerleave: hide, ...(onclick && {onclick})};
    plot.append(series.length > 1 ? svg('path', {...attrs, d: slice(from, to)}) : svg('circle', {...attrs, cx: SIZE / 2, cy: SIZE / 2, r: RADIUS}));
    from = to;
    for (const item of items) {
      const key = el('span', {class: 'swatch'});
      key.style.background = color;
      legend.append(el('li', {onpointermove: event => show(event, item.label, color, item.seconds, [item]), onpointerleave: hide}, key,
        el('span', {class: 'pie-label'}, item.open ? link(item.open, 'report', item.label) : item.label),
        el('strong', null, hours(item.seconds)), el('span', {class: 'pie-share muted'}, percent(item.seconds))));
    }
  }
  area.append(plot, legend, tip);
  return el('figure', {class: 'card chart pie'},
    el('figcaption', null, el('h2', null, 'Time by'), el('button', {type: 'button', class: 'report-select', 'data-focus': 'group', 'aria-haspopup': 'listbox',
      'aria-label': `Time by ${groupings[group]}`, onclick: chooseGroup}, groupings[group])), area);
}
