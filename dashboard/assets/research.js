(() => {
  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    })[ch]);
  }

  function params() {
    return new URLSearchParams(location.search);
  }

  function setParam(key, value) {
    const next = params();
    if (value) next.set(key, value);
    else next.delete(key);
    const query = next.toString();
    history.replaceState(null, "", query ? `${location.pathname}?${query}` : location.pathname);
  }

  function initLibrary() {
    const form = document.getElementById("library-filters");
    const grid = document.getElementById("library-grid");
    if (!form || !grid) return;
    const cards = [...grid.querySelectorAll(".book-card")];
    const fields = ["phase", "topic", "author", "status", "category"];
    fields.forEach((name) => {
      const value = params().get(name);
      if (value && form.elements[name]) form.elements[name].value = value;
    });
    function apply() {
      const phase = form.elements.phase.value;
      const topic = form.elements.topic.value;
      const author = form.elements.author.value;
      const status = form.elements.status.value;
      const category = form.elements.category.value;
      cards.forEach((card) => {
        const topics = (card.dataset.topic || "").split(/\s+/);
        const authors = (card.dataset.author || "").split("|");
        const show =
          (!phase || card.dataset.phase === phase) &&
          (!topic || topics.includes(topic)) &&
          (!author || authors.includes(author)) &&
          (!status || card.dataset.status === status) &&
          (!category || card.dataset.category === category);
        card.hidden = !show;
      });
      fields.forEach((name) => setParam(name, form.elements[name].value));
    }
    form.addEventListener("change", apply);
    form.querySelectorAll("[data-view]").forEach((button) => {
      button.addEventListener("click", () => {
        const view = button.getAttribute("data-view");
        grid.classList.toggle("view-shelf", view === "shelf");
        grid.classList.toggle("view-list", view === "list");
        form.querySelectorAll("[data-view]").forEach((other) => {
          other.setAttribute("aria-pressed", other === button ? "true" : "false");
        });
      });
    });
    apply();
  }

  function initConnections() {
    const form = document.getElementById("connection-filters");
    const list = document.getElementById("connection-text");
    const explorer = document.getElementById("connection-explorer");
    const svg = document.getElementById("connection-svg");
    if (!form || !list) return;
    const items = [...list.querySelectorAll("li[data-from]")];
    const entity = params().get("entity") || "";
    const type = params().get("type") || "";
    if (entity && form.elements.entity) form.elements.entity.value = entity;
    if (type && form.elements.type) form.elements.type.value = type;

    function neighbors(selected, rel) {
      const found = [];
      items.forEach((item) => {
        if (rel && item.dataset.type !== rel) return;
        if (item.dataset.from === selected) found.push(item.dataset.to);
        if (item.dataset.to === selected) found.push(item.dataset.from);
      });
      return [...new Set(found)];
    }

    function draw(selected, rel) {
      if (!explorer || !svg || !selected) {
        if (explorer) explorer.hidden = true;
        return;
      }
      explorer.hidden = false;
      const nearby = neighbors(selected, rel).slice(0, 12);
      const cx = 320;
      const cy = 180;
      const nodes = [`<circle cx="${cx}" cy="${cy}" r="18" fill="#7eb6ff"></circle>`,
        `<text x="${cx}" y="${cy + 36}" text-anchor="middle" fill="#e8eef5" font-size="12">${escapeHtml(selected)}</text>`];
      nearby.forEach((id, index) => {
        const angle = (Math.PI * 2 * index) / Math.max(nearby.length, 1) - Math.PI / 2;
        const x = cx + Math.cos(angle) * 130;
        const y = cy + Math.sin(angle) * 110;
        nodes.push(`<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" stroke="#2a3544"></line>`);
        nodes.push(`<circle cx="${x}" cy="${y}" r="12" fill="#182230" stroke="#7eb6ff"></circle>`);
        nodes.push(`<text x="${x}" y="${y + 28}" text-anchor="middle" fill="#9aa8b8" font-size="11">${escapeHtml(id)}</text>`);
      });
      const neighborList = document.getElementById("connection-neighbors");
      if (neighborList) {
        neighborList.innerHTML = nearby.length
          ? `<ul>${nearby.map((id) => `<li>${escapeHtml(id)}</li>`).join("")}</ul>`
          : "<p>No direct neighbors.</p>";
      }
      svg.innerHTML = nodes.join("");
    }

    function apply() {
      const selected = form.elements.entity.value;
      const rel = form.elements.type.value;
      items.forEach((item) => {
        const matchEntity = !selected || item.dataset.from === selected || item.dataset.to === selected;
        const matchType = !rel || item.dataset.type === rel;
        item.hidden = !(matchEntity && matchType);
      });
      setParam("entity", selected);
      setParam("type", rel);
      draw(selected, rel);
    }
    form.addEventListener("change", apply);
    apply();
  }

  async function initCompare() {
    const select = document.getElementById("observation-select");
    const root = document.getElementById("comparison-root");
    if (!select || !root) return;
    const wanted = params().get("observation");
    if (wanted) select.value = wanted;
    else if ([...select.options].some((option) => option.value === "washington-radar-returns")) {
      select.value = "washington-radar-returns";
    }
    let payload;
    try {
      payload = await fetch("data/research-compare.json").then((r) => r.json());
    } catch {
      return;
    }
    function render() {
      const observation = payload.observations.find((item) => item.slug === select.value) || payload.observations[0];
      if (!observation) return;
      setParam("observation", observation.slug);
      const rows = payload.hypotheses.map((hypothesis) => {
        const reading = (hypothesis.readings || {})[observation.id] || {};
        const text = reading.text || "No sourced reading has been published for this pair yet.";
        const label = reading.label || "interpretation";
        const kind = hypothesis.kind_label || hypothesis.kind;
        return `<article class="panel"><h3>${escapeHtml(hypothesis.title)}</h3><p class="caption">${escapeHtml(kind)} · ${escapeHtml(label)}</p><p>${escapeHtml(text)}</p></article>`;
      });
      root.innerHTML = `<p><strong>Observation.</strong> ${escapeHtml(observation.statement)} (${escapeHtml(observation.source_id)} · ${escapeHtml(observation.locator)})</p>${rows.join("")}`;
    }
    select.addEventListener("change", render);
    render();
  }

  document.addEventListener("DOMContentLoaded", () => {
    initLibrary();
    initConnections();
    initCompare().catch(() => {});
  });
})();
