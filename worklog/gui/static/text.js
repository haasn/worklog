/** Count things, such as `1 entry` or `2 entries`. */
export const plural = (number, one, many) => `${number.toLocaleString()} ${number === 1 ? one : many}`;

export const countSessions = number => plural(number, 'session', 'sessions');

export const byName = (a, b) => a.name.localeCompare(b.name);

/** Say what a preview of some patterns found. */
export const describeMatches = (result, several = false) => `${several ? 'Together, they match' : 'Matches'} ${plural(result.count, 'entry', 'entries')}`;
