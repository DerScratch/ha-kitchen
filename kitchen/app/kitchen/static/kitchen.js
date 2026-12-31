// The delegated listeners keep working after data-inline forms replace the page's content.

// Filter lists while typing or with the chosen filters, and hide groups without a match.
let searchText = "";
let filtersOpen = false;

function filterButtons() {
  return [...document.querySelectorAll("[data-filter]")];
}

function filterKey() {
  return `kitchen-filters-${document.getElementById("filters").dataset.page}`;
}

// The chosen values by heading
function chosenFilters() {
  const chosen = {};
  for (const button of filterButtons()) {
    if (button.ariaPressed !== "true") continue;
    (chosen[button.parentElement.dataset.heading] ??= []).push(button.dataset.filter);
  }
  return chosen;
}

// Filters stay on while going from page to page, until the app is closed.
function saveFilters() {
  try {
    sessionStorage.setItem(filterKey(), JSON.stringify(chosenFilters()));
  } catch {
    // The browser may not allow storage. Then they only last on this page.
  }
}

function showFilters() {
  const panel = document.getElementById("filters");
  if (!panel) return;
  let saved = {};
  try {
    saved = JSON.parse(sessionStorage.getItem(filterKey())) ?? {};
  } catch {}
  for (const button of filterButtons()) {
    const values = saved[button.parentElement.dataset.heading] ?? [];
    button.ariaPressed = values.includes(button.dataset.filter);
  }
  openFilters(filtersOpen);
}

function openFilters(open) {
  filtersOpen = open;
  document.getElementById("filters").toggleAttribute("data-open", open);
  const toggle = document.querySelector("[data-filter-toggle]");
  if (toggle) toggle.ariaExpanded = open;
}

function applySearch() {
  const words = searchText.toLowerCase().split(/\s+/).filter(Boolean);
  // Any of the values under a heading, but every heading
  const chosen = Object.entries(chosenFilters());
  let found = false;
  for (const group of document.querySelectorAll("[data-group]")) {
    let matches = 0;
    for (const row of group.querySelectorAll("[data-text]")) {
      const text = row.dataset.text.toLowerCase();
      const filters = JSON.parse(row.dataset.filters);
      row.hidden =
        !words.every((word) => text.includes(word)) ||
        !chosen.every(([heading, values]) =>
          values.some((value) => filters[heading]?.includes(value)),
        );
      if (!row.hidden) matches += 1;
    }
    group.hidden = matches === 0;
    found ||= matches > 0;
  }
  const message = document.querySelector("[data-no-match]");
  if (message) message.hidden = found;
}

// Mark the suggested tags that the item has.
function showTags() {
  for (const button of document.querySelectorAll("[data-tag]")) {
    const tags = button.form.elements.tags.value.toLowerCase().split(",");
    button.ariaPressed = tags.some((tag) => tag.trim() === button.dataset.tag);
  }
}
showTags();

// Suggest a number of pieces for a weight. What the person typed stays.
const GRAMS = { mg: 0.001, g: 1, kg: 1000, oz: 28.3495, lb: 453.592 };

function suggestPieces(form) {
  const label = form?.querySelector("[data-pieces]");
  if (!label) return;
  const input = label.querySelector("input");
  const grams = GRAMS[form.elements.unit.value.trim().toLowerCase()];
  label.hidden = !grams;
  input.disabled = !grams;
  if (!grams || input.dataset.typed) return;
  const amount = Number(form.elements.amount.value.replace(",", "."));
  const pieces = Math.round((amount * grams) / label.dataset.pieces);
  input.value = pieces > 0 && Number.isFinite(pieces) ? pieces : "";
}

// Buttons that fill in everything there is. Pressing one again brings back the suggestion.
function showAll() {
  for (const button of document.querySelectorAll("[data-all]")) {
    const { value } = document.getElementById(button.getAttribute("aria-controls"));
    button.ariaPressed = Number(value.replace(",", ".")) === Number(button.dataset.all);
  }
  const stored = document.getElementById("store-servings");
  if (!stored) return;
  document.querySelector("[data-with-servings]").hidden = !Number(stored.value.replace(",", "."));
}

// Suggest until when cooked servings last. A date that the person chose stays.
function suggestExpiry(form) {
  const input = form.elements.expires_on;
  if (!input?.dataset.keeps || "typed" in input.dataset) return;
  const day = new Date(form.elements.cooked_on.value); // Midnight in UTC
  if (form.elements.store_stockroom.value !== input.dataset.fridge || Number.isNaN(+day)) {
    input.value = "";
    return;
  }
  day.setUTCDate(day.getUTCDate() + Number(input.dataset.keeps));
  input.value = day.toISOString().slice(0, 10);
}

