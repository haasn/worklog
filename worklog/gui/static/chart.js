import {shade} from './colors.js';
import {el} from './dom.js';
import {navigate, project, state} from './state.js';
import {formatDate, hours} from './time.js';

const HEIGHT = 240;
const MARGIN = {top: 16, right: 16, bottom: 28, left: 42};
const SERIES = 8;
// Reused so that a new chart can be drawn, and focused, before it is measured.
let width = 0;

function svg(tag, attrs, ...children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'fill') node.style.fill = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

const formats = {day: {long: {weekday: 'long', day: 'numeric', month: 'long'}, short: {day: 'numeric', month: 'short'}},
  month: {long: {month: 'long', year: 'numeric'}, short: {month: 'short'}}, year: {long: {year: 'numeric'}, short: {year: 'numeric'}}};
const sum = values => Object.values(values).reduce((total, value) => total + value, 0);

/** The projects by their total, the largest at the bottom. The smallest share a color if there are many. */
function seriesOf(columns) {
  const totals = new Map();
  for (const {projects} of columns) {
    for (const [id, seconds] of Object.entries(projects)) totals.set(id, (totals.get(id) ?? 0) + seconds);
  }
  const ids = [...totals].filter(([, seconds]) => seconds > 0).sort(([, a], [, b]) => b - a).map(([id]) => id);
  const special = {several: 'Several projects', none: 'No project'};
  const shown = ids.length > SERIES ? ids.slice(0, SERIES - 1) : ids;
  const series = shown.map(id => ({label: project(id)?.name ?? special[id] ?? id, color: shade(project(id)?.color), value: values => values[id] ?? 0}));
  const rest = ids.slice(shown.length);
  if (rest.length) series.push({label: 'Other', color: 'var(--several)', value: values => rest.reduce((total, id) => total + (values[id] ?? 0), 0)});
  return series;
}

function scale(seconds) {
  const most = Math.max(seconds / 3600, .5);
  let step = [.25, .5, 1, 2, 3, 6, 12, 24].find(value => most / value <= 4);
  for (let power = 10; !step; power *= 10) step = [2.5, 5, 10].map(value => value * power).find(value => most / value <= 4);
  return {step, limit: Math.ceil(most / step - 1e-9) * step};
}

function column(left, top, size, height, round) {
  const radius = round ? Math.min(4, size / 2, height) : 0;
  return `M${left},${top + height}V${top + radius}Q${left},${top} ${left + radius},${top}H${left + size - radius}Q${left + size},${top} ${left + size},${top + radius}V${top + height}Z`;
}

function draw({unit, columns}, series, tip) {
  const inner = {width: width - MARGIN.left - MARGIN.right, height: HEIGHT - MARGIN.top - MARGIN.bottom};
  const {step, limit} = scale(Math.max(...columns.map(item => sum(item.projects))));
  const y = value => MARGIN.top + inner.height * (1 - value / limit);
  const band = inner.width / columns.length;
  const size = Math.max(2, Math.min(28, band * .65));
  const root = svg('svg', {width, height: HEIGHT, role: 'group', 'aria-label': `Hours per ${unit}`});
  for (let value = 0; value <= limit; value += step) {
    root.append(svg('line', {x1: MARGIN.left, x2: width - MARGIN.right, y1: y(value), y2: y(value), class: value ? 'grid' : 'axis'}),
      svg('text', {x: MARGIN.left - 8, y: y(value) + 4, class: 'axis-label', 'text-anchor': 'end'}, `${value}h`));
  }
  const every = Math.ceil(46 / band);
  const hits = columns.map(({date, projects}, index) => {
    const center = MARGIN.left + band * (index + .5);
    const parts = series.map(item => ({...item, seconds: item.value(projects)})).filter(item => item.seconds > 0);
    let total = 0;
    parts.forEach((part, number) => {
      const bottom = y(total / 3600) - (number ? 2 : 0);
      total += part.seconds;
      const top = y(total / 3600);
      if (bottom - top > .5) root.append(svg('path', {fill: part.color, d: column(center - size / 2, top, size, bottom - top, number === parts.length - 1)}));
    });
    if (index % every === 0) root.append(svg('text', {x: center, y: HEIGHT - 8, class: 'axis-label', 'text-anchor': 'middle'},
      unit === 'day' && index && !date.endsWith('-01') && band * every < 60 ? Number(date.slice(8)) : formatDate(date, formats[unit].short)));
    const title = formatDate(date, formats[unit].long);
    const show = () => {
      tip.replaceChildren(el('div', {class: 'tip-date'}, title),
        ...parts.toReversed().map(part => {
          const key = el('span', {class: 'swatch'});
          key.style.background = part.color;
          return el('div', {class: 'tip-row'}, key, el('span', null, part.label), el('strong', null, hours(part.seconds)));
        }), parts.length !== 1 && el('div', {class: 'tip-total'}, 'Total', el('strong', null, hours(total))));
      tip.hidden = false;
      const right = center + size / 2 + 8;
      const left = right + tip.offsetWidth <= width ? right : center - size / 2 - 8 - tip.offsetWidth;
      tip.style.left = `${Math.max(0, left)}px`;
    };
    const open = () => navigate({date, after: null, before: null}, 'report');
    return svg('rect', {x: MARGIN.left + band * index, y: MARGIN.top, width: band, height: inner.height, class: 'hit', role: 'link', tabindex: index ? -1 : 0,
      'data-focus': `column-${date}`, 'aria-label': `${title}: ${hours(total)}`, onpointerenter: show, onfocus: show, onblur: () => { tip.hidden = true; }, onclick: open,
      onkeydown: event => {
        const next = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: columns.length - 1}[event.key];
        if (hits[next]) {
          hits[index].setAttribute('tabindex', -1);
          hits[next].setAttribute('tabindex', 0);
          hits[next].focus();
        } else if (event.key === 'Enter') open();
        else return;
        event.preventDefault();
      }});
  });
  root.append(...hits);
  return root;
}

export function chart() {
  const data = state.report.chart;
  const series = seriesOf(data.columns);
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
    el('figcaption', null, el('div', null, el('h2', null, `Hours per ${data.unit}`), el('p', {class: 'muted'}, 'Rounded time by project')),
      el('div', {class: 'legend'}, series.map(({label, color}) => {
        const key = el('span', {class: 'swatch'});
        key.style.background = color;
        return el('span', null, key, label);
      }))),
    el('div', {class: 'plot-area'}, plot, tip));
}
