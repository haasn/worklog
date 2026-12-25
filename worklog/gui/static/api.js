export async function api(path, options) {
  const response = await fetch(path, options);
  let body;
  try {
    body = await response.json();
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error(`The server did not return JSON (${response.status}).`);
  }
  if (!response.ok) throw new Error(body.error || `Request failed (${response.status}).`);
  return body;
}

const texts = new WeakMap();
function serialize(body) {
  if (!texts.has(body)) texts.set(body, JSON.stringify(body));
  return texts.get(body);
}

/** Whether two responses are the same. Each is only serialized once, as they can be large. */
export const isSame = (left, right) => serialize(left) === serialize(right);

export const post = (path, body) => api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
