// A plan is immutable for the duration of a rehearsal. Only one sentence
// can have a temporary main-image override. It never feeds the next sentence.
export function makeStage(plan, mode) {
  const rows = plan.screens;
  const assets = new Map(plan.assets.map(a => [a.id, a]));
  const override = { index: -1, image: null, enabled: false };
  const sceneKinds = new Set(["cg", "diff", "bg"]);

  function image(asset, cand, label, url = cand.url) {
    return { id: asset.id, title: asset.title, cid: cand.id, parent: cand.parent,
      url, thumb: cand.thumb || url, label };
  }

  function resolve(id, slot) {
    if (!id) return null;
    const asset = assets.get(id);
    const missing = issue => ({ id, title: asset?.title || id, issue });
    if (!asset || asset.kind === "missing") return missing("缺少资产记录");
    if (slot === "portrait" && asset.kind !== "portrait") return missing("未配置独立半身像");
    if (slot === "main" && !sceneKinds.has(asset.kind)) return missing("需绑定场景、CG 或差分");
    if (mode === "snapshot") {
      const pin = asset.candidates.find(c => c.id === asset.pinned);
      return pin?.original ? image(asset, pin, "试读", pin.original) : missing(asset.issue || "未找到选图");
    }
    const adopted = asset.candidates.find(c => c.id === asset.selected_candidate_id);
    const selected = slot === "layer" ? adopted?.original : adopted?.url;
    if (selected) return image(asset, adopted, "已采用", selected);
    if (adopted) return missing("采用文件缺失");
    if (mode === "trial") {
      const latest = asset.candidates.filter(c => !c.archived && (slot === "layer" ? c.original : c.url)).at(-1);
      if (latest) return image(asset, latest, "候选", slot === "layer" ? latest.original : latest.url);
    }
    return missing("尚未采用");
  }

  const base = rows.map(row => ({
    main: resolve(row.asset_id, "main"),
    portrait: resolve(row.speaker_portrait_id, "portrait"),
    layers: row.overlay_ids.map(id => resolve(id, "layer")),
  }));
  const mainAt = i => override.enabled && i === override.index ? override.image : base[i]?.main;
  function at(i) {
    const main = mainAt(i);
    const previous = mainAt(i - 1);
    const next = mainAt(i + 1);
    const warnings = [];
    if (main?.parent && previous?.id === main.parent.asset && previous.cid !== main.parent.candidate) {
      warnings.push("差分以 " + main.parent.candidate + " 为母图，请对照上一幕。");
    }
    if (next?.parent && main?.cid && next.parent.asset === main.id && next.parent.candidate !== main.cid) {
      warnings.push("下一幕按 " + next.parent.candidate + " 制作，当前为 " + main.cid + "。请连看动作。");
    }
    if (override.enabled && override.index === i && next?.parent?.asset === rows[i].asset_id &&
        main.id !== rows[i].asset_id) warnings.push("下一幕沿用原母图制作，请检查衔接。");
    let start = i;
    while (main?.url && start > 0 && !rows[start - 1].choices.length &&
           mainAt(start - 1)?.url === main.url) start--;
    return { ...base[i], main, row: rows[i], start, warnings };
  }

  function options(i, other) {
    const row = rows[i];
    const groups = new Map();
    function include(id, reason) {
      if (id && !groups.has(id) && sceneKinds.has(assets.get(id)?.kind)) groups.set(id, reason);
    }
    if (other) include(other, "本章");
    else {
      include(row.asset_id, "本幕");
      include(assets.get(row.asset_id)?.parent_asset_id, "母图");
      include(rows[i - 1]?.asset_id, "上幕");
      include(rows[i + 1]?.asset_id, "下幕");
    }
    const result = [];
    for (const [id, reason] of groups) {
      const asset = assets.get(id);
      for (const cand of asset.candidates) {
        if (!cand.archived && cand.url) result.push({ ...image(asset, cand, "仅本幕"), reason });
      }
    }
    return result;
  }

  function range(i, around) {
    if (rows[i].boundary) return null;
    let from = around ? Math.max(0, i - 1) : i;
    let end = around ? Math.min(rows.length - 1, i + 1) : rows.length - 1;
    for (let j = from; j <= end; j++) {
      if (rows[j].choices.length) { end = j; break; }
    }
    return { from, end, back: i };
  }

  return { at, options, range, assets, override, base, mode };
}

// Compare the issued selection with today's adopted-first preview. Compare
// identities, not URLs: pinned originals and normalized previews differ.
export function compareSelections(plan) {
  if (!plan.snapshot) return new Map();
  const pinned = makeStage(plan, "snapshot").base;
  const current = makeStage(plan, "trial").base;
  const slots = frame => [frame.main, frame.portrait, ...frame.layers];
  const label = item => item?.cid || item?.issue || "无";
  const differences = new Map();
  pinned.forEach((frame, i) => {
    const next = slots(current[i]);
    const reasons = [];
    slots(frame).forEach((item, j) => {
      if (!item && !next[j]) return;
      if (item?.cid && item.cid === next[j]?.cid) return;
      const slot = ["主画面","半身像"][j] ?? ("叠层 " + (j - 1));
      reasons.push(slot + " · 试读 " + label(item) + " / 当前预览 " + label(next[j]));
    });
    if (reasons.length) differences.set(i, reasons.join("，"));
  });
  return differences;
}
