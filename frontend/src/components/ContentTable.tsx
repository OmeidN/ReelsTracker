import { Fragment, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { ContentRow, Platform, PostLatest } from "../api";
import { PLATFORMS, PLATFORM_COLOR, PLATFORM_LABEL, fullNum, num, pct, secs, shortDate } from "../format";
import { MarkerLegend, Markers } from "./Markers";

type Metric = "avg_pct_watched" | "avg_view_duration_s" | "views" | "hook";

const METRICS: { key: Metric; label: string; title: string }[] = [
  { key: "avg_pct_watched", label: "% watched", title: "Average % of the video watched (can exceed 100% with loops)" },
  { key: "avg_view_duration_s", label: "Avg dur.", title: "Average view duration" },
  { key: "views", label: "Views", title: "Lifetime views (latest snapshot)" },
  { key: "hook", label: "Hook", title: "TikTok: full-video watched rate · Instagram: % of views skipped in the first 3s (lower is better)" },
];

// YouTube has no completion/skip metric, so its group has no hook column.
const metricsFor = (p: Platform) => (p === "youtube" ? METRICS.filter((m) => m.key !== "hook") : METRICS);

type SortKey = { kind: "name" } | { kind: "date" } | { kind: "metric"; platform: Platform; metric: Metric };

function hookValue(p: PostLatest | undefined): number | null {
  if (!p) return null;
  if (p.platform === "tiktok") return p.completion_rate;
  if (p.platform === "instagram") return p.skip_rate;
  return null;
}

function value(p: PostLatest | undefined, m: Metric): number | null {
  if (!p) return null;
  if (m === "hook") return hookValue(p);
  return p[m] as number | null;
}

/** The metric used to pick the best platform in a row: the sorted metric if it's comparable, else % watched. */
function compareMetric(sort: SortKey): Exclude<Metric, "hook"> {
  if (sort.kind === "metric" && sort.metric !== "hook") return sort.metric;
  return "avg_pct_watched";
}

export function ContentTable({ rows }: { rows: ContentRow[] }) {
  const nav = useNavigate();
  const [sort, setSort] = useState<SortKey>({ kind: "date" });
  const [desc, setDesc] = useState(true);
  const cmp = compareMetric(sort);

  const sorted = useMemo(() => {
    const out = [...rows];
    const s = sort;
    const key = (r: ContentRow): number | string | null => {
      if (s.kind === "name") return r.name.toLowerCase();
      if (s.kind === "date") return r.published_at ?? "";
      return value(r.platforms[s.platform], s.metric);
    };
    out.sort((a, b) => {
      const ka = key(a), kb = key(b);
      if (ka == null && kb == null) return 0;
      if (ka == null) return 1; // missing values always last
      if (kb == null) return -1;
      const c = ka < kb ? -1 : ka > kb ? 1 : 0;
      return desc ? -c : c;
    });
    return out;
  }, [rows, sort, desc]);

  const clickSort = (s: SortKey) => {
    const same = JSON.stringify(s) === JSON.stringify(sort);
    setDesc(same ? !desc : s.kind !== "name");
    setSort(s);
  };
  const isSorted = (s: SortKey) => JSON.stringify(s) === JSON.stringify(sort);
  const arrow = (s: SortKey) => (isSorted(s) ? (desc ? " ↓" : " ↑") : "");

  return (
    <>
      <div className="table-wrap">
        <table className="content">
          <thead>
            <tr>
              <th className="name group" />
              <th className="group" />
              {PLATFORMS.map((p) => (
                <th key={p} className="group gstart" colSpan={metricsFor(p).length}>
                  <span className="swatch" style={{ background: PLATFORM_COLOR[p] }} />{PLATFORM_LABEL[p]}
                </th>
              ))}
            </tr>
            <tr>
              <th className={`name ${isSorted({ kind: "name" }) ? "sorted" : ""}`} onClick={() => clickSort({ kind: "name" })}>
                Content{arrow({ kind: "name" })}
              </th>
              <th className={isSorted({ kind: "date" }) ? "sorted" : ""} onClick={() => clickSort({ kind: "date" })}>
                Posted{arrow({ kind: "date" })}
              </th>
              {PLATFORMS.map((p) =>
                metricsFor(p).map((m, i) => {
                  const s: SortKey = { kind: "metric", platform: p, metric: m.key };
                  const label = m.key === "hook" ? (p === "tiktok" ? "Completion" : "Skip") : m.label;
                  return (
                    <th key={p + m.key} title={m.title} className={`${i === 0 ? "gstart" : ""} ${isSorted(s) ? "sorted" : ""}`}
                      onClick={() => clickSort(s)}>
                      {label}{arrow(s)}
                    </th>
                  );
                }),
              )}
            </tr>
          </thead>
          <tbody>
            {sorted.map((r) => {
              const vals = PLATFORMS.map((p) => value(r.platforms[p], cmp));
              const present = vals.filter((v): v is number => v != null);
              const best = present.length >= 2 ? Math.max(...present) : null;
              return (
                <tr key={r.id ?? `p${r.post_id}`} style={{ cursor: "pointer" }}
                  onClick={() => nav(r.id != null ? `/content/${r.id}` : "/link")}>
                  <td className="name" title={r.id != null ? r.name : `${r.name}: not linked yet. Click to link it or give it its own content item.`}>
                    {r.name}{r.id == null && <span className="mk link" style={{ marginLeft: 6 }}>UNLINKED</span>}
                  </td>
                  <td className="muted">{shortDate(r.published_at)}</td>
                  {PLATFORMS.map((p, pi) => {
                    const post = r.platforms[p];
                    const isBest = best != null && vals[pi] === best;
                    return (
                      <Fragment key={p}>
                        {metricsFor(p).map((m, i) => (
                          <Cell key={m.key} post={post} metric={m.key} first={i === 0}
                            best={isBest && m.key === cmp} bestRow={isBest} />
                        ))}
                      </Fragment>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <MarkerLegend />
      <div className="legend">
        <span><span className="besttag">BEST</span> highest {cmp === "avg_pct_watched" ? "% watched" : cmp === "views" ? "views" : "avg view duration"} in the row (sort by a metric to compare on it)</span>
      </div>
    </>
  );
}

function Cell({ post, metric, first, best, bestRow }: {
  post: PostLatest | undefined; metric: Metric; first: boolean; best: boolean; bestRow: boolean;
}) {
  const cls = `${first ? "gstart" : ""} ${bestRow ? "best" : ""} ${bestRow && first ? "bestedge" : ""}`;
  if (!post) return <td className={`${cls} na`}>{first ? "not posted" : ""}</td>;
  let text: string;
  let flags = null;
  let title: string | undefined;
  switch (metric) {
    case "avg_pct_watched":
      text = pct(post.avg_pct_watched);
      flags = post.avg_pct_watched_flags;
      if (post.avg_pct_watched == null && post.platform === "instagram" && !post.duration_s)
        title = "Needs the video length: link to the YouTube/TikTok post or enter it on the detail page";
      break;
    case "avg_view_duration_s":
      text = secs(post.avg_view_duration_s);
      flags = post.avg_view_duration_s_flags;
      break;
    case "views":
      text = num(post.views);
      title = fullNum(post.views);
      flags = post.views_flags;
      break;
    default:
      text = pct(hookValue(post), 0);
      flags = post.platform === "tiktok" ? post.completion_rate_flags : post.skip_rate_flags;
  }
  return (
    <td className={cls} title={title}>
      <span className={text === "—" ? "na" : ""}>{text}</span>
      <Markers flags={flags} showBaseline={metric === "views"} />
      {metric === "avg_pct_watched" && post.duration_source === "linked" && post.avg_pct_watched != null && (
        <span className="mk link" title="Video length copied from a linked post of the same content item">LEN</span>
      )}
      {best && <span className="besttag">BEST</span>}
    </td>
  );
}
