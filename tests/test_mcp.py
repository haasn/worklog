import os
import sys
import unittest
from contextlib import asynccontextmanager
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from worklog.gui.api import dispatch
from worklog.journal import Journal

if find_spec('mcp') is not None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client


@unittest.skipUnless(find_spec('mcp') is not None, 'requires the MCP SDK')
class McpTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.env = {'XDG_CONFIG_HOME': str(base / 'config'), 'XDG_DATA_HOME': str(base / 'data'),
                    'WORKLOG_WRITABLE': str(base)}
        self.enterContext(patch.dict(os.environ, self.env))
        config = base / 'config/worklog/config.toml'
        config.parent.mkdir(parents=True)
        config.write_text('[report]\ntimezone = "UTC"\n[source.github]\nusername = "private-profile"\n')
        self.activity = base / 'data/worklog/activity'
        self.journal = Journal(self.activity, 'desktop')
        self.journal.append([self.event('first', '10:00'), self.event('second', '10:02')])

    @staticmethod
    def event(id, time):
        return {'v': 1, 'source': 'pi', 'id': id, 'machine': 'desktop', 'type': 'agent.prompt',
                'ts': f'2025-01-01T{time}:00Z', 'duration': 60, 'branch': 'feature',
                'data': {'prompt': 'example journal evidence'}}

    @asynccontextmanager
    async def client(self, *args):
        command = StdioServerParameters(command=sys.executable, args=['-m', 'worklog', 'mcp', *args], env=self.env,
                                        cwd=Path(__file__).resolve().parents[1])
        async with stdio_client(command) as (read, write), ClientSession(read, write) as session:
            initialized = await session.initialize()
            self.assertEqual(initialized.serverInfo.name, 'Worklog')
            yield session

    async def call(self, client, tool, error=None, **args):
        result = await client.call_tool(tool, args)
        if error is not None:
            self.assertTrue(result.isError, result)
            self.assertIn(error, result.content[0].text)
            return
        self.assertFalse(result.isError, result)
        self.assertIsInstance(result.structuredContent, dict)
        return result.structuredContent

    async def test_dashboard_and_stdio_share_the_review_workspace(self):
        async with self.client() as client:
            await self.check_dashboard_and_stdio(client)

    async def check_dashboard_and_stdio(self, client):
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        self.assertTrue(tools['list_sessions'].annotations.readOnlyHint)
        self.assertTrue(tools['edit_session'].annotations.destructiveHint)
        query = {'date': 'all'}
        project = await self.call(client, 'save_project', id='example', expected=None,
                                  project={'name': 'Example', 'patterns': {'pi.branch': '^feature$'}})
        before = dispatch('GET', '/api/report', query, {})
        row, = before['sessions']
        self.assertEqual(before['projects'][0]['id'], 'example')
        config = before['projects'][0]['config']
        await self.call(client, 'save_project', error='has changed', id='example', expected={},
                        project={'name': 'Example'})
        summary = await self.call(client, 'report_totals', query=query)
        self.assertNotIn('private-profile', str(summary))
        self.assertEqual(summary['totals'], before['summary']['totals'])
        preview = await self.call(client, 'preview_rules', patterns={'branch': '^feature$'}, projects=['example'])
        self.assertEqual(preview['count'], 2)
        await self.call(client, 'preview_rules', error='branch', patterns={'branch': '['})

        detail = await self.call(client, 'get_session', id=row['id'], limit=1)
        self.assertEqual((detail['total'], detail['next_offset']), (2, 1))
        self.assertIn(['data.prompt', 'example journal evidence'], detail['entries'][0]['attributes'])
        next_page = await self.call(client, 'get_session', id=row['id'], offset=detail['next_offset'])
        self.assertEqual(next_page['entries'][0]['ref'], ['pi', 'second'])
        self.assertEqual(next_page['revision'], detail['revision'])
        await self.call(client, 'get_session', error='greater than or equal', id=row['id'], limit=0)
        session = {key: detail[key] for key in ('id', 'revision')}

        task, = (await self.call(client, 'save_task', task={'name': 'Follow-up', 'projects': ['example']}))['saved']
        edit = {'op': 'label', 'sessions': [session], 'task_id': task['id']}
        await self.call(client, 'edit_session', error='has changed', edit=edit | {'project_id': 'missing'})
        old = self.activity / 'desktop/2025-01-01'
        evidence = old.read_bytes()
        saved = await self.call(client, 'edit_session', edit=edit | {'project_id': 'example'})
        dashboard = dispatch('GET', '/api/report', query, {})
        row, = dashboard['sessions']
        self.assertEqual(row['task_id'], task['id'])
        await self.call(client, 'undo_edit', handle=saved['undo_handle'])
        await self.call(client, 'undo_edit', error='unknown or expired', handle=saved['undo_handle'])
        self.assertEqual(old.read_bytes(), evidence)
        self.assertIsNone(dispatch('GET', '/api/report', query, {})['sessions'][0]['task_id'])

        dispatch('POST', '/api/edit/config', query, {'changes': [
            {'table': ['project', 'example'], 'value': config | {'name': 'Renamed'}, 'expected': config}]})
        renamed = await self.call(client, 'get_definition', kind='projects', id='example')
        self.assertEqual(renamed['name'], 'Renamed')
        await self.call(client, 'undo_edit', error='has changed', handle=project['undo_handle'])

    async def test_read_only(self):
        async with self.client('--read-only') as reader:
            tools = (await reader.list_tools()).tools
            self.assertTrue(tools)
            self.assertTrue(all(tool.annotations.readOnlyHint for tool in tools))
            await self.call(reader, 'save_task', error='Unknown tool', task={'name': 'Should not be saved'})

    async def test_stale_automatic_session(self):
        async with self.client() as writer:
            query = {'date': 'all'}
            row, = (await self.call(writer, 'list_sessions', query=query, status='unclaimed'))['sessions']
            detail = await self.call(writer, 'get_session', id=row['id'])
            ref = {key: detail[key] for key in ('id', 'revision')}
            self.journal.append([self.event('third', '10:03')])
            other, = dispatch('GET', '/api/report', query, {})['sessions']
            self.assertEqual(other['id'], ref['id'])
            await self.call(writer, 'edit_session', error='review it again',
                            edit={'op': 'exclude', 'sessions': [ref], 'excluded': True})
            self.assertEqual(dispatch('GET', '/api/report', query, {})['sessions'][0]['status'], 'unclaimed')
