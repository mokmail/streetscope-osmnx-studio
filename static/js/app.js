/* =============================================================================
   StreetScope — front-end controller
   A thin, opinionated UI over the StreetScope API (which wraps OSMnx).
   ========================================================================== */
import { drawRose, renderBars, setBar, paintRange } from "./charts.js";

/* ---------------------------------------------------------------- utilities */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const nf = (value, digits = 0) =>
  Number(value ?? 0).toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
const clamp = (v, min, max) => Math.min(max, Math.max(min, v));
const debounce = (fn, wait = 250) => {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
};
const LN36 = Math.log(36);

const HW_COLORS = {
  motorway: "#ff7a59",
  trunk: "#ff9a6b",
  primary: "#f0b429",
  secondary: "#e8c25a",
  tertiary: "#c9d06a",
  residential: "#7fd1c0",
  living_street: "#8ad8b0",
  service: "#6f8fa8",
  unclassified: "#8ea3c9",
  footway: "#a79bf5",
  path: "#b48ff0",
  steps: "#d08ff0",
  cycleway: "#4fe3c6",
  pedestrian: "#9adfd0",
  track: "#9fb4c9",
};
const HW_WEIGHT = {
  motorway: 3,
  trunk: 2.8,
  primary: 2.6,
  secondary: 2.2,
  tertiary: 1.9,
  residential: 1.4,
  unclassified: 1.3,
  living_street: 1.2,
  service: 1,
  track: 0.9,
  footway: 0.85,
  path: 0.8,
  steps: 0.8,
  cycleway: 1,
};

const state = {
  theme: localStorage.getItem("ss-theme") || "dark",
  basemap: localStorage.getItem("ss-basemap") || "dark",
  health: null,
  demos: [],
  areaMode: "search",
  place: null,
  point: null,
  radius: 700,
  box: null,
  demo: null,
  networkType: "walk",
  simplify: true,
  retainAll: false,
  customFilter: "",
  network: null,
  jobId: null,
  jobTimer: null,
  bearingColor: true,
  showNodes: false,
  mode: "idle",
  routeDraft: [],
  isoOrigin: null,
  isoMode: "distance",
  isoSlider: { distance: 5, time: 10 },
  bcK: 80,
  bcValues: null,
  layers: {},
  busy: false,
};

/* -------------------------------------------------------------------- toasts */
function toast(message, kind = "info", timeout = 6000) {
  const node = document.createElement("div");
  node.className = `toast is-${kind}`;
  node.innerHTML = `<span class="dot"></span><p></p>`;
  $("p", node).textContent = message;
  $("#toasts").appendChild(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transition = "opacity .25s";
    setTimeout(() => node.remove(), 260);
  }, timeout);
}

/* ----------------------------------------------------------------------- api */
async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const detail =
      (payload && (payload.detail || payload.error)) || response.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return payload;
}

/* ---------------------------------------------------------------------- map */
// StreetScope is a kmail studio project and opens in Vienna.
const DEFAULT_CENTER = [48.2084, 16.3721];
const DEFAULT_ZOOM = 15;

const map = L.map("map", {
  zoomControl: true,
  preferCanvas: true,
  worldCopyJump: true,
  minZoom: 2,
  maxZoom: 19,
  zoomAnimationThreshold: 6,
}).setView(DEFAULT_CENTER, DEFAULT_ZOOM);

L.control.scale({ position: "bottomleft", imperial: false, maxWidth: 110 }).addTo(map);

const BASEMAPS = {
  dark: {
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    attr: "Basemap &copy; Esri, HERE, Garmin, &copy; OpenStreetMap contributors",
    maxNativeZoom: 16,
  },
  streets: {
    url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    attr: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  },
  satellite: {
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attr: "Imagery &copy; Esri, Maxar, Earthstar Geographics",
    maxNativeZoom: 17,
  },
};

let baseLayer = null;
function setBasemap(name) {
  if (baseLayer) map.removeLayer(baseLayer);
  const config = BASEMAPS[name] || BASEMAPS.dark;
  baseLayer = L.tileLayer(config.url, {
    attribution: config.attr,
    subdomains: config.subdomains || "abc",
    maxZoom: 19,
    maxNativeZoom: config.maxNativeZoom || 19,
  }).addTo(map);
  baseLayer.setZIndex(0);
  $$("#basemap button").forEach((btn) =>
    btn.classList.toggle("is-active", btn.dataset.basemap === name),
  );
  state.basemap = name;
  localStorage.setItem("ss-basemap", name);
}

const edgeRenderer = L.canvas({ padding: 0.35 });
const previewGroup = L.layerGroup().addTo(map);

/* ------------------------------------------------------------------- helpers */
function dismissEmptyState() {
  const el = $("#empty-state");
  if (!el || el.hidden || el.classList.contains("is-dismissed")) return;
  el.classList.add("is-dismissed");
  setTimeout(() => {
    el.hidden = true;
    el.classList.remove("is-dismissed");
  }, 420);
}

function setHint(text) {
  const bar = $("#hintbar");
  if (!text) {
    bar.hidden = true;
    return;
  }
  $("#hint-text").textContent = text;
  bar.hidden = false;
}

function setMode(mode) {
  state.mode = mode;
  if (mode !== "idle") dismissEmptyState();
  const container = map.getContainer();
  container.classList.toggle("is-drawing", mode === "draw-box");
  container.classList.toggle("is-picking", mode === "pick-point" || mode === "pick-route" || mode === "pick-iso");
  $$("#pick-point-btn, #draw-box-btn, #pick-route-btn, #pick-iso-btn").forEach((btn) =>
    btn.classList.toggle("is-active", btn.dataset.mode === mode),
  );
  const hints = {
    "pick-point": "Click the map to place the pin · Esc to cancel",
    "draw-box": "Hold and drag to draw a bounding box · Esc to cancel",
    "pick-route": state.routeDraft.length
      ? "Click the destination point · Esc to cancel"
      : "Click the start point · Esc to cancel",
    "pick-iso": "Click the map to set the reach origin · Esc to cancel",
  };
  setHint(hints[mode] || null);
  if (mode === "pick-route") {
    state.routeDraft = [];
    renderRouteDraft();
    updateRouteReadout();
    $("#route-result").hidden = true;
  }
  if (mode === "pick-point" || mode === "draw-box" || mode === "pick-iso") {
    if (mode !== "pick-iso") state.isoOrigin = null;
  }
}

function clearGroup(name) {
  if (state.layers[name]) {
    map.removeLayer(state.layers[name]);
    delete state.layers[name];
  }
}

const ANALYSIS_KEYS = ["route", "iso", "centrality"];

/**
 * Keep a single analysis overlay on the map: the active result should be the
 * only thing competing with the base street layer.
 */
