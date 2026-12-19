import { makeStage, compareSelections } from "/web/rehearsal_model.js";

const esc = value => String(value ?? "").replace(/[&<>"']/g, ch =>
  ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[ch]);
const transitions = {
  cut: "直接切换", fade_white: "柔白过场", fade_black: "黑场过渡", long_fade_black: "长黑场",
  blackout: "黑场", dissolve: "轻柔溶图", slow_dissolve: "缓慢溶图",
};
const paths = {
  prev:"M15 5l-7 7 7 7", next:"M9 5l7 7-7 7", back:"M20 12H4m7-7-7 7 7 7",
  play:"M6 4l13 8-13 8Z", stop:"M5 5h14v14H5Z", search:"M16 16l5 5M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0",
  sound:"M11 4L5 9H2v6h3l6 5ZM15 8q4 4 0 8M18 5q7 7 0 14",
  mute:"M11 4L5 9H2v6h3l6 5ZM16 9l6 6m0-6-6 6",
  view:"M2 12Q12 -3 22 12Q12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  close:"M5 5l14 14M5 19L19 5", replay:"M4 10a8 8 0 1 1 1 7M4 4v6h6M10 9l5 3-5 3Z",
};
const icon = name => '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + paths[name] + '"/></svg>';

const shell = `
  <header class="rh-head">
    <div class="rh-brand"><b>墨</b><strong>只读排演</strong></div>
    <div class="rh-project"></div>
    <select class="rh-mode" aria-label="选图依据"></select>
    <button class="rh-load" title="载入本章的 selection.json">载入选图</button>
    <input class="rh-file" type="file" accept=".json,application/json" hidden>
    <button class="rh-close" aria-label="回到故事板">${icon("back")}<span>回到故事板</span></button>
  </header>
  <div class="rh-body">
    <button class="rh-shade" aria-label="收起面板" hidden></button>
    <aside class="rh-script" aria-label="演出稿">
      <div class="rh-section"><strong>演出稿</strong><span class="rh-count"></span>
        <button class="rh-fold" aria-label="收起演出稿">${icon("close")}</button></div>
      <label class="rh-find">${icon("search")}<input type="search" id="rh-search" aria-label="搜索原句、人物或幕号" placeholder="搜索原句、人物或幕号"></label>
      <button class="rh-diff" title="比较试读与当前采用优先预览，跳到下一处差异" hidden></button>
      <div class="rh-lines"></div>
    </aside>
    <main class="rh-main">
      <div class="rh-tools">
        <button class="rh-show-script">演出稿</button>
        <strong class="rh-position"></strong>
        <button class="rh-return" hidden></button>
        <button class="rh-reset" hidden>撤下试换</button>
        <button class="rh-show-info">来源与换图</button>
      </div>
      <div class="rh-stage"><div class="rh-frame"></div></div>
      <div class="rh-controls">
        <button class="rh-prev" aria-label="上一幕" title="上一幕 · ←">${icon("prev")}</button>
        <button class="rh-play">${icon("play")}从这里播</button>
        <button class="rh-next" aria-label="下一幕" title="下一幕 · →">${icon("next")}</button>
        <button class="rh-around" title="自动连看前后幕，结束回到本句">${icon("replay")}连看前后</button>
        <button class="rh-clean" aria-label="只看画面" title="只看画面 · H" aria-pressed="false">${icon("view")}</button>
        <button class="rh-mute" aria-label="静音" title="静音 · M" aria-pressed="false">${icon("sound")}</button>
      </div>
      <div class="rh-strip" aria-label="相邻画面"></div>
      <div class="rh-note" role="status"></div>
    </main>
    <aside class="rh-info" aria-label="本幕来源和试换画面">
      <div class="rh-section"><strong>本幕来源</strong><span class="rh-id"></span>
        <button class="rh-fold" aria-label="收起本幕信息">${icon("close")}</button></div>
      <div class="rh-info-scroll">
        <div class="rh-details"></div>
        <div class="rh-compare">
          <div class="rh-section"><strong>试换画面</strong><button class="rh-toggle" hidden></button></div>
          <select class="rh-scope" aria-label="选择试放素材"></select>
          <div class="rh-options"></div>
          <p class="rh-help">一次只试换一幕。切换选图模式或退出排演即还原。</p>
        </div>
      </div>
    </aside>
  </div>`;

export async function openRehearsal({load, standalone = false, drafts = false}) {
  if (document.querySelector(".rehearsal[open]")) return;
  const opener = document.activeElement;
  const view = document.createElement("dialog");
  view.className = "rehearsal";
  view.setAttribute("aria-label", "视觉小说只读排演");
  view.innerHTML = '<div class="rh-loading" role="status">正在读取本章…</div>';
  document.body.append(view);
  view.showModal();
  const get = cls => view.querySelector(".rh-" + cls);
  let plan, stage, index, rows, buttons, options, sourceBack, playing, differences;
  let timer, poll, generation = 0, muted = false, loading = false;
  const music = new Audio(), voice = new Audio(), effect = new Audio();
  const tracks = [music, voice, effect];
  music.loop = true;
  const compact = matchMedia("(max-width:820px)");
  const drawer = matchMedia("(max-width:1120px)");
  const reflow = () => panel("");
  const resetAudio = player => {
    player.pause();
    if (player.hasAttribute("src")) { player.removeAttribute("src"); player.load(); }
  };

  function halt() {
    clearTimeout(timer);
    playing = null;
    tracks.forEach(resetAudio);
  }
  function dispose() {
    halt();
    generation++;
    clearInterval(poll);
    compact.removeEventListener("change", reflow);
    drawer.removeEventListener("change", reflow);
  }
  function fatal(message) {
    dispose();
    view.onkeydown = null;
    delete view.dataset.panel;
    view.innerHTML = '<div class="rh-loading"><p>' + esc(message) + '</p>' +
      (standalone ? "请关闭此窗口后重新打开。" : '<button>回到故事板</button>') + '</div>';
    if (!standalone) view.querySelector("button").onclick = () => view.close();
  }

  const leave = () => {
    dispose();
    view.remove();
    window.removeEventListener("pagehide", dispose);
    document.removeEventListener("visibilitychange", visibility);
    opener?.focus({preventScroll: true});
  };
  const visibility = () => { if (document.hidden && playing) finish("排演已停止"); };
  view.onclose = leave;
  view.oncancel = e => {
    if (view.dataset.panel) { e.preventDefault(); panel(""); }
    else if (playing) { e.preventDefault(); finish("已回到起点"); }
    else if (standalone) e.preventDefault();
  };
  window.addEventListener("pagehide", dispose);
  document.addEventListener("visibilitychange", visibility);
  try { plan = await load(); }
  catch (error) { if (view.open) fatal(error.message); return; }
  if (!view.open) return;
  view.innerHTML = shell;
  compact.addEventListener("change", reflow);
  drawer.addEventListener("change", reflow);
  get("load").hidden = get("close").hidden = standalone;
  if (standalone) {
    poll = setInterval(async () => {
      try {
        if (!(await fetch("/api/rehearsal/status", {cache: "no-store"})).ok) throw new Error();
      } catch {
        if (view.open) fatal("作品占用状态已变化，排演已停止。");
      }
    }, 2000);
  }
  function panel(key) {
    if (!get("shade")) return;
    const previous = view.dataset.panel;
    view.dataset.panel = key;
    get("shade").hidden = !key;
    for (const name of ["head", "main", "script", "info"]) get(name).inert = !!key && key !== name;
    if (key === "script") get("find").querySelector("input").focus({preventScroll:true});
    if (key === "info") get("info").querySelector("button").focus();
    if (!key && previous) get("show-" + previous).focus({preventScroll:true});
  }

  const entry = () => rows.findIndex(row => row.id === plan.entry);
  const locate = id => rows.findIndex(row => row.id === id);
  const signal = text => { if (get("note")) get("note").textContent = text; };
  function mount(start) {
    rows = plan.screens;
    stage = makeStage(plan, plan.snapshot ? "snapshot" : "trial");
    differences = compareSelections(plan);
    const diff = get("diff");
    diff.hidden = !plan.snapshot;
    diff.disabled = !differences.size;
    diff.innerHTML = differences.size ? "选图差异 · " + differences.size + " 幕" + icon("next") : "本章选图一致";
    sourceBack = null;
    get("project").textContent = plan.project + "  /  " + plan.title;
    get("project").title = get("project").textContent;
    get("mode").innerHTML = (plan.snapshot ? '<option value="snapshot">试读 ' +
      plan.snapshot.verified + '/' + plan.snapshot.total + '</option>' : "") +
      '<option value="trial">采用优先 · 含候选</option><option value="adopted">只看已采用</option>';
    get("scope").innerHTML = '<option value="">本幕、母图与相邻画面</option>' +
      plan.assets.filter(a => ["cg","bg","diff"].includes(a.kind)).map(a =>
        '<option value="' + esc(a.id) + '">' + esc(a.title) + '</option>').join("");
    const [w,h] = plan.canvas;
    get("frame").style.setProperty("--ratio", String(w / h));
    get("frame").style.setProperty("--dialogue", plan.dialogue_ratio * 100 + "%");
    get("lines").innerHTML = rows.map((r,i) =>
      '<button data-row="' + i + '" tabindex="-1"><span>' + esc(r.id) + '</span><b>' +
      esc(r.speaker || (r.blank ? "过场" : "旁白")) +
      (differences.has(i) ? '<em>选图不同</em>' : '') + '</b><div>' + esc(r.text || "……") +
      '</div></button>').join("") + '<p hidden>没有匹配的句子</p>';
    buttons = [...get("lines").querySelectorAll("button")];
    get("find").querySelector("input").value = "";
    index = start ?? entry();
    show(index);
    buttons[index].scrollIntoView({block:"center"});
  }

  function playAudio(cue, player) {
    if (!cue?.url) { resetAudio(player); return; }
    if (player === music && player.getAttribute("src") === cue.url) return;
    player.src = cue.url;
    player.play().catch(err => {
      if (err.name !== "AbortError" && player.getAttribute("src") === cue.url) signal("无法播放 " + cue.name);
    });
  }

  function stageContent(state, animate) {
    const {row, main, layers, portrait} = state;
    const frame = get("frame");
    const token = ++generation;
    const scene = document.createElement("div");
    scene.className = "rh-scene" + (row.blank ? " rh-" + row.blank : "");
    const picture = (item, cls) => item?.url ?
      '<img class="rh-' + cls + '" alt="' + esc(item.title) + '" src="' + esc(item.url) + '">' : "";
    const body = row.blank ? '<div class="rh-interlude">' + esc(row.text) + '</div>' :
      (picture(main, "image") || '<div class="rh-placeholder">' + esc(main?.issue || "本幕未绑定画面") + '</div>') +
      layers.map(layer => picture(layer, "layer")).join("") +
      '<div class="rh-dialogue">' + picture(portrait, "portrait") +
      '<div>' + (row.speaker ? '<strong>' + esc(row.speaker) + '</strong>' : '') +
      '<div>' + esc(row.text) + '</div></div></div>';
    scene.innerHTML = body;
    const ready = [...scene.querySelectorAll("img")].map(async img => {
      try { await img.decode(); }
      catch {
        if (token !== generation) return;
        const failure = document.createElement("span");
        failure.className = "rh-placeholder";
        failure.textContent = img.alt + " 载入失败";
        img.replaceWith(failure);
      }
    });
    const old = frame.lastElementChild;
    for (const child of [...frame.children]) if (child !== old) child.remove();
    if (old) old.getAnimations().forEach(anim => anim.cancel());
    // Keep the previous frame visible until the replacement is decoded.
    // Rapid navigation cancels pending renders through the generation check.
    frame.style.backgroundColor = "";
    frame.setAttribute("aria-busy","true");
    Promise.all(ready).then(() => {
      if (token !== generation || !view.open) return;
      frame.setAttribute("aria-busy","false");
      const t = row.transition;
      const motion = animate && !matchMedia("(prefers-reduced-motion: reduce)").matches;
      const dissolve = motion && ["slow_dissolve","dissolve"].includes(t);
      const curtain = motion && ["fade_white","fade_black","long_fade_black","blackout"].includes(t);
      if (curtain || dissolve) {
        if (curtain) frame.style.backgroundColor = t === "fade_white" ? "white" : "black";
        else frame.style.backgroundColor = "";
        if (curtain) frame.replaceChildren();
        frame.append(scene);
        const duration = t === "slow_dissolve" || t === "long_fade_black" ? 950 : 490;
        const fade = scene.animate([{opacity:0},{opacity:1}], {duration, easing:"ease-out"});
        fade.onfinish = () => old?.remove();
        scene.querySelector(".rh-dialogue, .rh-interlude")?.animate(
          [{opacity:0},{opacity:0,offset:0.55},{opacity:1}], {duration:duration + 180});
      } else frame.replaceChildren(scene);

      if (!playing) return;
      playAudio(row.music, music);
      playAudio(row.voice, voice);
      playAudio(row.sfx, effect);
      const wait = Math.max(2400, 1200 + row.text.length * 156);
      const advance = () => {
        if (token !== generation || !playing) return;
        if (!voice.paused && !voice.ended && voice.currentTime > 0) {
          timer = setTimeout(advance, 180);
        } else if (index >= playing.end) {
          finish(row.choices.length ? "已到选项，未自动选择路线" : "连放结束，已回到起点");
        } else show(index + 1, true);
      };
      timer = setTimeout(advance, wait);
    });
  }

  const thumb = (item, row) => row?.blank ?
    '<span class="rh-thumb rh-' + row.blank + '">' + (row.blank === "white" ? "白场" : "黑场") + '</span>' :
    item?.thumb ? '<img class="rh-thumb" src="' + esc(item.thumb) + '" alt="">' :
      '<span class="rh-thumb">缺图</span>';
  function inspect(state) {
    const {row, main, portrait, start, layers} = state;
    const jump = (target, label) => '<button class="rh-trace" data-trace="' + target +
      '">' + esc(label + " " + rows[target].id) + icon("next") + '</button>';
    const line = (label, detail, extra = "", slot = "") => '<div class="rh-detail" data-slot="' + slot + '"><div><span>' +
      label + '</span>' + extra + '</div>' + detail + '</div>';
    const badge = item => item?.issue ? '<span class="rh-warn">' + esc(item.issue) + '</span>' :
      item ? esc(item.label + " · " + item.cid) : "";
    const info = item => '<div class="rh-media">' + thumb(item) + '<div>' + esc(item.title) + '</div></div>';
    const cue = row.music;
    const musicLabel = !cue ? (row.boundary ? "来路未确定" : "未设置") :
      cue.stop ? "已停声" : esc(cue.name) + (cue.url ? "" : ' <span class="rh-warn">缺文件</span>');
    const source = cue?.source && cue.source !== row.id ?
      jump(locate(cue.source), "来自") : cue ? "本幕" : "";
    const parent = main?.parent;
    const parentId = stage.assets.get(main?.id)?.parent_asset_id;
    const credit = parent ? '<small>母图 ' + esc(parent.asset + " · " + parent.candidate) +
      (parent.trial ? "（试放）" : "") + '</small>' :
      parentId ? '<small>母图 ' + esc(parentId) + ' · 版本未记录</small>' : "";
    const layersInfo = layers.map(item => line("叠层", esc(item.title), badge(item))).join("");
    const oneShot = [row.voice, row.sfx].map((item,i) => item ?
      line(i ? "音效" : "语音", esc(item.name), item.url ? "进入时" : "缺文件") : "").join("");
    get("details").innerHTML =
      (differences.has(index) ? '<p class="rh-warn">' + esc(differences.get(index)) + '</p>' : "") +
      line("主画面", (row.blank ? (row.blank === "white" ? "白场" : "黑场") + (row.text ? " · 文字过场" : "")
        : main ? info(main) + credit : "未绑定画面") +
        (start !== index ? jump(start, "同图始于") : ""), badge(main), "main") +
      layersInfo + (portrait && !row.blank ? line("对白半身像", info(portrait), badge(portrait), "portrait") : "") +
      line("环境声 / 配乐", musicLabel, source) + oneShot +
      line("过场", esc(transitions[row.transition] || row.transition || "默认连镜")) +
      state.warnings.map(text => '<p class="rh-warn">' + esc(text) + '</p>').join("");
    get("compare").hidden = !!row.blank;
    get("id").textContent = row.id;
    const active = stage.override.index === index;
    get("toggle").hidden = !active;
    get("toggle").textContent = stage.override.enabled ? "看原图 A" : "看试换 B";
    get("toggle").title = "按 B 切换";
    get("reset").hidden = !stage.override.image;
    get("reset").textContent = active ? "撤下试换" :
      "撤下 " + (rows[stage.override.index]?.id || "") + " 试换";
    drawOptions();
  }

  function drawOptions() {
    const current = stage.at(index).main;
    options = stage.options(index, get("scope").value);
    get("options").innerHTML = options.map((opt,n) => {
      const selected = opt.id === current?.id && current?.cid === opt.cid;
      const title = opt.title + " · " + opt.cid;
      return '<button data-option="' + n + '" aria-pressed="' + selected + '" title="' + esc(title) +
        '" aria-label="' + esc(opt.reason + " " + title) + '">' + thumb(opt) +
        '<span>' + esc(opt.reason + " · " + opt.cid) + '</span></button>';
    }).join("") || '<small>此处暂无候选，可在上方选择同章其他画面。</small>';
  }

  function strip() {
    const cells = [index - 1, index, index + 1];
    get("strip").innerHTML = cells.map((i,n) => {
      if (!rows[i]) return '<div></div>';
      const {row, main} = stage.at(i);
      return '<button data-seek="' + i + '" aria-current="' + (i === index) + '">' + thumb(main, row) +
        '<div><strong>' + esc(["上幕","本幕","下幕"][n]) + ' · ' + esc(row.id) + '</strong><span>' +
        esc(row.text || row.speaker || "……") + '</span></div></button>';
    }).join("");
  }

  function show(i, animate = false) {
    if (i < 0 || i >= rows.length) return;
    clearTimeout(timer);
    resetAudio(voice);
    resetAudio(effect);
    const moved = i !== index;
    if (moved) {
      get("scope").value = "";
      get("info-scroll").scrollTop = 0;
    }
    const previous = buttons[index];
    if (moved && previous) {
      previous.setAttribute("aria-current","false");
      previous.tabIndex = -1;
    }
    index = i;
    const state = stage.at(i);
    const {row} = state;
    const current = buttons[i];
    current.setAttribute("aria-current","true");
    current.tabIndex = 0;
    if (moved && !current.hidden) {
      const box = get("lines").getBoundingClientRect();
      const rect = current.getBoundingClientRect();
      if (rect.bottom > box.bottom - 8 || rect.top < box.top + 8) current.scrollIntoView({block:"center"});
    }
    get("position").textContent = row.id + "  /  " + (row.speaker || (row.blank ? "过场" : "旁白"));
    get("count").textContent = (i + 1) + " / " + rows.length + " 幕";
    get("return").hidden = sourceBack == null && index === entry();
    get("return").textContent = "回到 " + rows[sourceBack ?? entry()].id;
    get("prev").disabled = i === 0;
    get("next").disabled = i === rows.length - 1;
    get("play").disabled = !!row.boundary;
    get("play").innerHTML = playing ? icon("stop") + "停止连放" : icon("play") + "从这里播";
    get("around").disabled = !!playing || !!row.boundary;
    get("mode").disabled = !!playing || loading;
    get("load").disabled = !!playing || loading;
    get("scope").disabled = !!playing;
    get("compare").inert = !!playing;
    get("reset").disabled = !!playing;
    inspect(state);
    strip();
    const issue = [state.main, state.portrait, ...state.layers].find(v => v?.issue);
    const notes = [];
    if (row.boundary) notes.push(row.boundary + " 有选项。未确定来路，仅可逐幕查看。");
    else if (row.choices.length) notes.push("本幕有选项，连放在此停止。");
    if (state.warnings.length) notes.push(state.warnings[0]);
    else if (differences.has(i)) notes.push(differences.get(i));
    if (issue) notes.push(issue.title + " · " + issue.issue);
    if (stage.override.enabled && stage.override.index === index) notes.push("仅本幕试换 · " + state.main.cid);
    if (drafts) notes.push("仅排演已保存的版本，未存草稿仍在故事板。");
    signal(notes.join("  ") || (playing ? "自动连放中，停止后回到 " + rows[playing.back].id :
      "方向键逐幕查看　·　H 只看画面　·　M 静音"));
    stageContent(state, animate);
  }

  function seek(i) {
    if (i < 0 || i >= rows.length) return;
    halt();
    show(i);
  }
  function finish(message) {
    const back = playing.back;
    seek(back);
    if (message) signal(message);
  }
  function play(around) {
    if (playing) { finish("已回到起点"); return; }
    const span = stage.range(index, around);
    if (!span) return;
    panel("");
    playing = span;
    show(span.from, true);
  }

  mount();
  get("close").onclick = () => view.close();
  get("frame").onclick = e => {
    if (playing) return;
    if (drawer.matches) panel("info");
    const slot = e.target.closest(".rh-portrait") ? "portrait" : "main";
    const detail = get("details").querySelector('[data-slot="' + slot + '"]');
    detail?.scrollIntoView({block:"nearest"});
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      detail?.animate([{backgroundColor:"var(--accent-wash)"},{backgroundColor:"transparent"}], {duration:700});
    }
  };
  get("prev").onclick = () => seek(index - 1);
  get("next").onclick = () => seek(index + 1);
  get("play").onclick = () => play(false);
  get("around").onclick = () => play(true);
  get("scope").onchange = drawOptions;
  get("mode").onchange = () => {
    stage = makeStage(plan, get("mode").value);
    seek(index);
  };
  get("return").onclick = () => {
    const back = sourceBack ?? entry();
    sourceBack = null;
    seek(back);
  };
  get("details").onclick = e => {
    const trace = e.target.closest("[data-trace]");
    if (!trace) return;
    sourceBack = index;
    panel("");
    seek(Number(trace.dataset.trace));
    get("return").focus({preventScroll:true});
  };
  get("lines").onclick = e => {
    const button = e.target.closest("[data-row]");
    if (button) { panel(""); seek(Number(button.dataset.row)); }
  };
  const search = get("find").querySelector("input");
  search.oninput = () => {
    const q = search.value.trim().toLowerCase();
    for (const b of buttons) b.hidden = !b.textContent.toLowerCase().includes(q);
    get("lines").querySelector("p").hidden = buttons.some(b => !b.hidden);
  };
  search.onkeydown = e => {
    if (e.isComposing) return;
    if (e.key === "Enter") {
      const hit = buttons.find(b => !b.hidden);
      if (hit) { search.blur(); hit.click(); }
    }
  };
  get("diff").onclick = () => {
    const changed = [...differences.keys()];
    if (!changed.length) return;
    search.value = "";
    search.oninput();
    const target = changed.find(i => i > index) ?? changed[0];
    if (target !== index && !differences.has(index)) sourceBack = index;
    panel("");
    seek(target);
  };
  get("strip").onclick = e => {
    const button = e.target.closest("[data-seek]");
    if (button) seek(Number(button.dataset.seek));
  };
  get("options").onclick = e => {
    const button = e.target.closest("[data-option]");
    if (!button || playing) return;
    const n = Number(button.dataset.option);
    const opt = options[n];
    const orig = stage.base[index].main;
    if (orig?.id === opt.id && orig?.cid === opt.cid && orig.url) {
      if (stage.override.index === index) stage.override.enabled = false;
    } else {
      Object.assign(stage.override, {index, image: opt, enabled: true});
    }
    show(index);
    get("options").querySelector('[data-option="' + n + '"]')?.focus({preventScroll:true});
  };
  get("toggle").onclick = () => {
    if (stage.override.index !== index || playing) return;
    stage.override.enabled = !stage.override.enabled;
    show(index);
  };
  get("reset").onclick = () => {
    Object.assign(stage.override, {index:-1, image:null, enabled:false});
    show(index);
  };
  get("clean").onclick = () => {
    const clean = view.classList.toggle("rh-clean-mode");
    get("clean").setAttribute("aria-pressed", String(clean));
  };
  get("mute").onclick = () => {
    muted = !muted;
    for (const player of tracks) player.muted = muted;
    get("mute").setAttribute("aria-pressed", String(muted));
    get("mute").innerHTML = icon(muted ? "mute" : "sound");
    get("mute").title = muted ? "恢复声音 · M" : "静音 · M";
  };
  get("show-script").onclick = () => {
    panel("script");
    buttons[index].scrollIntoView({block:"center"});
  };
  get("show-info").onclick = () => panel("info");
  for (const b of view.querySelectorAll(".rh-fold,.rh-shade")) b.onclick = () => panel("");
  get("load").onclick = () => get("file").click();
  get("file").onchange = async e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file || loading) return;
    loading = true;
    halt();
    get("load").disabled = true;
    signal("正在核对本章和选图原件…");
    try {
      if (file.size > 2 ** 20) throw new Error("选图清单过大，请确认选择的是 selection.json。");
      const selection = JSON.parse(await file.text());
      if (!selection?.assets || !selection.scene_sha256) throw new Error("请选择含章节校验值的选图清单。");
      const next = await load({scene_sha256: selection.scene_sha256, assets: selection.assets});
      if (!view.open || !get("frame")) return;
      if (next.scene_sha256 !== plan.scene_sha256) throw new Error("章节已更新，退出后重新排演。");
      plan = next;
      mount(index);
    } catch (err) {
      signal(err instanceof SyntaxError ? "无法解析选图清单，请选择 JSON 文件。" : err.message);
    } finally {
      loading = false;
      if (get("load")) get("load").disabled = get("mode").disabled = !!playing;
    }
  };
  view.onkeydown = e => {
    if (e.isComposing || e.ctrlKey || e.altKey || e.metaKey ||
        ["INPUT","SELECT"].includes(e.target.tagName)) return;
    const key = e.key.toLowerCase();
    if (key === "arrowleft" || key === "arrowup") seek(index - 1);
    else if (key === "arrowright" || key === "arrowdown") seek(index + 1);
    else if (key === "h") get("clean").click();
    else if (key === "m") get("mute").click();
    else if (key === "b") get("toggle").click();
    else if (key === "p") get("play").click();
    else if (key === "/") {
      if (get("show-script").getClientRects().length) panel("script");
      else search.focus();
    } else return;
    e.preventDefault();
  };
}
