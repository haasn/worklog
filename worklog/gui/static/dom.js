/** Open a web page in a new tab. The address comes from recorded data, so only allow web pages. */
export const external = (url, ...content) => /^https?:\/\//.test(url)
  ? el('a', {href: url, target: '_blank', rel: 'noopener noreferrer'}, content) : content;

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

export function restoreFocus(anchor) {
  const key = anchor?.dataset?.focus;
  const target = anchor?.isConnected ? anchor : key ? document.querySelector(`[data-focus="${CSS.escape(key)}"]`) : null;
  target?.focus({preventScroll: true});
}

export function svg(tag, attrs, ...children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'fill') node.style.fill = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}
