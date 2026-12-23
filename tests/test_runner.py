import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from worklog.config import SOURCES, Config
from worklog.importers import Batch
from worklog.journal import Journal, events
from worklog.runner import read_state, run


class Fixture:
    def poll(self, machine, cursor):
        if cursor is None:
            yield Batch([], {'offset': 1})
        yield Batch([dict(v=1, machine=machine, ts='2026-01-01T00:00:00Z',
                          source='fixture', type='test', id='1')], {'offset': 2})


class RunnerTest(unittest.TestCase):
    def test_interrupted_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(SOURCES, fixture=Fixture):
            root = Path(tmp)
            config = Config(root, 'test', {'fixture': {}})
            journal = Journal(root / 'activity', config.machine)
            state = root / 'state/fixture.json'
            append = journal.append

            def interrupted(batch):
                result = append(batch)
                if batch:
                    raise RuntimeError('interrupted after write')
                return result

            with patch.object(journal, 'append', interrupted), self.assertRaises(RuntimeError):
                run(config, 'fixture', journal)
            self.assertEqual(read_state(state)['cursor'], {'offset': 1})
            self.assertEqual(len(events(root / 'activity')), 1)
            self.assertEqual(run(config, 'fixture', journal), {'duplicate': 1})
            self.assertEqual(read_state(state)['cursor'], {'offset': 2})
            self.assertNotIn('error', read_state(state))

    def test_new_revision_or_selection_replays_once(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(SOURCES, fixture=Fixture):
            config = Config(Path(tmp), 'test', {'fixture': {}})
            journal = Journal(Path(tmp) / 'activity', config.machine)
            cursors = []
            poll = Fixture.poll

            def recorded(self, machine, cursor):
                cursors.append(cursor)
                return poll(self, machine, cursor)

            with patch.object(Fixture, 'poll', recorded):
                run(config, 'fixture', journal)
                with patch.object(Fixture, 'revision', 2, create=True):
                    run(config, 'fixture', journal)
                    run(config, 'fixture', journal)
                    with patch.object(Fixture, 'selection', ['demo'], create=True):
                        run(config, 'fixture', journal)
                        run(config, 'fixture', journal)
            self.assertEqual(cursors, [None, None, {'offset': 2}, None, {'offset': 2}])
