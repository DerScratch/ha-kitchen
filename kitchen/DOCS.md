# Kitchen

A catalog of your groceries, what you have in stock, and your recipes. Meal planning and
shopping follow in later versions.

Open **Kitchen** from the app page, or turn on **Show in sidebar** there. There is
nothing to configure and no separate login.

## Items

Every ingredient and everything you buy is an item. How it is tracked decides how much
work it is:

- **Staple**, such as milk or oil: only unopened packages count. Press **Opened** when you
  open one.
- **Measured**, such as 10 onions or 500 g of minced meat: an exact amount.
- **Estimate**, such as rice: plenty, low or empty.

Turn on **Track expiry dates** for items that spoil. Kitchen shows them under **Use soon**
from three days before they expire.

Weights convert to weights and volumes to volumes. If a recipe uses another kind of unit
than the item, add a conversion to the item, such as 1 carton = 1000 ml or 1 pcs = 150 g.

## Stock

The page shows only what is in stock. When something has run out, add it again on the page
of the item or with **Count stock**.

**By place** groups the items by stockroom. **By category** groups them by their tags, such as
vegetables, pasta or rice, with everything that expires soon at the top. The groups come from
the tags that are suggested when you edit an item. An item with several of these tags is in the
first group that fits, so cheese is not listed again under dairy. Items with only tags of your
own are grouped by the first of them, and items without tags are under **Other**.

**Count stock** lists every item by stockroom, for a quick check once a week. After
cooking, press **I cooked this** in the recipe: Kitchen proposes what to take out of stock,
and nothing changes until you confirm.

## Timers

A recipe step with a time has a button that starts a timer. It is the same kind of timer that
a voice assistant starts, so you can also ask Assist how much time is left, or pause it.

When it finishes, Home Assistant notifies the phone of the person who started it. This needs
the Home Assistant app on that phone, and the phone selected for you in **Settings > People**.
On Android, choose the sound under **Timers** in the notification settings of the app.

A restart of Home Assistant ends all running timers without a notification.

## Colors

If your Home Assistant profile uses the [Material You theme](https://github.com/Nerwyn/material-you-theme),
Kitchen takes over its colors and its light or dark mode. With
[Material You Utilities](https://github.com/Nerwyn/material-you-utilities), these are the
colors you chose there. Changes show at once. Neither is required: with any other theme,
Kitchen uses its own colors.

## Connect Claude

Claude can import and change recipes, items and stock through Home Assistant.

1. In Home Assistant, open **Settings > Devices & services**. Kitchen appears under
   **Discovered** as a Model Context Protocol Client. Add it.
2. Open the **Model Context Protocol** integration (the server, not the client) and copy
   the individual URL of Kitchen. Home Assistant must be reachable from the internet, for
   example through Home Assistant Link.
3. In Claude, add a custom connector with that URL and sign in with an administrator
   account of Home Assistant.

This URL can read and change Kitchen. The settings of the main URL, such as **Read-only**,
do not apply to it. After an app update, new tools can take up to 30 minutes to appear.

## Backups

All data is in one database that Home Assistant includes in every backup of this app.
The app stops for a moment during a backup so that the copy is consistent.

After you restore an older app version, also restore the backup from that time: an
older version refuses to open a database that a newer version has changed.
