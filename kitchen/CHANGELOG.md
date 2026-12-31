# Changelog

## 0.13.1

- When Claude checks a recipe, it now sees what your planned meals need, as the recipe page does. For a planned meal, it uses the servings and options you chose.
- Claude can list the recipes you have enough for, leave out an optional choice of a planned meal again, and remove the days a recipe keeps.
- Claude can correct the expiry date of something in stock, and move it or a part of it to another stockroom, such as 4 of 8 servings to the freezer.
- If Claude has an old list of tools, it now tells you how to refresh it instead of saying that something is not possible.

## 0.13.0

- Recipes can say how many days they keep after cooking. Kitchen then fills in the expiry date when you store servings in the fridge. Enter the days under **Keeps (days)** when you edit a recipe.
- The database changes with this update. To go back to an older version, also restore a backup from before it.

## 0.12.0

- **I cooked this** can store cooked servings in your stock, with the stockroom, the day you cooked them and an optional expiry date. They show up under **Cooked**.
- An **All** button next to each ingredient takes everything there is of it out of stock, for example 255 g of chicken when the recipe asks for 200 g.
- Servings have + and − buttons everywhere: in recipes, on the meal plan and when you edit a recipe.
- Claude can store cooked servings too. After the update, the new tool can take up to 30 minutes to appear.
- The database changes with this update. To go back to an older version, also restore a backup from before it.

## 0.11.0

- When you put your shopping away, the item is a dropdown with all your items. Type to search it, for example to store bacon instead of guanciale. If nothing has that name, the dropdown offers to create the item.
- The stockroom you choose for a new item becomes its usual one. Items that have a usual stockroom keep it, also if you store something elsewhere.

## 0.10.0

- **Put away shopping** on the Stock page shows what you ticked off on the shopping list, with the usual stockroom selected. Correct amounts, swap items, add others or leave some out, then store everything at once. What is stored or left out disappears from the shopping list.
- Claude can put your shopping away too. After the update, the new tools can take up to 30 minutes to appear.

## 0.9.0

- **Add** on the Add Meals page asks for the options of recipes with choices, such as rice or baguette. What is in stock is selected already, and the plan keeps what you choose.

## 0.8.0

- A **Filter** button next to every search field, for example for cocktails with nothing missing. What you choose stays on while you go from page to page.
- Recipes start with mains, sides and salads, and end with cocktails.
- **Add Meals** on the Plan page opens a list of all recipes, where you set the servings with + and − and add several meals in a row.

## 0.7.1

- Stock opens grouped by category. Switch to **By place** to see it by stockroom.
- The choice of your shopping list in Home Assistant is now in the **Settings** of Kitchen. The list you chose stays chosen.

## 0.7.0

- Plan meals with the servings you want, and tick them off with **I cooked this**.
- Planned meals share your stock, so the plan shows whether there is enough for all of them.
- Put what is missing on your shopping list in Home Assistant, without duplicates. Choose the list once under **Plan > Shopping list**.
- Claude can plan meals and fill the shopping list.
- The database changes with this update. To go back to an older version, also restore a backup from before it.

## 0.6.0

- Recipes can have choices: pick one option, such as baguette or rice, or any of several ingredients that share a total.
- Steps can belong to an option and only show when you pick it.
- The database changes with this update. To go back to an older version, also restore a backup from before it.

## 0.5.0

- Staples track the opened package, for example "1 bottle + ¼ open". Turn on **Track what is left of the opened one** for each existing staple you want this for.
- With a package size, recipes take exact amounts from the opened package and open the next one when it is used up.
- Buy by weight, count in pieces: Kitchen suggests how many onions are in 1 kg, and learns the average weight when you correct it.
- Recipes show pieces and weights together, and ask you to check when stock is only just short.
- Stock can be grouped by category, such as vegetables, pasta or rice.
- Suggests category tags when you edit an item.
- Recipe timers have simpler names, so that you can ask Assist about them.
- The database changes with this update. To go back to an older version, also restore a backup from before it.

## 0.4.0

- Stock only shows items that are in stock.
- Start Home Assistant timers from recipe steps.

## 0.3.0

- Follows the colors and dark mode of Home Assistant when the Material You theme is selected, including colors from Material You Utilities.

## 0.2.0

- Item catalog with tags, stockrooms and unit conversions.
- Stock with expiry dates and a weekly count.
- Recipes that scale and compare with your stock.
- AI tools, so that Claude can import recipes.
- Removes the test note.

## 0.1.2

- Shows when the test note was last saved.

## 0.1.1

No changes. It was meant to show when the test note was saved, but was built without that change.

## 0.1.0

First version. It proves that installing, updating and backing up work.

- Opens inside Home Assistant and shows the running version.
- Keeps a test note and the list of versions that have run, so you can check that data survives updates and restored backups.
