import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import preflight as pf


class Checks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base/'source'
        self.root.mkdir()

    def test_links_and_missing(self):
        target = self.base/'external'
        target.mkdir()
        (target/'model').write_bytes(b'abc')
        (self.root/'model').symlink_to(target/'model')
        (self.root/'lost').symlink_to(self.base/'missing')
        (self.root/'cycle').symlink_to(self.root)
        row, _ = pf.scan([(self.root,'private')],allowed=(target,))
        self.assertEqual((row['links'],row['linkedBytes'],row['brokenByRoot']), (3,3,{'1':1}))
        self.assertTrue(row['needsReview'])
        self.assertNotIn('private',str(row))
        row, _ = pf.scan([(self.root,'source'),(self.base/'missing','missing')])
        self.assertEqual((row['unavailable'],row['resolvedFiles']), (1,0))

    def test_database_and_ole(self):
        (self.root/'Thumbs.db').write_bytes(bytes.fromhex('d0cf11e0a1b11ae1'))
        path = self.root/'catalog.sqlite'
        with closing(sqlite3.connect(path)) as db:
            db.execute('pragma journal_mode=wal')
            db.execute('create table notes(x)')
            db.execute('insert into notes values (1)')
            db.commit()
            row, sample = pf.scan([(self.root,'sample')])
            self.assertEqual(row['databases'],1)
            before = pf.st.inventory(self.root)
            self.assertEqual(pf.drill({'db':sample['db']})['db']['checked'],1)
            self.assertEqual(pf.st.inventory(self.root),before)

    def test_restore_refuses_links_and_nonempty(self):
        note = self.root/'note.md'
        note.write_text('example')
        link = self.root/'link'
        link.symlink_to(note)
        with self.assertRaises(ValueError):
            pf.restore_one(link,'note',self.base)
        self.assertTrue(pf.restore_one(note,'note',self.base))
        with self.assertRaises(FileExistsError):
            pf.restore_one(note,'note',self.base)

    def test_failure_does_not_count(self):
        note = self.root/'note.md'
        note.write_text('')
        result = pf.drill({'note':[note],'db':[]})
        self.assertEqual(result['note'],dict(candidates=1,checked=0,rejected=1))
        self.assertEqual(result['db']['checked'],0)

    def test_cloud_placeholder_is_not_sampled(self):
        path = self.root/'sample.pdf'
        path.write_bytes(b'pdf')
        with patch.object(pf.stat,'SF_DATALESS',0x40000000,create=True):
            from types import SimpleNamespace
            info = SimpleNamespace(st_flags=0x40000000,st_size=3,st_mode=0o100644)
            with patch.object(Path,'lstat',return_value=info):
                row, sample = pf.scan([(path,'file')])
        self.assertEqual(row['cloudOnly'],1)
        self.assertEqual(sample['pdf'],[])


if __name__ == '__main__':
    unittest.main()
