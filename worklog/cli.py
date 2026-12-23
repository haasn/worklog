import argparse
import json
import re
import sys
from contextlib import nullcontext
from datetime import UTC, date, datetime
from fnmatch import fnmatchcase

from .config import SOURCES, Config, configure, load_profiles, set_enabled
from .credentials import AUTH_SOURCES, configure_token
from .journal import Journal, events
from .runner import locked, read_state, run


def date_prefix(value):
    try:
        if not re.fullmatch(r'[0-9]{4}(-[0-9]{2}){0,2}', value):
            raise ValueError
        date.fromisoformat(value + '-01' * (2 - value.count('-')))
    except ValueError:
        raise argparse.ArgumentTypeError('expected YYYY, YYYY-MM or YYYY-MM-DD') from None
    return value


def boundary(value):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        return stamp.astimezone(UTC).isoformat(timespec='microseconds').removesuffix('+00:00') + 'Z'
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError('expected an ISO date or timestamp') from None


def selector(value):
    field, sep, pattern = value.partition('=')
    if not sep or not all(field.split('.')):
        raise argparse.ArgumentTypeError('expected FIELD=PATTERN')
    return field, pattern


def matches(event, filters):
    for field, patterns in filters.items():
        value = event
        for key in field.split('.'):
            if not isinstance(value, dict) or key not in value:
                return False
            value = value[key]
        items = value if isinstance(value, list) else [value]
        if not any(fnmatchcase(str(item), pattern) for item in items
                   if not isinstance(item, (list, dict)) for pattern in patterns):
            return False
    return True


def parse_args(argv):
    parser = argparse.ArgumentParser(prog='worklog', description='Local activity journal')
    commands = parser.add_subparsers(dest='command', required=True)
    poll = commands.add_parser('import', help='poll a named source immediately or poll automatic sources that are due')
    poll.add_argument('source', nargs='?', choices=sorted(SOURCES),
                      help='poll this source regardless of its interval or automatic selection')
    poll.add_argument('--dry-run', action='store_true', help='preview counts without writing')
    poll.add_argument('--rescan', action='store_true', help='replay retained history for the named source')
    show = commands.add_parser('events', help='list observations across machines')
    show.add_argument('--date', type=date_prefix, help='UTC start date: YYYY, YYYY-MM or YYYY-MM-DD')
    show.add_argument('--after', type=boundary, help='start at or after ISO date/time (default UTC)')
    show.add_argument('--before', type=boundary, help='start before ISO date/time (default UTC)')
    filters = show.add_argument_group('case-sensitive shell patterns',
                                      'Repeat a field for alternatives; different fields must all match.')
    for field in ('source', 'machine', 'type', 'project', 'branch', 'device',
                  'data.cwd', 'data.program', 'data.category'):
        option = field.split('.')[-1]
        filters.add_argument('--' + option, dest='selectors', action='append', metavar='PATTERN',
                             type=lambda value, key=field: (key, value), help=f'match {field}')
    filters.add_argument('--where', dest='selectors', action='append', type=selector,
                         metavar='FIELD=PATTERN', help='match a field or list member, e.g. data.title_matches=mpv')
    status = commands.add_parser('status', help='show local importer health')
    sources = commands.add_parser('sources', help='list registered importers')
    settings = commands.add_parser('config', help='show or edit a source profile')
    settings.add_argument('source', choices=sorted(SOURCES))
    settings.add_argument('assignments', nargs='*', metavar='KEY=VALUE',
                          help='omit to show saved settings; e.g. interval=12h, enabled=true')
    enable = commands.add_parser('enable', help='include an existing profile in automatic imports')
    enable.add_argument('source', choices=sorted(SOURCES))
    disable = commands.add_parser('disable', help='only import this profile when named explicitly')
    disable.add_argument('source', choices=sorted(SOURCES))
    auth = commands.add_parser('auth', help='save an existing API token for a configured source')
    auth.add_argument('source', choices=sorted(AUTH_SOURCES))
    auth.add_argument('--token-file', metavar='PATH', help='read the token from an existing private file instead of prompting')
    report = commands.add_parser('report', help='summarize accounted journal activity')
    report.add_argument('--date', metavar='PERIOD', help='local YYYY, YYYY-MM, YYYY-MM-DD or all (default: current month)')
    report.add_argument('--after', metavar='YYYY-MM-DD', help='inclusive local start date')
    report.add_argument('--before', metavar='YYYY-MM-DD', help='exclusive local end date')
    report.add_argument('--group-by', metavar='DIMENSION[,DIMENSION...]', action='append',
                        help='group by year, month, day, project, task, branch, repository, source or machine '
                             '(default: project,task)')
    report.add_argument('--task', metavar='NAME', help='only this task, by name or ID, or none')
    report.add_argument('--where', dest='selectors', metavar='FIELD=VALUE', action='append', type=selector,
                        help='only sessions with a matching entry (* is a wildcard), or project=NAME for a single project')
    report.add_argument('--json', action='store_true', help='emit the versioned report as JSON')
    gui = commands.add_parser('gui', help='open the local reporting dashboard')
    gui.add_argument('--port', type=int, default=0, help='loopback port (default: choose an available port)')
    gui.add_argument('--no-browser', action='store_true', help='print the URL without opening a browser')
    mcp = commands.add_parser('mcp', help='serve the reporting workspace over MCP stdio')
    mcp.add_argument('--read-only', action='store_true', help='only expose review tools')
    for sub in (poll, show, status, sources, settings, enable, disable, auth):
        sub.add_argument('--json', action='store_true', help='emit JSON Lines')
    args = parser.parse_args(argv)
    if args.command == 'import' and args.rescan and args.source is None:
        poll.error('--rescan requires a source')
    if args.command == 'events' and args.after and args.before and args.after >= args.before:
        show.error('--after must be earlier than --before')
    return args


