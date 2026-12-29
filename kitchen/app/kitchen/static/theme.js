// Use the colors of Home Assistant when its Material You theme is selected. The theme defines
// the colors, and Material You Utilities, if installed, replaces them with the user's own.
// Without the theme, or outside Home Assistant, kitchen.css keeps its own colors.
//
// This runs before the page is drawn, so that it does not flash in the wrong colors.
(() => {
  const COLORS = [
    "primary",
    "on-primary",
    "secondary-container",
    "on-secondary-container",
    "tertiary-container",
    "on-tertiary-container",
    "error-container",
    "on-error-container",
    "surface",
    "surface-container",
    "on-surface",
    "on-surface-variant",
    "outline-variant",
  ].map((name) => `--md-sys-color-${name}`);

  let source;
  try {
    // Ingress serves this page from the same origin as Home Assistant around it.
    source = parent.document;
  } catch {
    return;
  }
  const homeAssistant = source.querySelector("home-assistant");
  if (!homeAssistant) return;

  const root = document.documentElement;

  function applyTheme() {
    const themes = homeAssistant.hass?.themes;
    const styles = parent.getComputedStyle(source.documentElement);
    const colors = COLORS.map((name) => styles.getPropertyValue(name).trim());
    // Home Assistant sets some of these colors for every theme, so check the name as well.
    if (themes?.theme?.includes("Material You") && colors.every(Boolean)) {
      COLORS.forEach((name, index) => root.style.setProperty(name, colors[index]));
      root.dataset.materialYou = themes.darkMode ? "dark" : "light";
    } else {
      COLORS.forEach((name) => root.style.removeProperty(name));
      delete root.dataset.materialYou;
    }
  }

  // Follow changes of the theme, its colors and dark mode while the page is open.
  const observer = new MutationObserver(applyTheme);
  addEventListener("pageshow", () => {
    applyTheme();
    observer.observe(source.documentElement, {
      attributeFilter: ["style"],
      characterData: true,
      childList: true,
      subtree: true,
    });
  });
  addEventListener("pagehide", () => observer.disconnect());
  applyTheme();
})();
