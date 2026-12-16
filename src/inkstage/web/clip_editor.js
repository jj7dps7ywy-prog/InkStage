// Edit only the fields owned by this form. The server retains keyframes,
// candidates, audio and Blender bindings for each existing clip ID.
export function clipEditor({ form, plan, esc, toast }) {
  const list = form.querySelector("[data-clip-list]");
  const existing = new Map((plan?.clips || []).map(clip => [clip.id, clip]));
  const rows = () => [...list.querySelectorAll("[data-clip-row]")];
  const field = (row, name) => row.querySelector('[name="' + name + '"]');
  function renumber() {
    const all = rows();
    all.forEach((row, i) => {
      row.querySelector("strong").textContent = "镜头 " + (i + 1);
      row.querySelector("[data-up]").disabled = i === 0;
      row.querySelector("[data-down]").disabled = i === all.length - 1;
    });
  }
  function add(clip) {
    const saved = existing.has(clip.id);
    const row = document.createElement("div");
    row.className = "clip-edit-row stack";
    row.dataset.clipRow = "";
    row.innerHTML = '<div class="between"><strong></strong><div class="row">' +
      '<button type="button" class="btn subtle" data-up>上移</button>' +
      '<button type="button" class="btn subtle" data-down>下移</button>' +
      '<button type="button" class="btn subtle danger" data-remove>移除</button></div></div>' +
      '<div class="form-2col"><label class="field">编号<input name="clip-id" required ' +
      (saved ? "readonly " : "") + 'value="' + esc(clip.id) + '"></label>' +
      '<label class="field">时长（秒）<input name="seconds" type="number" min="0.101" max="600" step="0.001" required value="' + esc(clip.seconds) + '"></label></div>' +
      '<label class="field">镜头标题<input name="clip-title" value="' + esc(clip.title) + '"></label>' +
      '<label class="field">画面与动作<textarea name="brief" rows="2">' + esc(clip.prompt_brief) + '</textarea></label>';
    list.append(row);
  }
  function nextId() {
    const used = new Set([...existing.keys(), ...rows().map(row => field(row, "clip-id").value)]);
    for (let i = 1; ; i++) {
      const id = "shot-" + String(i).padStart(2, "0");
      if (!used.has(id)) return id;
    }
  }
  function newShot() {
    add({ id: nextId(), seconds: 5, title: "", prompt_brief: "" });
    renumber();
  }
  list.onclick = async e => {
    const button = e.target.closest("button");
    const row = button?.closest("[data-clip-row]");
    if (!row) return;
    if (button.hasAttribute("data-up") && row.previousElementSibling) list.insertBefore(row, row.previousElementSibling);
    if (button.hasAttribute("data-down") && row.nextElementSibling) list.insertBefore(row.nextElementSibling, row);
    if (button.hasAttribute("data-remove")) {
      const id = field(row, "clip-id").value;
      if (existing.has(id) && !await inkConfirm("保存后将从筹备单移除 " + id + " 及其候选关联。","移除片段？","移除","取消",true)) return;
      row.remove();
    }
    renumber();
  };
  for (const clip of existing.values()) add(clip);
  if (!plan) newShot();
  renumber();
  form.querySelector("[data-add-clip]").onclick = () => {
    newShot();
    field(list.lastElementChild, "clip-title").focus();
  };
  form.querySelector("[data-paste-clips]").onclick = () => {
    const text = form.elements.clips_text;
    const lines = text.value.split("\n").map(s => s.trim()).filter(Boolean);
    const used = new Set(rows().map(row => field(row, "clip-id").value));
    const items = [];
    for (const line of lines) {
      const [id, title, duration, ...brief] = line.split("|").map(part => part.trim());
      const seconds = Number(duration);
      if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(id) || used.has(id) || !(seconds > .1 && seconds <= 600)) {
        toast("请检查编号、重复项和时长，出错行 " + (items.length + 1), "error");
        return;
      }
      used.add(id);
      items.push({ id, title, seconds, prompt_brief: brief.join(" | ") });
    }
    items.forEach(add);
    renumber();
    text.value = "";
  };
  return () => {
    if (form.elements.clips_text.value.trim()) throw new Error("还有未添加的粘贴内容，请先添加或清空。");
    return rows().map(row => {
      const id = field(row, "clip-id").value.trim();
      return {
        id, title: field(row, "clip-title").value.trim() || id,
        seconds: Number(field(row, "seconds").value), prompt_brief: field(row, "brief").value.trim(),
      };
    });
  };
}