def _report(args):
    from .report.workspace import Workspace

    query = {key: value for key in ('date', 'after', 'before', 'task') if (value := getattr(args, key)) is not None}
    if args.group_by:
        query['group_by'] = ','.join(args.group_by)
    for key, pattern in args.selectors or ():
        if key in {'date', 'after', 'before', 'group_by'}:
            raise ValueError(f'--where does not accept {key!r}; use the report option instead')
        if key in query:
            raise ValueError(f'duplicate report filter: {key!r}')
        query[key] = pattern
    report = Workspace().report(query)['summary']
    if args.json:
        print(json.dumps(report, allow_nan=False))
    else:
        period = report['period']
        print(f"Report: {period['start'] or 'open start'} to {period['end_exclusive'] or 'open end'} "
              f"(exclusive), {period['timezone']}")
        columns = report['group_by']
        print(*columns, 'actual (s)', 'rounded (s)', 'sessions', sep='\t')
        for row in report['rows']:
            print(*(row['group'][key] or '—' for key in columns),
                  row['actual_seconds'], row['rounded_seconds'], row['session_count'], sep='\t')
        totals = report['totals']
        print(f"Total: {totals['actual_seconds']}s actual, {totals['rounded_seconds']}s rounded; "
              f"{totals['unassigned_seconds']}s without a task, {totals['conflict_seconds']}s conflict, "
              f"{totals['excluded_seconds']}s excluded, {totals['unclaimed_seconds']}s outside projects")
    return 0