function clearAnalysis(except) {
  ANALYSIS_KEYS.filter((key) => key !== except).forEach(clearGroup);
  if (except !== "route") {
    clearGroup("routeDraft");
    state.routeDraft = [];
    $("#route-result").hidden = true;
  }
  if (except !== "centrality") $("#bc-legend").hidden = true;
  // Drop any sticky edge tooltip left hovering over the old overlay.
  $$(".leaflet-tooltip").forEach((el) => el.remove());
}

function markerIcon(letter) {
  return L.divIcon({
    className: "pin-marker",
    html: `<div class="route-marker" style="width:24px;height:24px">${letter}</div>`,
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  });
}

/* --------------------------------------------------------------- geocoding */
const searchInput = $("#search-input");
const searchResults = $("#search-results");

function placeBboxToBounds(bbox) {
  // Nominatim returns [south, north, west, east]
  const [south, north, west, east] = bbox;
  return L.latLngBounds([south, west], [north, east]);
}

async function runSearch(query) {
  if (query.trim().length < 2) {
    searchResults.innerHTML = "";
    searchResults.classList.remove("has-items");
    return;
  }
  searchResults.innerHTML = `<li><button class="result-btn" disabled><span>Searching…</span></button></li>`;
  searchResults.classList.add("has-items");
  try {
    const data = await api(`/api/geocode?q=${encodeURIComponent(query)}&limit=6`);
    if (!data.results.length) {
      searchResults.innerHTML = `<li><button class="result-btn" disabled><span>No match — try “City, Country”.</span></button></li>`;
      return;
    }
    searchResults.innerHTML = data.results
      .map(
        (item, index) => `
        <li role="option" aria-selected="false">
          <button class="result-btn" data-index="${index}">
            <strong>${escapeHtml(item.title || item.display_name)}</strong>
            <span>${escapeHtml(item.display_name)}</span>
          </button>
        </li>`,
      )
      .join("");
    $$(".result-btn", searchResults).forEach((btn) => {
      btn.addEventListener("click", () => selectPlace(data.results[Number(btn.dataset.index)]));
    });
  } catch (error) {
    searchResults.innerHTML = `<li><button class="result-btn" disabled><span>${escapeHtml(error.message)}</span></button></li>`;
  }
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function selectPlace(place) {
  state.place = place;
  state.areaMode = "search";
  searchResults.classList.remove("has-items");
  searchResults.innerHTML = "";
  searchInput.value = place.title || "";
  const limit = state.health?.max_area_km2 ?? 60;
  const areaKm2 = place.bbox ? bboxAreaKm2(place.bbox) : null;
  place.tooLarge = areaKm2 != null && areaKm2 > limit;
  // A single address or POI has a bbox a few metres wide — treat it as a point so
  // Overpass is asked for a usable radius instead of an empty sliver.
  place.tooSmall = areaKm2 != null && areaKm2 > 0 && areaKm2 < 0.05;
  place.areaKm2 = areaKm2;

  $("#chosen-place").hidden = false;
  $("#chosen-title").textContent = place.title || place.display_name;
  $("#chosen-sub").textContent =
    areaKm2 != null
      ? `${place.display_name} · ${nf(areaKm2, 1)} km²`
      : place.display_name;
  if (place.tooLarge) {
    $("#search-hint").textContent = `That place covers ${nf(
      areaKm2,
      1,
    )} km² — more than the ${nf(limit, 0)} km² interactive limit. StreetScope will use a ${state.radius} m radius around its centre instead. Draw a box for a custom shape.`;
  } else if (place.tooSmall) {
    $("#search-hint").textContent = `That result is a single place, not an area. StreetScope will download a ${nf(
      state.radius,
    )} m radius around it — change the radius on the Pin tab.`;
  } else {
    $("#search-hint").textContent = "Pick a suggestion to use its OpenStreetMap boundary.";
  }

  previewGroup.clearLayers();
  if (place.bbox && !place.tooLarge && !place.tooSmall) {
    const bounds = placeBboxToBounds(place.bbox);
    L.rectangle(bounds, {
      className: "map-draw-rect",
      interactive: false,
      weight: 1.4,
    }).addTo(previewGroup);
    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 15 });
  } else if (place.tooLarge || place.tooSmall) {
    L.circle([place.lat, place.lon], {
      radius: place.tooLarge ? Math.max(state.radius, 900) : state.radius,
      className: "map-draw-rect",
      weight: 1.4,
      fillOpacity: 0.06,
      interactive: false,
    }).addTo(previewGroup);
    map.setView([place.lat, place.lon], place.tooSmall ? 15 : 14);
  } else {
    map.setView([place.lat, place.lon], 13);
  }
  markStep("step-area");
}

/* ---------------------------------------------------------------- map modes */
let dragStart = null;
let dragRect = null;
let suppressClick = false;

map.on("mousedown", (event) => {
  if (state.mode !== "draw-box") return;
  map.dragging.disable();
  dragStart = event.latlng;
  dragRect = L.rectangle(L.latLngBounds(event.latlng, event.latlng), {
    className: "map-draw-rect",
    interactive: false,
  }).addTo(map);
});

map.on("mousemove", (event) => {
  const { lat, lng } = event.latlng;
  $("#status-cursor").textContent = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
  if (!dragStart || !dragRect) return;
  dragRect.setBounds(L.latLngBounds(dragStart, event.latlng));
  const b = dragRect.getBounds();
  updateBoxReadout(b);
});

map.on("mouseup", (event) => {
  if (!dragStart || !dragRect) return;
  map.dragging.enable();
  const bounds = dragRect.getBounds();
  const north = bounds.getNorth();
  const south = bounds.getSouth();
  const west = bounds.getWest();
  const east = bounds.getEast();
  dragStart = null;
  dragRect = null;
  suppressClick = true;
  setTimeout(() => (suppressClick = false), 240);

  const heightKm = (north - south) * 110.57;
  const widthKm = (east - west) * 111.32 * Math.cos(((north + south) / 2) * Math.PI / 180);
  if (widthKm < 0.1 || heightKm < 0.1) {
    updateBoxReadout(null);
    toast("That box is too small — drag a wider area.", "err");
    return;
  }
  state.box = [west, south, east, north];
  updateBoxReadout(bounds);
  setMode("idle");
  markStep("step-area");
  toast(`Area selected: ${widthKm.toFixed(2)} × ${heightKm.toFixed(2)} km`, "ok", 3500);
});

