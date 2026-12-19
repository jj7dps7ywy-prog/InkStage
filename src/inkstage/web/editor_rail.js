// The list is stable while stepping through a chapter or reviewing candidates.
// Filter its existing rows without replacing the stage or losing keyboard focus.
const stateByRoot = new WeakMap();

export function mountEditor(root, { snapshot, scope, header, rows, detail, selected, onSelect }) {
  let view = stateByRoot.get(root);
  const reuse = view?.scope === scope && view.rail.isConnected;
  if (!reuse || view.snapshot !== snapshot) {
    const query = reuse ? view.search.value : "";
    const pending = reuse && view.pending;
    const position = reuse ? [view.list.scrollTop, view.list.scrollLeft] : [0, 0];
    const story = scope.startsWith("story:");
    const hint = story ? "搜幕号、角色、台词" : "搜编号、名称、人物或幕号";
    root.innerHTML = '<div class="split-layout">' +
      '<aside class="card side-rail">' + header +
      '<div class="rail-tools"><label><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>' +
      '<input id="rail-search" type="search" autocomplete="off" aria-label="' + hint + '" placeholder="' + hint + '" title="按 / 搜索"></label>' +
      '<button type="button" class="btn subtle" id="rail-pending" aria-pressed="false">待画</button></div>' +
      '<div class="rail-scroll">' + rows() +
      '<div class="rail-empty" hidden>没有匹配项。<button type="button" class="btn subtle">清除筛选</button></div></div>' +
      '</aside><section class="stack editor-detail"></section></div>';
    const rail = root.querySelector(".side-rail");
    const list = rail.querySelector(".rail-scroll");
    const search = rail.querySelector("input");
    const toggle = rail.querySelector("#rail-pending");
    const empty = rail.querySelector(".rail-empty");
    const entries = [...list.querySelectorAll(".screen-card")].map(button => ({
      button, id: button.dataset.screen || button.dataset.asset,
      text: (button.textContent + " " + button.dataset.keywords).toLowerCase(),
      pending: button.dataset.pending === "true",
    }));
    view = { scope, snapshot, rail, search, list, pending, entries, pane: root.querySelector(".editor-detail") };
    stateByRoot.set(root, view);
    const filter = () => {
      const term = search.value.trim().toLowerCase();
      const words = term.split(/\s+/);
      let hits = 0;
      for (const row of entries) {
        row.button.hidden = (view.pending && !row.pending) || !words.every(word => row.text.includes(word));
        if (!row.button.hidden) hits++;
      }
      list.classList.toggle("filtered", !!term || view.pending);
      toggle.setAttribute("aria-pressed", String(view.pending));
      toggle.textContent = view.pending ? "待画 " + hits : "待画";
      empty.hidden = hits !== 0;
    };
    search.value = query;
    search.oninput = filter;
    search.onkeydown = e => {
      if (e.isComposing) return;
      if (e.key === "Escape") {
        e.preventDefault();
        search.value = ""; view.pending = false; filter(); search.blur(); revealSelection(view);
      }
      if (e.key === "Enter") {
        e.preventDefault();
        const hit = entries.find(row => !row.button.hidden);
        if (hit) { search.blur(); view.onSelect(hit.id); }
      }
    };
    toggle.onclick = () => { view.pending = !view.pending; filter(); revealSelection(view); };
    empty.querySelector("button").onclick = () => { search.value = ""; view.pending = false; filter(); };
    list.onclick = e => {
      const button = e.target.closest(".screen-card");
      if (button) view.onSelect(button.dataset.screen || button.dataset.asset);
    };
    filter();
    list.scrollTo(position[1], position[0]);
  }
  view.onSelect = onSelect;
  view.pane.innerHTML = detail;
  if (view.active?.id === selected) return;
  view.active?.button.setAttribute("aria-pressed", "false");
  view.active = view.entries.find(row => row.id === selected);
  view.active?.button.setAttribute("aria-pressed", "true");
  revealSelection(view);
}

function revealSelection(view) {
  const button = view?.active?.button;
  if (button?.isConnected && !button.hidden) {
    const rect = button.getBoundingClientRect();
    const box = view.list.getBoundingClientRect();
    const dx = Math.min(0, rect.left - box.left) || Math.max(0, rect.right - box.right);
    const dy = Math.min(0, rect.top - box.top) || Math.max(0, rect.bottom - box.bottom);
    if (dx || dy) view.list.scrollBy(dx, dy);
  }
}

matchMedia("(max-width: 920px)").addEventListener("change", () => {
  requestAnimationFrame(() => revealSelection(stateByRoot.get(document.getElementById("tab-root"))));
});
