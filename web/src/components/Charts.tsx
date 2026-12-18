import { useEffect, useId, useMemo, useRef, useState } from 'react';

export type ChartPoint = { t: number; v: number | null };
export type ChartSeries = {
  name: string;
  color: string;
  points: ChartPoint[];
  fill?: boolean;
};

type AreaChartProps = {
  series: ChartSeries[];
  from: number;
  to: number;
  formatY: (value: number) => string;
  formatX?: (t: number, sameDay: boolean) => string;
  height?: number;
  fixedMax?: number;
  ariaLabel?: string;
};

const W = 320;
const L = 46;
const R = 8;
const T = 12;
const B = 24;

export function AreaChart({
  series,
  from,
  to,
  formatY,
  formatX,
  height = 160,
  fixedMax,
  ariaLabel,
}: AreaChartProps) {
  const H = height;
  const plotW = W - L - R;
  const plotH = H - T - B;
  const svgRef = useRef<SVGSVGElement>(null);
  const [hoverT, setHoverT] = useState<number | null>(null);
  const clipId = useId().replace(/:/g, '');

  useEffect(() => {
    setHoverT(null);
  }, [from, to]);

  const prepared = useMemo(() => {
    const span = Math.max(1, to - from);
    const cleaned = series.map((item) => ({
      ...item,
      points: item.points
        .filter((p) => Number.isFinite(p.t) && p.t >= from && p.t <= to && p.v != null && Number.isFinite(p.v))
        .map((p) => ({ t: p.t, v: p.v as number }))
        .sort((a, b) => a.t - b.t),
    }));
    const values = cleaned.flatMap((item) => item.points.map((p) => p.v));
    if (!values.length) {
      return { cleaned, max: 1, min: 0, span, count: 0 };
    }
    const rawMax = fixedMax ?? Math.max(...values);
    const max = rawMax > 0 ? rawMax : 1;
    const min = Math.min(0, ...values);
    const uniqueTimes = new Set<number>();
    for (const item of cleaned) for (const p of item.points) uniqueTimes.add(p.t);
    return { cleaned, max, min, span, count: uniqueTimes.size };
  }, [series, from, to, fixedMax]);

  const X = (t: number) => L + plotW * ((t - from) / (to - from || 1));
  const Y = (v: number) => T + plotH * (1 - (v - prepared.min) / (prepared.max - prepared.min || 1));

  if (prepared.count === 0) {
    return (
      <div className="flex h-40 items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/60 text-sm text-slate-500">
        Нет данных
      </div>
    );
  }

  const gapSeconds = prepared.span > 86400 ? 3 * 86400 : prepared.span > 3600 ? 300 : 45;
  const segmentsFor = (points: { t: number; v: number }[]) => {
    const segments: { t: number; v: number }[][] = [];
    let current: { t: number; v: number }[] = [];
    for (const p of points) {
      if (current.length && p.t - current[current.length - 1].t > gapSeconds) {
        segments.push(current);
        current = [];
      }
      current.push(p);
    }
    if (current.length) segments.push(current);
    return segments;
  };

  const allTimes = Array.from(new Set(prepared.cleaned.flatMap((s) => s.points.map((p) => p.t)))).sort((a, b) => a - b);
  const sameDay = new Date(from * 1000).toDateString() === new Date(to * 1000).toDateString();
  const xLabel = (t: number) => {
    if (formatX) return formatX(t, sameDay);
    const date = new Date(t * 1000);
    if (sameDay) return date.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
    return date.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' });
  };

  const gridCount = 3;
  const yTicks = Array.from({ length: gridCount + 1 }, (_, i) => {
    const value = prepared.min + ((prepared.max - prepared.min) * i) / gridCount;
    return { value, y: Y(value) };
  });
  const xTicks = [0, 0.33, 0.67, 1].map((fraction) => ({
    t: from + (to - from) * fraction,
    x: L + plotW * fraction,
    anchor: fraction === 0 ? 'start' : fraction === 1 ? 'end' : 'middle' as 'start' | 'end' | 'middle',
  }));

  const handlePointer = (event: React.PointerEvent<SVGSVGElement>) => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0) return;
    const svgX = ((event.clientX - rect.left) / rect.width) * W;
    if (svgX < L - 4 || svgX > W - R + 4) {
      setHoverT(null);
      return;
    }
    const fraction = Math.min(1, Math.max(0, (svgX - L) / plotW));
    const time = from + fraction * (to - from);
    let nearest: number | null = null;
    let distance = Infinity;
    for (const candidate of allTimes) {
      const delta = Math.abs(candidate - time);
      if (delta < distance) {
        distance = delta;
        nearest = candidate;
      }
    }
    setHoverT(nearest);
  };

  const hoverPoints = hoverT == null
    ? []
    : prepared.cleaned.map((item) => {
        const point = item.points.find((p) => p.t === hoverT) || null;
        return { series: item, point };
      }).filter((entry) => entry.point);

  const tooltipLines = hoverT == null ? [] : [
    { text: new Date(hoverT * 1000).toLocaleString('ru-RU', {
        day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
      }), color: '' },
    ...hoverPoints.map(({ series: item, point }) => ({
      text: `${item.name}: ${formatY(point!.v)}`,
      color: item.color,
    })),
  ];
  const tooltipW = Math.max(118, ...tooltipLines.map((line) => line.text.length * 5.6 + 28));
  const tooltipH = tooltipLines.length * 14 + 12;
  const hoverX = hoverT == null ? L : X(hoverT);
  const tooltipX = hoverX + tooltipW + 12 > W - R ? Math.max(2, hoverX - tooltipW - 10) : hoverX + 10;
  const tooltipY = T + 2;

  const handleKeyDown = (event: React.KeyboardEvent<SVGSVGElement>) => {
    if (!allTimes.length) return;
    const current = hoverT == null ? -1 : allTimes.indexOf(hoverT);
    if (event.key === 'ArrowRight') {
      event.preventDefault();
      setHoverT(allTimes[Math.min(allTimes.length - 1, current + 1)] ?? allTimes[0]);
    } else if (event.key === 'ArrowLeft') {
      event.preventDefault();
      setHoverT(allTimes[Math.max(0, current <= 0 ? 0 : current - 1)] ?? allTimes[0]);
    } else if (event.key === 'Home') {
      event.preventDefault();
      setHoverT(allTimes[0]);
    } else if (event.key === 'End') {
      event.preventDefault();
      setHoverT(allTimes[allTimes.length - 1]);
    } else if (event.key === 'Escape') {
      setHoverT(null);
    }
  };

  return (
    <svg
      ref={svgRef}
      viewBox={`0 0 ${W} ${H}`}
      className="h-auto w-full touch-pan-y select-none overflow-visible rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500"
      role="img"
      tabIndex={0}
      aria-label={ariaLabel || prepared.cleaned.map((item) => item.name).join(', ')}
      onPointerMove={handlePointer}
      onPointerLeave={() => setHoverT(null)}
      onKeyDown={handleKeyDown}
      onBlur={() => setHoverT(null)}
    >
      <defs>
        <clipPath id={clipId}>
          <rect x={L} y={T} width={plotW} height={plotH} />
        </clipPath>
      </defs>
      {yTicks.map((tick, index) => (
        <g key={'y' + index}>
          <line
            x1={L}
            x2={W - R}
            y1={tick.y}
            y2={tick.y}
            className="stroke-slate-200"
            strokeWidth="1"
            strokeDasharray={index === 0 ? undefined : '3 4'}
          />
          <text
            x={L - 7}
            y={tick.y + 3}
            textAnchor="end"
            className="fill-slate-500"
            fontSize="10"
          >
            {formatY(tick.value)}
          </text>
        </g>
      ))}
      {xTicks.map((tick, index) => (
        <g key={'x' + index}>
          <line
            x1={tick.x}
            x2={tick.x}
            y1={T}
            y2={H - B}
            className="stroke-slate-100"
            strokeWidth="1"
          />
          <text
            x={tick.x}
            y={H - 7}
            textAnchor={tick.anchor}
            className="fill-slate-500"
            fontSize="10"
          >
            {xLabel(tick.t)}
          </text>
        </g>
      ))}
      <g clipPath={`url(#${clipId})`}>
        {prepared.cleaned.map((item) => {
          const segments = segmentsFor(item.points);
          return segments.map((segment, segIndex) => {
            const line = segment.map((p, i) => `${i === 0 ? 'M' : 'L'} ${X(p.t).toFixed(1)} ${Y(p.v).toFixed(1)}`).join(' ');
            const area = segment.length > 1 && item.fill
              ? `${line} L ${X(segment[segment.length - 1].t).toFixed(1)} ${H - B} L ${X(segment[0].t).toFixed(1)} ${H - B} Z`
              : null;
            return (
              <g key={`${item.name}-${segIndex}`}>
                {area ? <path d={area} fill={item.color} fillOpacity="0.12" stroke="none" /> : null}
                {segment.length > 1 ? (
                  <path
                    d={line}
                    fill="none"
                    stroke={item.color}
                    strokeWidth="2"
                    strokeLinejoin="round"
                    strokeLinecap="round"
                  />
                ) : null}
                {segment.length === 1 ? (
                  <circle cx={X(segment[0].t)} cy={Y(segment[0].v)} r="2.8" fill={item.color} />
                ) : null}
                {segIndex === segments.length - 1 ? (
                  <circle
                    cx={X(segment[segment.length - 1].t)}
                    cy={Y(segment[segment.length - 1].v)}
                    r="2.8"
                    fill={item.color}
                    stroke="#ffffff"
                    strokeWidth="1.5"
                  />
                ) : null}
              </g>
            );
          });
        })}
      </g>
      {hoverT != null ? (
        <g pointerEvents="none">
          <line
            x1={hoverX}
            x2={hoverX}
            y1={T}
            y2={H - B}
            className="stroke-slate-400"
            strokeWidth="1"
            strokeDasharray="3 3"
          />
          {hoverPoints.map(({ series: item, point }) => (
            <circle
              key={'dot-' + item.name}
              cx={X(point!.t)}
              cy={Y(point!.v)}
              r="3.4"
              fill={item.color}
              stroke="#ffffff"
              strokeWidth="1.6"
            />
          ))}
          <rect
            x={tooltipX}
            y={tooltipY}
            width={tooltipW}
            height={tooltipH}
            rx="7"
            className="fill-slate-900"
            fillOpacity="0.92"
          />
          {tooltipLines.map((line, index) => (
            <g key={'tip' + index}>
              {line.color ? (
                <circle cx={tooltipX + 9} cy={tooltipY + 11 + index * 14} r="2.5" fill={line.color} />
              ) : null}
              <text
                x={tooltipX + (line.color ? 16 : 8)}
                y={tooltipY + 14 + index * 14}
                className="fill-white"
                fontSize="9.5"
              >
                {line.text}
              </text>
            </g>
          ))}
        </g>
      ) : null}
    </svg>
  );
}

export function seriesValues(series: ChartSeries[], from: number, to: number): number[] {
  const values: number[] = [];
  for (const item of series) {
    for (const point of item.points) {
      if (point.v != null && Number.isFinite(point.v) && point.t >= from && point.t <= to) {
        values.push(point.v);
      }
    }
  }
  return values;
}

export function seriesStats(
  series: ChartSeries[],
  from: number,
  to: number,
  format: (value: number) => string,
): string {
  const values = seriesValues(series, from, to);
  if (!values.length) return '';
  const min = Math.min(...values);
  const max = Math.max(...values);
  const average = values.reduce((sum, value) => sum + value, 0) / values.length;
  return `мин ${format(min)} · сред ${format(average)} · макс ${format(max)}`;
}