// Send the servings a moment after the last tap on + or −, so that several taps count as one.
const stepped = new Map(); // The new values by id of the input, because sending replaces it
let stepTimer;

function sendSteps() {
  clearTimeout(stepTimer);
  if (!stepped.size) return;
  stepTimer = setTimeout(() => {
    // One after the other, or an older answer could replace a newer one.
    if (document.querySelector("main form[data-sending]")) return sendSteps();
    const [id, value] = stepped.entries().next().value;
    stepped.delete(id);
    const input = document.getElementById(id);
    if (input) {
      input.value = value;
      input.form.requestSubmit();
    }
    sendSteps();
  }, 400);
}

// Show new content, but keep the focus on a + or − button and what is not sent yet.
function replaceMain(page) {
  const focused = document.activeElement?.closest("[data-step]")?.getAttribute("aria-label");
  document.querySelector("main").replaceWith(page.querySelector("main"));
  for (const [id, value] of stepped) {
    const input = document.getElementById(id);
    if (input) input.value = value;
  }
  if (focused) document.querySelector(`[data-step][aria-label="${CSS.escape(focused)}"]`)?.focus();
}

document.addEventListener("input", (event) => {
  showAll();
  if (event.target.name === "pieces") event.target.dataset.typed = event.target.value;
  else suggestPieces(event.target.form);
  if (event.target.name === "tags") showTags();
  if (event.target.matches(".purchase [name=item]")) {
    markNew(event.target.closest(".purchase"), false);
    openItems(event.target, event.target.value);
  }
  countPurchases();
  if (!event.target.matches("[data-search]")) return;
  searchText = event.target.value;
  applySearch();
});

// Enter in the search field of a form must not save the form. The same goes for long forms that
// store everything at once.
document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.matches("[data-search], .put-away input")) {
    event.preventDefault();
  }
});

// Putting the shopping away: another item has its own unit, stockroom and kind of amount.
function itemOption(name) {
  const key = name.trim().replace(/\s+/g, " ").toLowerCase();
  return [...document.querySelectorAll("#items option")].find(
    (option) => option.value.toLowerCase() === key,
  );
}

function markNew(row, isNew) {
  row.querySelector("[name=new]").value = isNew ? "1" : "";
  row.toggleAttribute("data-new", isNew);
}

function showItem(row, name, create = false) {
  const option = itemOption(name);
  if (!option && !create) return; // Not in the catalog. What was entered stays.
  markNew(row, !option);
  const fields = (field) => row.querySelector(`[name="${field}"]`);
  const { tracking, unit, stockroom, usual, expiry } = option?.dataset ?? {
    tracking: "measured",
    unit: fields("unit").value || "pcs",
    stockroom: fields("stockroom").value,
    usual: fields("amount").value,
  };
  // The same unit means the same amount: 150 g of bacon instead of 150 g of guanciale.
  if (row.dataset.tracking !== tracking || fields("unit").value !== unit) {
    fields("amount").value = usual;
  }
  fields("unit").value = unit;
  fields("stockroom").value = stockroom;
  row.dataset.tracking = tracking;
  row.toggleAttribute("data-expiry", Boolean(expiry));
  if (!expiry) fields("expires_on").value = "";
}

// The dropdown of the item fields: all items when it opens, those that match while typing, and
// a new item if there is none with that name.
const itemList = document.createElement("ul");
itemList.id = "item-list";
itemList.setAttribute("role", "listbox");
itemList.setAttribute("aria-label", "Items");
let itemInput; // The field that shows the dropdown

function openItems(input, text) {
  const opening = itemInput !== input;
  if (opening) closeItems();
  itemInput = input;
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  const found = new Map(); // By name of the item, because other names may match too
  for (const option of document.querySelectorAll("#items option")) {
    const label = option.getAttribute("label"); // The name of the item, if this is another one
    const [name, alias] = label ? [label, option.value] : [option.value];
    if (found.has(name) || (alias && !words.length)) continue;
    const key = option.value.toLowerCase();
    if (words.every((word) => key.includes(word))) {
      found.set(name, { name, alias, first: key.startsWith(words[0] ?? "") });
    }
  }
  const items = [...found.values()].sort((a, b) => b.first - a.first);
  const rows = items.map(({ name, alias }) => {
    const row = document.createElement("li");
    row.textContent = alias ? `${name} (${alias})` : name;
    row.dataset.item = name;
    return row;
  });
  if (text.trim() && !itemOption(text)) {
    const row = document.createElement("li");
    row.textContent = `Create new item “${text.trim()}”`;
    row.dataset.item = text.trim();
    row.dataset.create = "";
    rows.push(row);
  }
  rows.forEach((row, index) => {
    row.id = `item-option-${index}`;
    row.setAttribute("role", "option");
  });
  itemList.replaceChildren(...rows);
  input.closest(".combobox").append(itemList);
  input.ariaExpanded = "true";
  const current = rows.find((row) => row.dataset.item === input.value);
  activateItem(words.length ? rows[0] : current);
  if (opening) itemList.scrollIntoView({ block: "nearest" });
}