map.on("click", (event) => {
  if (suppressClick) return;
  const { lat, lng } = event.latlng;
  if (state.mode === "pick-point") {
    state.point = { lat, lng };
    previewGroup.clearLayers();
    L.marker([lat, lng], { icon: markerIcon("•"), interactive: false }).addTo(previewGroup);
    L.circle([lat, lng], {
      radius: state.radius,
      className: "map-draw-rect",
      weight: 1.4,
      fillOpacity: 0.06,
      interactive: false,
    }).addTo(previewGroup);
    $("#point-readout").textContent = `${lat.toFixed(5)}, ${lng.toFixed(5)} · radius ${state.radius} m`;
    $("#point-readout").classList.add("is-set");
    setMode("idle");
    markStep("step-area");
  } else if (state.mode === "pick-route") {
    if (state.routeDraft.length >= 2) state.routeDraft = [];
    state.routeDraft.push([lat, lng]);
    renderRouteDraft();
    updateRouteReadout();
    if (state.routeDraft.length === 2) {
      setMode("idle");
      computeRoute();
    } else {
      setHint("Click the destination point · Esc to cancel");
    }
  } else if (state.mode === "pick-iso") {
    state.isoOrigin = [lat, lng];
    clearGroup("iso");
    setMode("idle");
    computeIsochrone();
  }
});

function renderRouteDraft() {
  clearGroup("routeDraft");
  const group = L.layerGroup().addTo(map);
  state.routeDraft.forEach(([lat, lng], index) => {
    L.marker([lat, lng], { icon: markerIcon(index === 0 ? "A" : "B"), interactive: false }).addTo(group);
  });
  state.layers.routeDraft = group;
  $("#pick-route-btn").classList.toggle("is-active", state.mode === "pick-route");
}

function updateBoxReadout(bounds) {
  const out = $("#box-readout");
  if (!bounds) {
    out.textContent = "Hold and drag on the map to define an area.";
    out.classList.remove("is-set");
    return;
  }
  const north = bounds.getNorth();
  const south = bounds.getSouth();
  const west = bounds.getWest();
  const east = bounds.getEast();
  const heightKm = (north - south) * 110.57;
  const widthKm = (east - west) * 111.32 * Math.cos(((north + south) / 2) * Math.PI / 180);
  const areaKm2 = widthKm * heightKm;
  const limit = state.health?.max_area_km2 ?? 60;
  const over = areaKm2 > limit;
  out.textContent = `${widthKm.toFixed(2)} × ${heightKm.toFixed(2)} km · ${nf(areaKm2, 2)} km²${
    over ? ` · over the ${nf(limit, 0)} km² limit` : ""
  }`;
  out.classList.toggle("is-over", over);
  out.classList.add("is-set");
}

$("#hint-cancel").addEventListener("click", () => {
  setMode("idle");
  if (state.mode === "idle") setHint(null);
});

/* ------------------------------------------------------------------- build */
function bboxFromNominatim(bbox) {
  if (!bbox) return null;
  const [south, north, west, east] = bbox;
  return [west, south, east, north];
}

function bboxAreaKm2(bbox) {
  const [south, north, west, east] = bbox;
  const mid = ((south + north) / 2) * Math.PI / 180;
  const width = (east - west) * 111.32 * Math.abs(Math.cos(mid));
  const height = (north - south) * 110.57;
  return width * height;
}

function buildSpec() {
  const base = {
    network_type: state.networkType,
    simplify: state.simplify,
    retain_all: state.retainAll,
    custom_filter: state.customFilter.trim() || null,
  };
  if (state.areaMode === "demo") {
    if (!state.demo) throw new Error("Choose a demo dataset first.");
    return { ...base, kind: "demo", slug: state.demo };
  }
  if (state.areaMode === "point") {
    if (!state.point) throw new Error("Drop a pin on the map first.");
    return {
      ...base,
      kind: "point",
      center: [state.point.lat, state.point.lng],
      dist: state.radius,
    };
  }
  if (state.areaMode === "box") {
    if (!state.box) throw new Error("Draw a bounding box on the map first.");
    return { ...base, kind: "bbox", bbox: state.box };
  }
  if (!state.place) throw new Error("Search for a place and pick a suggestion first.");
  if (state.place.tooLarge || state.place.tooSmall) {
    return {
      ...base,
      kind: "point",
      center: [state.place.lat, state.place.lon],
      dist: state.place.tooLarge ? Math.max(state.radius, 900) : state.radius,
      title: state.place.title || state.place.display_name.split(",")[0],
    };
  }
  return {
    ...base,
    kind: "place",
    query: state.place.display_name,
    bbox: bboxFromNominatim(state.place.bbox),
    title: state.place.title || state.place.display_name.split(",")[0],
  };
}

async function startBuild() {
  if (state.busy) return;
  let spec;
  try {
    spec = buildSpec();
  } catch (error) {
    toast(error.message, "err");
    return;
  }
  state.busy = true;
  $("#build-btn").classList.add("is-loading");
  $("#build-btn").disabled = true;
  $("#build-progress").hidden = false;
  $("#build-note").textContent = "Downloading and modelling the network…";
  $("#loading").hidden = false;
  $("#loading-title").textContent = "Building network";
  $("#loading-step").textContent = "Queued…";
  setBar($("#loading-bar"), 0.03);
  setBar($("#build-bar"), 0.03);

  try {
    const { job_id: jobId } = await api("/api/build", {
      method: "POST",
      body: JSON.stringify(spec),
    });
    state.jobId = jobId;
    pollJob(jobId);
  } catch (error) {
    finishBuild();
    toast(error.message, "err", 9000);
  }
}

function pollJob(jobId) {
  clearTimeout(state.jobTimer);
  const startedAt = Date.now();
  const tick = async () => {
    try {
      const job = await api(`/api/jobs/${jobId}`);
      const seconds = Math.round((Date.now() - startedAt) / 1000);
      const suffix = seconds >= 3 ? ` · ${seconds}s` : "";
      const slow = seconds > 25 ? " — public Overpass mirrors can be slow; bundled demos load instantly." : "";
      $("#loading-step").textContent = `${job.step}${suffix}${slow}`;
      $("#build-step").textContent = `${job.step}${suffix}`;
      setBar($("#loading-bar"), job.progress);
      setBar($("#build-bar"), job.progress);
      if (job.status === "done") {
        finishBuild();
        applyNetwork(job.result);
        return;
      }
      if (job.status === "error") {
        finishBuild();
        $("#build-note").textContent = "Build failed — see the message.";
        toast(job.error || "Build failed.", "err", 12000);
        return;
      }
      state.jobTimer = setTimeout(tick, 650);
    } catch (error) {
      finishBuild();
      toast(error.message, "err");
    }
  };
  tick();
}

function finishBuild() {
  state.busy = false;
  $("#build-btn").classList.remove("is-loading");
  $("#build-btn").disabled = false;
  $("#loading").hidden = true;
  $("#build-progress").hidden = true;
  setBar($("#loading-bar"), 0);
  setBar($("#build-bar"), 0);
}

