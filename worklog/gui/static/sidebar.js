/** Let the sidebar be resized. The width in rem is only remembered in this browser. */
const KEY = 'sidebar-width';
const [LEAST, USUAL, MOST] = [14, 18, 32];
const handle = document.getElementById('sidebar-edge');
let width = USUAL;

function resize(value) {
  width = Math.min(MOST, Math.max(LEAST, value));
  document.documentElement.style.setProperty('--sidebar-width', `${width}rem`);
  handle.setAttribute('aria-valuenow', String(Math.round(width)));
}

function save() {
  if (width === USUAL) localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, String(width));
}

handle.setAttribute('aria-valuemin', String(LEAST));
handle.setAttribute('aria-valuemax', String(MOST));
handle.addEventListener('pointerdown', event => {
  if (event.button) return;
  event.preventDefault();
  handle.setPointerCapture(event.pointerId);
});
handle.addEventListener('pointermove', event => {
  if (handle.hasPointerCapture(event.pointerId)) resize(event.clientX / parseFloat(getComputedStyle(document.documentElement).fontSize));
});
handle.addEventListener('lostpointercapture', save);
handle.addEventListener('dblclick', () => { resize(USUAL); save(); });
handle.addEventListener('keydown', event => {
  const next = {ArrowLeft: width - 1, ArrowRight: width + 1, Home: LEAST, End: MOST}[event.key];
  if (next === undefined) return;
  event.preventDefault();
  resize(next);
  save();
});
resize(Number(localStorage.getItem(KEY)) || USUAL);
