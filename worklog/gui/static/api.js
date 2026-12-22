import {el} from './dom.js';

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

export const post = (path, body) => api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});

export function downloadSummary(summary) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(summary, null, 2) + '\n'], {type: 'application/json'}));
  const link = el('a', {href: url, download: `worklog-${summary.period.start?.slice(0, 10) ?? 'all'}.json`});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
