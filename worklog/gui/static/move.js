import {el} from './dom.js';
import {editLabel} from './labels.js';
import {updateTask} from './patterns.js';
import {dot} from './picker.js';
import {edit, isWithin, keepSelected, pathOf, projectOf, selected, state, tint} from './state.js';

const START = 5; // How far to move before it is no longer a click, in pixels.
const EDGE = 32; // How close to the edge the list scrolls.
const HOLD = 600; // How long to stay on a closed section to open it, in ms.

const byId = id => state.report?.tasks.find(row => row.id === id);

/**
 * Move tasks by dragging them in a list, which can be rendered again at any time. Its nodes have the ID of
 * a task in `data-task`, or in `data-add` that of the one to add to, which is empty for the top level.
 * `expand` opens the section of a task.
 */
export function moveTasks(container, expand) {
  let drag = null;

  const list = () => container.querySelector('.sidebar-shortcuts');
  const nodes = () => [...container.querySelectorAll('.nav-node')];

  /** Find what is under the pointer. Everything below the last node is the top level. */
  function hit({x, y}) {
    const box = list().getBoundingClientRect();
    if (x < box.left || x > box.right || y < box.top || y > box.bottom) return null;
    const all = nodes();
    return all.find(node => y < node.getBoundingClientRect().bottom + 1) ?? all.findLast(node => node.dataset.add === '');
  }

  /** Return the parent which a node stands for, null for the top level, or nothing if the task can't go there. */
  function parentAt(node) {
    const row = byId(drag.id);
    const id = node?.dataset.task ?? node?.dataset.add;
    if (!row || id === undefined) return undefined;
    if (!id) return row.parent == null ? undefined : null;
    const parent = byId(id);
    return !parent || parent.id === row.parent || isWithin(parent, row) || !projectOf(parent) || pathOf(parent).some(({archived}) => archived) ? undefined : parent;
  }

  function update() {
    const node = hit(drag);
    drag.parent = parentAt(node);
    for (const other of nodes()) {
      other.classList.toggle('nav-target', other === node && drag.parent !== undefined);
      other.classList.toggle('nav-moving', other.dataset.task === drag.id);
    }
    drag.label.style.transform = `translate(${drag.x + 12}px, ${drag.y + 12}px)`;
    const closed = node?.querySelector('[aria-expanded="false"]') && node.dataset.task !== drag.id ? node.dataset.task : undefined;
    if (closed === drag.closed) return;
    clearTimeout(drag.timer);
    drag.closed = closed;
    if (closed) drag.timer = setTimeout(() => { expand(closed); update(); }, HOLD);
  }

  function scroll() {
    const box = list().getBoundingClientRect();
    const speed = Math.max(0, drag.y - box.bottom + EDGE) - Math.max(0, box.top + EDGE - drag.y);
    if (speed) {
      list().scrollTop += Math.min(EDGE, Math.max(-EDGE, speed)) / 3;
      update();
    }
    drag.frame = requestAnimationFrame(scroll);
  }

  function start() {
    const row = byId(drag.id);
    if (!row) return stop();
    drag.label = el('div', {class: 'nav-drag'}, dot(tint(row)), row.name);
    document.body.append(drag.label);
    document.documentElement.classList.add('moving-task');
    drag.frame = requestAnimationFrame(scroll);
  }

  function stop() {
    clearTimeout(drag.timer);
    cancelAnimationFrame(drag.frame);
    drag.label?.remove();
    document.documentElement.classList.remove('moving-task');
    for (const node of nodes()) node.classList.remove('nav-target', 'nav-moving');
    drag = null;
  }

  /** The link would otherwise open if the pointer is still on it. */
  function ignoreClick() {
    const ignore = event => { event.preventDefault(); event.stopPropagation(); };
    window.addEventListener('click', ignore, {capture: true, once: true});
    setTimeout(() => window.removeEventListener('click', ignore, true));
  }

  function drop(row, parent) {
    if (!parent) return editLabel(row, null);
    expand(parent.id);
    // Links can name a task by its path, which changes.
    const current = selected();
    const goBack = current && keepSelected(current.id);
    edit(`Moved ${row.name} to ${parent.name}`, updateTask(row.id, () => ({parent: parent.id}))).catch(() => goBack?.());
  }

  container.addEventListener('pointerdown', event => {
    const id = event.target.closest('.nav-item')?.closest('[data-task]')?.dataset.task;
    if (drag || !id || event.pointerType === 'touch' || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    drag = {id, from: [event.clientX, event.clientY], pointer: event.pointerId};
  });
  window.addEventListener('pointermove', event => {
    if (!drag || drag.cancelled || event.pointerId !== drag.pointer) return;
    [drag.x, drag.y] = [event.clientX, event.clientY];
    if (!drag.label) {
      if (Math.hypot(drag.x - drag.from[0], drag.y - drag.from[1]) < START) return;
      start();
    }
    if (drag) update();
  });
  window.addEventListener('pointerup', event => {
    if (!drag || event.pointerId !== drag.pointer) return;
    if (drag.label || drag.cancelled) ignoreClick();
    // The report may have been loaded again since the pointer last moved.
    if (drag.label) update();
    const [row, parent] = [byId(drag.id), drag.parent];
    stop();
    if (row && parent !== undefined) drop(row, parent);
  });
  window.addEventListener('pointercancel', () => drag && stop());
  window.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !drag?.label) return;
    event.preventDefault();
    event.stopPropagation();
    const {pointer} = drag;
    stop();
    // Until the button is released.
    drag = {pointer, cancelled: true};
  }, true);
}