// Shows all items, or what matches if the field has a name that is not in the catalog.
function openAllItems(input) {
  openItems(input, itemOption(input.value) ? "" : input.value);
}

function activateItem(row) {
  for (const other of itemList.children) other.ariaSelected = String(other === row);
  if (!row) return itemInput.removeAttribute("aria-activedescendant");
  itemInput.setAttribute("aria-activedescendant", row.id);
  // Not scrollIntoView, which would also move the page.
  const above = row.offsetTop < itemList.scrollTop;
  const below = row.offsetTop + row.offsetHeight > itemList.scrollTop + itemList.clientHeight;
  if (above || below) itemList.scrollTop = row.offsetTop;
}

function closeItems() {
  if (!itemInput) return;
  itemInput.ariaExpanded = "false";
  itemInput.removeAttribute("aria-activedescendant");
  itemInput = undefined;
  itemList.remove();
}

function chooseItem(row) {
  const { item, create } = row.dataset;
  const input = itemInput;
  input.value = item;
  closeItems();
  showItem(input.closest(".purchase"), item, create !== undefined);
  countPurchases();
}

document.addEventListener("focusin", (event) => {
  if (!event.target.matches(".purchase [name=item]")) return;
  event.target.select(); // Typing replaces the item.
  openAllItems(event.target);
});
document.addEventListener("focusout", (event) => {
  if (event.target === itemInput) closeItems();
});
// The field keeps the focus while the dropdown is used.
itemList.addEventListener("mousedown", (event) => event.preventDefault());
itemList.addEventListener("click", (event) => {
  const row = event.target.closest("li");
  if (row) chooseItem(row);
});
document.addEventListener("click", (event) => {
  // The field may have the focus still, after something was chosen.
  const input = event.target.closest(".purchase [name=item]");
  if (input && !itemInput) openAllItems(input);
});
document.addEventListener("keydown", (event) => {
  if (!event.target.matches(".purchase [name=item]")) return;
  const rows = [...itemList.children];
  const active = rows.findIndex((row) => row.ariaSelected === "true");
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    if (!itemInput) return openAllItems(event.target);
    const step = event.key === "ArrowDown" ? 1 : -1;
    activateItem(rows[Math.min(Math.max(active + step, 0), rows.length - 1)]);
  } else if (event.key === "Enter" && itemInput && active >= 0) {
    chooseItem(rows[active]);
  } else if (event.key === "Escape") {
    closeItems();
  }
});

function skipRow(row, skip) {
  row.querySelector("[name=skip]").value = skip ? "1" : "";
  const button = row.querySelector("[data-skip]");
  button.ariaPressed = skip;
  button.textContent = skip ? "Undo" : "Don’t store";
  row.toggleAttribute("data-skipped", skip);
}

// The button says what it will do, because removed entries are gone from the shopping list.
function countPurchases() {
  const button = document.querySelector("[data-store]");
  if (!button) return;
  const rows = [...document.querySelectorAll(".purchase")];
  const removed = rows.filter((row) => row.hasAttribute("data-skipped")).length;
  const stored = rows.filter(
    (row) => !row.hasAttribute("data-skipped") && row.querySelector("[name=item]").value.trim(),
  ).length;
  const parts = [];
  if (stored) parts.push(`Store ${stored}`);
  if (removed) parts.push(`${stored ? "remove" : "Remove"} ${removed} from the list`);
  button.textContent = parts.join(", ") || "Nothing to store";
  button.disabled = !parts.length;
  for (const group of document.querySelectorAll("[data-skip-all]")) {
    const open = group.closest("section").querySelector(".purchase:not([data-skipped])");
    group.textContent = open ? "Don’t store any" : "Undo all";
  }
}
countPurchases();

