"""Synthetic tests; no real launcher backups or personal data required."""
import argparse
import sqlite3
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

import convert

SCHEMA = '''CREATE TABLE favorites (
_id INTEGER PRIMARY KEY, title TEXT, intent TEXT, container INTEGER, screen INTEGER,
cellX INTEGER, cellY INTEGER, spanX INTEGER, spanY INTEGER, itemType INTEGER,
appWidgetId INTEGER NOT NULL DEFAULT -1, icon BLOB, appWidgetProvider TEXT,
modified INTEGER NOT NULL DEFAULT 0, restored INTEGER NOT NULL DEFAULT 0,
profileId INTEGER DEFAULT 0, rank INTEGER NOT NULL DEFAULT 0, options INTEGER NOT NULL DEFAULT 0%s
)'''


class ConversionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.old = self.root / 'old.shed'
        self.template = self.root / 'template.lawnchairbackup'
        self.output = self.root / 'output.lawnchairbackup'
        self.make_backups()

    def make_backups(self):
        src = self.root / 'src.db'
        dst = self.root / 'dst.db'
        with sqlite3.connect(src) as db:
            db.execute(SCHEMA % ', customIcon BLOB')
            db.execute('PRAGMA user_version=31')
            db.execute('CREATE TABLE workspaceScreens (_id INTEGER PRIMARY KEY, screenRank INTEGER, modified INTEGER)')
            db.executemany('INSERT INTO workspaceScreens VALUES (?, ?, 0)', [(10, 0), (3, 1)])
            # App, folder, folder child, widget, internal widget and deep shortcut.
            db.executemany('INSERT INTO favorites (_id,title,intent,container,screen,cellX,cellY,spanX,spanY,itemType,appWidgetId,icon) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', [
                (1, 'Example', '#Intent;component=example.app/.Main;extendedLaunchFlags=0x4;sourceBounds=1%202;end', -100, 10, 0, 0, 1, 1, 0, -1, b'icon'),
                (2, 'Folder', None, -101, 0, 0, 0, 1, 1, 2, -1, None),
                (3, 'Child', '#Intent;component=example.child/.Main;end', 2, 0, 0, 0, 1, 1, 0, -1, None),
                (4, None, None, -100, 3, 0, 0, 3, 1, 4, 27, None),
                (5, None, None, -100, 10, 0, 1, 3, 1, 5, -101, None),
                (6, 'Shortcut', '#Intent;S.shortcut_id=example;end', -100, 3, 0, 1, 1, 1, 6, -1, None),
            ])
        with sqlite3.connect(dst) as db:
            db.execute(SCHEMA % ', appWidgetSource INTEGER NOT NULL DEFAULT -1')
            db.execute('PRAGMA user_version=32')
            db.execute("INSERT INTO favorites (_id,title) VALUES (99,'Destination default')")
        with zipfile.ZipFile(self.old, 'w') as z:
            z.writestr('lcbkp', '[1,"Synthetic",7,"01-01-2020"]')
            z.write(src, 'launcher.db')
            z.writestr(convert.LEGACY_XML, '<map><string name="migration_src_workspace_size">3,4</string><int name="migration_src_hotseat_count" value="3"/></map>')
        grid = convert.pb_field(1, 2, b'4,5') + convert.pb_field(2, 0, 4)
        with zipfile.ZipFile(self.template, 'w') as z:
            z.write(dst, 'launcher.db')
            z.writestr('info.pb', convert.pb_field(2, 0, 1) + convert.pb_field(7, 2, grid) + convert.pb_field(99, 0, 42))
            z.writestr(convert.MODERN_XML, '<map><string name="workspace_screen_order">0</string><boolean name="unrelated" value="true"/></map>')
            for member in ('preferences', 'preferences.preferences_pb', 'screenshot.png'):
                z.writestr(member, b'synthetic placeholder')

    def args(self, **kwargs):
        args = dict(old=self.old, template=self.template, output=self.output, columns=None, rows=None, dock=None)
        args.update(kwargs)
        return argparse.Namespace(**args)

    def test_layout_and_metadata(self):
        convert.convert(self.args())
        with zipfile.ZipFile(self.output) as z:
            self.assertIsNone(z.testzip())
            xml = convert.xml_values(ET.fromstring(z.read(convert.MODERN_XML)))
            self.assertEqual(xml['migration_src_db_file'], 'launcher_4_3_3.db')
            self.assertEqual(xml['workspace_screen_order'], '0, 1')
            self.assertEqual(xml['unrelated'], 'true')
            info = {n:v for n, _, v, _ in convert.fields(z.read('info.pb'))}
            self.assertEqual(info[99], 42)
            self.assertEqual({n:v for n, _, v, _ in convert.fields(info[7])}, {1:b'3,4',2:3})
            out_db = self.root / 'out.db'
            out_db.write_bytes(z.read('launcher.db'))
        with sqlite3.connect(out_db) as db:
            self.assertEqual(db.execute('SELECT _id FROM favorites ORDER BY _id').fetchall(), [(1,), (2,), (3,), (4,), (6,)])
            self.assertEqual(db.execute('SELECT screen,intent,icon FROM favorites WHERE _id=1').fetchone(), (0,'#Intent;component=example.app/.Main;end',b'icon'))
            self.assertEqual(db.execute('SELECT container FROM favorites WHERE _id=3').fetchone(), (2,))
            self.assertEqual(db.execute('SELECT screen,appWidgetId,restored FROM favorites WHERE _id=4').fetchone(), (1,-1,7))
            self.assertEqual(db.execute('SELECT intent FROM favorites WHERE _id=6').fetchone(), ('#Intent;S.shortcut_id=example;end',))

    def test_too_small_grid(self):
        with self.assertRaisesRegex(ValueError, 'outside workspace grid'):
            convert.convert(self.args(columns=2))
        self.assertFalse(self.output.exists())

    def test_no_overwrite(self):
        self.output.write_bytes(b'existing data')
        with self.assertRaisesRegex(ValueError, 'already exists'):
            convert.convert(self.args())
        self.assertEqual(self.output.read_bytes(), b'existing data')

    def test_truncated_protobuf(self):
        with self.assertRaisesRegex(ValueError, 'Truncated'):
            convert.patch_info(b'\x3a\x08\x01', 3, 4, 3)


if __name__ == '__main__':
    unittest.main()
