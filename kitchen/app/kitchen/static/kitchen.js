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

document.addEventListener("input", (event) => {
  if (event.target.name === "pieces") event.target.dataset.typed = event.target.value;
  else suggestPieces(event.target.form);
  if (event.target.name === "tags") showTags();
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

function showItem(row, name) {
  const option = itemOption(name);
  if (!option) return; // Not in the catalog. What was entered stays.
  const { tracking, unit, stockroom, usual, expiry } = option.dataset;
  const fields = (field) => row.querySelector(`[name="${field}"]`);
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
    showItem(row, button.dataset.suggest);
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
    if (servings > 0) input.value = Number(servings.toFixed(3));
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
    document.querySelector("main").replaceWith(page.querySelector("main"));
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
    document.querySelector("main").replaceWith(page.querySelector("main"));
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
  for (const form of document.forms) {
    delete form.dataset.sending;
    suggestPieces(form);
  }
});
