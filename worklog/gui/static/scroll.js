/** Remember how far lists are scrolled, which are the elements with a `data-scroll`, to restore it once they are rendered again. */
const kept = new Map();
/** Lists which are still too short. */
const waiting = new WeakMap();

const lists = root => root.querySelectorAll('[data-scroll]');

/** Remember the positions on a page, which has a unique key. */
export function keepScroll(root, key) {
  if (!kept.has(key)) kept.set(key, new Map());
  for (const node of lists(root)) kept.get(key).set(node.dataset.scroll, waiting.get(node) ?? node.scrollTop);
}

function scrollTo(node, top) {
  node.scrollTop = top;
  if (node.scrollTop < Math.floor(top)) waiting.set(node, top);
  else waiting.delete(node);
}

export function restoreScroll(root, key) {
  for (const node of lists(root)) {
    const top = kept.get(key)?.get(node.dataset.scroll);
    if (top !== undefined && top !== node.scrollTop) scrollTo(node, top);
  }
}

/** Continue after more of a list was rendered. */
export function resumeScroll(node) {
  if (waiting.has(node)) scrollTo(node, waiting.get(node));
}

export function resetScroll(node) {
  waiting.delete(node);
  node.scrollTop = 0;
}

// Do not go back once somebody scrolls.
for (const type of ['wheel', 'touchmove', 'keydown', 'pointerdown']) {
  window.addEventListener(type, event => waiting.delete(event.target.closest?.('[data-scroll]')), {capture: true, passive: true});
}