/* -------------------------------------------------------------- rendering */
function applyNetwork(payload) {
  state.network = payload;
  state.routeDraft = [];
  state.isoOrigin = null;
  state.bcValues = null;
  ["edges", "nodes", "route", "iso", "centrality", "routeDraft"].forEach(clearGroup);
  previewGroup.clearLayers();

  renderEdges();
  renderStatsBar();
  renderInsights();
  renderLegend();
  updateExportLinks();
  updateStatus(payload);

  $("#empty-state").hidden = true;
  $("#statsbar").hidden = false;
  $("#card-insights").hidden = false;
  $("#card-tools").hidden = false;
  $("#card-export").hidden = false;
  $("#map-legend").hidden = false;
  $("#route-result").hidden = true;
  $("#iso-result").hidden = true;
  $("#centrality-result").hidden = true;
  $("#bc-legend").hidden = true;
  $("#route-readout").innerHTML = "<span><em>From</em> —</span><span><em>To</em> —</span>";
  $("#route-readout").classList.remove("is-set");
  markStep("step-area");
  markStep("step-type");

  if (payload.bounds) {
    map.fitBounds(payload.bounds, { padding: [50, 50], maxZoom: 17 });
  }
  const cacheSource = payload.cache_source || (payload.cached ? "memory" : null);
  $("#build-note").textContent = cacheSource === "disk"
    ? `Opened from the area cache · analysed ${timeAgo(payload.built_at)}`
    : cacheSource === "memory"
      ? "Loaded from the in-memory cache."
      : `Built in ${payload.elapsed ?? "?"} s · ${payload.info?.source ?? "OSM"}`;
  toast(
    `${payload.info?.title ?? "Network"} · ${nf(payload.stats.n_nodes)} nodes, ${nf(
      payload.stats.n_edges,
    )} edges${cacheSource === "disk" ? " · from cache" : ""}`,
    "ok",
    4500,
  );
  loadRecentAreas();
  if (window.innerWidth <= 980) $("#sidebar").classList.remove("is-open");

  // draw the eye to the freshly revealed panels
  ["#card-insights", "#card-tools", "#card-export"].forEach((selector) => {
    const card = $(selector);
    card.classList.add("flash");
    setTimeout(() => card.classList.remove("flash"), 2600);
  });
}

function edgeStyle(feature) {
  const props = feature.properties || {};
  const highway = props.hw || "unclassified";
  const weight = HW_WEIGHT[highway] ?? 1.3;
  if (state.bearingColor && typeof props.b === "number") {
    const hue = 150 + (props.b / 180) * 210;
    const light = state.theme === "light" ? 46 : 62;
    return {
      color: `hsl(${hue}, 76%, ${light}%)`,
      weight,
      opacity: 0.9,
    };
  }
  return {
    color: HW_COLORS[highway] || "#8ea3c9",
    weight,
    opacity: 0.92,
  };
}

function renderEdges() {
  clearGroup("edges");
  clearGroup("nodes");
  const payload = state.network;
  if (!payload) return;
  const interactive = payload.edges.features.length < 12000;
  const layer = L.geoJSON(payload.edges, {
    renderer: edgeRenderer,
    style: edgeStyle,
    interactive,
    onEachFeature: (feature, lyr) => {
      if (!interactive) return;
      const p = feature.properties || {};
      const bits = [];
      if (p.n) bits.push(`<b>${escapeHtml(p.n)}</b>`);
      if (p.hw) bits.push(escapeHtml(String(p.hw).replaceAll("_", " ")));
      if (typeof p.l === "number") bits.push(`${nf(p.l, 0)} m`);
      if (typeof p.b === "number") bits.push(`${nf(p.b, 0)}° bearing`);
      lyr.bindTooltip(bits.join(" · "), { sticky: true, direction: "top", opacity: 1 });
    },
  }).addTo(map);
  state.layers.edges = layer;
  layer.bringToBack();

  if (state.showNodes && payload.nodes) renderNodes();
}

function renderNodes() {
  clearGroup("nodes");
  const payload = state.network;
  if (!payload || !payload.nodes) {
    toast("Intersection markers are not available for a network this large.", "info");
    return;
  }
  state.layers.nodes = L.geoJSON(payload.nodes, {
    renderer: edgeRenderer,
    pointToLayer: (feature, latlng) =>
      L.circleMarker(latlng, {
        radius: feature.properties?.sc > 2 ? 2.4 : 1.5,
        color: "rgba(124,140,255,.9)",
        weight: 0,
        fillColor: "#7c8cff",
        fillOpacity: 0.75,
        interactive: false,
      }),
  }).addTo(map);
}

const STAT_DEFS = [
  { key: "n_nodes", label: "Nodes" },
  { key: "n_edges", label: "Edges" },
  { key: "total_length_km", label: "Length", unit: " km", digits: 1, primary: true },
  { key: "n_intersections", label: "Intersections" },
  {
    key: "circuity_avg",
    label: "Circuity",
    digits: 2,
    tip: "Network distance ÷ straight-line distance, averaged over edges",
  },
  {
    key: "orientation_entropy_norm",
    label: "Orientation",
    format: (v) => (v == null ? "—" : `${Math.round(v * 100)}%`),
    tip: "Normalised street orientation entropy — 100% means every direction equally common",
  },
];

function renderStatsBar() {
  const stats = state.network?.stats || {};
  $("#statsbar").innerHTML = STAT_DEFS.map((def) => {
    const raw = stats[def.key];
    const display = def.format
      ? def.format(raw)
      : raw == null
        ? "—"
        : `${nf(raw, def.digits ?? 0)}${def.unit ?? ""}`;
    const suffix = def.unit && !def.format ? "" : "";
    return `<div class="stat${def.primary ? " is-key" : ""}" title="${def.tip || def.label}">
      <span>${def.label}</span><strong>${display}${suffix}</strong></div>`;
  }).join("");
}

function metricHtml(label, value, unit = "", accent = false, tip = "") {
  return `<div class="metric${accent ? " is-accent" : ""}" ${tip ? `title="${tip}"` : ""}>
    <span>${label}</span><strong>${value}${unit ? `<small>${unit}</small>` : ""}</strong></div>`;
}

