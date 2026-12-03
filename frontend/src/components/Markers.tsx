import type { Flags } from "../api";

/** Small badges marking numbers that came from a manual import or a baseline snapshot. */
export function Markers({ flags, showBaseline = false }: { flags: Flags | null | undefined; showBaseline?: boolean }) {
  if (!flags) return null;
  return (
    <>
      {flags.source === "import" && (
        <span className="mk imp" title={`From manual import${flags.import_file ? ` (${flags.import_file})` : ""}, ${flags.captured_on}`}>
          IMP
        </span>
      )}
      {showBaseline && flags.is_baseline && (
        <span className="mk base" title="Baseline: first snapshot for this video. Daily views start from the next sync.">
          BASE
        </span>
      )}
    </>
  );
}

export function MarkerLegend() {
  return (
    <div className="legend">
      <span><span className="mk imp">IMP</span> from a manual import</span>
      <span><span className="mk base">BASE</span> baseline snapshot (no daily change yet)</span>
      <span><span className="mk link">LEN</span> video length copied from a linked post</span>
      <span>— not available</span>
    </div>
  );
}
