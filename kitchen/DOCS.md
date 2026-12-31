# Kitchen

A catalog of your groceries, what you have in stock, your recipes, and the meals you plan to
cook.

Open **Kitchen** from the app page, or turn on **Show in sidebar** there. There is
nothing to configure and no separate login.

## Items

Every ingredient and everything you buy is an item. How it is tracked decides how much
work it is:

- **Staple**, such as milk, oil or pasta: closed packages, and what is left of the opened one.
- **Measured**, such as 10 onions or 500 g of minced meat: an exact amount.
- **Estimate**, such as rice: plenty, low or empty.

Turn on **Track expiry dates** for items that spoil. Kitchen shows them under **Use soon**
from three days before they expire.

Weights convert to weights and volumes to volumes. If a recipe uses another kind of unit
than the item, add a conversion to the item, such as 1 carton = 1000 ml or 1 pcs = 150 g.

### Opened packages

Press **Opened** when you open a package of a staple. It then shows as "1 bottle + 1 open".
Choose what is left, such as ½, or press **Empty** when it is used up. Only closed packages
count for restocking.

Add the package size to the item as a conversion, such as 1 pack = 500 g. Recipes can then
take exact amounts out of the opened package, open the next one when it is used up, and tell
you if there is not enough. All packages of an item count as the same size, so a 1 kg bag of
pasta is 2 packs.

For things like salt or yeast, turn off **Track what is left of the opened one**. Opening a
package then takes it out of stock.

### Pieces and weights

Count onions or carrots in pieces, and add a conversion such as 1 pcs = 125 g. When you add
1 kg, Kitchen suggests 8 pieces. If you count a different number, enter that, and Kitchen
remembers the new average weight. Recipes show both units.

Because weights are averages, Kitchen asks you to check when the stock is at most 15 % too
small, instead of calling it missing.

## Search and filter

Every list has a search field with a **Filter** button next to it. The button shows what you can
choose from: the category and tags of recipes, or the category and place of items. **Nothing
missing** shows the recipes that you have enough for, after what your meal plan needs. The stock
can also be filtered by what to use soon, what is opened and what is low.

Several values under one heading show everything that has any of them. Values under different
headings narrow the list down, such as cocktails with nothing missing.

What you choose stays on while you go from page to page, for example to switch between cocktails.
It is shown below the search field. Tap it there to remove it.

## Stock

The page shows only what is in stock. When something has run out, add it again on the page
of the item or with **Count stock**.

The items are grouped by category, such as vegetables, pasta or rice, with everything that
expires soon at the top. **By place** groups them by stockroom instead. The categories come from
the tags that are suggested when you edit an item. An item with several of these tags is in the
first group that fits, so cheese is not listed again under dairy. Items with only tags of your
own are grouped by the first of them, and items without tags are under **Other**.

**Count stock** lists every item by stockroom, for a quick check once a week. After
cooking, press **I cooked this** in the recipe: Kitchen proposes what to take out of stock,
and nothing changes until you confirm.

### After cooking

**I cooked this** shows the amounts of the recipe. Correct what differs. **All** takes everything
there is of an item, for example if you used the whole pack of chicken. Press it again to go back
to the amount of the recipe. For packages of unknown size, choose **None left at all**.

To keep cooked servings, such as leftovers or a sauce, set how many under **Store what is left**.
Choose the stockroom, the day you cooked them and, if you like, when they expire. The first time,
Kitchen adds an item with the name of the recipe, counted in servings. If you can also buy
something with that name, the item is called "BBQ Sauce (cooked)", for example. The stock shows
these items under **Cooked**, and uses the oldest servings first.

Kitchen fills in the expiry date if the recipe says how long it keeps. Enter that under **Keeps
(days)** when you edit a recipe. Count the days in the fridge, for what you store: the sauce or
meat, not rice or pasta that you cook fresh. The first stockroom in the **Settings** counts as the
fridge. For any other, such as the freezer, choose the date yourself.

## Recipes

Recipes are grouped by category. Mains come first, then sides, salads, soups and starters.
Desserts, sauces, drinks and cocktails come last, and your own categories in between. This works
with the English and German names, such as Salad or Salat.

## Recipes with choices

For variations, add a choice when you edit a recipe:

- **Pick one**, such as rice or baguette as a side. Each option has its own amount. If an option
  needs several ingredients, give them the same option name.
