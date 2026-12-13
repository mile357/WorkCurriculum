/**
 * WorkCurriculum — Modern Field Atlas Theme Engine & WCAG Contrast Contract
 * Single cohesive visual system:
 *   - Light Mode: Field Atlas / Cartographic Roadmap
 *   - Dark Mode:  Night Observatory / Star Chart
 *   - Curated personal accent hues + invariant semantic status colors
 */

export const ASSET_VERSION = "46";
export const THEME_CACHE_KEY = "lifecurriculum_active_theme_cache_v1";
export const CANONICAL_THEME_ID = "atlas";
export const DEFAULT_ACCENT_HEX = "#177573";

export const ATLAS_ACCENTS = [
  { name: "Compass Teal", hex: "#177573" },
  { name: "Atlas Cobalt", hex: "#2D6CDF" },
  { name: "Ocean Cerulean", hex: "#0E7C9E" },
  { name: "Celestial Indigo", hex: "#635BFF" },
  { name: "Sextant Plum", hex: "#8B4FA8" },
  { name: "Canyon Rose", hex: "#B84A6E" },
  { name: "Terracotta", hex: "#B34B24" },
];

export const FALLBACK_THEMES = [
  {
    id: CANONICAL_THEME_ID,
    name: "Modern Field Atlas",
    description: "Warm cartographic field atlas in light mode and luminous night observatory star chart in dark mode.",
    order: 1,
    modes: ["dark", "light"],
    defaultMode: "dark",
    defaultAccent: DEFAULT_ACCENT_HEX,
    accents: ATLAS_ACCENTS,
    metaThemeColor: { dark: "#0B111A", light: "#F4F0E6" },
    preview: {
      dark: { canvas: "#0B111A", tile: "#131C2A", accent: DEFAULT_ACCENT_HEX },
      light: { canvas: "#F4F0E6", tile: "#FAF7F0", accent: DEFAULT_ACCENT_HEX },
    },
    stylesheetUrl: "/themes/atlas/theme.css",
  },
];

export const ThemeRegistry = new Map();

export function sanitizeColor(val, fallback = DEFAULT_ACCENT_HEX) {
  const str = String(val || "").trim();
  return /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(str) ? str : fallback;
}

export function parseHexColor(hexColor, fallback = DEFAULT_ACCENT_HEX) {
  const clean = sanitizeColor(hexColor, fallback).slice(1);
  const full =
    clean.length === 3
      ? clean
          .split("")
          .map((c) => c + c)
          .join("")
      : clean;
  const r = parseInt(full.slice(0, 2), 16);
  const g = parseInt(full.slice(2, 4), 16);
  const b = parseInt(full.slice(4, 6), 16);
  return { r, g, b, hex: `#${full.toUpperCase()}` };
}

export function parseCssColorToHex(rawColor, fallback = "#0B111A") {
  const str = String(rawColor || "").trim();
  if (/^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(str)) {
    return parseHexColor(str, fallback).hex;
  }
  const match = str.match(/^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)/i);
  if (match) {
    const toHex = (n) =>
      Math.max(0, Math.min(255, Math.round(Number(n))))
        .toString(16)
        .padStart(2, "0");
    return `#${toHex(match[1])}${toHex(match[2])}${toHex(match[3])}`.toUpperCase();
  }
  return parseHexColor(fallback, "#0B111A").hex;
}

