export type Platform = "youtube" | "tiktok" | "instagram";

export interface Flags {
  source: string;
  import_file: string | null;
  is_baseline: boolean;
  captured_on: string;
}

export interface PostLatest {
  id: number;
  platform: Platform;
  platform_video_id: string;
  content_item_id: number | null;
  title: string | null;
  caption: string | null;
  published_at: string | null;
  duration_s: number | null;
  duration_source: string | null;
  views: number | null;
  views_flags: Flags | null;
  avg_pct_watched: number | null;
  avg_pct_watched_flags: Flags | null;
  avg_view_duration_s: number | null;
  avg_view_duration_s_flags: Flags | null;
  completion_rate: number | null;
  completion_rate_flags: Flags | null;
  skip_rate: number | null;
  skip_rate_flags: Flags | null;
  captured_on: string | null;
  snapshot_count: number;
}

export interface SnapshotRow {
  captured_on: string;
  views_lifetime: number | null;
  views_delta: number | null;
  gap_days: number | null;
  is_baseline: boolean;
  avg_view_duration_s: number | null;
  avg_pct_watched: number | null;
  completion_rate: number | null;
  skip_rate: number | null;
  source: string;
  import_file: string | null;
}

export interface PostDetail extends PostLatest {
  snapshots: SnapshotRow[];
  daily_views: { day: string; views: number; estimated: boolean; source: string }[];
  retention_curve: {
    captured_on: string;
    points: { elapsed_ratio: number; audience_watch_ratio: number | null; relative_performance: number | null }[];
  } | null;
}

export interface ContentRow {
  /** null for a post that isn't linked to a content item yet (then post_id is set). */
  id: number | null;
  post_id?: number;
  name: string;
  notes: string | null;
  published_at: string | null;
  platforms: Partial<Record<Platform, PostLatest>>;
}

export interface PlatformStatus {
  last_synced: string | null;
  last_run_status: string | null;
  last_run_detail: string | null;
  last_import: string | null;
}

export interface Overview {
  range: string;
  start: string | null;
  end: string;
  total_views: number;
  platforms: Record<Platform, {
    videos: number;
    avg_pct_watched: number | null;
    avg_view_duration_s: number | null;
    views: number;
    includes_import: boolean;
    baseline_excluded: boolean;
  }>;
  status: Record<Platform, PlatformStatus>;
}

export interface Suggestion {
  post: PostLatest;
  target_kind: "post" | "content_item";
  target: any;
  score: number;
  hours_apart: number | null;
  title_similarity: number;
}

export interface ImportResult {
  rows: number;
  created_posts: number;
  created: number;
  updated: number;
  skipped: number;
  errors: string[];
  unmapped_columns: string[];
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = r.statusText;
    try {
      msg = (await r.json()).detail ?? msg;
    } catch { /* not json */ }
    throw new Error(msg);
  }
  return r.json();
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  status: () => req<{ platforms: Record<Platform, PlatformStatus>; seed_data: boolean }>("/api/status"),
  overview: (range: string) => req<Overview>(`/api/overview?range=${range}`),
  content: () => req<{ items: ContentRow[]; unlinked_rows: ContentRow[]; unlinked_posts: number }>("/api/content"),
  contentDetail: (id: number) =>
    req<{ id: number; name: string; notes: string | null; posts: PostDetail[] }>(`/api/content/${id}`),
  createContent: (name: string, post_ids: number[] = [], notes?: string) =>
    req<{ id: number }>("/api/content", json("POST", { name, post_ids, notes })),
  updateContent: (id: number, body: { name?: string; notes?: string }) =>
    req(`/api/content/${id}`, json("PATCH", body)),
  deleteContent: (id: number) => req(`/api/content/${id}`, { method: "DELETE" }),
  posts: (unlinked = false) => req<PostLatest[]>(`/api/posts?unlinked=${unlinked}`),
  patchPost: (id: number, body: { content_item_id?: number; unlink?: boolean; duration_s?: number; clear_duration?: boolean }) =>
    req<PostLatest>(`/api/posts/${id}`, json("PATCH", body)),
  suggestions: () => req<Suggestion[]>("/api/link-suggestions"),
  importFile: (file: File, platform: string) => {
    const fd = new FormData();
    fd.append("file", file);
    if (platform) fd.append("platform", platform);
    return req<ImportResult>("/api/import", { method: "POST", body: fd });
  },
};
