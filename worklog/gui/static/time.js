export function duration(seconds) {
  if (!Number.isFinite(seconds)) return '—';
  if (seconds === 0) return '0m';
  if (seconds < 1) return '<1s';
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const rest = Math.floor(seconds) % 60;
  return [hours && `${hours}h`, minutes && `${minutes}m`, rest && `${rest}s`].filter(Boolean).join(' ');
}

const clocks = new Map();

function clock(timezone) {
  if (!clocks.has(timezone)) clocks.set(timezone, {
    date: new Intl.DateTimeFormat('en-CA', {timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit'}),
    dayTime: new Intl.DateTimeFormat(undefined, {timeZone: timezone, dateStyle: 'medium', timeStyle: 'short'}),
    time: new Intl.DateTimeFormat(undefined, {timeZone: timezone, hour: 'numeric', minute: '2-digit'}),
    offset: new Intl.DateTimeFormat(undefined, {timeZone: timezone, timeZoneName: 'shortOffset'}),
  });
  return clocks.get(timezone);
}

export function localDate(value, timezone) {
  return clock(timezone).date.format(value);
}

export function timeLabel(value, timezone, includeDay = false) {
  const {dayTime, time} = clock(timezone);
  return (includeDay ? dayTime : time).format(new Date(value));
}

export function sessionTimes(session, timezone) {
  const start = localDate(new Date(session.start), timezone);
  const end = localDate(new Date(session.end), timezone);
  const formatter = clock(timezone).offset;
  const offset = value => formatter.formatToParts(new Date(value)).find(part => part.type === 'timeZoneName').value;
  const startOffset = offset(session.start);
  const endOffset = offset(session.end);
  const days = Math.round((Date.parse(end) - Date.parse(start)) / 86_400_000);
  const showOffsets = startOffset !== endOffset;
  return `${timeLabel(session.start, timezone)}${showOffsets ? ` ${startOffset}` : ''} – ${timeLabel(session.end, timezone)}${days ? ` (+${days}d)` : ''}${showOffsets ? ` ${endOffset}` : ''}`;
}

export function dayStart(utcMidnight, timezone) {
  const date = new Date(utcMidnight).toISOString().slice(0, 10);
  const day = 86_400_000;
  let left = utcMidnight - day;
  let right = utcMidnight + day;
  // Find the local date boundary rather than assuming every day lasts 24 hours.
  while (right - left > 1) {
    const middle = Math.floor((left + right) / 2);
    if (localDate(middle, timezone) < date) left = middle;
    else right = middle;
  }
  return right;
}

/** Format a duration for display, to the minute. */
export function hours(seconds) {
  const minutes = Math.round(seconds / 60);
  if (!minutes) return seconds > 0 ? '<1m' : '0h';
  const whole = Math.floor(minutes / 60);
  return [whole && `${whole}h`, minutes % 60 && `${minutes % 60}m`].filter(Boolean).join(' ');
}

/** Local `YYYY-MM-DDTHH:MM`, as used by time inputs and accepted by the server. */
export function localTime(value, timezone) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).formatToParts(new Date(value)).map(({type, value: text}) => [type, text]));
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

export function addDays(date, days) {
  return new Date(Date.parse(date) + days * 86_400_000).toISOString().slice(0, 10);
}

export function formatDate(date, options) {
  return new Intl.DateTimeFormat(undefined, {timeZone: 'UTC', ...options}).format(new Date(date));
}