function renderInsights() {
  const payload = state.network;
  const s = payload.stats;
  $("#insights-title").textContent = payload.info?.title || "Insights";
  $("#insights-sub").textContent = payload.info?.subtitle || "Network summary";

  $("#metric-list").innerHTML = [
    metricHtml("Area", nf(s.area_km2, 2), "km²", false, "Convex hull of the network"),
    metricHtml("Street length", nf(s.street_length_km, 1), "km", true),
    metricHtml("Avg segment", nf(s.avg_segment_m, 0), "m"),
    metricHtml("Intersections / km²", nf(s.intersection_density_km2, 1)),
    metricHtml("Street density", nf(s.street_density_km2 ?? (s.total_length_km / (s.area_km2 || 1)), 1), "km/km²"),
    metricHtml("Nodes / km²", nf(s.node_density_km2, 0)),
    metricHtml("Components", nf(s.n_components)),
    metricHtml("Largest component", `${nf(s.largest_component_pct, 0)}%`),
  ].join("");

  const bearings = payload.charts.bearings;
  drawRose($("#rose"), bearings.values, bearings.step);
  const entropy = s.orientation_entropy;
  const norm = s.orientation_entropy_norm;
  $("#entropy-out").textContent =
    entropy == null ? "—" : `${entropy.toFixed(2)} / ${LN36.toFixed(2)}` + (norm != null ? ` · ${Math.round(norm * 100)}%` : "");

  const degrees = payload.charts.degrees;
  renderBars($("#degree-bars"), degrees.labels, degrees.values);
  $("#degree-avg").textContent = `avg ${nf(s.avg_degree, 2)}`;

  const segments = payload.charts.segments;
  renderBars($("#segment-bars"), segments.labels, segments.values);
  $("#seg-avg").textContent = `avg ${nf(s.avg_segment_m, 0)} m`;

  const highways = payload.charts.highways;
  renderBars(
    $("#highway-bars"),
    highways.labels.map((l) => l.replaceAll("_", " ")),
    highways.values,
  );
}

function renderLegend(extra = []) {
  const payload = state.network;
  const rows = [];
  if (state.bearingColor) {
    rows.push(`<div class="legend-wheel"><div class="wheel"></div>
      <div>Edges coloured by bearing<br /><span style="opacity:.7">0° → 180° wraps the hue wheel</span></div></div>`);
  } else {
    rows.push(`<div class="legend-row"><i style="background:#f0b429"></i>Primary roads</div>
      <div class="legend-row"><i style="background:#7fd1c0"></i>Residential streets</div>
      <div class="legend-row"><i style="background:#a79bf5"></i>Footways &amp; paths</div>`);
  }
  for (const row of extra) rows.push(row);
  const scale = $("#map-legend");
  scale.innerHTML = `<h4>${escapeHtml(payload?.info?.title || "Legend")}</h4>${rows.join("")}`;
}

function updateStatus(payload) {
  $("#status-source").textContent = `${payload.info?.source ?? "OSM"} · ${payload.network_type ?? ""}`;
  $("#status-zoom").textContent = `z${map.getZoom()}`;
}

map.on("zoomend", () => {
  $("#status-zoom").textContent = `z${map.getZoom()}`;
});

/* --------------------------------------------------------- overlay focus */
/**
 * Keep one analysis layer readable: dim the base street layer and any other
 * analysis overlay so the active result is the thing you look at.
 */
function focusAnalysis(activeKey) {
  const dim = (layer, opacity) => {
    if (!layer) return;
    const style = { opacity, fillOpacity: Math.min(opacity, 0.16) };
    if (typeof layer.setStyle === "function") layer.setStyle(style);
    else if (layer.eachLayer) {
      layer.eachLayer((child) => child.setStyle && child.setStyle(style));
    }
  };
  ["route", "iso", "centrality"].forEach((key) => {
    if (key !== activeKey) dim(state.layers[key], 0.16);
  });
  if (state.layers.edges) dim(state.layers.edges, activeKey ? 0.14 : 0.9);
}

/* ---------------------------------------------------------------- steps */
function markStep(id) {
  const el = document.getElementById(id);
  if (!el || el.classList.contains("done")) return;
  el.classList.add("done");
  el.innerHTML = '<svg><use href="#i-check"/></svg>';
}

/* ------------------------------------------------------------------- route */
function updateRouteReadout() {
  const [a, b] = state.routeDraft;
  const out = $("#route-readout");
  out.innerHTML = `
    <span><em>From</em> ${a ? `${a[0].toFixed(4)}, ${a[1].toFixed(4)}` : "—"}</span>
    <span><em>To</em> ${b ? `${b[0].toFixed(4)}, ${b[1].toFixed(4)}` : "—"}</span>`;
  out.classList.toggle("is-set", Boolean(a && b));
}

async function computeRoute() {
  if (!state.network || state.routeDraft.length < 2) return;
  const [start, end] = state.routeDraft;
  showLoading("Routing", "Finding the shortest path on the graph…");
  try {
    const result = await api(`/api/networks/${state.network.id}/route`, {
      method: "POST",
      body: JSON.stringify({ start, end }),
    });
    clearAnalysis("route");
    const group = L.layerGroup().addTo(map);
    L.geoJSON(result.geojson, {
      style: { color: "#ffffff", weight: 8, opacity: 0.35, lineCap: "round" },
      interactive: false,
    }).addTo(group);
    const line = L.geoJSON(result.geojson, {
      style: { color: "#4fe3c6", weight: 4.5, opacity: 1, lineCap: "round" },
      interactive: false,
    }).addTo(group);
    state.layers.route = group;
    map.fitBounds(line.getBounds(), { padding: [70, 70], maxZoom: 17 });

    const minutes = result.duration_s / 60;
    const duration =
      minutes >= 60 ? `${nf(minutes / 60, 1)} h` : `${nf(minutes, 1)} min`;
    renderResultGrid($("#route-result"), [
      ["Distance", `${nf(result.distance_m / 1000, 2)} km`],
      ["Travel time", duration],
      ["Straight line", `${nf(result.straight_m / 1000, 2)} km`],
      ["Circuity", nf(result.circuity, 2)],
    ]);
    renderLegend([
      `<div class="legend-row"><i style="background:#4fe3c6"></i>Shortest path (${nf(result.distance_m, 0)} m)</div>`,
    ]);
    focusAnalysis("route");
    toast(`Route: ${nf(result.distance_m / 1000, 2)} km · ${duration}`, "ok", 4000);
  } catch (error) {
    toast(error.message, "err", 8000);
  } finally {
    hideLoading();
  }
}

function renderResultGrid(container, cells) {
  container.hidden = false;
  container.innerHTML = cells
    .map(
      ([label, value]) =>
        `<div class="cell"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`,
    )
    .join("");
}

/* -------------------------------------------------------------- isochrone */
// Slider steps per mode: 1 → 100 m for radius, 1 → 1 min for walking time.
const ISO_SLIDER = {
  distance: { min: 1, max: 30, step: 1 },
  time: { min: 1, max: 30, step: 1 },
};

/** Budget in metres (distance mode) or minutes (walking-time mode). */
function isoValue() {
  const slider = $("#iso-range");
  const step = Number(slider.value);
  state.isoSlider[state.isoMode] = step;
  return state.isoMode === "distance" ? step * 100 : step;
}

