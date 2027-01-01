(() => {
  const COV = {
    full_text: { label: "full text", color: "#3ddc97" },
    partial_text: { label: "partial text", color: "#f0b429" },
    catalog_only: { label: "catalog only", color: "#6b7c93" },
    unavailable: { label: "unavailable", color: "#e85d5d" },
  };
  const COV_ORDER = ["full_text", "partial_text", "catalog_only", "unavailable"];

  const chartInstances = [];

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    })[ch]);
  }

  function safeHref(url) {
    try {
      const parsed = new URL(url, window.location.href);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") return escapeHtml(parsed.href);
    } catch {
      return "#";
    }
    return "#";
  }

  function fmtCov(key) {
    return COV[key]?.label || key;
  }

  function covBadge(key) {
    return `<span class="cov-badge cov-${key}">${fmtCov(key)}</span>`;
  }

  function isPdfUrl(url) {
    return /\.pdf(\?|#|$)/i.test(url || "");
  }

  function pageChips(claim, sourceUrl) {
    if (!claim.pages?.length) return "";
    const pdf = isPdfUrl(sourceUrl);
    return claim.pages
      .map((p) => {
        const href = pdf ? `${sourceUrl}#page=${p}` : sourceUrl;
        const target = pdf ? ` target="_blank" rel="noopener"` : "";
        return `<a href="${safeHref(href)}"${target}>PDF p.${escapeHtml(p)}</a>`;
      })
      .join("");
  }

  function destroyCharts() {
    while (chartInstances.length) chartInstances.pop().destroy();
  }

  function chartDefaults() {
    Chart.defaults.color = "#9aa8b8";
    Chart.defaults.borderColor = "#2a3544";
    Chart.defaults.font.family = "'Syne', system-ui, sans-serif";
  }

  function stackedPublisherChart(canvas, publisherCoverage, onSelect) {
    const pubs = Object.entries(publisherCoverage).sort((a, b) => {
      const ta = COV_ORDER.reduce((s, k) => s + (a[1][k] || 0), 0);
      const tb = COV_ORDER.reduce((s, k) => s + (b[1][k] || 0), 0);
      return tb - ta;
    });
    const labels = pubs.map(([p]) => p);
    const datasets = COV_ORDER.map((key) => ({
      label: fmtCov(key),
      data: pubs.map(([, c]) => c[key] || 0),
      backgroundColor: COV[key].color,
      stack: "cov",
    }));
    const ch = new Chart(canvas, {
      type: "bar",
      data: { labels, datasets },
      options: {
        indexAxis: "y",
        responsive: true,
        plugins: {
          legend: { position: "bottom" },
          tooltip: { mode: "index" },
        },
        scales: { x: { stacked: true }, y: { stacked: true } },
        onClick: (_e, elems) => {
          if (!elems.length || !onSelect) return;
          const pub = labels[elems[0].index];
          const ds = COV_ORDER[elems[0].datasetIndex];
          onSelect({ publisher: pub, coverage: ds });
        },
      },
    });
    chartInstances.push(ch);
  }

  function yearHistogram(canvas, yearCounts, onSelect) {
    const known = Object.entries(yearCounts).filter(([y]) => y !== "unknown");
    const years = known.map(([y]) => parseInt(y, 10)).sort((a, b) => a - b);
    if (!years.length) return;
    const min = years[0];
    const max = years[years.length - 1];
    const labels = [];
    const data = [];
    for (let y = min; y <= max; y += 1) {
      labels.push(String(y));
      data.push(yearCounts[String(y)] || 0);
    }
    const unknown = yearCounts.unknown || 0;
    if (unknown) {
      labels.push("unknown");
      data.push(unknown);
    }
    const ch = new Chart(canvas, {
      type: "bar",
      data: {
        labels,
        datasets: [{ label: "Listings", data, backgroundColor: "#7eb6ff" }],
      },
      options: {
        responsive: true,
        plugins: { legend: { display: false } },
        onClick: (_e, elems) => {
          if (!elems.length || !onSelect) return;
          onSelect({ year: labels[elems[0].index] });
        },
      },
    });
    chartInstances.push(ch);
  }

  function placeBar(canvas, placeCounts, onSelect) {
    const entries = Object.entries(placeCounts).sort((a, b) => b[1] - a[1]);
    const na = entries.find(([p]) => p === "N/A");
    const rest = entries.filter(([p]) => p !== "N/A");
    const top = rest.slice(0, 15);
    const otherSum = rest.slice(15).reduce((s, [, c]) => s + c, 0);
    const labels = top.map(([p]) => p);
    const data = top.map(([, c]) => c);
    if (na) {
      labels.push("N/A");
      data.push(na[1]);
    }
    if (otherSum) {
      labels.push("Other");
      data.push(otherSum);
    }
    const topSet = new Set(top.map(([p]) => p));
    const ch = new Chart(canvas, {
      type: "bar",
      data: {
        labels,
        datasets: [{ label: "Listings", data, backgroundColor: "#3ddc97" }],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        plugins: { legend: { display: false } },
        onClick: (_e, elems) => {
          if (!elems.length || !onSelect) return;
          const place = labels[elems[0].index];
          onSelect({ place, topSet });
        },
      },
    });
    chartInstances.push(ch);
  }

  function coverageByRelease(canvas, byRelease) {
    const ids = Object.keys(byRelease).sort((a, b) => parseInt(a, 10) - parseInt(b, 10));
    const datasets = COV_ORDER.map((key) => ({
      label: fmtCov(key),
      data: ids.map((id) => byRelease[id][key] || 0),
      backgroundColor: COV[key].color,
    }));
    const ch = new Chart(canvas, {
      type: "bar",
      data: { labels: ids.map((id) => `R${id}`), datasets },
      options: {
        responsive: true,
        scales: { x: { stacked: true }, y: { stacked: true } },
        plugins: { legend: { position: "bottom" } },
      },
    });
    chartInstances.push(ch);
  }

  function publicationLine(canvas, series) {
    const ch = new Chart(canvas, {
      type: "line",
      data: {
        labels: series.map((r) => `R${r.release_id}`),
        datasets: [
          {
            label: "Files added",
            data: series.map((r) => r.files_added),
            borderColor: "#7eb6ff",
            tension: 0.25,
          },
          {
            label: "Cumulative",
            data: series.map((r) => r.cumulative),
            borderColor: "#f0b429",
            tension: 0.25,
          },
        ],
      },
      options: { responsive: true, plugins: { legend: { position: "bottom" } } },
    });
    chartInstances.push(ch);
  }

  function doughnut(canvas, coverage, onSelect) {
    const keys = COV_ORDER.filter((k) => coverage[k]);
    const ch = new Chart(canvas, {
      type: "doughnut",
      data: {
        labels: keys.map(fmtCov),
        datasets: [
          {
            data: keys.map((k) => coverage[k]),
            backgroundColor: keys.map((k) => COV[k].color),
          },
        ],
      },
      options: {
        onClick: (_e, elems) => {
          if (!elems.length || !onSelect) return;
          onSelect({ coverage: keys[elems[0].index] });
        },
      },
    });
    chartInstances.push(ch);
  }

  function simpleBar(canvas, counts, label, onSelect, keyName) {
    const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
    const ch = new Chart(canvas, {
      type: "bar",
      data: {
        labels: entries.map(([k]) => k.replace(/_/g, " ")),
        datasets: [{ label, data: entries.map(([, v]) => v), backgroundColor: "#7eb6ff" }],
      },
      options: {
        indexAxis: "y",
        plugins: { legend: { display: false } },
        onClick: (_e, elems) => {
          if (!elems.length || !onSelect) return;
          onSelect({ [keyName]: entries[elems[0].index][0] });
        },
      },
    });
    chartInstances.push(ch);
  }

  function pagesBar(canvas, documents) {
    const rows = documents
      .filter((d) => d.pages_examined)
      .sort((a, b) => b.pages_examined - a.pages_examined)
      .slice(0, 40);
    const ch = new Chart(canvas, {
      type: "bar",
      data: {
        labels: rows.map((d) => d.listing_label),
        datasets: [{ label: "Pages examined", data: rows.map((d) => d.pages_examined), backgroundColor: "#6b7c93" }],
      },
      options: {
        indexAxis: "y",
        plugins: { legend: { display: false } },
        scales: { y: { ticks: { font: { size: 9 } } } },
      },
    });
    chartInstances.push(ch);
  }

  function makeChartPanel(title, caption, tall) {
    const el = document.createElement("section");
    el.className = `panel chart-panel${tall ? " tall" : ""}`;
    el.innerHTML = `<h3>${escapeHtml(title)}</h3><p class="caption">${escapeHtml(caption)}</p><canvas role="img" aria-label="${escapeHtml(title)}"></canvas>`;
    return el;
  }

  function attachChartTable(panel, headers, rows) {
    const details = document.createElement("details");
    details.className = "chart-data";
    const summary = document.createElement("summary");
    summary.textContent = "Chart data";
    const table = document.createElement("table");
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    headers.forEach((h) => {
      const th = document.createElement("th");
      th.textContent = h;
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);
    const tbody = document.createElement("tbody");
    rows.forEach((row) => {
      const tr = document.createElement("tr");
      row.forEach((cell) => {
        const td = document.createElement("td");
        td.textContent = String(cell ?? "");
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(thead);
    table.appendChild(tbody);
    details.appendChild(summary);
    details.appendChild(table);
    panel.appendChild(details);
  }

  function createFilterBar(container, onChange) {
    container.innerHTML = `
      <input type="search" id="filter-search" placeholder="Search label..." aria-label="Search label" />
      <select id="filter-publisher" aria-label="Publisher"><option value="">All publishers</option></select>
      <select id="filter-year" aria-label="Catalog year"><option value="">All years</option></select>
      <select id="filter-place" aria-label="Catalog place"><option value="">All places</option></select>
      <select id="filter-coverage" aria-label="Coverage"><option value="">All coverage</option></select>
      <button type="button" id="filter-clear">Clear</button>`;
    const state = { publisher: "", year: "", place: "", coverage: "", q: "" };
    const apply = () => onChange({ ...state });
    container.querySelector("#filter-search").addEventListener("input", (e) => {
      state.q = e.target.value.toLowerCase();
      apply();
    });
    ["publisher", "year", "place", "coverage"].forEach((key) => {
      container.querySelector(`#filter-${key}`).addEventListener("change", (e) => {
        state[key] = e.target.value;
        apply();
      });
    });
    container.querySelector("#filter-clear").addEventListener("click", () => {
      Object.keys(state).forEach((k) => {
        state[k] = "";
      });
      container.querySelector("#filter-search").value = "";
      container.querySelectorAll("select").forEach((s) => {
        s.value = "";
      });
      apply();
    });
    return {
      setOptions(docs) {
        const fill = (id, values) => {
          const sel = container.querySelector(id);
          const cur = sel.value;
          const rest = sel.innerHTML.split("</option>")[0] + "</option>";
          sel.innerHTML =
            rest +
            [...values]
              .sort()
              .map((v) => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`)
              .join("");
          sel.value = cur;
        };
        fill("#filter-publisher", new Set(docs.map((d) => d.publisher || "unknown")));
        fill(
          "#filter-year",
          new Set(docs.map((d) => (d.catalog_year == null ? "unknown" : String(d.catalog_year)))),
        );
        fill("#filter-place", new Set(docs.map((d) => d.location || "unknown")));
        fill("#filter-coverage", new Set(docs.map((d) => d.coverage)));
      },
      setFilter(patch) {
        Object.assign(state, patch);
        const setSelect = (id, value) => {
          const sel = container.querySelector(id);
          const next = value || "";
          if (next && ![...sel.options].some((o) => o.value === next)) {
            const opt = document.createElement("option");
            opt.value = next;
            opt.textContent = next;
            sel.appendChild(opt);
          }
          sel.value = next;
        };
        if ("publisher" in patch) setSelect("#filter-publisher", patch.publisher);
        if ("coverage" in patch) setSelect("#filter-coverage", patch.coverage);
        if ("year" in patch) {
          const y = patch.year;
          setSelect("#filter-year", y == null || y === "" ? (y === null ? "unknown" : "") : String(y));
        }
        if ("place" in patch) setSelect("#filter-place", patch.place);
        apply();
      },
      getState: () => ({ ...state }),
    };
  }

  function publisherOf(doc) {
    return doc.publisher || "unknown";
  }

  function placeOf(doc) {
    return doc.location || "unknown";
  }

  function matchFilters(doc, f, topSet) {
    if (f.q && !doc.listing_label.toLowerCase().includes(f.q)) return false;
    if (f.publisher && publisherOf(doc) !== f.publisher) return false;
    if (f.coverage && doc.coverage !== f.coverage) return false;
    const y = doc.catalog_year == null ? "unknown" : String(doc.catalog_year);
    if (f.year && y !== String(f.year)) return false;
    if (f.place) {
      const place = placeOf(doc);
      if (f.place === "Other" && topSet) {
        if (place === "N/A" || topSet.has(place)) return false;
      } else if (place !== f.place) return false;
    }
    return true;
  }

  async function initHome() {
    chartDefaults();
    const data = await fetch("data/index.json").then((r) => r.json());
    const stats = data.stats;
    const statEl = document.getElementById("stat-line");
    const repeat = stats.repeated_labels[0];
    statEl.innerHTML = `
      <span>${stats.listings} listings</span>
      <span>${stats.distinct_labels} distinct labels</span>
      <span>${stats.repeated_labels.length ? "Repeat: " + escapeHtml(repeat) : "No cross-release repeats"}</span>`;

    const charts = document.getElementById("home-charts");
    const aggr = data.home_aggregates;
    let topPlaceSet = null;

    function renderTable(f) {
      const body = document.getElementById("corpus-body");
      const rows = data.documents.filter((d) => matchFilters(d, f, f.place === "Other" ? topPlaceSet : null));
      body.innerHTML = rows
        .map(
          (d) => `<tr>
          <td><a href="release-${escapeHtml(d.release_id)}.html#${escapeHtml(d.anchor)}">${escapeHtml(d.listing_label)}</a></td>
          <td>${escapeHtml(d.release_id)}</td>
          <td>${escapeHtml(publisherOf(d))}</td>
          <td>${escapeHtml(d.catalog_year ?? "unknown")}</td>
          <td>${escapeHtml(placeOf(d))}</td>
          <td>${covBadge(d.coverage)}</td>
        </tr>`,
        )
        .join("");
    }

    const filters = createFilterBar(document.getElementById("corpus-filters"), renderTable);
    filters.setOptions(data.documents);

    function onChartFilter(patch) {
      const cur = filters.getState();
      const yearStr = patch.year !== undefined ? String(patch.year) : "";
      const same =
        (patch.publisher && patch.publisher === cur.publisher && patch.coverage === cur.coverage) ||
        (patch.year !== undefined && yearStr === (cur.year || "")) ||
        (patch.place && patch.place === cur.place);
      if (same) {
        topPlaceSet = null;
        filters.setFilter({ publisher: "", coverage: "", year: "", place: "" });
      } else {
        topPlaceSet = patch.place === "Other" ? patch.topSet || null : null;
        filters.setFilter({
          publisher: patch.publisher || "",
          coverage: patch.coverage || "",
          year: patch.year !== undefined ? String(patch.year) : "",
          place: patch.place || "",
        });
      }
      document.getElementById("corpus-section").scrollIntoView({ behavior: "smooth" });
    }

    destroyCharts();
    charts.innerHTML = "";
    const p1 = makeChartPanel(
      "Publisher x coverage",
      "Publishing bucket from the catalog (distinct labels). Click a segment to filter the list.",
    );
    charts.appendChild(p1);
    stackedPublisherChart(p1.querySelector("canvas"), aggr.publisher_coverage, onChartFilter);
    attachChartTable(
      p1,
      ["Publisher", "Coverage", "Listings"],
      Object.entries(aggr.publisher_coverage).flatMap(([pub, counts]) =>
        COV_ORDER.filter((k) => counts[k]).map((k) => [pub, fmtCov(k), counts[k]]),
      ),
    );

    const p2 = makeChartPanel("Catalog year", "Encounter or document date from the catalog. Unknown includes N/A and undated.");
    charts.appendChild(p2);
    yearHistogram(p2.querySelector("canvas"), aggr.catalog_year_counts, onChartFilter);
    attachChartTable(
      p2,
      ["Year", "Listings"],
      Object.entries(aggr.catalog_year_counts).sort((a, b) => String(a[0]).localeCompare(String(b[0]), undefined, { numeric: true })),
    );

    const p3 = makeChartPanel("Catalog place", "Top places; Western and Westen United States are separate catalog strings.");
    charts.appendChild(p3);
    placeBar(p3.querySelector("canvas"), aggr.place_counts, onChartFilter);
    attachChartTable(
      p3,
      ["Place", "Listings"],
      Object.entries(aggr.place_counts).sort((a, b) => b[1] - a[1]),
    );

    const p4 = makeChartPanel("Coverage by release", "Per-release listing counts.");
    charts.appendChild(p4);
    coverageByRelease(p4.querySelector("canvas"), data.coverage_by_release);
    attachChartTable(
      p4,
      ["Release", "Coverage", "Listings"],
      Object.keys(data.coverage_by_release)
        .sort((a, b) => parseInt(a, 10) - parseInt(b, 10))
        .flatMap((id) => COV_ORDER.filter((k) => data.coverage_by_release[id][k]).map((k) => [id, fmtCov(k), data.coverage_by_release[id][k]])),
    );

    const p5 = makeChartPanel(
      "PURSUE publication",
      "When each batch was published (2026), not catalog year.",
      true,
    );
    charts.appendChild(p5);
    publicationLine(p5.querySelector("canvas"), data.publication_series);
    attachChartTable(
      p5,
      ["Release", "Date", "Files added", "Cumulative"],
      data.publication_series.map((r) => [r.release_id, r.date, r.files_added, r.cumulative]),
    );

    const cards = document.getElementById("release-cards");
    cards.innerHTML = data.releases
      .map((r) => {
        const c = r.coverage;
        const total = c.total || 1;
        const segs = COV_ORDER.map(
          (k) => `<span style="width:${((c[k] || 0) / total) * 100}%;background:${COV[k].color}"></span>`,
        ).join("");
        return `<a class="release-card" href="release-${escapeHtml(r.release_id)}.html">
          <h3>Release ${escapeHtml(r.release_id)}</h3>
          <div class="meta">${escapeHtml(r.release_date)} / run ${escapeHtml(r.run_id)}</div>
          <div class="mini-coverage">${segs}</div>
          <div>${escapeHtml(c.total)} files</div>
        </a>`;
      })
      .join("");

    renderTable(filters.getState());
  }

  function idToAnchor(documents, docId) {
    const hit = documents.find((d) => d.listing_label.toUpperCase() === docId.toUpperCase());
    return hit?.anchor;
  }

  async function initRelease() {
    chartDefaults();
    const rid = document.body.dataset.releaseId;
    const data = await fetch(`data/release-${rid}.json`).then((r) => r.json());
    document.getElementById("release-meta").innerHTML = `
      Report ${escapeHtml(data.report_date)} / Published ${escapeHtml(data.release_date)} / Run <code>${escapeHtml(data.run_id)}</code>`;
    document.getElementById("exec-summary").innerHTML = `<h2>Executive summary</h2><p>${escapeHtml(data.executive_summary || "")}</p>`;

    const findings = document.getElementById("key-findings");
    if (data.key_findings?.length) {
      findings.innerHTML = `<h2>Key findings</h2>${data.key_findings
        .map(
          (f) =>
            `<div class="finding-block"><p>${escapeHtml(f.text)}</p><div class="finding-chips">${(f.document_ids || [])
              .map((id) => {
                const a = idToAnchor(data.documents, id);
                return a ? `<a href="#${escapeHtml(a)}">${escapeHtml(id)}</a>` : `<span>${escapeHtml(id)}</span>`;
              })
              .join("")}</div></div>`,
        )
        .join("")}`;
    } else {
      findings.innerHTML = "";
    }

    const charts = document.getElementById("release-charts");
    destroyCharts();
    charts.innerHTML = "";
    let topPlaceSet = null;
    const filters = createFilterBar(document.getElementById("release-filters"), renderCards);
    filters.setOptions(data.documents);

    function onChartFilter(patch) {
      topPlaceSet = patch.place === "Other" ? patch.topSet || null : null;
      filters.setFilter({
        publisher: patch.publisher || "",
        coverage: patch.coverage || "",
        year: patch.year !== undefined ? String(patch.year) : "",
        place: patch.place || "",
      });
      document.getElementById("release-list-section").scrollIntoView({ behavior: "smooth" });
    }

    const c1 = makeChartPanel("This batch: publisher x coverage", "All listings in this release.");
    charts.appendChild(c1);
    stackedPublisherChart(c1.querySelector("canvas"), data.publisher_coverage, onChartFilter);
    attachChartTable(
      c1,
      ["Publisher", "Coverage", "Listings"],
      Object.entries(data.publisher_coverage).flatMap(([pub, counts]) =>
        COV_ORDER.filter((k) => counts[k]).map((k) => [pub, fmtCov(k), counts[k]]),
      ),
    );
    const c2 = makeChartPanel("Catalog year", "Dates on catalog records in this release.");
    charts.appendChild(c2);
    yearHistogram(c2.querySelector("canvas"), data.catalog_year_counts, onChartFilter);
    attachChartTable(
      c2,
      ["Year", "Listings"],
      Object.entries(data.catalog_year_counts).sort((a, b) => String(a[0]).localeCompare(String(b[0]), undefined, { numeric: true })),
    );
    const c3 = makeChartPanel("Catalog place", "Place strings from the catalog.");
    charts.appendChild(c3);
    placeBar(c3.querySelector("canvas"), data.place_counts, onChartFilter);
    attachChartTable(
      c3,
      ["Place", "Listings"],
      Object.entries(data.place_counts).sort((a, b) => b[1] - a[1]),
    );
    const c4 = makeChartPanel("Coverage", "How much text was examined.");
    charts.appendChild(c4);
    doughnut(c4.querySelector("canvas"), data.coverage, onChartFilter);
    attachChartTable(
      c4,
      ["Coverage", "Listings"],
      COV_ORDER.filter((k) => data.coverage[k]).map((k) => [fmtCov(k), data.coverage[k]]),
    );
    const c5 = makeChartPanel("Claim types", "Attributed claim kinds with page citations.");
    charts.appendChild(c5);
    simpleBar(c5.querySelector("canvas"), data.claim_type_counts, "Claims", null, "type");
    attachChartTable(
      c5,
      ["Claim type", "Claims"],
      Object.entries(data.claim_type_counts || {}).sort((a, b) => b[1] - a[1]),
    );
    const c6 = makeChartPanel("Source access", "How document text was obtained.");
    charts.appendChild(c6);
    simpleBar(c6.querySelector("canvas"), data.source_method_counts, "Method", null, "method");
    attachChartTable(
      c6,
      ["Method", "Listings"],
      Object.entries(data.source_method_counts || {}).sort((a, b) => b[1] - a[1]),
    );
    const c7 = makeChartPanel("Pages examined", "Documents with page counts (top 40).");
    charts.appendChild(c7);
    pagesBar(c7.querySelector("canvas"), data.documents);
    attachChartTable(
      c7,
      ["Document", "Pages examined"],
      data.documents
        .filter((d) => d.pages_examined)
        .sort((a, b) => b.pages_examined - a.pages_examined)
        .slice(0, 40)
        .map((d) => [d.listing_label, d.pages_examined]),
    );

    const qp = document.getElementById("quality-panel");
    if (Array.isArray(data.quality_checks)) {
      qp.innerHTML = `<h2>Quality checks</h2><ul>${data.quality_checks
        .slice(0, 40)
            .map((i) => `<li><strong>${escapeHtml(i.severity)}</strong> <code>${escapeHtml(i.code)}</code> - ${escapeHtml(i.message)}</li>`)
        .join("")}${data.quality_checks.length > 40 ? "<li>...</li>" : ""}</ul>`;
    } else {
      qp.innerHTML = `<h2>Quality checks</h2><p>No duplicate-summary, mismatched-identity, or analysis-flag issues were detected.</p>`;
    }

    const news = document.getElementById("news-body");
    if (data.news?.length) {
      news.innerHTML = `<ul>${data.news.map((n) => `<li><a href="${safeHref(n.url)}" target="_blank" rel="noopener">${escapeHtml(n.title)}</a> - ${escapeHtml(n.summary)}</li>`).join("")}</ul>`;
    } else {
      news.innerHTML = "<p>No news items for this cycle.</p>";
    }

    function renderCards(f) {
      const host = document.getElementById("document-cards");
      const docs = data.documents.filter((d) => matchFilters(d, f, f.place === "Other" ? topPlaceSet : null));
      host.innerHTML = docs
        .map((d) => {
          const claims = (d.claims || [])
            .map(
              (c) => `<li><span class="claim-type">${escapeHtml((c.type || "").replace(/_/g, " "))}</span> ${escapeHtml(c.statement)}
              <div class="page-chips">${pageChips(c, d.source_url)}</div></li>`,
            )
            .join("");
          return `<article class="doc-card" id="${escapeHtml(d.anchor)}">
            <header>
              <div class="doc-glyph" style="border-color:${COV[d.coverage]?.color || "#6b7c93"}">PDF</div>
              <div>
                <h3>${escapeHtml(d.listing_label)}</h3>
                <div class="meta">${d.title !== d.listing_label ? escapeHtml(d.title) : ""}</div>
              </div>
            </header>
            <div class="meta-grid">
              <span>Publisher: ${escapeHtml(publisherOf(d))}</span>
              <span>Date: ${escapeHtml(d.catalog_date || "-")}</span>
              <span>Place: ${escapeHtml(placeOf(d))}</span>
              <span>${covBadge(d.coverage)}</span>
              ${d.newness ? `<span>${escapeHtml(d.newness)}</span>` : ""}
            </div>
            ${d.source_access?.raw ? `<p><strong>Source access:</strong> ${escapeHtml(d.source_access.raw)}</p>` : ""}
            <p>${escapeHtml(d.summary)}</p>
            ${d.relevance ? `<p><em>${escapeHtml(d.relevance)}</em></p>` : ""}
            ${claims ? `<h4>Attributed claims</h4><ul class="claims">${claims}</ul>` : ""}
            ${d.limitations ? `<p><strong>Limits:</strong> ${escapeHtml(d.limitations)}</p>` : ""}
            <p><a href="${safeHref(d.source_url)}" target="_blank" rel="noopener">Open source</a></p>
          </article>`;
        })
        .join("");
    }
    renderCards(filters.getState());

    if (location.hash) {
      const el = document.querySelector(location.hash);
      if (el) el.scrollIntoView();
    }
  }

  function documentLinks(plate) {
    return (plate.links || [])
      .map((link) => {
        if (link.href) {
          return `<a href="${escapeHtml(link.href)}">${escapeHtml(link.label)}</a>`;
        }
        return escapeHtml(link.label);
      })
      .join(" · ");
  }

  function plateCard(plate) {
    return `<article class="plate-card" id="${escapeHtml(plate.id)}">
      <a class="plate-image" href="${escapeHtml(plate.image)}">
        <img src="${escapeHtml(plate.image)}" alt="${escapeHtml(plate.label + " " + plate.title)}" width="1024" height="1024" loading="lazy" decoding="async" />
      </a>
      <div class="plate-body">
        <h3>${escapeHtml(plate.title)}</h3>
        <p class="plate-docs">${documentLinks(plate)}</p>
        <blockquote>${escapeHtml(plate.quote)}</blockquote>
        <p><strong>Assessment:</strong> ${escapeHtml(plate.assessment)}</p>
        <p class="caption">${escapeHtml(plate.inferred)}</p>
        <p class="plate-label">${escapeHtml(plate.label)}</p>
      </div>
    </article>`;
  }

  async function initReconstructions() {
    const data = await fetch("data/reconstructions.json").then((r) => r.json());
    const notice = document.getElementById("recon-notice");
    if (notice && data.notice) notice.textContent = data.notice;

    const gallery = document.getElementById("recon-gallery");
    const filters = document.getElementById("recon-filters");
    const families = data.families || [];

    function render(family) {
      const plates = family ? data.plates.filter((plate) => plate.family === family) : data.plates;
      const groups = families
        .map((item) => {
          const rows = plates.filter((plate) => plate.family === item.id);
          if (!rows.length) return "";
          return `<section class="plate-section" id="${escapeHtml(item.id)}">
            <h2>${escapeHtml(item.label)}</h2>
            <div class="plate-grid">${rows.map(plateCard).join("")}</div>
          </section>`;
        })
        .join("");
      gallery.innerHTML = groups;
      filters.querySelectorAll("button").forEach((btn) => {
        const selected = (btn.dataset.family || "") === (family || "");
        btn.classList.toggle("active", selected);
        btn.setAttribute("aria-pressed", selected ? "true" : "false");
      });
    }

    filters.innerHTML = [`<button type="button" data-family="" aria-pressed="true">All plates</button>`]
      .concat(families.map((item) => `<button type="button" data-family="${escapeHtml(item.id)}" aria-pressed="false">${escapeHtml(item.label)}</button>`))
      .join("");
    filters.addEventListener("click", (event) => {
      const btn = event.target.closest("button");
      if (!btn) return;
      render(btn.dataset.family || "");
    });
    render("");
    if (location.hash) {
      const target = document.querySelector(location.hash);
      if (target) target.scrollIntoView();
    }
  }

  function capSearchHits(documents, extra, selected) {
    if (selected) return documents.concat(extra).slice(0, 40);
    if (!extra.length) return documents.slice(0, 40);
    if (!documents.length) return extra.slice(0, 40);
    const research = extra.slice(0, 39);
    const room = Math.max(1, 40 - research.length);
    return documents.slice(0, room).concat(research);
  }

  async function initSearch() {
    const form = document.getElementById("search-form");
    const input = document.getElementById("search-q");
    const results = document.getElementById("search-results");
    const typeSelect = document.getElementById("search-type");
    if (!form || !input || !results) return;
    const index = await fetch("data/search.json").then((r) => r.json());
    let research = [];
    try {
      research = await fetch("data/research-search.json").then((r) => r.json());
    } catch {
      research = [];
    }
    function run(query) {
      const q = query.trim().toLowerCase();
      const selected = typeSelect ? typeSelect.value : "";
      if (!q) {
        results.innerHTML = "";
        return;
      }
      const documents = (!selected || selected === "document")
        ? index.filter((row) => {
            const hay = [row.id, row.title, row.place, row.date, row.summary, ...(row.claims || [])]
              .join(" ")
              .toLowerCase();
            return hay.includes(q);
          }).map((row) => ({ ...row, type: "document", label: row.id }))
        : [];
      const extra = research.filter((row) => {
        if (selected && row.type !== selected) return false;
        const hay = [row.id, row.title, row.summary, row.type].join(" ").toLowerCase();
        return hay.includes(q);
      });
      const hits = capSearchHits(documents, extra, selected);
      results.innerHTML = hits
        .map((row) => `<li><span class="caption">${escapeHtml(row.type)}</span> <a href="${escapeHtml(row.href)}">${escapeHtml(row.label || row.id)}</a> — ${escapeHtml(row.title)}</li>`)
        .join("") || "<li>No matches.</li>";
    }
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      run(input.value);
    });
    if (typeSelect) typeSelect.addEventListener("change", () => run(input.value));
    const initial = new URLSearchParams(location.search).get("q") || "";
    if (initial) {
      input.value = initial;
      run(initial);
    }
  }

  async function initDataCharts() {
    const charts = document.getElementById("home-charts");
    if (!charts || typeof Chart === "undefined") return;
    chartDefaults();
    const data = await fetch("data/index.json").then((r) => r.json());
    const aggr = data.home_aggregates;
    destroyCharts();
    charts.innerHTML = "";
    const p1 = makeChartPanel(
      "Publisher x coverage",
      "Publishing bucket from the catalog (distinct labels).",
    );
    charts.appendChild(p1);
    stackedPublisherChart(p1.querySelector("canvas"), aggr.publisher_coverage, () => {});
    attachChartTable(
      p1,
      ["Publisher", "Coverage", "Listings"],
      Object.entries(aggr.publisher_coverage).flatMap(([pub, counts]) =>
        COV_ORDER.filter((k) => counts[k]).map((k) => [pub, fmtCov(k), counts[k]]),
      ),
    );
    const p2 = makeChartPanel("Catalog year", "Encounter or document date from the catalog. Unknown includes N/A and undated.");
    charts.appendChild(p2);
    yearHistogram(p2.querySelector("canvas"), aggr.catalog_year_counts, () => {});
    attachChartTable(
      p2,
      ["Year", "Listings"],
      Object.entries(aggr.catalog_year_counts).sort((a, b) => String(a[0]).localeCompare(String(b[0]), undefined, { numeric: true })),
    );
    const p3 = makeChartPanel("Catalog place", "Top places; Western and Westen United States are separate catalog strings.");
    charts.appendChild(p3);
    placeBar(p3.querySelector("canvas"), aggr.place_counts, () => {});
    attachChartTable(
      p3,
      ["Place", "Listings"],
      Object.entries(aggr.place_counts).sort((a, b) => b[1] - a[1]),
    );
    const p4 = makeChartPanel("Coverage by release", "Per-release listing counts.");
    charts.appendChild(p4);
    coverageByRelease(p4.querySelector("canvas"), data.coverage_by_release);
    attachChartTable(
      p4,
      ["Release", "Coverage", "Listings"],
      Object.keys(data.coverage_by_release)
        .sort((a, b) => parseInt(a, 10) - parseInt(b, 10))
        .flatMap((id) => COV_ORDER.filter((k) => data.coverage_by_release[id][k]).map((k) => [id, fmtCov(k), data.coverage_by_release[id][k]])),
    );
    const p5 = makeChartPanel(
      "PURSUE publication",
      "When each batch was published (2026), not catalog year.",
      true,
    );
    charts.appendChild(p5);
    publicationLine(p5.querySelector("canvas"), data.publication_series);
    attachChartTable(
      p5,
      ["Release", "Date", "Files added", "Cumulative"],
      data.publication_series.map((r) => [r.release_id, r.date, r.files_added, r.cumulative]),
    );
  }

  function boot() {
    const page = document.body.dataset.page;
    if (page === "search") {
      initSearch().catch((err) => console.error(err));
      return;
    }
    if (page === "data") {
      initDataCharts().catch((err) => console.error(err));
      return;
    }
    if (document.body.dataset.prerendered === "true") {
      if (location.hash) {
        const el = document.querySelector(location.hash);
        if (el) el.scrollIntoView();
      }
      return;
    }
    if (page === "reconstructions") {
      initReconstructions().catch((err) => console.error(err));
      return;
    }
    if (typeof Chart === "undefined") {
      console.error("Chart.js did not load");
      return;
    }
    if (page === "home") initHome().catch((err) => console.error(err));
    if (page === "release") initRelease().catch((err) => console.error(err));
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();