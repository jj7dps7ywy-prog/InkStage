// Inkstage Fluid Liquid Glass Motion Engine (Zero-dependency Vanilla ES Module)
// 60fps GPU-compositor-only spring physics: never mutates width/height inside rAF
// so sidebar & segmented pill sliding runs with zero layout thrashing.

const pillMemory = new Map();
const activeSprings = new Map();

function prefersReducedMotion() {
  return typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Interruptible 2D spring using pure GPU `transform: translate3d(...) scale(...)`.
 * Width/height are written once at target size before animation starts, eliminating per-frame reflow.
 */
function animateLiquidPill(key, pillEl, target, { axis = "x", animate = true } = {}) {
  const prevCancel = activeSprings.get(key);
  if (prevCancel) {
    prevCancel();
    activeSprings.delete(key);
  }

  const prev = pillMemory.get(key);
  const reduced = prefersReducedMotion();
  const tw = Math.max(12, target.w);
  const th = Math.max(12, target.h);

  // Write layout box once at target size so rAF loop is 100% compositor-only
  pillEl.style.width = tw + "px";
  pillEl.style.height = th + "px";
  pillEl.style.opacity = "1";

  if (!animate || reduced || !prev) {
    pillEl.style.transform = `translate3d(${target.x.toFixed(2)}px, ${target.y.toFixed(2)}px, 0)`;
    pillEl.classList.remove("is-moving");
    pillMemory.set(key, { x: target.x, y: target.y, w: tw, h: th, vx: 0, vy: 0, vw: 0, vh: 0 });
    return;
  }

  let x = prev.x;
  let y = prev.y;
  let w = prev.w;
  let h = prev.h;
  let vx = prev.vx || 0;
  let vy = prev.vy || 0;
  let vw = prev.vw || 0;
  let vh = prev.vh || 0;

  // Snappy, silky iOS spring constants (high responsiveness, subtle organic settle)
  const stiffness = axis === "y" ? 360 : 410;
  const damping = axis === "y" ? 28.5 : 30.5;
  const sizeStiff = 420;
  const sizeDamp = 34;

  let last = performance.now();
  let rafId = 0;

  pillEl.classList.add("is-moving");

  const step = now => {
    const dt = Math.min(Math.max((now - last) / 1000, 0.001), 1 / 30);
    last = now;

    vx += (-stiffness * (x - target.x) - damping * vx) * dt;
    vy += (-stiffness * (y - target.y) - damping * vy) * dt;
    vw += (-sizeStiff * (w - tw) - sizeDamp * vw) * dt;
    vh += (-sizeStiff * (h - th) - sizeDamp * vh) * dt;

    x += vx * dt;
    y += vy * dt;
    w += vw * dt;
    h += vh * dt;

    const speedX = Math.abs(vx);
    const speedY = Math.abs(vy);
    const primarySpeed = axis === "y" ? speedY : speedX;
    const stretch = Math.min(primarySpeed * 0.00018, 0.16);
    const squash = stretch * 0.32;

    const sizeSx = Math.max(0.4, w / tw);
    const sizeSy = Math.max(0.4, h / th);
    const sx = sizeSx * (axis === "y" ? (1 - squash * 0.55) : (1 + stretch));
    const sy = sizeSy * (axis === "y" ? (1 + stretch * 0.85) : (1 - squash));

    // Compensate origin-center scaling so visual top-left stays anchored at (x, y)
    const cx = x + (w - tw) * 0.5;
    const cy = y + (h - th) * 0.5;

    pillEl.style.transform = `translate3d(${cx.toFixed(2)}px, ${cy.toFixed(2)}px, 0) scale(${sx.toFixed(4)}, ${sy.toFixed(4)})`;
    pillMemory.set(key, { x, y, w, h, vx, vy, vw, vh });

    const settled =
      Math.abs(x - target.x) < 0.3 &&
      Math.abs(y - target.y) < 0.3 &&
      Math.abs(w - tw) < 0.4 &&
      Math.abs(h - th) < 0.4 &&
      speedX < 1.5 &&
      speedY < 1.5 &&
      Math.abs(vw) < 1.8 &&
      Math.abs(vh) < 1.8;

    if (settled) {
      pillEl.style.transform = `translate3d(${target.x.toFixed(2)}px, ${target.y.toFixed(2)}px, 0)`;
      pillEl.classList.remove("is-moving");
      pillMemory.set(key, { x: target.x, y: target.y, w: tw, h: th, vx: 0, vy: 0, vw: 0, vh: 0 });
      activeSprings.delete(key);
      return;
    }
    rafId = requestAnimationFrame(step);
  };

  rafId = requestAnimationFrame(step);
  activeSprings.set(key, () => cancelAnimationFrame(rafId));
}

function measureRelative(container, el) {
  const cr = container.getBoundingClientRect();
  const er = el.getBoundingClientRect();
  return {
    x: er.left - cr.left - container.clientLeft + container.scrollLeft,
    y: er.top - cr.top - container.clientTop + container.scrollTop,
    w: er.width,
    h: er.height,
  };
}

/**
 * Sync the floating Liquid Glass selection capsule in the left sidebar navigation.
 * If the active child item is inside a collapsed group, smoothly docks onto its parent toggle.
 */
export function syncSidebarLiquidPill({ animate = true } = {}) {
  const nav = document.getElementById("sidebar-nav");
  const pill = document.getElementById("sidebar-liquid-pill");
  const shell = document.getElementById("app-shell");
  if (!nav || !pill) return;

  const isRail = Boolean(shell?.classList.contains("is-rail"));
  let targetEl = nav.querySelector('.nav-item[aria-current="page"]');
  if (targetEl) {
    const group = targetEl.closest(".nav-group");
    const toggle = group?.querySelector(".nav-group-toggle");
    if (toggle && (isRail || toggle.getAttribute("aria-expanded") === "false" || targetEl.offsetParent === null)) {
      targetEl = toggle;
    }
  }
  if (!targetEl) {
    pill.style.opacity = "0";
    return;
  }

  const rect = measureRelative(nav, targetEl);
  if (rect.w < 4 || rect.h < 4) {
    pill.style.opacity = "0";
    return;
  }
  animateLiquidPill("sidebar-nav", pill, rect, { axis: "y", animate });
}

/**
 * Enhance every .segmented control inside `root` with a sliding Liquid Glass thumb
 * that preserves its previous geometry across full DOM re-renders.
 */
export function syncSegmentedLiquidPills(root = document, { animate = true } = {}) {
  root.querySelectorAll(".segmented").forEach((seg, idx) => {
    const key = "seg:" + (seg.dataset.liquidId || seg.getAttribute("aria-label") || idx);
    let thumb = seg.querySelector(":scope > .liquid-seg-pill");
    if (!thumb) {
      thumb = document.createElement("span");
      thumb.className = "liquid-seg-pill";
      thumb.setAttribute("aria-hidden", "true");
      seg.prepend(thumb);
    }
    const activeBtn = seg.querySelector('.seg-btn[aria-pressed="true"]');
    if (!activeBtn) {
      thumb.style.opacity = "0";
      return;
    }
    const rect = measureRelative(seg, activeBtn);
    if (rect.w < 4 || rect.h < 4) return;
    animateLiquidPill(key, thumb, rect, { axis: "x", animate });

    if (!seg.dataset.liquidBound) {
      seg.dataset.liquidBound = "1";
      seg.addEventListener("pointerdown", e => {
        const btn = e.target.closest(".seg-btn");
        if (!btn || btn.disabled) return;
        thumb.classList.add("is-pressed");
      });
      const release = () => thumb.classList.remove("is-pressed");
      seg.addEventListener("pointerup", release);
      seg.addEventListener("pointerleave", release);
      seg.addEventListener("pointercancel", release);
    }
  });
}

/**
 * Bind pointer-down liquid lens swell on sidebar nav & lightweight press ripple.
 */
export function bindFluidFeedback() {
  const nav = document.getElementById("sidebar-nav");
  const pill = document.getElementById("sidebar-liquid-pill");
  if (nav && pill) {
    nav.addEventListener("pointerdown", e => {
      if (e.target.closest(".nav-item, .nav-group-toggle")) {
        pill.classList.add("is-pressed");
      }
    }, { passive: true });
    const release = () => pill.classList.remove("is-pressed");
    nav.addEventListener("pointerup", release, { passive: true });
    nav.addEventListener("pointerleave", release, { passive: true });
    nav.addEventListener("pointercancel", release, { passive: true });
  }

  document.addEventListener("pointerdown", e => {
    if (prefersReducedMotion()) return;
    const target = e.target.closest(".btn, .nav-item, .nav-group-toggle");
    if (!target || target.disabled) return;
    const rect = target.getBoundingClientRect();
    const size = Math.max(rect.width, rect.height) * 1.35;
    const wave = document.createElement("span");
    wave.className = "m3-ripple";
    wave.style.width = size + "px";
    wave.style.height = size + "px";
    wave.style.left = (e.clientX - rect.left - size / 2) + "px";
    wave.style.top = (e.clientY - rect.top - size / 2) + "px";
    target.appendChild(wave);
    wave.addEventListener("animationend", () => wave.remove(), { once: true });
    setTimeout(() => wave.remove(), 420);
  }, { passive: true });

  let resizeRaf = 0;
  window.addEventListener("resize", () => {
    if (resizeRaf) cancelAnimationFrame(resizeRaf);
    resizeRaf = requestAnimationFrame(() => {
      resizeRaf = 0;
      syncSidebarLiquidPill({ animate: false });
      syncSegmentedLiquidPills(document, { animate: false });
    });
  }, { passive: true });

  nav?.addEventListener("transitionend", e => {
    if (e.propertyName === "grid-template-rows") {
      requestAnimationFrame(() => syncSidebarLiquidPill({ animate: true }));
    }
  });
}
