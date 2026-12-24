import {el, svg} from './dom.js';
import {isDivided, navigate, selected, state, task, timezone, tint, uncounted} from './state.js';
import {formatDate, hours, timeLabel} from './time.js';

const HEIGHT = 240;
const MARGIN = {top: 18, right: 8, bottom: 26, left: 54};
const SERIES = 8;
// Reused so that a new chart can be drawn, and focused, before it is measured.
let width = 0;

const formats = {day: {long: {weekday: 'long', day: 'numeric', month: 'long'}, short: {day: 'numeric', month: 'short'}},
  month: {long: {month: 'long', year: 'numeric'}, short: {month: 'short'}}, year: {long: {year: 'numeric'}, short: {year: 'numeric'}}};
/** Name a column, which is a date or the start of an hour. */
const columnLabel = (date, unit, style) => unit !== 'hour' ? formatDate(date, formats[unit][style]) :
  style === 'short' ? timeLabel(date, timezone()) : `${timeLabel(date, timezone())} – ${timeLabel(Date.parse(date) + 3_600_000, timezone())}`;
const duration = elapsed => elapsed.reduce((total, {seconds}) => total + seconds, 0);

/** Name a task, or work on none of those below the selected one. */
export function taskEntry(id, divided) {
  const row = task(id);
  const special = {several: 'Several tasks', none: 'No task'};
  if (Object.hasOwn(uncounted, id)) return {id, label: uncounted[id], color: id === 'excluded' ? 'var(--stripe)' : 'var(--unclaimed)'};
  // Neutral, as subtasks can look much like the task above them.
  if (divided && row && row === selected()) return {id, label: 'No task', color: 'var(--stripe)'};
  return {id, label: row?.name ?? special[id] ?? id, color: tint(row)};
}

/** Sort entries by their time, the longest first. The shortest share a color if there are many. */
export function seriesOf(entries) {
  const sorted = entries.filter(({seconds}) => seconds > 0).sort((a, b) => Math.round(b.seconds - a.seconds) || (a.id < b.id ? -1 : 1));
  const shown = sorted.length > SERIES ? sorted.slice(0, SERIES - 1) : sorted;
  const series = shown.map(item => ({label: item.label, color: item.color, items: [item]}));
  const rest = sorted.slice(shown.length);
  if (rest.length) series.push({label: 'Other', color: 'var(--several)', items: rest});
  return series;
}

/** The tasks in all columns, the one with the longest total at the bottom. */
function columnSeries(columns) {
  const totals = new Map();
  for (const {tasks} of columns) {
    for (const [id, seconds] of Object.entries(tasks)) totals.set(id, (totals.get(id) ?? 0) + seconds);
  }
  return seriesOf([...totals].map(([id, seconds]) => ({...taskEntry(id, isDivided()), seconds})))
    .map(({items, ...series}) => ({...series, ids: items.map(({id}) => id)}));
}

/** Divide the elapsed time of a column by which series were worked on at once, so that each stays together. */
function stack(elapsed, series) {
  const groups = new Map();
  for (const {tasks, seconds} of elapsed) {
    // Tasks which round to nothing only count for the elapsed time.
    const members = series.flatMap(({ids}, index) => ids.some(id => tasks.includes(id)) ? [index] : []);
    const group = groups.get(members.join()) ?? {members, seconds: 0};
    group.seconds += seconds;
    groups.set(members.join(), group);
  }
  const order = ({members: a}, {members: b}) => {
    const index = a.findIndex((member, position) => member !== b[position]);
    return index < 0 ? a.length - b.length : a[index] - (b[index] ?? -1);
  };
  return [...groups.values()].filter(({seconds}) => seconds > 0).sort(order);
}

function scale(seconds) {
  const most = Math.max(seconds / 3600, .5);
  let step = [.25, .5, 1, 2, 3, 6, 12, 24].find(value => most / value <= 4);
  for (let power = 10; !step; power *= 10) step = [2.5, 5, 10].map(value => value * power).find(value => most / value <= 4);
  return {step, limit: Math.ceil(most / step - 1e-9) * step};
}

function column(left, top, size, height, roundLeft, roundRight) {
  const radius = Math.min(4, size / 2, height), a = roundLeft ? radius : 0, b = roundRight ? radius : 0;
  return `M${left},${top + height}V${top + a}Q${left},${top} ${left + a},${top}H${left + size - b}Q${left + size},${top} ${left + size},${top + b}V${top + height}Z`;
}