document.addEventListener("change", (event) => {
  if (event.target.matches("[data-keeps]")) event.target.dataset.typed = "";
  if (event.target.matches("[name=cooked_on], [name=store_stockroom]")) {
    suggestExpiry(event.target.form);
  }
  if (event.target.matches(".purchase [name=item]")) {
    showItem(event.target.closest(".purchase"), event.target.value);
  }
  if (event.target.matches("[data-submit]")) event.target.form.requestSubmit();
  if (event.target.matches("[data-tracking-select]")) {
    event.target.form.dataset.tracking = event.target.value;
  }
});

document.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.matches("[data-add]")) {
    const template = button.previousElementSibling;
    const rows = template.previousElementSibling;
    rows.append(template.content.cloneNode(true));
    rows.lastElementChild.querySelector("input, textarea").focus();
    countPurchases();
  } else if (button.matches("[data-suggest]")) {
    const row = button.closest(".purchase");
    row.querySelector("[name=item]").value = button.dataset.suggest;
    showItem(row, button.dataset.suggest, "create" in button.dataset);
    countPurchases();
  } else if (button.matches("[data-skip]")) {
    const row = button.closest(".purchase");
    skipRow(row, !row.hasAttribute("data-skipped"));
    countPurchases();
  } else if (button.matches("[data-skip-all]")) {
    const rows = [...button.closest("section").querySelectorAll(".purchase")];
    const skip = rows.some((row) => !row.hasAttribute("data-skipped"));
    for (const row of rows) skipRow(row, skip);
    countPurchases();
  } else if (button.matches("[data-tag]")) {
    const input = button.form.elements.tags;
    const tags = input.value.split(",").map((tag) => tag.trim()).filter(Boolean);
    const others = tags.filter((tag) => tag.toLowerCase() !== button.dataset.tag);
    if (others.length === tags.length) others.push(button.dataset.tag);
    input.value = others.join(", ");
    showTags();
  } else if (button.matches("[data-filter-toggle]")) {
    openFilters(!filtersOpen);
  } else if (button.matches("[data-filter]")) {
    button.ariaPressed = button.ariaPressed !== "true";
    saveFilters();
    applySearch();
  } else if (button.matches("[data-clear]")) {
    for (const filter of filterButtons()) filter.ariaPressed = false;
    saveFilters();
    searchText = document.querySelector("[data-search]").value = "";
    applySearch();
  } else if (button.matches("[data-step]")) {
    const input = button.parentElement.querySelector("input");
    const servings = Number(input.value.replace(",", ".")) + Number(button.dataset.step);
    // Up to three decimals, as the app writes numbers.
    if (servings > 0 || (servings === 0 && "zero" in input.dataset)) {
      input.value = Number(servings.toFixed(3));
      showAll();
      if ("submit" in input.dataset) {
        stepped.set(input.id, input.value);
        sendSteps();
      }
    }
  } else if (button.matches("[data-all]")) {
    const input = document.getElementById(button.getAttribute("aria-controls"));
    input.value = button.ariaPressed === "true" ? input.defaultValue : button.dataset.all;
    showAll();
  } else if (button.matches("[data-remove]")) {
    button.closest(button.dataset.remove || ".row").remove();
    countPurchases();
  } else if (button.dataset.confirm && button.textContent !== button.dataset.confirm) {
    // The first press only asks. Browser dialogs may be blocked inside Home Assistant.
    event.preventDefault();
    button.textContent = button.dataset.confirm;
  }
});

// Offer the options of the choices for the steps.
document.addEventListener("focusin", (event) => {
  if (event.target.name !== "step_option") return;
  const names = [...document.querySelectorAll(".choice .ingredient")].map(
    (row) =>
      row.querySelector("[name=ingredient_option]").value.trim() ||
      row.querySelector("[name=ingredient_item]").value.trim(),
  );
  const options = [...new Set(names.filter(Boolean))].map((name) => new Option("", name));
  document.getElementById("options").replaceChildren(...options);
});

// Show a recipe with other servings or picks, without losing the scroll position.
let lastPicks;

async function showPicks(form) {
  const url = `${form.getAttribute("action")}?${new URLSearchParams(new FormData(form))}`;
  const { name, value } = document.activeElement;
  lastPicks = url;
  try {
    const response = await fetch(url);
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    if (lastPicks !== url) return; // Something else was picked in the meantime.
    replaceMain(page);
  } catch {
    location.assign(url);
    return;
  }
  history.replaceState(null, "", url);
  countDown();
  const fields = [...document.querySelectorAll("main input")];
  fields.find((field) => field.name === name && field.value === value)?.focus();
}

// Choose the options of a recipe in a popup before it is planned. It shows the form of the
// page that the browser would open without this script.
const popup = document.createElement("dialog");
popup.setAttribute("aria-labelledby", "choose-title");
document.body.append(popup);
let popupOpener; // The form of the recipe on the page below