/**
 * Repaint the slider's label and read-out from its *live* value.
 * This must never write `slider.value`: doing that inside the "input" handler
 * yanked the thumb back to the stored budget on every pointer move, which made
 * both the radius and the walking-time slider feel frozen.
 */
function updateIsoControl() {
  const slider = $("#iso-range");
  const step = Number(slider.value);
  state.isoSlider[state.isoMode] = step;
  if (state.isoMode === "distance") {
    $("#iso-label").textContent = "Radius";
    $("#iso-out").textContent = `${nf(step * 100, 0)} m`;
  } else {
    $("#iso-label").textContent = "Walking time";
    $("#iso-out").textContent = `${nf(step, 0)} min`;
  }
  paintRange(slider);
}

/** Adopt the remembered budget for the current mode (mode switch and boot). */
function syncIsoControl() {
  const slider = $("#iso-range");
  const { min, max, step } = ISO_SLIDER[state.isoMode] || ISO_SLIDER.distance;
  slider.min = min;
  slider.max = max;
  slider.step = step;
  slider.value = state.isoSlider[state.isoMode];
  updateIsoControl();
}

async function computeIsochrone() {
  if (!state.network || !state.isoOrigin) return;
  const value = isoValue();
  showLoading("Measuring reach", "Truncating the graph and building the reachable area…");
  try {
    const result = await api(`/api/networks/${state.network.id}/isochrone`, {
      method: "POST",
      body: JSON.stringify({
        origin: state.isoOrigin,
        mode: state.isoMode,
        distance_m: state.isoMode === "distance" ? value : 0,
        minutes: state.isoMode === "time" ? value : 0,
      }),
    });
    clearAnalysis("iso");
    const group = L.layerGroup().addTo(map);
    L.geoJSON(result.polygon, {
      style: {
        color: "#7c8cff",
        weight: 2,
        opacity: 0.9,
        fillColor: "#7c8cff",
        fillOpacity: 0.16,
      },
      interactive: false,
    }).addTo(group);
    L.marker(result.origin, { icon: markerIcon("◎"), interactive: false }).addTo(group);
    state.layers.iso = group;
    map.fitBounds(L.geoJSON(result.polygon).getBounds(), { padding: [60, 60] });

    renderResultGrid($("#iso-result"), [
      ["Area", `${nf(result.area_km2, 2)} km²`],
      ["Street length", `${nf(result.length_km, 1)} km`],
      ["Nodes reached", nf(result.n_nodes)],
      ["Segments", nf(result.n_edges)],
    ]);
    renderLegend([
      `<div class="legend-row"><i style="background:#7c8cff"></i>${
        state.isoMode === "distance" ? `${value} m` : `${value} min`
      } reach</div>`,
    ]);
    focusAnalysis("iso");
    toast(
      `Reachable area: ${nf(result.area_km2, 2)} km² with ${nf(result.n_nodes)} nodes`,
      "ok",
      4200,
    );
  } catch (error) {
    toast(error.message, "err", 8000);
  } finally {
    hideLoading();
  }
}

/* ------------------------------------------------------------- centrality */
function bcColor(value) {
  const stops = [
    [0, [43, 58, 85]],
    [0.35, [61, 123, 209]],
    [0.65, [245, 196, 81]],
    [1, [255, 93, 93]],
  ];
  let lo = stops[0];
  let hi = stops[stops.length - 1];
  for (let i = 0; i < stops.length - 1; i += 1) {
    if (value >= stops[i][0] && value <= stops[i + 1][0]) {
      lo = stops[i];
      hi = stops[i + 1];
      break;
    }
  }
  const span = hi[0] - lo[0] || 1;
  const t = clamp((value - lo[0]) / span, 0, 1);
  const rgb = lo[1].map((c, i) => Math.round(c + (hi[1][i] - c) * t));
  return `rgb(${rgb.join(",")})`;
}

async function computeCentrality() {
  if (!state.network) return;
  showLoading("Computing centrality", "Sampling edge betweenness — this can take a moment…");
  try {
    const result = await api(`/api/networks/${state.network.id}/centrality`, {
      method: "POST",
      body: JSON.stringify({ k: state.bcK }),
    });
    clearAnalysis("centrality");
    state.layers.centrality = L.geoJSON(result.geojson, {
      renderer: edgeRenderer,
      interactive: false,
      style: (feature) => {
        const v = feature.properties.bc ?? 0;
        return {
          color: bcColor(v),
          weight: 0.9 + v * 4.2,
          opacity: v < 0.05 ? 0.35 : 0.95,
        };
      },
    }).addTo(map);
    state.layers.centrality.bringToFront();

    renderResultGrid($("#centrality-result"), [
      ["Sample", `${nf(result.k)} sources`],
      ["Edges", nf(result.n_edges)],
      ["Mean", nf(result.mean, 4)],
      ["Max", nf(result.max, 4)],
    ]);
    $("#centrality-result").hidden = false;
    $("#bc-legend").hidden = false;

    if (result.top_streets?.length) {
      const top = document.createElement("div");
      top.className = "bars-block";
      top.innerHTML = `<h3>Busiest segments <span class="tag">betweenness</span></h3><div class="bars">${result.top_streets
        .map(
          (s) =>
            `<div class="bar-row" title="${escapeHtml(s.name)}">
               <span style="grid-column:1/3;color:var(--text-dim)">${escapeHtml(s.name)}</span>
               <b>${nf(s.bc, 2)}</b></div>`,
        )
        .join("")}</div>`;
      const existing = $("#centrality-result").nextElementSibling;
      if (existing?.classList.contains("bars-block")) existing.remove();
      $("#centrality-result").after(top);
    }

    renderLegend([
      `<div class="legend-row"><i style="background:linear-gradient(90deg,#2b3a55,#3d7bd1,#f5c451,#ff5d5d)"></i>Edge betweenness</div>`,
    ]);
    focusAnalysis("centrality");
    toast(`Centrality ready · ${nf(result.n_edges)} edges scored`, "ok", 4000);
  } catch (error) {
    toast(error.message, "err", 9000);
  } finally {
    hideLoading();
  }
}

/* ------------------------------------------------------------------- loading */
function showLoading(title, step) {
  $("#loading").hidden = false;
  $("#loading-title").textContent = title;
  $("#loading-step").textContent = step;
  setBar($("#loading-bar"), 0.35);
  setTimeout(() => setBar($("#loading-bar"), 0.7), 600);
}
function hideLoading() {
  if (state.busy) return;
  $("#loading").hidden = true;
  setBar($("#loading-bar"), 0);
}

/* ------------------------------------------------------------------- export */
function updateExportLinks() {
  if (!state.network) return;
  $$("[data-export]").forEach((link) => {
    const fmt = link.dataset.export;
    link.href = `/api/networks/${state.network.id}/export/${fmt}`;
    link.setAttribute("download", "");
    link.removeAttribute("aria-disabled");
  });
}

