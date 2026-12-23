import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from worklog.importers.firefox import Firefox


class FirefoxTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'places.sqlite'
        # Firefox holds the lock, with recent visits only in the write-ahead log.
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA journal_mode = WAL; PRAGMA locking_mode = EXCLUSIVE;
            CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT);
            CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, place_id INTEGER, visit_date INTEGER, visit_type INTEGER);
        """)

    def visit(self, url, title=None, date=1_700_000_000_123_456, kind=1):
        place = self.db.execute('INSERT INTO moz_places (url, title) VALUES (?, ?)', (url, title)).lastrowid
        self.db.execute('INSERT INTO moz_historyvisits (place_id, visit_date, visit_type) VALUES (?, ?, ?)', (place, date, kind))

    def poll(self, cursor=None):
        batches = list(Firefox(str(self.path), match='demo', ignore='login').poll('desktop', cursor))
        return [event for batch in batches for event in batch.events], batches[-1].cursor if batches else cursor

    def test_only_matching_visits_are_recorded_without_their_query(self):
        self.visit('https://user:pass@example.org/demo/?token=x#y', 'Page')
        self.visit('https://example.org/other', 'private')
        self.visit('https://example.org/login?to=demo')
        self.visit('https://example.org/', 'About demo')
        self.visit('https://example.org/demo/frame', kind=8)
        self.visit('file:///home/me/demo')
        self.visit('javascript://[demo')
        events, cursor = self.poll()
        self.assertEqual([event['data'] for event in events], [
            {'page': 'example.org/demo', 'page_title': 'Page'}, {'page': 'example.org', 'page_title': 'About demo'}])
        self.assertEqual(self.poll(cursor), ([], cursor))

    def test_projects_select_pages_by_what_is_recorded(self):
        for url, title in (('https://a.org/x', 'Other'), ('https://b.org/', 'About a.org'), ('https://b.org/x', 'Topic'),
                           ('https://b.org/?q=topic', None), ('https://a.org/login', 'Topic')):
            self.visit(url, title)
        firefox = Firefox(str(self.path), ignore='login')
        with self.assertRaisesRegex(ValueError, 'in a project'):
            list(firefox.poll('desktop', None))
        firefox.use_patterns([('data.page', re.compile(r'^a\.org')), (None, re.compile('^topic', re.IGNORECASE)),
                              ('project', re.compile('b'))])
        batch, = firefox.poll('desktop', None)
        self.assertEqual([event['data']['page'] for event in batch.events], ['a.org/x', 'b.org/x'])

    def test_a_synced_copy_is_the_same_visit(self):
        self.visit('https://demo.org/')
        (first,), cursor = self.poll()
        self.visit('https://demo.org/', date=1_700_000_000_123_000)
        (second,), _ = self.poll(cursor)
        self.assertEqual(first, second)
