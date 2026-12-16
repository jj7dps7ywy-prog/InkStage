// Optional modular feature: A/B Wipe Comparison for CG & Character Consistency
// Supports comparing candidates, diff vs parent CG, or cross-asset consistency (e.g. character faces / props).
// To remove permanently, delete this file and remove its 2 hook points in app.js.

export function collectCompareTargets(asset, focused, allAssets) {
  const targets = [];
  if (asset.parent_asset_id) {
    const parent = allAssets.find(a => a.id === asset.parent_asset_id);
    if (parent?.active_url) {
      targets.push({
        key: "asset:" + parent.id,
        label: "母图基准 · " + parent.title + " (" + (parent.selected_candidate_id || "白模") + ")",
        url: parent.selected_url || parent.active_url,
      });
    }
  }
  for (const cand of asset.candidates || []) {
    if (!cand.url || cand.id === focused?.id || (cand.archived && !cand.is_selected)) continue;
    targets.push({
      key: "cand:" + cand.id,
      label: "同资产候选 · " + cand.id + (cand.is_selected ? " ★采用中" : ""),
      url: cand.url,
    });
  }
  for (const other of allAssets) {
    if (other.id === asset.id || other.id === asset.parent_asset_id) continue;
    if (!["cg", "bg", "diff", "character", "prop"].includes(other.kind) || !other.active_url) continue;
    targets.push({
      key: "asset:" + other.id,
      label: "其他资产 · " + other.title,
      url: other.selected_url || other.active_url,
    });
  }
  return targets;
}

export function buildAbStageMarkup({
  focused,
  targets,
  selectedKey,
  splitPos,
  esc,
}) {
  const active = targets.find(t => t.key === selectedKey) ?? targets[0] ?? null;
  if (!focused?.url || !active) {
    return {
      stageBody: '<div class="empty-stage"><div><strong>暂无可对比的第二张画面</strong><p class="muted-sm" style="color:#a59cb5;margin-top:.3rem">请导入至少 2 张候选图，或对比其他已定稿 CG / 角色资产</p></div></div>',
      stageControls: '',
    };
  }
  const stageBody =
    '<img src="' + esc(active.url) + '" alt="对比基准图">' +
    '<img class="split-top-layer" id="ab-split-top" src="' + esc(focused.url) + '" alt="当前检视候选" style="clip-path:inset(0 0 0 ' + splitPos + '%)">' +
    '<div class="split-bar" id="ab-split-bar" style="left:' + splitPos + '%"></div>' +
    '<div class="vn-hud-top">' +
    '<span class="hud-chip">左：' + esc(active.label) + '</span>' +
    '<span class="hud-chip">右：当前 ' + esc(focused.id) + '</span>' +
    '</div>';
  const stageControls =
    '<div class="stage-slider-row">' +
    '<label class="row" style="gap:.4rem"><span>对比对象</span>' +
    '<select id="ab-target-select" style="max-width:260px">' +
    targets.map(t => '<option value="' + esc(t.key) + '"' + (t.key === active.key ? ' selected' : '') + '>' + esc(t.label) + '</option>').join("") +
    '</select></label>' +
    '<input type="range" id="ab-split-range" min="0" max="100" value="' + splitPos + '" aria-label="A/B 卷帘位置">' +
    '<span id="ab-split-val">' + splitPos + '%</span></div>';
  return { stageBody, stageControls };
}

export function bindAbCompareEvents(root, {
  onSplitChange,
  onTargetChange,
}) {
  const abRange = root.querySelector("#ab-split-range");
  if (abRange) {
    abRange.addEventListener("input", e => {
      const val = Number(e.target.value);
      const top = root.querySelector("#ab-split-top");
      const bar = root.querySelector("#ab-split-bar");
      const label = root.querySelector("#ab-split-val");
      if (top) top.style.clipPath = "inset(0 0 0 " + val + "%)";
      if (bar) bar.style.left = val + "%";
      if (label) label.textContent = val + "%";
      onSplitChange(val);
    });
  }
  root.querySelector("#ab-target-select")?.addEventListener("change", e => onTargetChange(e.target.value));
}
