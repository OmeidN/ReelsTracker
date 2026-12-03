import { useEffect, useState } from "react";
import { api, type Platform, type PlatformStatus } from "../api";
import { PLATFORMS, PLATFORM_COLOR, PLATFORM_LABEL, ago } from "../format";

export function StatusBar({ refreshKey }: { refreshKey: number }) {
  const [st, setSt] = useState<Record<Platform, PlatformStatus> | null>(null);
  useEffect(() => {
    api.status().then((s) => setSt(s.platforms)).catch(() => setSt(null));
  }, [refreshKey]);
  if (!st) return null;
  return (
    <div className="status">
      {PLATFORMS.map((p) => {
        const s = st[p];
        const title = [
          s.last_run_status ? `Last API run: ${s.last_run_status}${s.last_run_detail ? ` (${s.last_run_detail})` : ""}` : "No API runs yet",
          s.last_import ? `Last import: ${new Date(s.last_import + "Z").toLocaleString()}` : null,
        ].filter(Boolean).join("\n");
        return (
          <span key={p} title={title}>
            <span className="dot" style={{ background: PLATFORM_COLOR[p] }} />
            {PLATFORM_LABEL[p]}: synced {ago(s.last_synced)}
            {s.last_run_status === "error" && <span className="error"> · last run failed</span>}
          </span>
        );
      })}
    </div>
  );
}
