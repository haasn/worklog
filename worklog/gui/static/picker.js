import {shade} from './colors.js';
import {el} from './dom.js';

let current;

export const popoverOpen = () => !!current;

export function closePopover() {
  if (current?.matches(':popover-open')) current.hidePopover();
}

/** Show content next to an element until a click elsewhere, Escape or closePopover(). */
export function openPopover(anchor, content, {label, onclose} = {}) {
  const box = anchor.getBoundingClientRect();  // The anchor may be in the open one.
  closePopover();
  const key = anchor.dataset.focus;
  const node = el('div', {class: 'popover', popover: 'auto', role: 'dialog', 'aria-label': label}, content);
  // Everything outside of a modal dialog is inert.
  (anchor.closest('dialog') ?? document.body).append(node);
  node.showPopover();
  current = node;
  const size = node.getBoundingClientRect();
  node.style.left = `${Math.max(8, Math.min(box.left, innerWidth - size.width - 8))}px`;
  const below = innerHeight - box.bottom - 12;
  if (size.height <= below || below >= box.top) {
    node.style.top = `${box.bottom + 4}px`;
    node.style.maxHeight = `${below}px`;
  } else {
    node.style.bottom = `${innerHeight - box.top + 4}px`;
    node.style.maxHeight = `${box.top - 12}px`;
  }
  node.addEventListener('toggle', event => {
    if (event.newState !== 'closed') return;
    const focused = node.contains(document.activeElement) || document.activeElement === document.body;
    node.remove();
    if (current === node) {
      current = undefined;
      // A change may have replaced the element.
      if (focused) (anchor.isConnected ? anchor : key && document.querySelector(`[data-focus="${CSS.escape(key)}"]`))?.focus();
    }
    onclose?.();
  });
  return node;
}

let count = 0;

/**
 * Choose from a searchable list of {label, detail, color, heading, code, pick}.
 *
 * `items` is a list, or a function which searches for a text. `create` turns a
 * text without an exact match into another item.
 */
export function openPicker(anchor, {items, create, placeholder = 'Search…', label = placeholder, header}) {
  const id = `picker-${++count}`;
  let shown = [];
  let active = 0;
  let generation = 0;
  let timer;
  const list = el('ul', {id, role: 'listbox', class: 'picker-list', 'aria-label': label});
  const input = el('input', {
    type: 'text', role: 'combobox', autocomplete: 'off', spellcheck: 'false', placeholder, 'aria-label': label,
    'aria-controls': id, 'aria-expanded': 'true', 'aria-autocomplete': 'list',
    oninput: () => {
      clearTimeout(timer);
      timer = setTimeout(update, typeof items === 'function' ? 120 : 0);
    },
    onkeydown: async event => {
      if (event.isComposing) return;
      if (event.key === 'ArrowDown') move(active + 1);
      else if (event.key === 'ArrowUp') move(active - 1);
      else if (event.key === 'Enter') {
        clearTimeout(timer);
        await update(active);
        choose(shown[active]);
      } else return;
      event.preventDefault();
    },
  });
  const node = openPopover(anchor, [header && el('div', {class: 'picker-header'}, header), input, list], {label, onclose: () => { generation++; clearTimeout(timer); }});
  node.classList.add('picker');

  function choose(item) {
    if (!item) return;
    closePopover();
    item.pick();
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
  async function update(index = 0) {
    const text = input.value.trim();
    if (text === searched) return;
    const search = text.toLowerCase();
    const request = ++generation;
    let found;
    try {
      found = typeof items === 'function' ? await items(text) :
        items.filter(item => !search || item.label.toLowerCase().includes(search));
    } catch (error) {
      if (request === generation) {
        shown = [];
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
      item.color !== undefined && dot(item.color), el('span', {class: 'picker-label'}, item.code ? el('code', null, item.label) : item.label),
      item.detail != null && el('small', null, item.detail)),
    ]).filter(Boolean), ...(shown.length ? [] : [el('li', {class: 'picker-empty'}, 'Nothing found')]));
    move(Math.min(index, shown.length - 1));
  }
  update();
  input.focus();
}

export function dot(color) {
  const node = el('span', {class: 'dot', 'aria-hidden': 'true'});
  node.style.background = shade(color);
  return node;
}
