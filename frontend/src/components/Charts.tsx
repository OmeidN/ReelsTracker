import {
  CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import type { Platform, PostDetail } from "../api";
import { PLATFORM_COLOR, PLATFORM_LABEL, fullNum, num, pct, secs, shortDate } from "../format";

const AXIS = { stroke: "var(--text-3)", fontSize: 11, tickLine: false } as const;
const GRID = <CartesianGrid stroke="var(--grid)" vertical={false} />;

function Legend({ platforms, extra }: { platforms: Platform[]; extra?: React.ReactNode }) {
  return (
    <div className="chart-legend">
      {platforms.map((p) => (
        <span key={p}><span className="swatch" style={{ background: PLATFORM_COLOR[p] }} />{PLATFORM_LABEL[p]}</span>
      ))}
      {extra}
    </div>
  );
}

/* ---------------- YouTube retention curve ---------------- */

export function RetentionCurve({ post, mode }: { post: PostDetail; mode: "absolute" | "relative" }) {
  const curve = post.retention_curve;
  if (!curve) {
    return (
      <div className="empty">
        No retention curve for this video yet.
        {post.platform === "youtube" && " If YouTube returns none for Shorts, this stays empty; nothing is estimated."}
      </div>
    );
  }
  const dur = post.duration_s;
  const key = mode === "absolute" ? "audience_watch_ratio" : "relative_performance";
  const data = curve.points.map((p) => ({ x: p.elapsed_ratio, y: p[key] }));
  if (mode === "relative" && data.every((d) => d.y == null)) {
    return <div className="empty">YouTube didn't return relative retention for this video.</div>;
  }
  return (
    <ResponsiveContainer width="100%" height={260}>
      <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
        {GRID}
        <XAxis dataKey="x" type="number" domain={[0, 1]} tickFormatter={(v) => (dur ? `${Math.round(v * dur)}s` : pct(v))} {...AXIS} />
        <YAxis tickFormatter={(v) => pct(v)} width={44} {...AXIS} domain={mode === "relative" ? [0, 1] : [0, "auto"]} />
        {mode === "absolute" && <ReferenceLine y={1} stroke="var(--text-3)" strokeDasharray="3 3" />}
        {mode === "relative" && <ReferenceLine y={0.5} stroke="var(--text-3)" strokeDasharray="3 3" />}
        <Tooltip
          cursor={{ stroke: "var(--text-3)" }}
          content={({ active, payload }) => {
            if (!active || !payload?.length) return null;
            const d = payload[0].payload as { x: number; y: number | null };
            return (
              <div className="chart-tip">
                <div className="t">{pct(d.x)} into the video{dur ? ` (${(d.x * dur).toFixed(1)}s)` : ""}</div>
                <div>
                  {mode === "absolute" ? "Audience watching: " : "Vs. similar videos: "}
                  <b>{pct(d.y, 0)}</b>
                </div>
              </div>
            );
          }}
        />
        <Line dataKey="y" stroke={PLATFORM_COLOR.youtube} strokeWidth={2} dot={false} isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}

/* ---------------- retention trend over time ---------------- */

export type TrendMetric = "avg_pct_watched" | "avg_view_duration_s" | "completion_rate" | "skip_rate";

export const TREND_METRICS: { key: TrendMetric; label: string; fmt: (v: number | null) => string; platforms?: Platform[] }[] = [
  { key: "avg_pct_watched", label: "Avg % watched", fmt: (v) => pct(v) },
  { key: "avg_view_duration_s", label: "Avg view duration", fmt: (v) => secs(v) },
  { key: "completion_rate", label: "Completion (TikTok)", fmt: (v) => pct(v, 1), platforms: ["tiktok"] },
  { key: "skip_rate", label: "Skip rate (IG)", fmt: (v) => pct(v, 1), platforms: ["instagram"] },
];

export function RetentionTrend({ posts, metric }: { posts: PostDetail[]; metric: TrendMetric }) {
  const m = TREND_METRICS.find((x) => x.key === metric)!;
  const byDay = new Map<string, Record<string, any>>();
  const shown: Platform[] = [];
  for (const p of posts) {
    let any = false;
    for (const s of p.snapshots) {
      const v = s[metric];
      if (v == null) continue;
      any = true;
      const row = byDay.get(s.captured_on) ?? { day: s.captured_on };
      row[p.platform] = v;
      row[p.platform + "_src"] = s.source;
      byDay.set(s.captured_on, row);
    }
    if (any) shown.push(p.platform);
  }
  const data = [...byDay.values()].sort((a, b) => (a.day < b.day ? -1 : 1));
  if (!data.length) return <div className="empty">No {m.label.toLowerCase()} data for this content item.</div>;
  return (
    <>
      <Legend platforms={shown} extra={<span>hollow dot = imported value</span>} />
      <ResponsiveContainer width="100%" height={240}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
          {GRID}
          <XAxis dataKey="day" tickFormatter={shortDate} minTickGap={24} {...AXIS} />
          <YAxis tickFormatter={(v) => m.fmt(v)} width={48} {...AXIS} domain={["auto", "auto"]} />
          <Tooltip cursor={{ stroke: "var(--text-3)" }} content={<DayTip fmt={m.fmt} platforms={shown} />} />
          {shown.map((p) => (
            <Line key={p} dataKey={p} stroke={PLATFORM_COLOR[p]} strokeWidth={2} connectNulls isAnimationActive={false}
              dot={(props: any) => {
                const { cx, cy, payload, key } = props;
                if (payload[p + "_src"] !== "import" || cx == null) return <g key={key} />;
                return <circle key={key} cx={cx} cy={cy} r={4} fill="var(--surface)" stroke={PLATFORM_COLOR[p]} strokeWidth={2} />;
              }}
              activeDot={{ r: 4, stroke: "var(--surface)", strokeWidth: 2 }} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </>
  );
}

function DayTip({ active, payload, label, fmt, platforms }: any) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  return (
    <div className="chart-tip">
      <div className="t">{shortDate(label)}</div>
      {(platforms as Platform[]).map((p) => {
        const v = row[p + "_tip"] ?? row[p];
        return v == null ? null : (
          <div key={p}>
            <span className="swatch" style={{ background: PLATFORM_COLOR[p] }} />
            {PLATFORM_LABEL[p]}: <b>{fmt(v)}</b>
            {row[p + "_src"] === "import" && <span className="mk imp">IMP</span>}
            {row[p + "_est"] && <span className="mk est">EST</span>}
            {row[p + "_base"] && <span className="mk base">BASE</span>}
          </div>
        );
      })}
    </div>
  );
}

/* ---------------- views over time ---------------- */

export function ViewsOverTime({ posts, mode }: { posts: PostDetail[]; mode: "daily" | "cumulative" }) {
  const byDay = new Map<string, Record<string, any>>();
  const get = (d: string) => {
    const r = byDay.get(d) ?? { day: d };
    byDay.set(d, r);
    return r;
  };
  const shown: Platform[] = [];
  for (const p of posts) {
    let any = false;
    if (mode === "daily") {
      // Solid series for measured days, dashed series for days spread across a missed-sync gap.
      const pts = p.daily_views;
      pts.forEach((pt, i) => {
        any = true;
        const r = get(pt.day);
        r[p.platform + "_src"] = pt.source;
        if (pt.estimated) {
          r[p.platform + "_estv"] = pt.views;
          r[p.platform + "_est"] = true;
          r[p.platform + "_tip"] = pt.views;
          // connect the dashed run to its solid neighbours
          const prev = pts[i - 1];
          if (prev && !prev.estimated) get(prev.day)[p.platform + "_estv"] = prev.views;
          const next = pts[i + 1];
          if (next && !next.estimated) get(next.day)[p.platform + "_estv"] = next.views;
        } else {
          r[p.platform] = pt.views;
          r[p.platform + "_tip"] = pt.views;
        }
      });
    } else {
      for (const s of p.snapshots) {
        if (s.views_lifetime == null) continue;
        any = true;
        const r = get(s.captured_on);
        r[p.platform] = s.views_lifetime;
        r[p.platform + "_tip"] = s.views_lifetime;
        r[p.platform + "_src"] = s.source;
        r[p.platform + "_base"] = s.is_baseline;
      }
    }
    if (any) shown.push(p.platform);
  }
  const data = [...byDay.values()].sort((a, b) => (a.day < b.day ? -1 : 1));
  if (!data.length) return <div className="empty">No view data yet.</div>;
  return (
    <>
      <Legend platforms={shown} extra={mode === "daily" ? <span>dashed = missed syncs, change spread evenly across the gap</span> : <span>first point per platform = baseline</span>} />
      <ResponsiveContainer width="100%" height={260}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
          {GRID}
          <XAxis dataKey="day" tickFormatter={shortDate} minTickGap={24} {...AXIS} />
          <YAxis tickFormatter={(v) => num(v)} width={48} {...AXIS} />
          <Tooltip cursor={{ stroke: "var(--text-3)" }} content={<DayTip fmt={(v: number) => fullNum(v)} platforms={shown} />} />
          {shown.map((p) => (
            <Line key={p} dataKey={p} stroke={PLATFORM_COLOR[p]} strokeWidth={2} dot={false} isAnimationActive={false}
              connectNulls={mode === "cumulative"} activeDot={{ r: 4, stroke: "var(--surface)", strokeWidth: 2 }} />
          ))}
          {mode === "daily" && shown.map((p) => (
            <Line key={p + "_est"} dataKey={p + "_estv"}
              stroke={PLATFORM_COLOR[p]} strokeWidth={2} strokeDasharray="4 4" dot={false} isAnimationActive={false}
              activeDot={false} legendType="none" />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </>
  );
}
