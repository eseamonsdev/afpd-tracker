document.querySelectorAll("[data-online-presence]").forEach((container) => {
  const filters = container.querySelector("[data-presence-filters]");
  const buttons = container.querySelectorAll("[data-presence-filter]");
  const entries = container.querySelectorAll("[data-presence-entry]");
  const photos = container.querySelector("[data-presence-photos]");
  const photoCount = container.querySelectorAll("[data-presence-photo]").length;
  const table = container.querySelector("[data-presence-table]");
  const status = container.querySelector("[data-presence-status]");
  const empty = container.querySelector("[data-presence-empty]");

  if (!filters || !buttons.length || !status || !empty) return;

  function showCategory(category) {
    let visibleCount = 0;
    entries.forEach((entry) => {
      const categories = entry.dataset.presenceEntry.split(/\s+/);
      entry.hidden = category !== "all" && !categories.includes(category);
      if (!entry.hidden) visibleCount += 1;
    });
    if (table) table.hidden = visibleCount === 0;
    if (photos) {
      photos.hidden = category !== "all" && category !== "photos";
      if (!photos.hidden) visibleCount += photoCount;
    }
    buttons.forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.presenceFilter === category));
    });
    status.textContent = `${visibleCount} ${visibleCount === 1 ? "entry" : "entries"}`;
    empty.hidden = visibleCount !== 0;
  }

  buttons.forEach((button) => {
    button.addEventListener("click", () => showCategory(button.dataset.presenceFilter));
  });
  showCategory("all");
  filters.hidden = false;
  status.hidden = false;
});
