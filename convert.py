#!/usr/bin/env python3
"""Convert Lawnchair 2 layout backups using a Lawnchair 15/16 backup template.
Python 3.9+, standard library only. See README.md for limitations.
"""
import argparse
from collections import Counter
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

LEGACY_XML = 'ch.deletescape.lawnchair.plah_preferences.xml'
MODERN_XML = 'com.android.launcher3.prefs.xml'
REQUIRED = {'info.pb', 'launcher.db', MODERN_XML, 'preferences', 'preferences.preferences_pb', 'screenshot.png'}
COLUMNS = ('_id title intent container screen cellX cellY spanX spanY itemType '
           'appWidgetId icon appWidgetProvider modified restored profileId rank options').split()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def varint(n):
    require(n >= 0, 'Negative protobuf integer')
    result = bytearray()
    while n >= 128:
        result.append((n & 127) | 128)
        n >>= 7
    result.append(n)
    return bytes(result)


def read_varint(data, pos):
    n = 0
    for shift in range(0, 70, 7):
        require(pos < len(data), 'Truncated protobuf')
        b = data[pos]
        pos += 1
        n |= (b & 127) << shift
        if b < 128:
            return n, pos
    raise ValueError('Invalid protobuf varint')


def fields(data):
    """Read protobuf wire fields, retaining raw bytes for unknown fields."""
    pos = 0
    while pos < len(data):
        start = pos
        key, pos = read_varint(data, pos)
        number, wire = key >> 3, key & 7
        require(number > 0, 'Invalid protobuf field')
        if wire == 0:
            value, pos = read_varint(data, pos)
        elif wire == 2:
            length, pos = read_varint(data, pos)
            end = pos + length
            value, pos = data[pos:end], end
        elif wire in (1, 5):
            end = pos + (8 if wire == 1 else 4)
            value, pos = data[pos:end], end
        else:
            raise ValueError(f'Unsupported protobuf wire type {wire}')
        require(pos <= len(data), 'Truncated protobuf field')
        yield number, wire, value, data[start:pos]


def pb_field(number, wire, value):
    return varint(number * 8 + wire) + (varint(value) if wire == 0 else varint(len(value)) + value)


def patch_fields(data, updates):
    out = bytearray()
    seen = set()
    for number, wire, value, raw in fields(data):
        if number in updates:
            require(number not in seen, f'Duplicate protobuf field {number}')
            new_wire, new_value = updates[number]
            require(wire == new_wire, f'Unexpected wire type for field {number}')
            out.extend(pb_field(number, wire, new_value))
            seen.add(number)
        else:
            out.extend(raw)
    require(seen == updates.keys(), 'Missing expected protobuf fields; use a supported template')
    return bytes(out)


def patch_info(data, cols, rows, dock):
    grid = [value for number, wire, value, _ in fields(data) if number == 7 and wire == 2]
    require(len(grid) == 1, 'Template lacks supported layout metadata (include layout and settings)')
    old = {number: value for number, _, value, _ in fields(grid[0])}
    require(isinstance(old.get(1), bytes) and re.fullmatch(rb'\d+,\d+', old[1]) and isinstance(old.get(2), int),
            'Unrecognized layout metadata')
    patched = patch_fields(grid[0], {1: (2, f'{cols},{rows}'.encode()), 2: (0, dock)})
    return patch_fields(data, {7: (2, patched)})


def xml_values(root):
    require(root.tag == 'map', 'Unexpected Android preferences XML')
    return {e.get('name'): e.get('value', e.text) for e in root}


def dimensions(old_xml, args):
    p = xml_values(ET.fromstring(old_xml))
    match = re.fullmatch(r'(\d+)\s*,\s*(\d+)', p.get('migration_src_workspace_size') or '')
    cols, rows = map(int, match.groups()) if match else (0, 0)
    if not cols:
        cols = int(p.get('pref_numColumns') or 0)
    if not rows:
        rows = int(p.get('pref_numRows') or 0)
    dock = int(p.get('migration_src_hotseat_count') or 0)
    result = args.columns if args.columns is not None else cols, args.rows if args.rows is not None else rows, args.dock if args.dock is not None else dock
    require(all(1 <= n <= 100 for n in result), 'Cannot determine valid grid dimensions; specify --columns, --rows and --dock as needed')
    return result