function showPopup(page) {
  const form = page.querySelector("[data-choose]");
  if (!form) return false;
  popup.replaceChildren(form);
  if (!popup.open) popup.showModal();
  return true;
}

function closePopup() {
  lastPicks = undefined;
  popup.close();
}

async function showChoices(form) {
  const url = `${form.getAttribute("action")}?${new URLSearchParams(new FormData(form))}`;
  const { name, value } = document.activeElement;
  const scroll = popup.scrollTop;
  if (!popup.open) popupOpener = form;
  lastPicks = url;
  try {
    const response = await fetch(url);
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    if (lastPicks !== url) return; // Closed, or something else was picked in the meantime.
    if (!showPopup(page)) throw new Error("No choices");
  } catch {
    location.assign(url); // Shows what is wrong.
    return;
  }
  if (form === popupOpener) return;
  popup.scrollTop = scroll;
  const fields = [...popup.querySelectorAll("input")];
  fields.find((field) => field.name === name && field.value === value)?.focus();
}

popup.addEventListener("click", (event) => {
  const outside = event.target === popup;
  if (!outside && !event.target.closest("[data-close]")) return;
  event.preventDefault();
  closePopup();
});
popup.addEventListener("cancel", () => (lastPicks = undefined));

// Save quick changes without reloading, so the scroll position and search stay.
document.addEventListener("submit", async (event) => {
  const form = event.target;
  const button = event.submitter;
  if ((button?.getAttribute("formmethod") ?? form.method) !== "post") {
    if (!("inline" in form.dataset)) return;
    event.preventDefault();
    if ("popup" in form.dataset || popup.contains(form)) showChoices(form);
    else showPicks(form);
    return;
  }
  if (form.dataset.sending) {
    event.preventDefault(); // A double tap must not save twice.
    return;
  }
  form.dataset.sending = "true";
  if (!("inline" in form.dataset)) return;

  event.preventDefault();
  const inPopup = popup.contains(form);
  const row = inPopup ? popupOpener : form;
  const label = (inPopup ? row.querySelector(".primary") : button)?.getAttribute("aria-label");
  // What was entered for other rows stays.
  const kept = [...document.querySelectorAll("[data-keep]")].filter(
    (input) => input.form !== row && input.value !== input.defaultValue,
  );
  try {
    // form.action would be the button with that name.
    const url = button?.getAttribute("formaction") ?? form.getAttribute("action");
    const response = await fetch(url, { method: "POST", body: new FormData(form, button) });
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    if (inPopup) {
      lastPicks = undefined;
      if (showPopup(page)) return; // Something is wrong with the picks.
      closePopup();
    }
    replaceMain(page);
  } catch {
    location.reload();
    return;
  }
  for (const { id, value } of kept) {
    const input = document.getElementById(id);
    if (input) input.value = value;
  }
  countDown();
  const search = document.querySelector("[data-search]");
  if (search) search.value = searchText;
  showFilters();
  applySearch();
  if (label) document.querySelector(`button[aria-label="${CSS.escape(label)}"]`)?.focus();
});

// Show the time left on running timers. Home Assistant keeps the timers themselves.
function countDown() {
  for (const element of document.querySelectorAll("[data-seconds-left]")) {
    element.dataset.endsAt ??= Date.now() + element.dataset.secondsLeft * 1000;
    const seconds = Math.round((element.dataset.endsAt - Date.now()) / 1000);
    if (seconds <= 0) {
      element.textContent = "Finished";
      element.removeAttribute("data-seconds-left");
      element.closest("form").querySelector("button").hidden = true;
      continue;
    }
    const pad = (number) => String(number).padStart(2, "0");
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor(seconds / 60) % 60;
    element.textContent = hours
      ? `${hours}:${pad(minutes)}:${pad(seconds % 60)}`
      : `${minutes}:${pad(seconds % 60)}`;
  }
}
countDown();
setInterval(countDown, 1000);

// Going back shows the page as it was left, including the mark that it was sent.
addEventListener("pageshow", () => {
  // The browser may have filled in the search again.
  searchText = document.querySelector("[data-search]")?.value ?? "";
  showFilters();
  applySearch();
  for (const row of document.querySelectorAll(".purchase:has([data-skip])")) {
    skipRow(row, row.querySelector("[name=skip]").value !== "");
  }
  countPurchases();
  showAll();
  for (const form of document.forms) {
    delete form.dataset.sending;
    suggestPieces(form);
  }
});