function draw({unit, columns}, series, tip) {
  const inner = {width: width - MARGIN.left - MARGIN.right, height: HEIGHT - MARGIN.top - MARGIN.bottom};
  const {step, limit} = scale(Math.max(...columns.map(item => duration(item.elapsed))));
  const y = value => MARGIN.top + inner.height * (1 - value / limit);
  const band = inner.width / columns.length;
  const size = Math.max(2, Math.min(28, band * .65));
  const root = svg('svg', {width, height: HEIGHT, role: 'group', 'aria-label': `Time per ${unit}`});
  for (let value = 0; value <= limit; value += step) {
    root.append(svg('line', {x1: MARGIN.left, x2: width - MARGIN.right, y1: y(value), y2: y(value), class: value ? 'grid' : 'axis'}),
      svg('text', {x: MARGIN.left - 8, y: y(value) + 4, class: 'axis-label', 'text-anchor': 'end'}, hours(value * 3600)));
  }
  const every = Math.ceil(46 / band);
  const hits = columns.map(({date, tasks, elapsed}, index) => {
    const center = MARGIN.left + band * (index + .5);
    const parts = series.map(item => ({...item, seconds: item.ids.reduce((sum, id) => sum + (tasks[id] ?? 0), 0)})).filter(item => item.seconds > 0);
    const total = parts.reduce((sum, part) => sum + part.seconds, 0);
    const groups = stack(elapsed, series);
    const parallel = groups.some(({members}) => members.length > 1);
    let height = 0;
    groups.forEach(({members, seconds}, number) => {
      const bottom = y(height / 3600) - (number ? 1 : 0);
      height += seconds;
      const top = y(height / 3600);
      if (bottom - top <= .5) return;
      const colors = members.length ? members.map(member => series[member].color) : ['var(--several)'];
      const last = number === groups.length - 1, share = size / colors.length;
      colors.forEach((color, lane) => root.append(svg('path', {fill: color,
        d: column(center - size / 2 + share * lane, top, share, bottom - top, last && !lane, last && lane === colors.length - 1)})));
    });
    if (index % every === 0) root.append(svg('text', {x: center, y: HEIGHT - 8, class: 'axis-label', 'text-anchor': 'middle'},
      unit === 'day' && index && !date.endsWith('-01') && band * every < 60 ? Number(date.slice(8)) : columnLabel(date, unit, 'short')));
    const title = columnLabel(date, unit, 'long');
    const show = () => {
      tip.replaceChildren(...[el('div', {class: 'tip-date'}, title),
        ...parts.toReversed().map(part => {
          const key = el('span', {class: 'swatch'});
          key.style.background = part.color;
          return el('div', {class: 'tip-row'}, key, el('span', null, part.label), el('strong', null, hours(part.seconds)));
        }), parts.length !== 1 && el('div', {class: 'tip-total'}, 'Total', el('strong', null, hours(total))),
        parallel && el('div', {class: 'tip-row muted'}, 'Elapsed', el('strong', null, hours(height)))].filter(Boolean));
      tip.hidden = false;
      const right = center + size / 2 + 8;
      const left = right + tip.offsetWidth <= width ? right : center - size / 2 - 8 - tip.offsetWidth;
      tip.style.left = `${Math.max(0, left)}px`;
    };
    // The sessions of a day show what happened when.
    const open = unit !== 'hour' && (() => navigate({date, after: null, before: null}, 'report'));
    return svg('rect', {x: MARGIN.left + band * index, y: MARGIN.top, width: band, height: inner.height, class: open ? 'hit link' : 'hit', role: open ? 'link' : 'img', tabindex: index ? -1 : 0,
      'data-focus': `column-${date}`, 'aria-label': `${title}: ${hours(total)}${parallel ? `, ${hours(height)} elapsed` : ''}`, onpointerenter: show, onfocus: show, onblur: () => { tip.hidden = true; }, ...(open && {onclick: open}),
      onkeydown: event => {
        const next = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: columns.length - 1}[event.key];
        if (hits[next]) {
          hits[index].setAttribute('tabindex', -1);
          hits[next].setAttribute('tabindex', 0);
          hits[next].focus();
        } else if (event.key === 'Enter' && open) open();
        else return;
        event.preventDefault();
      }});
  });
  root.append(...hits);
  return root;
}

/** Show the hours over time. The `legend` can be left out if another chart has it. */
export function chart(legend) {
  const data = state.report.chart;
  const series = columnSeries(data.columns);
  if (data.columns.length < 2 || !series.length) return null;
  const plot = el('div', {class: 'plot'});
  const tip = el('div', {class: 'tip', hidden: true});
  if (width) plot.append(draw(data, series, tip));
  const observer = new ResizeObserver(() => {
    if (!plot.isConnected) observer.disconnect();
    else if (plot.clientWidth && plot.clientWidth !== Number(plot.firstChild?.getAttribute('width'))) {
      width = plot.clientWidth;
      tip.hidden = true;
      plot.replaceChildren(draw(data, series, tip));
    }
  });
  observer.observe(plot);
  return el('figure', {class: 'card chart', onpointerleave: () => { tip.hidden = true; }},
    el('figcaption', null, el('h2', {title: 'The height is the elapsed time. Colors side by side were worked on at the same time, and each counts in full.'}, `Time per ${data.unit}`),
      legend && series.length > 1 && el('div', {class: 'legend'}, series.map(({label, color}) => {
        const key = el('span', {class: 'swatch'});
        key.style.background = color;
        return el('span', null, key, label);
      }))),
    el('div', {class: 'plot-area'}, plot, tip));
}