def patch_xml(data, cols, rows, dock, pages):
    root = ET.fromstring(data)
    xml_values(root)
    updates = {'pref_workspaceColumns': cols, 'pref_workspaceRows': rows,
               'pref_hotseatColumns': dock, 'migration_src_workspace_size': f'{cols},{rows}',
               'migration_src_hotseat_count': dock, 'migration_src_db_file': f'launcher_{rows}_{cols}_{dock}.db'}
    # Lawnchair 16 stores workspace order here. Also synchronize unfolded dock
    # count when present. Leave unrelated destination settings untouched.
    existing = {e.get('name'): e for e in root}
    if 'workspace_screen_order' in existing:
        updates['workspace_screen_order'] = ', '.join(map(str, pages))
    if 'pref_hotseatColumnsUnfolded' in existing:
        updates['pref_hotseatColumnsUnfolded'] = dock
    for name, value in updates.items():
        if name in existing:
            root.remove(existing[name])
        elem = ET.SubElement(root, 'int' if isinstance(value, int) else 'string', name=name)
        if isinstance(value, int):
            elem.set('value', str(value))
        else:
            elem.text = value
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def clean_intent(intent):
    if not intent or '#Intent;' not in intent:
        return intent
    prefix, tail = intent.split('#Intent;', 1)
    return prefix + '#Intent;' + ';'.join(part for part in tail.split(';')
                                           if not re.fullmatch(r'(?:extendedLaunchFlags|sourceBounds)=.*', part))


def validate_layout(items, cols, rows, dock):
    ids = {r['_id']: r for r in items}
    occupied = set()
    for r in items:
        cid, screen = r['container'], r['screen']
        if cid == -100:
            x, y, w, h = (r[k] for k in ('cellX', 'cellY', 'spanX', 'spanY'))
            require(all(isinstance(v, int) for v in (x, y, w, h)) and x >= 0 and y >= 0 and w > 0 and h > 0 and x+w <= cols and y+h <= rows,
                    f'Item {r["_id"]} outside workspace grid; check dimensions')
            cells = {(cid, screen, i, j) for i in range(x, x+w) for j in range(y, y+h)}
        elif cid == -101:
            require(isinstance(screen, int) and 0 <= screen < dock, f'Item {r["_id"]} outside dock grid')
            cells = {(cid, screen)}
        else:
            require(cid in ids and ids[cid]['itemType'] == 2 and ids[cid]['container'] in (-100, -101), f'Invalid or unsupported folder parent for item {r["_id"]}')
            cells = set()
        require(not (cells & occupied), f'Overlapping desktop/dock items at item {r["_id"]}; cannot preserve layout safely')
        occupied.update(cells)


def convert_db(old_path, new_path, dims):
    with closing(sqlite3.connect(old_path)) as src, closing(sqlite3.connect(new_path)) as dst:
        src.row_factory = sqlite3.Row
        for db in (src, dst):
            db.execute('PRAGMA trusted_schema=OFF')
            require(db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'Input database integrity check failed')
        require(src.execute('PRAGMA user_version').fetchone()[0] == 31, 'Unsupported legacy database version (expected 31)')
        require(dst.execute('PRAGMA user_version').fetchone()[0] == 32, 'Unsupported destination database version (expected 32)')
        dest_cols = {r[1] for r in dst.execute('PRAGMA table_info(favorites)')}
        require(set(COLUMNS) <= dest_cols and 'appWidgetSource' in dest_cols, 'Unrecognized destination favorites schema')
        old_items = [dict(r) for r in src.execute('SELECT * FROM favorites ORDER BY _id')]
        require(all(set(COLUMNS) <= r.keys() for r in old_items), 'Unrecognized legacy favorites schema')
        screen_ids = [r[0] for r in src.execute('SELECT _id FROM workspaceScreens ORDER BY screenRank, _id')]
        screen_map = {screen: rank for rank, screen in enumerate(screen_ids)}
        items, skipped = [], Counter()
        for item in old_items:
            kind = item['itemType']
            if kind == 5:  # Lawnchair 2 internal/custom widget (e.g. At a Glance)
                skipped[kind] += 1
                continue
            require(kind in (0, 2, 4, 6), f'Unsupported legacy item type {kind} (item {item["_id"]}); refusing silent data loss')
            require(item['profileId'] == 0, f'Non-primary profile item {item["_id"]}; cross-profile migration is unsupported')
            if item['container'] == -100:
                require(item['screen'] in screen_map, f'Unknown screen for item {item["_id"]}')
                item['screen'] = screen_map[item['screen']]
            item['intent'] = clean_intent(item['intent'])
            if kind == 4:
                item['appWidgetId'] = -1
                item['restored'] = 7  # ID invalid | provider not ready | UI not ready
            items.append(item)
        validate_layout(items, *dims)
        with dst:
            dst.execute('DELETE FROM favorites')
            dst.executemany('INSERT INTO favorites (' + ','.join(COLUMNS) + ') VALUES (' + ','.join('?' for _ in COLUMNS) + ')',
                            ([r[k] for k in COLUMNS] for r in items))
        dst.execute('VACUUM')
        require(dst.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'Output database integrity check failed')
        require(dst.execute('SELECT COUNT(*) FROM favorites').fetchone()[0] == len(items), 'Output row count mismatch')
        counts = Counter(r['itemType'] for r in items)
        return len(screen_ids), counts, skipped