function relativeLuminance(hexColor) {
  const { r, g, b } = parseHexColor(hexColor, DEFAULT_ACCENT_HEX);
  const toLin = (c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * toLin(r) + 0.7152 * toLin(g) + 0.0722 * toLin(b);
}

export function contrastRatio(hexA, hexB) {
  const lumA = relativeLuminance(hexA);
  const lumB = relativeLuminance(hexB);
  const lighter = Math.max(lumA, lumB);
  const darker = Math.min(lumA, lumB);
  return (lighter + 0.05) / (darker + 0.05);
}

function mixHexColors(hexA, hexB, amount) {
  const a = parseHexColor(hexA, "#0B111A");
  const b = parseHexColor(hexB, "#FFFFFF");
  const t = Math.max(0, Math.min(1, Number(amount) || 0));
  const ch = (x, y) => Math.round(x + (y - x) * t).toString(16).padStart(2, "0");
  return `#${ch(a.r, b.r)}${ch(a.g, b.g)}${ch(a.b, b.b)}`.toUpperCase();
}

export function getContrastColor(hexColor) {
  const { hex } = parseHexColor(hexColor, DEFAULT_ACCENT_HEX);
  const whiteContrast = contrastRatio(hex, "#FFFFFF");
  const darkContrast = contrastRatio(hex, "#11161C");
  return whiteContrast >= 4.5 || whiteContrast >= darkContrast ? "#FFFFFF" : "#11161C";
}

export function ensureReadableOnSurface(fgHex, bgHex, minRatio = 4.5) {
  const fg = parseHexColor(fgHex, DEFAULT_ACCENT_HEX).hex;
  const bg = parseHexColor(bgHex, "#0B111A").hex;
  if (contrastRatio(fg, bg) >= minRatio) return fg;
  const target = contrastRatio("#FFFFFF", bg) >= contrastRatio("#11161C", bg) ? "#FFFFFF" : "#11161C";
  let low = 0;
  let high = 1;
  let best = target;
  for (let i = 0; i < 12; i++) {
    const mid = (low + high) / 2;
    const candidate = mixHexColors(fg, target, mid);
    if (contrastRatio(candidate, bg) >= minRatio) {
      best = candidate;
      high = mid;
    } else {
      low = mid;
    }
  }
  return best;
}

export async function discoverAndLoadThemes() {
  let themes = null;
  try {
    const res = await fetch("/api/themes", { cache: "no-store" });
    if (res.ok) {
      const data = await res.json();
      if (data && Array.isArray(data.themes) && data.themes.length > 0) {
        themes = data.themes;
      }
    }
  } catch (e) {
    // Offline fallback
  }
  if (!themes) themes = FALLBACK_THEMES;
  ThemeRegistry.clear();
  for (const def of themes) {
    if (def && def.id) ThemeRegistry.set(def.id, def);
  }
  if (!ThemeRegistry.has(CANONICAL_THEME_ID)) {
    ThemeRegistry.set(CANONICAL_THEME_ID, FALLBACK_THEMES[0]);
  }
  return Array.from(ThemeRegistry.values());
}

export function getActiveThemeDef(_settings) {
  return ThemeRegistry.get(CANONICAL_THEME_ID) || FALLBACK_THEMES[0];
}

export function getEffectiveThemeMode(settings, themeDef = getActiveThemeDef(settings)) {
  const allowed = Array.isArray(themeDef.modes) && themeDef.modes.length > 0 ? themeDef.modes : ["dark", "light"];
  const current = settings && settings.theme;
  if (allowed.includes(current)) return current;
  return themeDef.defaultMode && allowed.includes(themeDef.defaultMode) ? themeDef.defaultMode : allowed[0];
}

export function getThemeAccents(themeDef = getActiveThemeDef()) {
  return Array.isArray(themeDef.accents) && themeDef.accents.length > 0 ? themeDef.accents : ATLAS_ACCENTS;
}

export function getEffectiveThemeAccent(settings, themeDef = getActiveThemeDef(settings)) {
  const raw = settings && settings.accentColor;
  return sanitizeColor(raw, sanitizeColor(themeDef.defaultAccent, DEFAULT_ACCENT_HEX));
}

function getEffectiveSurfaceHex(themeDef, mode) {
  const previewSurface =
    (themeDef.preview && themeDef.preview[mode] && (themeDef.preview[mode].tile || themeDef.preview[mode].canvas)) ||
    null;
  const fallbackSurface = mode === "light" ? "#FAF7F0" : "#131C2A";
  const activeLink = document.getElementById("activeThemeStylesheet");
  const expectedPrefix = themeDef.stylesheetUrl || "";
  const linkMatches =
    !expectedPrefix ||
    (activeLink && String(activeLink.getAttribute("href") || "").startsWith(expectedPrefix));
  if (linkMatches && typeof getComputedStyle === "function") {
    const cs = getComputedStyle(document.documentElement);
    const tileVar = cs.getPropertyValue("--bg-tile").trim() || cs.getPropertyValue("--bg-canvas").trim();
    if (tileVar && !tileVar.startsWith("color-mix")) {
      return parseCssColorToHex(tileVar, previewSurface || fallbackSurface);
    }
  }
  return sanitizeColor(previewSurface, fallbackSurface);
}

export function updateAccentContrastTokens(settings) {
  const themeDef = getActiveThemeDef(settings);
  const mode = getEffectiveThemeMode(settings, themeDef);
  const accentHex = getEffectiveThemeAccent(settings, themeDef);
  const surfaceHex = getEffectiveSurfaceHex(themeDef, mode);
  document.documentElement.style.setProperty("--accent-text", ensureReadableOnSurface(accentHex, surfaceHex));
  document.documentElement.style.setProperty("--slot-accent", accentHex);
  document.documentElement.style.setProperty("--slot-accent-fg", getContrastColor(accentHex));
  document.documentElement.style.setProperty("--slot-accent-text", ensureReadableOnSurface(accentHex, surfaceHex));
}

let latestAppliedSettings = null;

export function applyThemeAndAccent(settings) {
  latestAppliedSettings = settings;
  const themeDef = getActiveThemeDef(settings);
  const mode = getEffectiveThemeMode(settings, themeDef);
  const accentHex = getEffectiveThemeAccent(settings, themeDef);
  // Apply data-theme attributes first so getEffectiveSurfaceHex reads the target mode's --bg-tile
  document.documentElement.setAttribute("data-theme-id", themeDef.id);
  document.documentElement.setAttribute("data-theme", mode);
  const surfaceHex = getEffectiveSurfaceHex(themeDef, mode);

  document.documentElement.style.setProperty("--accent", accentHex);
  document.documentElement.style.setProperty("--accent-fg", getContrastColor(accentHex));
  document.documentElement.style.setProperty("--accent-text", ensureReadableOnSurface(accentHex, surfaceHex));
  document.documentElement.style.setProperty("--slot-accent", accentHex);
  document.documentElement.style.setProperty("--slot-accent-fg", getContrastColor(accentHex));
  document.documentElement.style.setProperty("--slot-accent-text", ensureReadableOnSurface(accentHex, surfaceHex));

  const targetHref = themeDef.stylesheetUrl ? `${themeDef.stylesheetUrl}?v=${ASSET_VERSION}` : "";
  let link = document.getElementById("activeThemeStylesheet");
  if (
    targetHref &&
    /^\/themes\/[a-zA-Z0-9._\/-]+\.css\?v=/.test(targetHref) &&
    !targetHref.includes("..")
  ) {
    if (!link) {
      link = document.createElement("link");
      link.id = "activeThemeStylesheet";
      link.rel = "stylesheet";
      document.head.appendChild(link);
    }
    if (link.getAttribute("href") !== targetHref) {
      link.onload = () => updateAccentContrastTokens(latestAppliedSettings);
      link.setAttribute("href", targetHref);
    }
  } else if (link) {
    link.remove();
  }

  const fallbackMetaColor = mode === "light" ? "#F4F0E6" : "#0B111A";
  const metaColor = sanitizeColor(
    themeDef.metaThemeColor && themeDef.metaThemeColor[mode],
    fallbackMetaColor
  );
  const metaTheme = document.querySelector('meta[name="theme-color"]');
  if (metaTheme) metaTheme.setAttribute("content", metaColor);

  try {
    localStorage.setItem(
      THEME_CACHE_KEY,
      JSON.stringify({
        themeId: themeDef.id,
        mode,
        accent: accentHex,
        stylesheetUrl: themeDef.stylesheetUrl || "",
        metaColor,
      })
    );
  } catch (e) {}
}
