import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type ContentRow, type Overview as OverviewT } from "../api";
import { ContentTable } from "../components/ContentTable";
import { PLATFORMS, PLATFORM_COLOR, PLATFORM_LABEL, fullNum, num, pct, secs } from "../format";

const RANGES = [
  ["7d", "7 days"],
  ["28d", "28 days"],
  ["90d", "90 days"],
  ["all", "All time"],
] as const;

function loadRange(): string {
  try {
    return localStorage.getItem("rt.range") || "28d";
  } catch {
    return "28d";
  }
}

export default function Overview({ refreshKey }: { refreshKey: number }) {
  const [range, setRange] = useState(loadRange);
  const [ov, setOv] = useState<OverviewT | null>(null);
  const [rows, setRows] = useState<ContentRow[] | null>(null);
  const [unlinked, setUnlinked] = useState(0);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    try { localStorage.setItem("rt.range", range); } catch { /* ignore */ }
    api.overview(range).then(setOv).catch((e) => setErr(String(e)));
  }, [range, refreshKey]);
  useEffect(() => {
    api.content().then((c) => { setRows([...c.items, ...c.unlinked_rows]); setUnlinked(c.unlinked_posts); }).catch((e) => setErr(String(e)));
  }, [refreshKey]);

  if (err) return <div className="error">Could not reach the backend: {err}. Is <code>make dev</code> running?</div>;

  const pf = ov?.platforms;
  return (
    <div>
      <div className="header-row">
        <div>
          <h1>Overview</h1>
          <div className="muted small">
            Retention averages use each video's latest snapshot in the range. Views are views gained in the range.
          </div>
        </div>
        <span className="spacer" />
        <div className="seg" role="tablist" aria-label="Date range">
          {RANGES.map(([k, label]) => (
            <button key={k} className={range === k ? "on" : ""} onClick={() => setRange(k)}>{label}</button>
          ))}
        </div>
      </div>

      <div className="kpis">
        <div className="card kpi">
          <h3>Average % watched</h3>
          {PLATFORMS.map((p) => (
            <div className="plat-line" key={p}>
              <span><span className="swatch" style={{ background: PLATFORM_COLOR[p] }} />{PLATFORM_LABEL[p]}</span>
              <span className="val">{pct(pf?.[p].avg_pct_watched)}</span>
            </div>
          ))}
        </div>
        <div className="card kpi">
          <h3>Average view duration</h3>
          {PLATFORMS.map((p) => (
            <div className="plat-line" key={p}>
              <span><span className="swatch" style={{ background: PLATFORM_COLOR[p] }} />{PLATFORM_LABEL[p]}</span>
              <span className="val">{secs(pf?.[p].avg_view_duration_s)}</span>
            </div>
          ))}
        </div>
        <div className="card kpi">
          <h3>Total views {range === "all" ? "(lifetime)" : "gained"}</h3>
          <div className="hero" title={fullNum(ov?.total_views)}>{num(ov?.total_views)}</div>
          <div className="muted small" style={{ marginTop: 6 }}>
            {PLATFORMS.map((p) => (
              <span key={p} style={{ marginRight: 12 }}>
                <span className="swatch" style={{ background: PLATFORM_COLOR[p] }} />
                {num(pf?.[p].views)}
                {pf?.[p].includes_import && <span className="mk imp" title="Includes manually imported numbers">IMP</span>}
              </span>
            ))}
          </div>
          {pf && PLATFORMS.some((p) => pf[p].baseline_excluded) && (
            <div className="muted small" style={{ marginTop: 6 }}>
              Some videos only have a baseline snapshot in this range, so their views aren't counted yet.
            </div>
          )}
        </div>
      </div>

      <div className="section">
        <div className="header-row" style={{ marginBottom: 8 }}>
          <h2 style={{ margin: 0 }}>Content</h2>
          <span className="spacer" />
          {unlinked > 0 && (
            <Link to="/link" className="small">{unlinked} post{unlinked === 1 ? "" : "s"} not linked to a content item →</Link>
          )}
        </div>
        {rows == null ? <div className="empty">Loading…</div> : rows.length === 0 ? (
          <div className="empty card">
            No content items yet. <Link to="/import">Import a CSV</Link> or <Link to="/link">link synced posts</Link>.
          </div>
        ) : <ContentTable rows={rows} />}
      </div>
    </div>
  );
}
