# Kitchen

Recipes, pantry stock and meal planning. This first version only proves that
installing, updating and backing up work.

Open **Kitchen** from the app page, or turn on **Show in sidebar** there. There is
nothing to configure and no separate login.

## Backups

All data is in one database that Home Assistant includes in every backup of this app.
The app stops for a moment during a backup so that the copy is consistent.

After you restore an older app version, also restore the backup from that time: an
older version refuses to open a database that a newer version has changed.
