# Lawnchair 2 → 15/16 backup converter

Unofficial, local, layout-only migration utility for Lawnchair 2 `.shed` backups. It uses a new Lawnchair backup as a template for the destination schema instead of shipping a version-specific backup or requiring Android root access.

## Quick start

Requires Python 3.9 or newer. No pip packages, Android SDK, network access or account needed. Runs on Windows, macOS and Linux.

1. In Lawnchair 2, export a backup containing the home screen layout and preferences (`.shed`). Keep a copy.
2. In Lawnchair 15 or 16, create a new backup containing **Layout and settings** only (no wallpaper). Prefer a fresh installation or minimally configured destination: its settings are retained, but its home screen layout will be replaced. Back up any existing layout separately.
3. Put both files next to `convert.py` and run:

   ```sh
   python convert.py old.shed template.lawnchairbackup migrated.lawnchairbackup
   ```

   On some systems use `python3` or `py -3` instead of `python`. Quote filenames containing spaces.
4. Check the printed grid dimensions. Before restoring, configure the destination launcher to those dimensions and dock slot count. Disable the built-in dock search bar or At a Glance if they conflict with the original layout.
5. In the new Lawnchair, open Home settings → More → Restore backup, select `migrated.lawnchairbackup` and restore **Layout and settings**.
6. Rebind widgets and recreate any broken pinned shortcuts. Keep the input backups until satisfied.

If the old preferences lack valid grid metadata, or it is inaccurate, specify the dimensions explicitly:

```sh
python convert.py old.shed template.lawnchairbackup migrated.lawnchairbackup --columns 5 --rows 6 --dock 5
```

The converter refuses to overwrite any existing file. If it rejects a backup, keep the originals and investigate the error rather than forcing a schema conversion.

## What it migrates

| Data | Behavior |
|---|---|
| App icons | Copies database rows, cached icon blobs, titles and intents |
| Workspace | Preserves coordinates and spans; maps legacy screen IDs to sequential IDs in screen-rank order |
| Folders | Preserves IDs, parent relationships, ranks and contents |
| Dock | Preserves item slots |
| Grid | Updates source migration metadata, workspace/dock dimensions and backup metadata |
| Standard widgets | Preserves provider and placement, marks widget for rebinding |
| Pinned shortcuts | Copies stored IDs, titles, icons and intents; the OS/browser may not recognize them on the new launcher/device |
| Legacy internal widgets | Skips type 5 (e.g. old Lawnchair At a Glance) |

## Limitations and compatibility

- Tested against one real Lawnchair 2 (database version 31) backup and real Lawnchair 15 Beta 3 and Lawnchair 16 templates (database version 32). The original manually generated 15 conversion was successfully restored on Android; the generalized CLI produces **identical favorites records** for that case. Its generated 15/16 archives were validated offline, not separately restored on a phone. Other releases with the same schema may work; arbitrary future `15+` versions are not guaranteed.
- This is a **layout converter**, not a full settings migration. Legacy theme, gestures, drawer categories, custom icon overrides, renamed icon aliases, swipe actions, wallpaper and widget settings are not migrated. The preview screenshot and non-grid preferences come from the destination template; the preview will not depict the migrated layout. Empty pages may be discarded by the destination launcher.
- Android manages pinned/deep shortcuts outside the launcher database. Website shortcut URLs may not be present in the backup. A copied shortcut row does not guarantee a functional shortcut.
- Apps and widget providers must be installed on the destination, with compatible package/activity names. Work profile items, unknown legacy item types, overlapping workspace/dock cells, and unrecognized database versions are rejected rather than silently dropped. Only supported item types 0, 2, 4 and 6 are migrated. Some restored items may still be pruned by Android or Lawnchair.
- Keep a clean, version-matched destination backup. The converter does not modify either input; restoring its output replaces the destination's current layout. It does not collect or upload data. Generated backups are personal data and should not be shared publicly.

## Implementation

- Read the two ZIP archives without extracting arbitrary member paths.
- Start from the destination SQLite database, replace `favorites` with converted legacy rows, and preserve the target schema and defaults. Strip transient `sourceBounds` and `extendedLaunchFlags` fields from Android intent URIs. Reset standard widget IDs to `-1` and set the restore flags to `7`.
- Patch the grid metadata in the template `info.pb` using a small protobuf wire-format reader; preserve unknown fields. Update the associated SharedPreferences XML entries, including the migration database filename and workspace order when present.
- Validate the row count, SQLite integrity, folder relationships, grid bounds, cell overlaps and ZIP integrity. Keep the template's other supported files unchanged.

Run the synthetic regression tests (no real user backups included):

```sh
python -m unittest -v
```

Official backup instructions: https://docs.lawnchair.app/help/core-features/backup-restore-and-reset (or https://github.com/LawnchairLauncher/docs/blob/main/help/core-features/backup-restore-and-reset.md)

Related legacy migration request: https://github.com/LawnchairLauncher/lawnchair/issues/4653

Not affiliated with the Lawnchair project.