/* --------------------------------------------------------------------- init */
function initTheme() {
  document.documentElement.dataset.theme = state.theme;
  $("#theme-btn").addEventListener("click", () => {
    state.theme = state.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = state.theme;
    localStorage.setItem("ss-theme", state.theme);
    setBasemap(state.theme === "dark" ? "dark" : "streets");
    if (state.network) {
      drawRose($("#rose"), state.network.charts.bearings.values, state.network.charts.bearings.step);
      state.layers.edges?.setStyle(edgeStyle);
    }
  });
}

function initTabs() {
  $$(".segmented [data-area]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.areaMode = btn.dataset.area;
      $$(".segmented [data-area]").forEach((b) => {
        b.classList.toggle("is-active", b === btn);
        b.setAttribute("aria-selected", String(b === btn));
      });
      $$("[data-panel]").forEach((panel) =>
        panel.classList.toggle("is-active", panel.dataset.panel === state.areaMode),
      );
      if (state.areaMode === "demo") loadDemos();
      if (state.areaMode === "search") searchInput.focus();
      setMode("idle");
      if (state.areaMode === "point") setMode("pick-point");
      if (state.areaMode === "box") setMode("draw-box");
    });
  });

  $$("[data-tool]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("[data-tool]").forEach((b) => {
        b.classList.toggle("is-active", b === btn);
        b.setAttribute("aria-selected", String(b === btn));
      });
      $$("[data-tool-panel]").forEach((panel) =>
        panel.classList.toggle("is-active", panel.dataset.toolPanel === btn.dataset.tool),
      );
      // One analysis at a time: switching tool drops the previous overlay.
      clearAnalysis(btn.dataset.tool);
    });
  });

  $$("[data-iso-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.isoMode = btn.dataset.isoMode;
      $$("[data-iso-mode]").forEach((b) => {
        b.classList.toggle("is-active", b === btn);
        b.setAttribute("aria-selected", String(b === btn));
      });
      syncIsoControl();
      if (state.isoOrigin) computeIsochrone();
    });
  });
}

function initNetworkTypes() {
  const types = state.health?.network_types || {};
  const grid = $("#type-grid");
  grid.innerHTML = Object.entries(types)
    .map(
      ([key, meta]) => `
      <button class="type-btn${key === state.networkType ? " is-active" : ""}"
              data-type="${key}" role="radio" aria-checked="${key === state.networkType}"
              title="${escapeHtml(meta.hint)}">
        <strong>${escapeHtml(meta.label)}</strong>
        <span>${escapeHtml(meta.hint)}</span>
      </button>`,
    )
    .join("");
  $$(".type-btn", grid).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.networkType = btn.dataset.type;
      $$(".type-btn", grid).forEach((b) => {
        b.classList.toggle("is-active", b === btn);
        b.setAttribute("aria-checked", String(b === btn));
      });
    });
  });
}

async function loadDemos() {
  const list = $("#demo-list");
  try {
    if (!state.demos.length) {
      const data = await api("/api/demos");
      state.demos = data.demos;
    }
  } catch (error) {
    list.innerHTML = `<li><button class="demo-btn" disabled><div><strong>Demos unavailable</strong><span>${escapeHtml(error.message)}</span></div></button></li>`;
    return;
  }
  list.innerHTML = state.demos
    .map(
      (demo) => `
      <li><button class="demo-btn${state.demo === demo.slug ? " is-active" : ""}"
                  data-demo="${demo.slug}" ${demo.available ? "" : "disabled"}>
        <span class="swatch-mini" style="background:${demo.network_type === "walk" ? "#4fe3c6" : "#7c8cff"}"></span>
        <div><strong>${escapeHtml(demo.label)}</strong><span>${escapeHtml(demo.blurb)}</span></div>
        ${demo.available ? "" : '<span class="off">build</span>'}
      </button></li>`,
    )
    .join("");
  $$(".demo-btn[data-demo]", list).forEach((btn) => {
    btn.addEventListener("click", () => selectDemo(btn.dataset.demo));
  });

  // Vienna is the studio's home town: preselect the default demo so the first
  // build is one click away.
  if (!state.demo) {
    const fallback = state.demos.find((d) => d.default && d.available) ||
      state.demos.find((d) => d.available);
    if (fallback) {
      // open on the Demos tab without triggering another loadDemos() pass
      state.areaMode = "demo";
      $$(".segmented [data-area]").forEach((btn) => {
        const active = btn.dataset.area === "demo";
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-selected", String(active));
      });
      $$("[data-panel]").forEach((panel) =>
        panel.classList.toggle("is-active", panel.dataset.panel === "demo"),
      );
      selectDemo(fallback.slug, { fly: false, dismiss: false });
    }
  }
  loadRecentAreas();
}

function selectDemo(slug, options = {}) {
  const demo = state.demos.find((d) => d.slug === slug);
  if (!demo || !demo.available) return;
  state.demo = slug;
  state.areaMode = "demo";
  state.networkType = demo.network_type || "walk";
  initNetworkTypes();
  $$(".demo-btn[data-demo]").forEach((btn) =>
    btn.classList.toggle("is-active", btn.dataset.demo === slug),
  );
  if (demo.center && options.fly !== false) {
    map.setView(demo.center, options.zoom || 15);
  }
  if (options.dismiss !== false) dismissEmptyState();
  markStep("step-area");
}

