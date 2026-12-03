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

/* ---------------- retention curves (YouTube + TikTok) ---------------- */

export function RetentionCurves({ posts, mode }: { posts: PostDetail[]; mode: "absolute" | "relative" }) {
  const withCurve = posts.filter((p) => p.retention_curve && p.retention_curve.points.length);
  const shown = mode === "relative"
    ? withCurve.filter((p) => p.retention_curve!.points.some((pt) => pt.relative_performance != null))
    : withCurve;
  if (!shown.length) {
    return (
      <div className="empty">
        {mode === "relative"
          ? "YouTube didn't return relative retention for this video."
          : "No retention curve yet. If YouTube returns none for this Short, it stays empty; nothing is estimated."}
      </div>
    );
  }
  // Merge on elapsed ratio (YouTube: 100 points; TikTok: one per second).
  const byX = new Map<number, Record<string, any>>();
  for (const p of shown) {
    for (const pt of p.retention_curve!.points) {
      const x = Math.round(pt.elapsed_ratio * 1000) / 1000;
      const row = byX.get(x) ?? { x };
      row[p.platform] = mode === "absolute" ? pt.audience_watch_ratio : pt.relative_performance;
      byX.set(x, row);
    }
  }
  const data = [...byX.values()].sort((a, b) => a.x - b.x);
  const platforms = shown.map((p) => p.platform);
  const durs = new Map(shown.map((p) => [p.platform, p.duration_s]));
  return (
    <>
      <Legend platforms={platforms} />
      <ResponsiveContainer width="100%" height={260}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
          {GRID}
          <XAxis dataKey="x" type="number" domain={[0, 1]} tickFormatter={(v) => pct(v)} {...AXIS} />
          <YAxis tickFormatter={(v) => pct(v)} width={44} {...AXIS} domain={mode === "relative" ? [0, 1] : [0, "auto"]} />
          {mode === "absolute" && <ReferenceLine y={1} stroke="var(--text-3)" strokeDasharray="3 3" />}
          {mode === "relative" && <ReferenceLine y={0.5} stroke="var(--text-3)" strokeDasharray="3 3" />}
          <Tooltip
            cursor={{ stroke: "var(--text-3)" }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const d = payload[0].payload as Record<string, any>;
              return (
                <div className="chart-tip">
                  <div className="t">{pct(d.x)} into the video</div>
                  {platforms.map((p) => d[p] == null ? null : (
                    <div key={p}>
                      <span className="swatch" style={{ background: PLATFORM_COLOR[p] }} />
                      {PLATFORM_LABEL[p]}: <b>{pct(d[p], 0)}</b>
                      {durs.get(p) ? <span className="kv"> at {(d.x * durs.get(p)!).toFixed(1)}s</span> : null}
                    </div>
                  ))}
                </div>
              );
            }}
          />
          {platforms.map((p) => (
            <Line key={p} dataKey={p} stroke={PLATFORM_COLOR[p]} strokeWidth={2} dot={false} connectNulls
              isAnimationActive={false} activeDot={{ r: 4, stroke: "var(--surface)", strokeWidth: 2 }} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </>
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
