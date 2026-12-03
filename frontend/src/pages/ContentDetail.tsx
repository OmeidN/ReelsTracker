import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, type PostDetail } from "../api";
import { RetentionCurve, RetentionTrend, TREND_METRICS, ViewsOverTime, type TrendMetric } from "../components/Charts";
import { Markers } from "../components/Markers";
import { PLATFORM_COLOR, PLATFORM_LABEL, fullNum, num, pct, secs, shortDate } from "../format";

type Detail = { id: number; name: string; notes: string | null; posts: PostDetail[] };

export default function ContentDetail({ onChange }: { onChange: () => void }) {
  const { id } = useParams();
  const nav = useNavigate();
  const [d, setD] = useState<Detail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [curveMode, setCurveMode] = useState<"absolute" | "relative">("absolute");
  const [trend, setTrend] = useState<TrendMetric>("avg_pct_watched");
  const [viewsMode, setViewsMode] = useState<"daily" | "cumulative">("daily");
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [notes, setNotes] = useState("");

  const load = () => api.contentDetail(Number(id)).then((x) => { setD(x); setName(x.name); setNotes(x.notes ?? ""); }).catch((e) => setErr(String(e)));
  useEffect(() => { load(); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  if (err) return <div className="error">{err}</div>;
  if (!d) return <div className="empty">Loading…</div>;

  const yt = d.posts.find((p) => p.platform === "youtube");
  const tt = d.posts.find((p) => p.platform === "tiktok");
  const trendOptions = TREND_METRICS.filter((m) => !m.platforms || m.platforms.some((pl) => d.posts.some((p) => p.platform === pl)));

  const save = async () => {
    await api.updateContent(d.id, { name, notes });
    setEditing(false);
    load();
    onChange();
  };
  const remove = async () => {
    if (!confirm(`Delete "${d.name}"? Its posts and their data are kept and become unlinked.`)) return;
    await api.deleteContent(d.id);
    onChange();
    nav("/");
  };

  return (
    <div>
      <div className="small" style={{ marginBottom: 8 }}><Link to="/">← Overview</Link></div>
      <div className="header-row">
        {editing ? (
          <div className="grow" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <input value={name} onChange={(e) => setName(e.target.value)} />
            <textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Notes" />
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn primary" onClick={save}>Save</button>
              <button className="btn" onClick={() => setEditing(false)}>Cancel</button>
            </div>
          </div>
        ) : (
          <div>
            <h1>{d.name}</h1>
            {d.notes && <div className="muted">{d.notes}</div>}
          </div>
        )}
        <span className="spacer" />
        {!editing && <button className="btn" onClick={() => setEditing(true)}>Edit</button>}
        {!editing && <button className="btn" onClick={remove}>Delete</button>}
      </div>

      <div className="post-cards">
        {d.posts.map((p) => <PostCard key={p.id} post={p} onChange={() => { load(); onChange(); }} />)}
        {d.posts.length < 3 && (
          <div className="card muted small" style={{ display: "flex", alignItems: "center", justifyContent: "center" }}>
            <Link to="/link">Link another platform's post →</Link>
          </div>
        )}
      </div>

      <div className="row section">
        <div className="card chart-card grow" style={{ minWidth: 320 }}>
          <div className="header-row" style={{ marginBottom: 8 }}>
            <h2 style={{ margin: 0 }}>YouTube retention curve</h2>
            <span className="spacer" />
            {yt?.retention_curve && (
              <div className="seg">
                <button className={curveMode === "absolute" ? "on" : ""} onClick={() => setCurveMode("absolute")}>Absolute</button>
                <button className={curveMode === "relative" ? "on" : ""} onClick={() => setCurveMode("relative")}>Vs. similar</button>
              </div>
            )}
          </div>
          {yt ? (
            <>
              <RetentionCurve post={yt} mode={curveMode} />
              {yt.retention_curve && (
                <div className="muted small">
                  {curveMode === "absolute"
                    ? "Share of viewers watching at each point. Above 100% = people rewatching that part."
                    : "YouTube's ranking against videos of similar length (50% = typical)."}
                  {" "}Captured {shortDate(yt.retention_curve.captured_on)}.
                </div>
              )}
            </>
          ) : <div className="empty">Not posted on YouTube.</div>}
        </div>
        {tt && <TikTokRetentionNote />}
      </div>

      <div className="row section">
        <div className="card chart-card grow" style={{ minWidth: 320 }}>
          <div className="header-row" style={{ marginBottom: 8 }}>
            <h2 style={{ margin: 0 }}>Retention over time</h2>
            <span className="spacer" />
            <select value={trend} onChange={(e) => setTrend(e.target.value as TrendMetric)}>
              {trendOptions.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
            </select>
          </div>
          <RetentionTrend posts={d.posts} metric={trend} />
        </div>
        <div className="card chart-card grow" style={{ minWidth: 320 }}>
          <div className="header-row" style={{ marginBottom: 8 }}>
            <h2 style={{ margin: 0 }}>Views over time</h2>
            <span className="spacer" />
            <div className="seg">
              <button className={viewsMode === "daily" ? "on" : ""} onClick={() => setViewsMode("daily")}>Per day</button>
              <button className={viewsMode === "cumulative" ? "on" : ""} onClick={() => setViewsMode("cumulative")}>Lifetime</button>
            </div>
          </div>
          <ViewsOverTime posts={d.posts} mode={viewsMode} />
        </div>
      </div>
    </div>
  );
}

function TikTokRetentionNote() {
  return (
    <div className="card chart-card" style={{ flex: "0 1 280px" }}>
      <h2>TikTok retention curve</h2>
      <div className="muted small">
        TikTok's API has a per-second curve (<code>video_view_retention</code>). It will show here once TikTok is connected.
      </div>
    </div>
  );
}

function PostCard({ post, onChange }: { post: PostDetail; onChange: () => void }) {
  const [editDur, setEditDur] = useState(false);
  const [dur, setDur] = useState(post.duration_s?.toString() ?? "");
  const hook = post.platform === "tiktok"
    ? { label: "Completion", v: post.completion_rate, f: post.completion_rate_flags }
    : post.platform === "instagram"
      ? { label: "Skip rate (first 3s)", v: post.skip_rate, f: post.skip_rate_flags }
      : null;

  const saveDur = async () => {
    const n = parseFloat(dur);
    await api.patchPost(post.id, Number.isFinite(n) && n > 0 ? { duration_s: n } : { clear_duration: true });
    setEditDur(false);
    onChange();
  };
  const unlink = async () => {
    await api.patchPost(post.id, { unlink: true });
    onChange();
  };

  return (
    <div className="card post-card" style={{ borderTop: `3px solid ${PLATFORM_COLOR[post.platform]}` }}>
      <div style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
        <b>{PLATFORM_LABEL[post.platform]}</b>
        <span className="kv">{shortDate(post.published_at)}</span>
        <span style={{ flex: 1 }} />
        <button className="btn link small" onClick={unlink}>Unlink</button>
      </div>
      <div className="small muted" style={{ marginTop: 4, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
        title={post.title ?? post.caption ?? ""}>
        {post.title ?? post.caption ?? post.platform_video_id}
      </div>
      <div className="kv" style={{ marginTop: 4 }}>
        Length:{" "}
        {editDur ? (
          <>
            <input style={{ width: 70 }} value={dur} onChange={(e) => setDur(e.target.value)} placeholder="seconds" />{" "}
            <button className="btn link" onClick={saveDur}>save</button>{" "}
            <button className="btn link" onClick={() => setEditDur(false)}>cancel</button>
          </>
        ) : (
          <>
            {post.duration_s ? `${post.duration_s.toFixed(1)}s` : "unknown"}
            {post.duration_source && post.duration_source !== "api" && <span className="muted"> ({post.duration_source})</span>}
            {" "}<button className="btn link" onClick={() => setEditDur(true)}>edit</button>
          </>
        )}
      </div>
      <div className="metrics">
        <div><div className="kv">% watched</div><div className="v">{pct(post.avg_pct_watched)}<Markers flags={post.avg_pct_watched_flags} /></div></div>
        <div><div className="kv">Avg view duration</div><div className="v">{secs(post.avg_view_duration_s)}<Markers flags={post.avg_view_duration_s_flags} /></div></div>
        <div><div className="kv">Views</div><div className="v" title={fullNum(post.views)}>{num(post.views)}<Markers flags={post.views_flags} showBaseline /></div></div>
        {hook && <div><div className="kv">{hook.label}</div><div className="v">{pct(hook.v, 1)}<Markers flags={hook.f} /></div></div>}
      </div>
      {post.platform === "instagram" && !post.duration_s && (
        <div className="small" style={{ color: "var(--warn)", marginTop: 8 }}>
          Instagram doesn't return video length. Link this to the YouTube/TikTok post or enter it to get % watched.
        </div>
      )}
    </div>
  );
}
