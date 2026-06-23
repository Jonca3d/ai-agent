import { STAGE_ORDER, stageLabel } from "../stages.js";

// Vertical realtime timeline. Completed stages come from the backend "stage"
// events; we render the canonical happy-path skeleton and light up nodes as
// they complete, while also appending any off-path nodes (e.g. feedback replay).
export default function Timeline({ stages, processing }) {
  const completed = stages.map((s) => s.node).filter(Boolean);
  const completedSet = new Set(completed);

  const extraNodes = completed.filter((node) => !STAGE_ORDER.includes(node));
  const sequence = [...STAGE_ORDER, ...extraNodes];
  const lastCompletedIndex = sequence.reduce(
    (acc, node, idx) => (completedSet.has(node) ? idx : acc),
    -1
  );

  return (
    <div className="space-y-1">
      {sequence.map((node, idx) => {
        const isDone = completedSet.has(node);
        const isCurrent = processing && idx === lastCompletedIndex + 1;
        return (
          <div key={node} className="flex items-start gap-3">
            <div className="flex flex-col items-center">
              <span
                className={[
                  "mt-1 h-3 w-3 rounded-full border transition-colors",
                  isDone
                    ? "border-emerald-400 bg-emerald-400"
                    : isCurrent
                    ? "border-brand-400 bg-brand-400 animate-pulse-glow"
                    : "border-slate-600 bg-slate-800",
                ].join(" ")}
              />
              {idx < sequence.length - 1 && (
                <span
                  className={[
                    "w-px flex-1 min-h-[18px]",
                    isDone ? "bg-emerald-500/40" : "bg-slate-700",
                  ].join(" ")}
                />
              )}
            </div>
            <div className="pb-2">
              <p
                className={[
                  "text-sm leading-tight",
                  isDone ? "text-slate-100" : isCurrent ? "text-brand-300" : "text-slate-500",
                ].join(" ")}
              >
                {stageLabel(node)}
              </p>
              {isCurrent && <p className="text-xs text-brand-400/80">обрабатывается…</p>}
            </div>
          </div>
        );
      })}
    </div>
  );
}
