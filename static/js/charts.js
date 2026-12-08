/* Small, dependency-free chart helpers for StreetScope. */

const prefersReducedMotion = () =>
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Read a CSS custom property from the document root. */
export function cssVar(name, fallback = "") {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name);
  return value ? value.trim() : fallback;
}

/**
 * Draw a polar histogram of street orientations (the classic OSMnx "rose").
 * Bearings cover 0-180 degrees and are mirrored to the opposite quadrant so the
 * chart reads like a compass rose.
 */
export function drawRose(canvas, values, stepDeg, { label = "orientation" } = {}) {
  const ctx = canvas.getContext("2d");
  const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
  const cssSize = canvas.clientWidth || 232;
  const size = Math.max(180, Math.round(cssSize));
  canvas.width = size * dpr;
  canvas.height = size * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, size, size);

  const accent = cssVar("--accent", "#4fe3c6");
  const accent2 = cssVar("--accent-2", "#7c8cff");
  const gridColor = cssVar("--line-strong", "rgba(255,255,255,.14)");
  const textColor = cssVar("--muted", "#7b879e");

  const cx = size / 2;
  const cy = size / 2;
  const maxR = size / 2 - 22;
  const peak = Math.max(...values, 1e-6);

  // polar grid
  ctx.strokeStyle = gridColor;
  ctx.lineWidth = 1;
  ctx.fillStyle = textColor;
  ctx.font = `500 ${Math.max(9, size * 0.042)}px ${cssVar("--font", "sans-serif")}`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const ring of [0.33, 0.66, 1]) {
    ctx.beginPath();
    ctx.arc(cx, cy, maxR * ring, 0, Math.PI * 2);
    ctx.globalAlpha = ring === 1 ? 0.5 : 0.28;
    ctx.stroke();
  }
  ctx.globalAlpha = 1;

  const n = values.length;
  const binRad = (Math.PI * 2) / n;
  const innerR = size * 0.09;

  const paint = (offset) => {
    for (let i = 0; i < n; i += 1) {
      const value = values[i];
      if (!value) continue;
      const r = innerR + (maxR - innerR) * (value / peak);
      const a0 = i * binRad - Math.PI / 2 + offset;
      const a1 = a0 + binRad * 0.92;
      const hue = 168 + (i / n) * 250; // teal → indigo → magenta
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a0) * innerR, cy + Math.sin(a0) * innerR);
      ctx.arc(cx, cy, r, a0, a1);
      ctx.arc(cx, cy, innerR, a1, a0, true);
      ctx.closePath();
      const grad = ctx.createRadialGradient(cx, cy, innerR, cx, cy, maxR);
      grad.addColorStop(0, `hsla(${hue}, 78%, 58%, 0.42)`);
      grad.addColorStop(1, `hsla(${hue}, 82%, 62%, 0.96)`);
      ctx.fillStyle = grad;
      ctx.fill();
    }
  };
  paint(0);
  paint(Math.PI);

  // centre hole + cardinal labels
  ctx.beginPath();
  ctx.arc(cx, cy, innerR, 0, Math.PI * 2);
  ctx.fillStyle = cssVar("--panel-solid", "#12161f");
  ctx.fill();

  ctx.fillStyle = textColor;
  ctx.font = `600 ${Math.max(9, size * 0.045)}px ${cssVar("--font", "sans-serif")}`;
  const marks = [
    ["N", 0, -1],
    ["E", 1, 0],
    ["S", 0, 1],
    ["W", -1, 0],
  ];
  for (const [text, dx, dy] of marks) {
    ctx.fillText(text, cx + dx * (maxR + 9), cy + dy * (maxR + 9));
  }

  // peak indicator dot
  const peakIndex = values.indexOf(peak);
  if (peakIndex >= 0 && peak > 0.001) {
    const angle = peakIndex * binRad - Math.PI / 2 + binRad / 2;
    ctx.beginPath();
    ctx.arc(
      cx + Math.cos(angle) * (maxR + 4),
      cy + Math.sin(angle) * (maxR + 4),
      2.6,
      0,
      Math.PI * 2,
    );
    ctx.fillStyle = accent2;
    ctx.fill();
  }

  canvas.setAttribute(
    "aria-label",
    `Polar histogram of ${label}: strongest direction ${Math.round(
      peakIndex * stepDeg + stepDeg / 2,
    )} degrees`,
  );
  void accent;
}

/** Horizontal bar list, used for degree mix, segment lengths and way types. */
export function renderBars(container, labels, values, { format = (v) => v, unit = "" } = {}) {
  const total = values.reduce((a, b) => a + b, 0) || 1;
  const peak = Math.max(...values, 1);
  container.innerHTML = labels
    .map((label, i) => {
      const value = values[i] ?? 0;
      const pct = (value / peak) * 100;
      const share = ((value / total) * 100).toFixed(0);
      return `<div class="bar-row" title="${label}: ${format(value)}${unit} (${share}%)">
        <span>${label}</span>
        <div class="track"><div class="fill" style="width:${Math.max(pct, value ? 2 : 0)}%"></div></div>
        <b>${format(value)}</b>
      </div>`;
    })
    .join("");
}

/** Animate the width of the progress bars driven by the build job. */
export function setBar(el, fraction) {
  if (!el) return;
  el.style.width = `${Math.max(0, Math.min(1, fraction)) * 100}%`;
}

/** Set the gradient fill of a range input to match its value. */
export function paintRange(input, output) {
  const min = Number(input.min || 0);
  const max = Number(input.max || 100);
  const value = Number(input.value);
  const pct = ((value - min) / (max - min)) * 100;
  input.style.setProperty("--fill", `${pct}%`);
  if (output) {
    const template = output.dataset.template || input.dataset.template;
    output.textContent = template ? template.replace("{v}", String(value)) : String(value);
  }
}

export { prefersReducedMotion };