def execute(args):
    if args.command == 'report':
        return _report(args)
    if args.command == 'mcp':
        try:
            from .mcp import serve
        except ModuleNotFoundError as exc:
            if exc.name != 'mcp':
                raise
            raise ValueError("MCP support requires the MCP Python SDK, such as the python3-mcp package on Fedora") from None
        serve(read_only=args.read_only)
        return 0
    if args.command == 'gui':
        from .gui.server import launch

        launch(args.port, open_browser=not args.no_browser)
        return 0

    def output(record, text):
        print(json.dumps(record, default=str) if args.json else text)

    def show_source(name, enabled):
        output({'name': name, 'enabled': enabled}, f'{name}: {"automatic" if enabled else "manual"}')

    if args.command == 'config':
        if args.assignments:
            configure(args.source, args.assignments)
        else:
            options = load_profiles().get(args.source)
            if options is None:
                raise ValueError(f'no profile for {args.source}')
            lines = [f'[source.{args.source}]']
            lines.extend(f'{key} = {json.dumps(value, ensure_ascii=False, default=str)}'
                         for key, value in options.items())
            output({'name': args.source, 'settings': options}, '\n'.join(lines))
        return 0

    config = Config.load()
    root = config.root / 'activity'
    if args.command == 'events':
        filters = {}
        for field, pattern in args.selectors or []:
            filters.setdefault(field, []).append(pattern)
        for event in events(root, args.date, after=args.after, before=args.before):
            if not matches(event, filters):
                continue
            label = ' '.join(event[k] for k in ('ts', 'machine', 'source', 'type', 'project', 'branch') if k in event)
            data = event.get('data', {})
            if 'project' not in event and 'cwd' in data:
                label += f" {data['cwd']}"
            repository = data.get('repository')
            number = data.get('item_number')
            if repository or number:
                if not repository and 'repository_id' in data:
                    repository = f"repo:{data['repository_id']}"
                label += f" {repository or ''}"
                if number:
                    merge_request = event['source'] == 'gitlab' and data.get('item_kind') == 'pull_request'
                    label += f"{'!' if merge_request else '#'}{number}"
            if 'duration' in event:
                label += f" {event['duration']}s"
            output(event, label)
        return 0
    if args.command in ('enable', 'disable'):
        active = args.command == 'enable'
        set_enabled(args.source, active)
        show_source(args.source, active)
        return 0
    if args.command == 'auth':
        instance = configure_token(args.source, args.token_file)
        output({'name': args.source, 'instance': instance, 'token_saved': True},
               f'{args.source}: token saved for {instance}; use import --dry-run to verify it')
        return 0
    if args.command == 'sources':
        for name in sorted(SOURCES):
            show_source(name, name in config.enabled)
        return 0
    if args.command == 'status':
        for name in dict.fromkeys((*config.options, *SOURCES)):
            path = config.root / 'state' / f'{name}.json'
            if name not in config.options and not path.exists():
                continue
            state = read_state(path)
            state.pop('cursor', None)
            if 'checkpoint' in state:
                age = datetime.now(UTC) - datetime.fromisoformat(state['checkpoint'])
                state['age_seconds'] = int(age.total_seconds())
            summary = ' '.join(f'{key}={value}' for key, value in state.items())
            output({'name': name, **state}, f'{name}: {summary or "never polled"}')
        return 0

    selected = [args.source] if args.source else list(config.enabled)
    if not selected:
        return 0
    failed = False
    journal = Journal(root, config.machine, args.dry_run)
    with nullcontext() if args.dry_run else locked(config.root):
        for name in selected:
            try:
                counts = run(config, name, journal, rescan=args.rescan, automatic=args.source is None)
            except Exception as exc:
                print(f'{name}: {exc}', file=sys.stderr)
                failed = True
                continue
            prefix = 'preview ' if args.dry_run else ''
            if counts is None:
                output({'name': name, 'dry_run': args.dry_run, 'skipped': 'interval'},
                       f'{prefix}{name}: skipped (interval not elapsed)')
                continue
            stats = {key: counts[key] for key in ('new', 'updated', 'duplicate')}
            summary = ', '.join(f'{value} {key}' for key, value in stats.items())
            output({'name': name, 'dry_run': args.dry_run, **stats}, f'{prefix}{name}: {summary}')
    return int(failed)


def main(argv=None):
    args = parse_args(argv)
    try:
        return execute(args)
    except (OSError, ValueError, OverflowError) as exc:
        print(f'worklog: {exc}', file=sys.stderr)
        return 1
