import { useState } from "react";
import { api, type ImportResult } from "../api";
import { PLATFORMS, PLATFORM_LABEL } from "../format";

export default function ImportPage({ onChange }: { onChange: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [platform, setPlatform] = useState("");
  const [res, setRes] = useState<ImportResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const go = async () => {
    if (!file) return;
    setBusy(true); setErr(null); setRes(null);
    try {
      setRes(await api.importFile(file, platform));
      onChange();
    } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };

  return (
    <div style={{ maxWidth: 820 }}>
      <h1>Import CSV / XLSX</h1>
      <div className="muted small" style={{ marginBottom: 16 }}>
        For backfills, TikTok Studio exports, or a platform whose API isn't connected yet. One row per video per day.
        Imported numbers are marked <span className="mk imp">IMP</span> and never overwrite API data.
      </div>
      <div className="card" style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
        <input type="file" accept=".csv,.tsv,.xlsx,.xls" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <select value={platform} onChange={(e) => setPlatform(e.target.value)}>
          <option value="">Platform: from file's column</option>
          {PLATFORMS.map((p) => <option key={p} value={p}>{PLATFORM_LABEL[p]}</option>)}
        </select>
        <button className="btn primary" disabled={!file || busy} onClick={go}>{busy ? "Importing…" : "Import"}</button>
      </div>
      {err && <div className="error section">{err}</div>}
      {res && (
        <div className="card section">
          <div>
            {res.rows} rows · {res.created} snapshots added · {res.updated} updated · {res.skipped} skipped (API data kept) · {res.created_posts} new posts
          </div>
          {res.unmapped_columns.length > 0 && (
            <div className="muted small" style={{ marginTop: 6 }}>Ignored columns: {res.unmapped_columns.join(", ")}</div>
          )}
          {res.errors.length > 0 && (
            <ul className="error small">{res.errors.slice(0, 50).map((e) => <li key={e}>{e}</li>)}</ul>
          )}
          {res.created_posts > 0 && <div className="small" style={{ marginTop: 6 }}>New posts are unlinked: <a href="/link">link them</a>.</div>}
        </div>
      )}
      <div className="card section small">
        <h2>Columns</h2>
        <p className="muted">Headers are matched case-insensitively; common platform export names work too.</p>
        <table className="content" style={{ width: "auto" }}>
          <tbody>
            {[
              ["platform", "youtube / tiktok / instagram (or pick above)"],
              ["video_id", "also: item_id, media_id, Video ID"],
              ["date", "snapshot day (defaults to today)"],
              ["title, caption, published_at", "optional; used for link suggestions"],
              ["duration", "seconds or mm:ss (header with “ms” = milliseconds)"],
              ["views", "lifetime total. Use views_daily for per-day numbers"],
              ["avg_view_duration", "seconds; also average_time_watched"],
              ["avg_pct_watched", "0–1 ratio. Header with “%”/“percent”, or values like 45%, are read as percent"],
              ["completion_rate / skip_rate", "same rule as above (full_video_watched_rate, reels_skip_rate also accepted)"],
              ["content_item", "optional; links the row's post to a content item with this name"],
            ].map(([k, v]) => (
              <tr key={k}><td style={{ textAlign: "left" }}><code>{k}</code></td><td style={{ textAlign: "left" }} className="muted">{v}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
