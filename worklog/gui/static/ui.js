import {el, restoreFocus} from './dom.js';
import {dot, openPopover} from './picker.js';

export function showDialog({label, content, className = '', onclose}) {
  const previous = document.activeElement;
  const dialog = el('dialog', {class: className || null, 'aria-label': label, closedby: 'any', onclose: event => {
    dialog.remove();
    if (document.activeElement === document.body) restoreFocus(previous);
    onclose?.(event);
  }}, content);
  // Native light dismissal can close both layers on one click. Re-enable the
  // dialog's backdrop dismissal after the popover finishes closing.
  dialog.addEventListener('beforetoggle', event => {
    if (event.newState === 'open' && event.target.matches('[popover]')) dialog.setAttribute('closedby', 'closerequest');
  }, true);
  dialog.addEventListener('toggle', event => {
    if (event.newState === 'closed' && event.target.matches('[popover]') && !dialog.querySelector(':popover-open')) {
      dialog.setAttribute('closedby', 'any');
    }
  }, true);
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

export function showSheet({label, content, className = '', action, compact = false,
  submitClass = 'primary', cancelAttrs, onsubmit, onclose}) {
  const close = () => dialog.close();
  const spacer = el('span', {class: 'spacer'});
  const submit = el('button', {type: 'submit', class: submitClass}, action);
  const form = el('form', {onsubmit: event => { event.preventDefault(); onsubmit(dialog, submit); }},
    el(compact ? 'div' : 'header', {class: compact ? 'dialog-header row' : 'dialog-header'}, el('h2', null, label),
      compact && [spacer, el('button', {type: 'button', class: 'quiet', 'aria-label': 'Close', onclick: close}, '×')]),
    el('div', {class: 'dialog-body'}, content),
    el(compact ? 'div' : 'footer', {class: compact ? 'dialog-footer actions' : 'dialog-footer'}, !compact && spacer,
      el('button', {...cancelAttrs, type: 'button', onclick: close}, 'Cancel'), submit));
  const dialog = showDialog({label, content: form, className: `sheet ${className}`.trimEnd(), onclose});
  return {dialog, submit};
}

export function heading(title, count, ...actions) {
  return el('div', {class: 'section-heading'}, el('h2', null, title),
    count != null && count !== '' && el('span', {class: 'count muted'}, count),
    actions.length > 0 && el('div', {class: 'actions'}, actions));
}

export function dropdown({label, items, value, onchange}) {
  let menu;
  const trigger = el('button', {type: 'button', class: 'dropdown', 'aria-haspopup': 'menu', 'aria-expanded': 'false', disabled: !items.length,
    onclick: () => menu?.matches(':popover-open') ? menu.hidePopover() : open(),
    onkeydown: event => {
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      event.preventDefault();
      open(event.key === 'ArrowDown' ? 0 : items.length - 1);
    }});

  function render() {
    const selected = items.find(item => item.value === value);
    trigger.replaceChildren(...itemContent(selected ?? {label}));
    trigger.setAttribute('aria-label', selected ? `${label}: ${selected.label}` : label);
  }

  function itemContent(item) {
    return [...(item.color === undefined ? [] : [dot(item.color)]), el('span', null, item.label)];
  }

  function open(index = items.findIndex(item => item.value === value)) {
    if (menu?.matches(':popover-open') || !items.length) return;
    const options = items.map(item => el('button', {type: 'button', role: 'menuitemradio', tabindex: -1,
      'aria-checked': String(item.value === value), onclick: () => {
        node.hidePopover();
        if (item.value === value) return;
        value = item.value;
        render();
        onchange(value);
      }}, itemContent(item)));
    const node = openPopover(trigger, options, {label, className: 'dropdown-menu', role: 'menu', onclose: () => {
      if (menu === node) {
        menu = undefined;
        trigger.setAttribute('aria-expanded', 'false');
      }
    }});
    menu = node;
    trigger.setAttribute('aria-expanded', 'true');
    options[Math.max(0, index)].focus();
    node.addEventListener('keydown', event => {
      if (event.key === 'Tab') {
        // Let Tab move relative to the trigger before removing the menu.
        setTimeout(() => { if (node.matches(':popover-open')) node.hidePopover(); }, 0);
        return;
      }
      const current = options.indexOf(event.target);
      const next = {ArrowDown: (current + 1) % options.length, ArrowUp: (current + options.length - 1) % options.length,
        Home: 0, End: options.length - 1}[event.key];
      if (next === undefined) return;
      event.preventDefault();
      options[next].focus();
    });
  }

  render();
  return trigger;
}