function timeAgo(seconds) {
  if (!seconds) return "just now";
  const diff = Math.max(0, Math.round(Date.now() / 1000 - seconds));
  if (diff < 90) return "just now";
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`;
  if (diff < 86_400) return `${Math.round(diff / 3600)} h ago`;
  if (diff < 2_592_000) return `${Math.round(diff / 86_400)} d ago`;
  return new Date(seconds * 1000).toLocaleDateString();
}

/* ------------------------------------------------------- analysed area cache */
async function loadRecentAreas() {
  const wrap = $("#recent-wrap");
  const list = $("#recent-list");
  if (!wrap || !list) return;
  try {
    const data = await api("/api/areas");
    const areas = (data.areas || []).filter((area) => area.has_graph).slice(0, 8);
    if (!areas.length) {
      wrap.hidden = true;
      return;
    }
    wrap.hidden = false;
    list.innerHTML = areas
      .map(
        (area) => `
        <li><button class="recent-btn" data-signature="${area.signature}"
                    title="Reopen ${escapeHtml(area.title || "area")} without downloading it again">
          <span class="swatch-mini" style="background:${area.network_type === "walk" ? "#4fe3c6" : "#7c8cff"}"></span>
          <div>
            <strong>${escapeHtml(area.title || "Untitled area")}</strong>
            <span>${escapeHtml(area.network_type || "")} · ${nf(area.nodes)} nodes · ${nf(
              area.length_km,
              1,
            )} km · ${timeAgo(area.built_at)}</span>
          </div>
          <span class="recent-open">Open</span>
        </button></li>`,
      )
      .join("");
    $$(".recent-btn", list).forEach((btn) =>
      btn.addEventListener("click", () => openCachedArea(btn.dataset.signature)),
    );
  } catch (error) {
    wrap.hidden = true;
  }
}

async function openCachedArea(signature) {
  showLoading("Opening cached area", "Reading the saved graph from the area cache…");
  try {
    const payload = await api(`/api/areas/${signature}`);
    applyNetwork(payload);
  } catch (error) {
    toast(error.message, "err", 9000);
  } finally {
    hideLoading();
  }
}

function initControls() {
  // --- area: point radius
  const radius = $("#radius-range");
  radius.addEventListener("input", () => {
    state.radius = Number(radius.value);
    radius.dataset.template = "{v} m";
    paintRange(radius, $("#radius-out"));
  });
  radius.dataset.template = "{v} m";
  paintRange(radius, $("#radius-out"));

  // --- network toggles
  $("#opt-simplify").addEventListener("change", (e) => (state.simplify = e.target.checked));
  $("#opt-retain-all").addEventListener("change", (e) => (state.retainAll = e.target.checked));
  $("#opt-filter").addEventListener("input", (e) => (state.customFilter = e.target.value));

  // --- build
  $("#build-btn").addEventListener("click", startBuild);

  // --- pick buttons
  // Always (re)arm the mode: the tab that hosts the button already arms it, so a
  // toggle would disarm the map right when the user asks to pick something.
  $("#pick-point-btn").addEventListener("click", () => setMode("pick-point"));
  $("#draw-box-btn").addEventListener("click", () => setMode("draw-box"));
  $("#pick-route-btn").addEventListener("click", () => setMode("pick-route"));
  $("#pick-iso-btn").addEventListener("click", () => setMode("pick-iso"));

  // --- search
  const debounced = debounce((value) => runSearch(value), 400);
  searchInput.addEventListener("input", (e) => debounced(e.target.value));
  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      const first = $(".result-btn[data-index]", searchResults);
      if (first) first.click();
    }
  });
  $("#chosen-clear").addEventListener("click", () => {
    state.place = null;
    $("#chosen-place").hidden = true;
    previewGroup.clearLayers();
    searchInput.value = "";
    searchInput.focus();
  });

  // --- iso slider
  const isoRange = $("#iso-range");
  isoRange.addEventListener("input", () => updateIsoControl());
  isoRange.addEventListener("change", () => {
    updateIsoControl();
    if (state.isoOrigin) computeIsochrone();
  });
  syncIsoControl();

  // --- centrality
  const bcRange = $("#bc-range");
  bcRange.dataset.template = "{v} sources";
  paintRange(bcRange, $("#bc-out"));
  bcRange.addEventListener("input", () => {
    state.bcK = Number(bcRange.value);
    paintRange(bcRange, $("#bc-out"));
  });
  bcRange.addEventListener("change", () => {
    state.bcK = Number(bcRange.value);
  });
  $("#run-centrality").addEventListener("click", computeCentrality);
  state.bcK = Number(bcRange.value);

  // --- map controls
  $$("#basemap button").forEach((btn) =>
    btn.addEventListener("click", () => setBasemap(btn.dataset.basemap)),
  );
  $("#toggle-bearing").addEventListener("click", () => {
    state.bearingColor = !state.bearingColor;
    $("#toggle-bearing").setAttribute("aria-pressed", String(state.bearingColor));
    if (state.network) {
      state.layers.edges?.setStyle(edgeStyle);
      renderLegend();
    }
  });
  $("#toggle-nodes").addEventListener("click", () => {
    state.showNodes = !state.showNodes;
    $("#toggle-nodes").setAttribute("aria-pressed", String(state.showNodes));
    if (state.showNodes) renderNodes();
    else clearGroup("nodes");
  });
  $("#toggle-fit").addEventListener("click", () => {
    if (state.network?.bounds) map.fitBounds(state.network.bounds, { padding: [50, 50] });
  });

  // --- the intro ring lives only until the first interaction
  ["pointerdown", "keydown", "wheel", "touchstart"].forEach((event) =>
    window.addEventListener(event, () => dismissEmptyState(), { passive: true }),
  );

  // --- mobile sheet
  $("#sheet-btn").addEventListener("click", () => $("#sidebar").classList.toggle("is-open"));

  // --- shortcuts dialog
  const dialog = $("#shortcuts");
  $("#shortcut-btn").addEventListener("click", () => dialog.showModal());
  $("#shortcuts-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog) dialog.close();
  });

  // --- keyboard
  document.addEventListener("keydown", (e) => {
    const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
    if (e.key === "Escape") {
      setMode("idle");
      setHint(null);
      $$(".sidebar.is-open").forEach((el) => el.classList.remove("is-open"));
      return;
    }
    if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
    const key = e.key.toLowerCase();
    if (key === "/") {
      e.preventDefault();
      searchInput.focus();
    } else if (key === "b") {
      startBuild();
    } else if (key === "p") {
      setMode("pick-point");
    } else if (key === "d") {
      setMode("draw-box");
    } else if (key === "r") {
      if (state.network) setMode("pick-route");
    } else if (key === "i") {
      if (state.network) setMode("pick-iso");
    } else if (key === "f") {
      if (state.network?.bounds) map.fitBounds(state.network.bounds, { padding: [50, 50] });
    } else if (e.key === "?") {
      dialog.showModal();
    }
  });
}

async function initHealth() {
  try {
    const health = await api("/api/health");
    state.health = health;
    state.networkType = state.health.network_types?.walk ? "walk" : state.networkType;
    const pill = $("#engine-pill");
    pill.classList.add("is-ok");
    $("#engine-text").textContent = `OSMnx ${health.osmnx_version}`;
    $("#osmnx-version").textContent = `v${health.osmnx_version}`;
    pill.title = `Overpass mirror: ${health.overpass_url}\nLimit: ${health.max_area_km2} km² per selection`;
    initNetworkTypes();
    loadDemos();
  } catch (error) {
    $("#engine-pill").classList.add("is-bad");
    $("#engine-text").textContent = "API offline";
    toast(`Could not reach the StreetScope API: ${error.message}`, "err", 9000);
  }
}

function init() {
  initTheme();
  setBasemap(state.basemap);
  initTabs();
  initControls();
  initHealth();
  updateIsoControl();
  updateExportLinks();

  // subtle: keep the map sized correctly when the sidebar animates on mobile
  window.addEventListener("resize", debounce(() => map.invalidateSize(), 150));
  setTimeout(() => map.invalidateSize(), 300);
}

init();
