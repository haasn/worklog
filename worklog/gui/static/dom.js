export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs ?? {})) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child != null && child !== false) node.append(child);
  }
  return node;
}

export function option(value, label, selected = false) {
  return el('option', {value, selected}, label);
}

export function empty(title, text) {
  return el('div', {class: 'empty'}, el('strong', null, title), text && el('p', null, text));
}
