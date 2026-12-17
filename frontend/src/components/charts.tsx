import type { DayCount } from "../api/types";

/** Questions per day as plain SVG bars: no charting library, and every bar is a real count from the API. */
export function DayBars({ data, height = 140 }: { data: DayCount[]; height?: number }) {
  const max = Math.max(1, ...data.map((d) => d.questions));
  const width = 100; // percent-based viewBox; bars are laid out evenly
  const slot = width / Math.max(1, data.length);
  const bar = Math.min(slot * 0.62, 6);
  const total = data.reduce((sum, d) => sum + d.questions, 0);
  const label = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });

  return (
    <figure>
      <svg
        viewBox={`0 0 ${width} ${height / 4}`}
        preserveAspectRatio="none"
        className="w-full"
        style={{ height }}
        role="img"
        aria-label={`Questions asked per day: ${total} in total over ${data.length} days`}
      >
        <line x1="0" x2={width} y1={height / 4 - 0.5} y2={height / 4 - 0.5} stroke="var(--color-line-strong)" strokeWidth="0.4" />
        {data.map((d, i) => {
          const h = (d.questions / max) * (height / 4 - 3);
          return (
            <rect
              key={d.day}
              x={i * slot + (slot - bar) / 2}
              y={height / 4 - 0.5 - h}
              width={bar}
              height={h}
              rx="0.6"
              fill="var(--color-accent)"
              opacity={d.questions === 0 ? 0.15 : 0.9}
            >
              <title>{`${label(d.day)}: ${d.questions} ${d.questions === 1 ? "question" : "questions"}`}</title>
            </rect>
          );
        })}
      </svg>
      <figcaption className="mt-1 flex justify-between text-[11px] text-muted">
        <span>{data.length ? label(data[0].day) : ""}</span>
        <span>peak {max === 1 && total === 0 ? 0 : max}/day</span>
        <span>{data.length ? label(data[data.length - 1].day) : ""}</span>
      </figcaption>
    </figure>
  );
}

/** A horizontal progress-style bar, for shares such as ready vs failed documents. */
export function ShareBar({ parts }: { parts: { label: string; value: number; className: string }[] }) {
  const total = parts.reduce((s, p) => s + p.value, 0);
  if (total === 0) return <p className="text-sm text-muted">Nothing to show yet.</p>;
  return (
    <div>
      <div className="flex h-2.5 overflow-hidden rounded-full bg-panel-2" role="img" aria-label={parts.map((p) => `${p.label} ${p.value}`).join(", ")}>
        {parts.map((p) =>
          p.value > 0 ? <span key={p.label} className={p.className} style={{ width: `${(p.value / total) * 100}%` }} /> : null,
        )}
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        {parts.map((p) => (
          <li key={p.label} className="flex items-center gap-1.5">
            <span className={`h-2 w-2 rounded-full ${p.className}`} aria-hidden />
            {p.label} <strong className="text-ink-2">{p.value}</strong>
          </li>
        ))}
      </ul>
    </div>
  );
}
