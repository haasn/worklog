import {shade} from './colors.js';
import {el, restoreFocus} from './dom.js';

let current;

export const popoverOpen = () => !!current?.matches(':popover-open');

export function closePopover() {
  if (popoverOpen()) current.hidePopover();
}

/**
 * Show content next to an element until a click elsewhere, Escape or closePopover().
 *
 * `room` is the height in pixels which it may still grow to.
 */
export function openPopover(anchor, content, {label, onclose, className = '', role = 'dialog', room = 0} = {}) {
  const box = anchor.getBoundingClientRect();  // The anchor may be in the open one.
  closePopover();
  const node = el('div', {class: className ? `popover ${className}` : 'popover', popover: 'auto', role, 'aria-label': label}, content);
  // A popover inside a modal must remain in its subtree to be interactive.
  const dialog = anchor.closest('dialog');
  (dialog ?? document.body).append(node);
  node.showPopover({source: anchor});
  current = node;
  const size = node.getBoundingClientRect();
  node.style.left = `${Math.max(8, Math.min(box.left, innerWidth - size.width - 8))}px`;
  const below = innerHeight - box.bottom - 12;
  const above = box.top - 12;
  if (Math.max(size.height, room) <= below || below >= above) {
    node.style.top = `${box.bottom + 4}px`;
    node.style.maxHeight = `${Math.max(0, below)}px`;
  } else {
    node.style.bottom = `${innerHeight - box.top + 4}px`;
    node.style.maxHeight = `${above}px`;
  }
  node.addEventListener('toggle', event => {
    if (event.newState !== 'closed') return;
    const active = document.activeElement;
    const focused = node.contains(active) || active === document.body || active === dialog;
    node.remove();
    if (current === node) {
      current = undefined;
      if (focused) restoreFocus(anchor);
    }
    onclose?.();
  });
  return node;
}

let count = 0;

/**
 * Choose from a searchable list of {label, detail, color, heading, pick}.
 *
 * `items` is a list, or a function which searches for a text. `create` turns a
 * text without an exact match into another item. Instead of `pick`, `open`
 * returns another {title, items, create} to choose from next. The current
 * choice is `checked`, and one which is `unlikely` is never preselected by itself.
 * `path` lists such levels to start below, from which one can go back.
 */
export function openPicker(anchor, {items, create, path = [], placeholder = 'Search…', label = placeholder}) {
  const id = `picker-${++count}`;
  let shown = [];
  let active = 0;
  const levels = [];  // The ones to go back to.
  let generation = 0;
  let timer;
  const list = el('ul', {id, role: 'listbox', class: 'picker-list', 'aria-label': label});
  const title = el('span');
  const back = el('button', {type: 'button', class: 'quiet picker-back', hidden: true, onclick: () => { goBack(); input.focus(); }}, '‹ ', title);
  const input = el('input', {
    type: 'text', role: 'combobox', autocomplete: 'off', spellcheck: 'false', placeholder, 'aria-label': label,
    'aria-controls': id, 'aria-expanded': 'true', 'aria-autocomplete': 'list',
    oninput: () => {
      generation++;
      clearTimeout(timer);
      timer = setTimeout(update, typeof items === 'function' ? 120 : 0);
    },
    onkeydown: async event => {
      if (event.isComposing) return;
      if (event.key === 'ArrowDown') move(active + 1);
      else if (event.key === 'ArrowUp') move(active - 1);
      else if (levels.length && !input.value && ['Backspace', 'ArrowLeft'].includes(event.key)) goBack();
      else if (!input.value && event.key === 'ArrowRight' && shown[active]?.open) choose(shown[active]);
      else if (event.key === 'Enter') {
        event.preventDefault();
        clearTimeout(timer);
        if (await update(active) && node.matches(':popover-open')) choose(shown[active]);
        return;
      } else return;
      event.preventDefault();
    },
  });
  const node = openPopover(anchor, [back, input, list], {label, className: 'picker', room: 380, onclose: () => { generation++; clearTimeout(timer); }});

  function choose(item) {
    if (!item) return;
    if (item.open) {
      enter(item.open());
      input.focus();
      return;
    }
    closePopover();
    item.pick();
  }

  const goBack = () => show(levels.pop());

  function enter(level) {
    levels.push({items, create, title: title.textContent});
    show(level);
  }

  function show(level) {
    ({items, create} = level);
    title.textContent = level.title;
    back.hidden = !levels.length;
    back.setAttribute('aria-label', `Back from ${level.title}`);
    input.value = '';
    searched = undefined;
    clearTimeout(timer);
    update();
  }

  function move(index) {
    if (!shown.length) return;
    active = (index + shown.length) % shown.length;
    list.querySelectorAll('[role=option]').forEach((row, number) => {
      row.setAttribute('aria-selected', String(number === active));
      if (number === active) {
        input.setAttribute('aria-activedescendant', row.id);
        row.scrollIntoView({block: 'nearest'});
      }
    });
  }

  let searched;
  async function update(index) {
    const text = input.value.trim();
    if (text === searched) return true;
    const search = text.toLowerCase();
    const request = ++generation;
    let found;
    try {
      found = typeof items === 'function' ? await items(text) :
        items.filter(item => !search || item.label.toLowerCase().includes(search));
    } catch (error) {
      if (request === generation) {
        searched = undefined;
        shown = [];
        input.removeAttribute('aria-activedescendant');
        list.replaceChildren(el('li', {class: 'picker-empty'}, error.message));
      }
      return;
    }
    if (request !== generation) return;
    searched = text;
    shown = found.slice();
    const created = text && !found.some(item => item.label.toLowerCase() === search) && create?.(text);
    if (created) shown.push(created);
    list.replaceChildren(...shown.flatMap((item, number) => [
      item.heading && item.heading !== shown[number - 1]?.heading && el('li', {class: 'picker-heading', role: 'presentation'}, item.heading),
      el('li', {id: `${id}-${number}`, role: 'option', 'aria-selected': 'false', class: item.checked ? 'checked' : null,
        title: item.label, onclick: () => choose(item), onpointermove: () => { if (active !== number) move(number); }},
      item.color !== undefined && dot(item.color), el('span', {class: 'picker-label'}, item.label, item.below && el('small', null, item.below)),
      item.detail != null && el('small', null, item.detail), item.open && el('span', {class: 'muted', 'aria-hidden': 'true'}, '›')),
    ]).filter(Boolean), ...(shown.length ? [] : [el('li', {class: 'picker-empty'}, 'Nothing found')]));
    if (search) index ??= 0;
    index ??= shown.indexOf(shown.find(item => item.checked) ?? shown.find(item => !item.unlikely) ?? shown[0]);
    if (shown.length) move(Math.min(index, shown.length - 1));
    else input.removeAttribute('aria-activedescendant');
    return true;
  }
  if (path.length) path.forEach(enter);
  else update();
  input.focus();
}

export function dot(color) {
  const node = el('span', {class: 'dot', 'aria-hidden': 'true'});
  node.style.background = shade(color);
  return node;
}
