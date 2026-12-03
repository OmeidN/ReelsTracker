import type { Platform } from "./api";

export const PLATFORMS: Platform[] = ["youtube", "tiktok", "instagram"];

export const PLATFORM_LABEL: Record<Platform, string> = {
  youtube: "YouTube",
  tiktok: "TikTok",
  instagram: "Instagram",
};

// Validated (dataviz validator, dark surface, all-pairs) — colour follows the platform everywhere.
export const PLATFORM_COLOR: Record<Platform, string> = {
  youtube: "var(--c-youtube)",
  tiktok: "var(--c-tiktok)",
  instagram: "var(--c-instagram)",
};

export const pct = (v: number | null | undefined, digits = 0) =>
  v == null ? "—" : `${(v * 100).toFixed(digits)}%`;

export const secs = (v: number | null | undefined) => (v == null ? "—" : `${v.toFixed(1)}s`);

export const num = (v: number | null | undefined) => {
  if (v == null) return "—";
  const a = Math.abs(v);
  if (a >= 1e6) return `${(v / 1e6).toFixed(a >= 1e7 ? 0 : 1)}M`;
  if (a >= 1e4) return `${(v / 1e3).toFixed(0)}K`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return Math.round(v).toLocaleString();
};

export const fullNum = (v: number | null | undefined) => (v == null ? "—" : Math.round(v).toLocaleString());

export const shortDate = (iso: string | null | undefined) =>
  iso ? new Date(iso.length === 10 ? iso + "T00:00:00" : iso + (iso.endsWith("Z") ? "" : "Z"))
    .toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "—";

export function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const t = new Date(iso.endsWith("Z") ? iso : iso + "Z").getTime();
  const m = Math.round((Date.now() - t) / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h}h ago`;
  return `${Math.round(h / 24)}d ago`;
}
