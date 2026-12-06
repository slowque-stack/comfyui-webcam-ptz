// Webcam Capture (PTZ): live preview, PTZ pad, device refresh, driver dialog.
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE = "WebcamCapturePTZ";
const STEPS = { fine: 0.02, normal: 0.06, coarse: 0.15 };

const CSS = `
.wptz{display:flex;flex-direction:column;gap:4px;font:12px sans-serif;color:var(--input-text,#ddd);width:100%;height:100%;box-sizing:border-box}
.wptz-view{position:relative;flex:1 1 auto;min-height:120px;background:#111;border-radius:6px;overflow:hidden;display:flex;align-items:center;justify-content:center}
.wptz-view img{max-width:100%;max-height:100%;object-fit:contain;display:block}
.wptz-view .ph{color:#777;text-align:center;padding:8px}
.wptz-row{display:flex;gap:4px;align-items:center;flex-wrap:wrap}
.wptz button,.wptz select{background:var(--comfy-input-bg,#222);color:inherit;border:1px solid var(--border-color,#444);border-radius:4px;padding:2px 6px;cursor:pointer;font:inherit}
.wptz button:hover{filter:brightness(1.3)}
.wptz button.on{background:#2a6;color:#fff}
.wptz-pad{display:grid;grid-template-columns:repeat(3,26px);grid-template-rows:repeat(3,22px);gap:2px}
.wptz-pad button{padding:0}
.wptz-status{opacity:.75;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
`;

function injectCss() {
  if (document.getElementById("wptz-css")) return;
  const s = document.createElement("style");
  s.id = "wptz-css";
  s.textContent = CSS;
  document.head.appendChild(s);
}

const w = (node, name) => node.widgets?.find((x) => x.name === name);
const val = (node, name, d) => w(node, name)?.value ?? d;

function setWidget(node, name, v) {
  const wd = w(node, name);
  if (!wd) return;
  const o = wd.options || {};
  if (typeof v === "number") {
    if (o.min !== undefined) v = Math.max(o.min, v);
    if (o.max !== undefined) v = Math.min(o.max, v);
    v = Math.round(v * 1000) / 1000;
  }
  wd.value = v;
  wd.callback?.(v);
  node.setDirtyCanvas(true, true);
}

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "onclick") e.addEventListener("click", v);
    else if (k === "class") e.className = v;
    else e.setAttribute(k, v);
  }
  for (const k of kids) e.append(k);
  return e;
}

// Fire on click and keep firing while the button is held.
function holdButton(label, title, fn) {
  const b = el("button", { title }, label);
  let t = null;
  const stop = () => { clearInterval(t); clearTimeout(t); t = null; };
  b.addEventListener("pointerdown", (e) => {
    e.preventDefault(); e.stopPropagation();
    fn();
    stop();
    t = setTimeout(() => { t = setInterval(fn, 120); }, 350);
  });
  for (const ev of ["pointerup", "pointerleave", "pointercancel"]) b.addEventListener(ev, stop);
  return b;
}