- **Pick any number**, such as the vegetables in fried rice. Enter the total, such as 600 g, and
  the ones you pick share it evenly. Without a total, each has its own amount.

An optional choice can also be left out. If a step is only for one option, such as cooking the
rice, enter the option in that step.

In the recipe, Kitchen picks what you have enough of. If only one can be picked, that is what
expires soonest. Tap to change it. Under **Something else**, you can add any item of the catalog
for this time. **I cooked this** proposes only what you picked. Steps keep their numbers, so one
that is not needed leaves a gap.

Vegetables counted in pieces need a conversion such as 1 pcs = 80 g to share a total in grams.
Otherwise Kitchen asks you to check.

## Meal plan

Press **Add Meals** on the **Plan** page. Next to each recipe, set the servings with + and −, then
press **Add**. You stay on the page, so you can add several. **Add to plan** in a recipe works too.
You can change the servings on the plan at any time.

If a recipe has choices, **Add** first asks for the options. What is in stock is selected already.
The plan keeps your choice, and the shopping list only has what you picked. To change it later,
open the planned meal, pick, and press **Save to plan**.

Planned meals share your stock. If two meals need the same onions, only the first one counts
them, and the second one shows them as missing. Recipes that are not planned also show what is
left after the plan. Optional ingredients are not kept back.

**I cooked this** takes the ingredients out of stock once you confirm, and ticks the meal off.
This also works from the recipe itself. The page keeps showing the last ten meals you cooked.

### Shopping list

**Shopping list** on the Plan page shows what the planned meals lack. Select what to buy
and put it on your to-do list of Home Assistant. Nothing is added without you. If you have
several lists, choose the one for shopping once in the **Settings** of Kitchen.

- Staples are rounded up to whole packages, and to at least the amount you set to buy at once.
- What you may still have, such as rice that is low, is not selected. Neither is anything optional.
- Items that are on the list already are not added again, also if you wrote them yourself with the
  name or another name of the item. If the quantity there is too small, Kitchen offers to
  correct it.
- Kitchen removes nothing from the list until you put your shopping away.

The list must support descriptions and removing entries, as lists of the Local to-do integration
do.

### Put away shopping

Tick off what you buy on the shopping list. At home, press **Put away shopping** on the **Stock**
page. It shows everything that is ticked off, by day, with the item, the amount from the list and
the usual stockroom.

- Correct the amount, unit or stockroom if they differ from what you bought.
- Tap the item to choose another one if you bought something else, such as bacon instead of
  guanciale. Type to search. If no item has that name, the dropdown offers to create it.
- A new item has no usual stockroom yet. The one you choose is remembered. Items that have one keep
  it, also if you store something elsewhere this time.
- **Don't store** takes an entry off the list without adding it to the stock, such as baking paper.
  **Don't store any** does that for a whole day, for example if you have counted your stock since.
- **Add item** is for what was not on the list.
- An entry without an item stays on the list. Choose the item, or press **New item** to add it to
  the catalog.

The button at the bottom stores everything at once and takes it off the shopping list. If something
is wrong, such as a missing amount, Kitchen marks it and stores nothing yet.

Until you put it away, what you bought still counts as missing for your planned meals.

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

Claude can import and change recipes, items, stock and the meal plan, fill the shopping list, and
put your shopping away, through Home Assistant.

1. In Home Assistant, open **Settings > Devices & services**. Kitchen appears under
   **Discovered** as a Model Context Protocol Client. Add it.
2. Open the **Model Context Protocol** integration (the server, not the client) and copy
   the individual URL of Kitchen. Home Assistant must be reachable from the internet, for
   example through Home Assistant Link.
3. In Claude, add a custom connector with that URL and sign in with an administrator
   account of Home Assistant.

This URL can read and change Kitchen. The settings of the main URL, such as **Read-only**,
do not apply to it.

After an app update, Home Assistant can take up to 30 minutes to see new tools. Claude also keeps
its own list. If it says that it can't do something new, such as recipes with choices, open the
connectors in the settings of Claude, choose **Refresh tools list** in the menu of this connector,
and start a new chat.

## Backups

All data is in one database that Home Assistant includes in every backup of this app.
The app stops for a moment during a backup so that the copy is consistent.

After you restore an older app version, also restore the backup from that time: an
older version refuses to open a database that a newer version has changed.
