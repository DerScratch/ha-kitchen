// The delegated listeners keep working after data-inline forms replace the page's content.

// Filter lists while typing, and hide groups without a match.
let searchText = "";

function applySearch() {
  const words = searchText.toLowerCase().split(/\s+/).filter(Boolean);
  for (const group of document.querySelectorAll("[data-group]")) {
    let matches = 0;
    for (const row of group.querySelectorAll("[data-text]")) {
      const text = row.dataset.text.toLowerCase();
      row.hidden = !words.every((word) => text.includes(word));
      if (!row.hidden) matches += 1;
    }
    group.hidden = matches === 0;
  }
}

document.addEventListener("input", (event) => {
  if (!event.target.matches("[data-search]")) return;
  searchText = event.target.value;
  applySearch();
});

// Enter in the search field of a form must not save the form.
document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.matches("[data-search]")) event.preventDefault();
});

document.addEventListener("change", (event) => {
  if (event.target.matches("[data-tracking-select]")) {
    event.target.form.dataset.tracking = event.target.value;
  }
});

document.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.matches("[data-add]")) {
    const section = button.closest("section");
    const row = section.querySelector("template").content.cloneNode(true);
    section.querySelector("[data-rows]").append(row);
    section.querySelector("[data-rows]").lastElementChild.querySelector("input, textarea").focus();
  } else if (button.matches("[data-remove]")) {
    button.closest(".row").remove();
  } else if (button.dataset.confirm && button.textContent !== button.dataset.confirm) {
    // The first press only asks. Browser dialogs may be blocked inside Home Assistant.
    event.preventDefault();
    button.textContent = button.dataset.confirm;
  }
});

// Save quick changes without reloading, so the scroll position and search stay.
document.addEventListener("submit", async (event) => {
  const form = event.target;
  if (form.method !== "post") return;
  if (form.dataset.sending) {
    event.preventDefault(); // A double tap must not save twice.
    return;
  }
  form.dataset.sending = "true";
  if (!("inline" in form.dataset)) return;

  event.preventDefault();
  const label = event.submitter?.getAttribute("aria-label");
  try {
    // form.action would be the button with that name.
    const response = await fetch(form.getAttribute("action"), {
      method: "POST",
      body: new FormData(form, event.submitter),
    });
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    document.querySelector("main").replaceWith(page.querySelector("main"));
  } catch {
    location.reload();
    return;
  }
  const search = document.querySelector("[data-search]");
  if (search) search.value = searchText;
  applySearch();
  if (label) document.querySelector(`button[aria-label="${CSS.escape(label)}"]`)?.focus();
});

// Going back shows the page as it was left, including the mark that it was sent.
addEventListener("pageshow", () => {
  for (const form of document.forms) delete form.dataset.sending;
});