function setup(node) {
  injectCss();
  const st = { live: false, busy: false, hwAxes: [], ptzTimer: null, ptzBusy: false, ptzPending: false, url: null };

  const img = el("img");
  const ph = el("div", { class: "ph" }, "Live preview is off. Press ▶ Live.");
  const view = el("div", { class: "wptz-view" }, ph);
  const status = el("div", { class: "wptz-status" }, "");

  const liveBtn = el("button", { title: "Start/stop the live preview" }, "▶ Live");
  const stepSel = el("select", { title: "PTZ step size" });
  for (const k of Object.keys(STEPS)) stepSel.append(el("option", { value: k }, k));
  stepSel.value = "normal";

  const step = () => STEPS[stepSel.value] || 0.06;
  const move = (dp, dt, dz) => {
    if (dp) setWidget(node, "pan", val(node, "pan", 0) + dp * step());
    if (dt) setWidget(node, "tilt", val(node, "tilt", 0) + dt * step());
    if (dz) setWidget(node, "zoom", val(node, "zoom", 0) + dz * step());
    sendPtz();
  };
  const home = () => {
    setWidget(node, "pan", 0); setWidget(node, "tilt", 0); setWidget(node, "zoom", 0);
    sendPtz();
  };

  const pad = el("div", { class: "wptz-pad" },
    holdButton("↖", "pan left + tilt up", () => move(-1, 1, 0)),
    holdButton("↑", "tilt up", () => move(0, 1, 0)),
    holdButton("↗", "pan right + tilt up", () => move(1, 1, 0)),
    holdButton("←", "pan left", () => move(-1, 0, 0)),
    el("button", { title: "home: center, widest", onclick: home }, "⌂"),
    holdButton("→", "pan right", () => move(1, 0, 0)),
    holdButton("↙", "pan left + tilt down", () => move(-1, -1, 0)),
    holdButton("↓", "tilt down", () => move(0, -1, 0)),
    holdButton("↘", "pan right + tilt down", () => move(1, -1, 0)),
  );
  const zoomCol = el("div", { style: "display:flex;flex-direction:column;gap:2px" },
    holdButton("＋", "zoom in", () => move(0, 0, 1)),
    holdButton("－", "zoom out", () => move(0, 0, -1)),
  );

  const refreshBtn = el("button", { title: "Re-scan attached cameras", onclick: () => refreshDevices() }, "⟳ devices");
  const syncBtn = el("button", { title: "Read the camera's current pan/tilt/zoom into the widgets", onclick: () => syncFromCamera() }, "⇩ read PTZ");
  const dlgBtn = el("button", { title: "Open the camera driver's own settings window (on the ComfyUI machine)", onclick: () => driverDialog() }, "⚙ driver");
  const relBtn = el("button", { title: "Stop the preview and free the camera for other apps", onclick: () => { stopLive(); release(); } }, "⏏ release");

  const root = el("div", { class: "wptz" },
    view,
    el("div", { class: "wptz-row" }, pad, zoomCol,
      el("div", { style: "display:flex;flex-direction:column;gap:3px" },
        el("div", { class: "wptz-row" }, liveBtn, stepSel, syncBtn),
        el("div", { class: "wptz-row" }, refreshBtn, dlgBtn, relBtn))),
    status,
  );
  // Keep canvas shortcuts/drag from swallowing clicks inside the widget.
  root.addEventListener("pointerdown", (e) => e.stopPropagation());
  root.addEventListener("wheel", (e) => e.stopPropagation(), { passive: true });

  const dom = node.addDOMWidget("webcam_ptz_ui", "webcam_ptz", root, {
    serialize: false,
    hideOnZoom: false,
    getValue: () => null,
    setValue: () => {},
    getMinHeight: () => 300,
  });
  dom.serialize = false;

  const mode = () => val(node, "ptz_mode", "");
  const digitalAxes = () => {
    const m = mode();
    if (m === "off" || m === "hardware only") return [];
    if (m === "digital only") return ["pan", "tilt", "zoom"];
    return ["pan", "tilt", "zoom"].filter((a) => !st.hwAxes.includes(a));
  };

  async function loadControls() {
    try {
      const r = await api.fetchApi(`/webcam_ptz/controls?device=${encodeURIComponent(val(node, "device", ""))}`);
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.statusText);
      st.hwAxes = j.ptz || [];
      status.textContent = st.hwAxes.length
        ? `${j.name}: hardware ${st.hwAxes.join("/")}` + (st.hwAxes.length < 3 ? `; digital ${["pan", "tilt", "zoom"].filter((a) => !st.hwAxes.includes(a)).join("/")}` : "")
        : `${j.name}: no hardware PTZ, using digital crop`;
      return j;
    } catch (e) {
      st.hwAxes = [];
      status.textContent = `controls: ${e.message}`;
    }
  }

  async function sendPtz() {
    const m = mode();
    if (m === "off" || m === "digital only" || !st.hwAxes.length) return;
    if (st.ptzBusy) { st.ptzPending = true; return; }
    st.ptzBusy = true;
    try {
      const body = { device: val(node, "device", "") };
      for (const a of st.hwAxes) body[a] = val(node, a, 0);
      const r = await api.fetchApi("/webcam_ptz/ptz", { method: "POST", body: JSON.stringify(body) });
      const j = await r.json();
      if (j.unsupported?.length) status.textContent = `not supported: ${j.unsupported.join(", ")}`;
    } catch (e) {
      status.textContent = `ptz: ${e.message}`;
    } finally {
      st.ptzBusy = false;
      if (st.ptzPending) { st.ptzPending = false; sendPtz(); }
    }
  }

  async function syncFromCamera() {
    const j = await loadControls();
    if (!j?.controls) return;
    for (const a of st.hwAxes) if (j.controls[a]?.norm !== undefined) setWidget(node, a, j.controls[a].norm);
  }

  async function refreshDevices() {
    try {
      const r = await api.fetchApi("/webcam_ptz/devices");
      const j = await r.json();
      const dw = w(node, "device");
      if (dw) {
        dw.options.values = j.labels;
        if (!j.labels.includes(dw.value)) {
          // Keep the same camera if it was only renumbered.
          const name = String(dw.value).replace(/^\d+:\s*/, "");
          setWidget(node, "device", j.labels.find((l) => l.replace(/^\d+:\s*/, "") === name) ?? j.labels[0]);
        }
      }
      status.textContent = `${j.devices.length} camera(s): ${j.devices.map((d) => d.name).join(", ") || "none"}`;
      await loadControls();
    } catch (e) {
      status.textContent = `devices: ${e.message}`;
    }
  }

  async function driverDialog() {
    const r = await api.fetchApi("/webcam_ptz/driver_dialog", {
      method: "POST", body: JSON.stringify({ device: val(node, "device", ""), backend: val(node, "backend", "") }),
    });
    const j = await r.json().catch(() => ({}));
    status.textContent = j.ok ? "Driver settings opened on the ComfyUI machine's desktop" : `driver dialog not available${j.error ? ": " + j.error : ""}`;
  }

  async function release() {
    await api.fetchApi("/webcam_ptz/release", { method: "POST", body: JSON.stringify({ device: val(node, "device", "") }) }).catch(() => {});
    status.textContent = "camera released";
  }

  async function tick() {
    if (!st.live || st.busy) return;
    st.busy = true;
    try {
      const dig = digitalAxes();
      const q = new URLSearchParams({
        device: val(node, "device", ""), backend: val(node, "backend", ""),
        digital: dig.join(","), pan: val(node, "pan", 0), tilt: val(node, "tilt", 0), zoom: val(node, "zoom", 0),
        rotate: val(node, "rotate", "none"), mirror: !!val(node, "mirror", false), flip: !!val(node, "flip_vertical", false),
        size: 640, t: Date.now(),
      });
      const r = await api.fetchApi(`/webcam_ptz/frame?${q}`);
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.error || r.statusText);
      }
      const url = URL.createObjectURL(await r.blob());
      img.src = url;
      if (st.url) URL.revokeObjectURL(st.url);
      st.url = url;
      if (ph.isConnected) view.replaceChildren(img);
    } catch (e) {
      ph.textContent = `Preview error: ${e.message}`;
      view.replaceChildren(ph);
      stopLive();
    } finally {
      st.busy = false;
    }
  }

  function startLive() {
    st.live = true;
    liveBtn.textContent = "■ Stop";
    liveBtn.classList.add("on");
    ph.textContent = "Opening camera…";
    view.replaceChildren(ph);
    st.timer = setInterval(tick, 120);
    tick();
  }
  function stopLive() {
    st.live = false;
    clearInterval(st.timer);
    liveBtn.textContent = "▶ Live";
    liveBtn.classList.remove("on");
  }
  liveBtn.addEventListener("click", () => (st.live ? stopLive() : startLive()));

  // Re-read capabilities when the device changes; push manual widget edits to the motors.
  const hook = (name, fn) => {
    const wd = w(node, name);
    if (!wd) return;
    const orig = wd.callback;
    wd.callback = function (...a) {
      const r = orig?.apply(this, a);
      fn();
      return r;
    };
  };
  hook("device", () => loadControls());
  for (const a of ["pan", "tilt", "zoom"]) hook(a, () => { clearTimeout(st.ptzTimer); st.ptzTimer = setTimeout(sendPtz, 150); });

  const onRemoved = node.onRemoved;
  node.onRemoved = function () {
    stopLive();
    if (st.url) URL.revokeObjectURL(st.url);
    return onRemoved?.apply(this, arguments);
  };

  setTimeout(loadControls, 300);
  const sz = node.computeSize();
  node.setSize([Math.max(node.size[0], 360), Math.max(node.size[1], sz[1])]);
}

app.registerExtension({
  name: "webcam_ptz.capture",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE) return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      try { setup(this); } catch (e) { console.error("[webcam_ptz]", e); }
      return r;
    };
  },
});
