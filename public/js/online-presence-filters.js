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
      entry.hidden = !categories.includes(category);
      if (!entry.hidden) visibleCount += 1;
    });
    if (table) table.hidden = visibleCount === 0;
    if (photos) {
      photos.hidden = category !== "photos";
      if (!photos.hidden) visibleCount += photoCount;
    }
    buttons.forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.presenceFilter === category));
    });
    status.textContent = `${visibleCount} ${visibleCount === 1 ? "entry" : "entries"}`;
    empty.hidden = visibleCount !== 0;
  }

  const availableButtons = [...buttons].filter((button) => {
    const category = button.dataset.presenceFilter;
    const hasEntries = [...entries].some((entry) =>
      entry.dataset.presenceEntry.split(/\s+/).includes(category)
    );
    const hasPhotos = category === "photos" && photoCount > 0;
    button.hidden = !hasEntries && !hasPhotos;
    return !button.hidden;
  });

  availableButtons.forEach((button) => {
    button.addEventListener("click", () => showCategory(button.dataset.presenceFilter));
  });
  showCategory(availableButtons[0]?.dataset.presenceFilter ?? "photos");
  filters.hidden = availableButtons.length === 0;
  status.hidden = false;
});