def check_zip(z):
    names = z.namelist()
    require(len(set(names)) == len(names), 'Duplicate ZIP members')
    require(sum(i.file_size for i in z.infolist()) <= 256 * 1024 * 1024, 'Backup exceeds 256 MiB uncompressed safety limit')
    require(z.testzip() is None, 'Corrupt ZIP member')
    return set(names)


def convert(args):
    old, template, output = map(Path, (args.old, args.template, args.output))
    require(output.resolve() not in (old.resolve(), template.resolve()), 'Output must not be an input file')
    require(output.suffix == '.lawnchairbackup', 'Output must end with .lawnchairbackup')
    require(not output.exists(), 'Output already exists; choose a new filename')
    with zipfile.ZipFile(old) as legacy, zipfile.ZipFile(template) as modern, tempfile.TemporaryDirectory() as tmp:
        require({'lcbkp', LEGACY_XML, 'launcher.db'} <= check_zip(legacy), 'Not a supported Lawnchair 2 layout backup')
        require(REQUIRED <= check_zip(modern), 'Not a supported Lawnchair 15/16 layout and settings backup')
        dims = dimensions(legacy.read(LEGACY_XML), args)
        a, b = Path(tmp)/'legacy.db', Path(tmp)/'modern.db'
        a.write_bytes(legacy.read('launcher.db'))
        b.write_bytes(modern.read('launcher.db'))
        pages, counts, skipped = convert_db(a, b, dims)
        replacements = {'launcher.db': b.read_bytes(),
                        'info.pb': patch_info(modern.read('info.pb'), *dims),
                        MODERN_XML: patch_xml(modern.read(MODERN_XML), *dims, range(pages))}
        # Never extract ZIP paths to disk. Copy only the known template members;
        # intentionally omit template wallpaper and any unknown extensions.
        unknown = set(modern.namelist()) - REQUIRED
        if unknown:
            raise ValueError('Template contains extra members; create a layout-only backup without wallpaper: ' + ', '.join(sorted(unknown)))
        archive = Path(tmp)/'output.zip'
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
            for name in modern.namelist():
                z.writestr(name, replacements[name] if name in replacements else modern.read(name))
        with zipfile.ZipFile(archive) as z:
            check_zip(z)
        with output.open('xb') as f:
            f.write(archive.read_bytes())
    print(f'Created {output}: {dims[0]} columns x {dims[1]} rows, {dims[2]} dock slots, {pages} source pages')
    print(f'Transferred {sum(counts.values())} items: {counts[0]} apps, {counts[2]} folders, {counts[4]} widget placements, {counts[6]} pinned shortcuts')
    if skipped:
        print(f'Skipped {sum(skipped.values())} legacy internal widgets (type 5).')
    print('Widgets need rebinding; pinned shortcuts may need recreation. Legacy appearance settings and wallpaper are not migrated.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('old', help='Lawnchair 2 .shed backup')
    parser.add_argument('template', help='Fresh layout-only backup from destination Lawnchair 15/16')
    parser.add_argument('output', help='New .lawnchairbackup file')
    parser.add_argument('--columns', type=int, help='Override legacy workspace columns')
    parser.add_argument('--rows', type=int, help='Override legacy workspace rows')
    parser.add_argument('--dock', type=int, help='Override legacy dock slot count')
    args = parser.parse_args()
    try:
        convert(args)
    except (ValueError, OSError, sqlite3.Error, zipfile.BadZipFile, ET.ParseError, KeyError, TypeError) as exc:
        print(f'Conversion failed: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
