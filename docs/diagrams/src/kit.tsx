/** Hand-positioned block-diagram primitives for the README figures.
 *  Figures choose every coordinate; the kit only draws. Classic black-on-white,
 *  hairline borders, one restrained accent for the project's own components. */
import React from "react";

export const C = {
  canvas: "#ffffff",
  frame: "#d0d7de",    // outer figure border
  rule: "#e6eaef",     // header rule, card dividers
  ink: "#1f2328",      // titles
  body: "#3d444d",     // body text
  sub: "#59636e",      // subtitles, secondary text
  muted: "#818b98",    // captions, eyebrows, bullets
  border: "#c8d1da",   // card border
  card: "#ffffff",
  group: "#f6f8fa",    // grouping container / component pill fill
  groupLine: "#d8dee4",
  chip: "#eef1f4",     // connector label fill (a step darker than the canvas)
  chipLine: "#d0d7de",
  wire: "#59636e",     // connectors + arrowheads
  accent: "#0969da",
  accentSoft: "#eef5ff",
  accentInk: "#0550ae",
};

export const FONT = "'Segoe UI', 'Helvetica Neue', Helvetica, Arial, sans-serif";
/** Keep plain family names: a quoted hyphenated name such as 'SFMono-Regular' makes
 *  resvg drop the whole stack and render a condensed display face instead. */
export const MONO = "Consolas, 'SF Mono', Menlo, monospace";
/** Consolas advance width (1126/2048 em). Chips and pills are sized from it. */
const MONO_ADV = 0.55;
export const monoWidth = (text: string, size: number) => text.length * size * MONO_ADV;

export const PAD = 40;          // outer margin
export const RULE_Y = 96;       // header rule

/* ---------- figure frame ---------- */

export type LegendItem = { kind: "solid" | "dashed" | "accent"; label: string };

export function Figure(props: {
  w: number; h: number; title: string; subtitle: string; legend?: LegendItem[]; children: React.ReactNode;
}) {
  const { w, h, title, subtitle, legend, children } = props;
  return (
    <svg xmlns="http://www.w3.org/2000/svg" width={w} height={h} viewBox={`0 0 ${w} ${h}`} fontFamily={FONT}>
      <defs>
        <marker id="ah" viewBox="0 0 10 8" markerWidth="10" markerHeight="8" refX="9.5" refY="4"
                orient="auto" markerUnits="userSpaceOnUse">
          <path d="M0,0 L10,4 L0,8 L2.6,4 Z" fill={C.wire} />
        </marker>
        <filter id="lift" x="-10%" y="-10%" width="120%" height="130%">
          <feDropShadow dx="0" dy="1" stdDeviation="1.4" floodColor={C.ink} floodOpacity="0.08" />
        </filter>
      </defs>
      <rect x="0.5" y="0.5" width={w - 1} height={h - 1} rx="12" fill={C.canvas} stroke={C.frame} />
      <text x={PAD} y="50" fontSize="21" fontWeight="600" fill={C.ink}>{title}</text>
      <text x={PAD} y="75" fontSize="13.5" fill={C.sub}>{subtitle}</text>
      {legend && <Legend right={w - PAD} y={50} items={legend} />}
      <line x1={PAD} y1={RULE_Y} x2={w - PAD} y2={RULE_Y} stroke={C.rule} />
      {children}
    </svg>
  );
}

/** Right-aligned key for line styles / the accent. Text width is estimated for
 *  12.5px Segoe UI; labels are short, so the estimate is safe. */
function Legend(props: { right: number; y: number; items: LegendItem[] }) {
  const { right, y, items } = props;
  const est = (s: string) => s.length * 6.4;
  let x = right;
  const placed = [...items].reverse().map((it) => {
    const tw = est(it.label);
    x -= tw;
    const tx = x;
    x -= 30;              // sample (22) + gap (8)
    const sx = x;
    x -= 22;              // spacing to next item
    return { it, tx, sx };
  });
  return (
    <g fontSize="12.5" fill={C.sub}>
      {placed.map(({ it, tx, sx }, i) => (
        <g key={i}>
          {it.kind === "accent"
            ? <rect x={sx + 4} y={y - 9.5} width="14" height="11" rx="3" fill={C.accentSoft} stroke={C.accent} strokeWidth="1.3" />
            : <line x1={sx} y1={y - 4} x2={sx + 22} y2={y - 4} stroke={C.wire} strokeWidth="1.4"
                    strokeDasharray={it.kind === "dashed" ? "4 3" : undefined} />}
          <text x={tx} y={y}>{it.label}</text>
        </g>
      ))}
    </g>
  );
}

/* ---------- boxes ---------- */

/** Card header metrics, relative to the card's top edge. */
export function cardMetrics(o: { eyebrow?: boolean; sub?: boolean }) {
  const e = o.eyebrow ? 20 : 0;
  const titleY = 32 + e;
  const subY = titleY + 20;
  const divY = (o.sub ? subY : titleY) + 16;
  return { titleY, subY, divY };
}

export function Card(props: {
  x: number; y: number; w: number; h: number; title?: string; sub?: React.ReactNode; eyebrow?: string;
  accent?: boolean; divider?: boolean; children?: React.ReactNode;
}) {
  const { x, y, w, h, title, sub, eyebrow, accent, divider = true, children } = props;
  const m = cardMetrics({ eyebrow: !!eyebrow, sub: !!sub });
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx="8" fill={C.card} filter="url(#lift)" />
      {eyebrow && (
        <text x={x + 18} y={y + 28} fontSize="10.5" fontWeight="600" letterSpacing="1.2"
              fill={accent ? C.accent : C.muted}>{eyebrow}</text>
      )}
      {title && <text x={x + 18} y={y + m.titleY} fontSize="16" fontWeight="600" fill={C.ink}>{title}</text>}
      {sub && <text x={x + 18} y={y + m.subY} fontSize="12.5" fill={C.sub}>{sub}</text>}
      {divider && <line x1={x + 18} y1={y + m.divY} x2={x + w - 18} y2={y + m.divY} stroke={C.rule} />}
      {children}
      {/* border drawn last so footers / bands never cover it */}
      <rect x={x} y={y} width={w} height={h} rx="8" fill="none"
            stroke={accent ? C.accent : C.border} strokeWidth={accent ? 1.5 : 1} />
    </g>
  );
}

/** A grouping container: flat light-gray panel with a header. */
export function Group(props: { x: number; y: number; w: number; h: number; title: string; sub?: string; children?: React.ReactNode }) {
  const { x, y, w, h, title, sub, children } = props;
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx="10" fill={C.group} stroke={C.groupLine} />
      <text x={x + 18} y={y + 32} fontSize="16" fontWeight="600" fill={C.ink}>{title}</text>
      {sub && <text x={x + 18} y={y + 52} fontSize="12.5" fill={C.sub}>{sub}</text>}
      {children}
    </g>
  );
}

/** A component inside a card (monospace name in a small rounded box). */
export function Pill(props: { x: number; y: number; w: number; text: string; accent?: boolean; h?: number }) {
  const { x, y, w, text, accent, h = 28 } = props;
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx="6" fill={accent ? C.accentSoft : C.group}
            stroke={accent ? C.accent : C.groupLine} strokeWidth={accent ? 1.2 : 1} />
      <text x={x + w / 2} y={y + h / 2 + 4.3} textAnchor="middle" fontSize="12.5" fontFamily={MONO}
            fill={accent ? C.accentInk : C.ink}>{text}</text>
    </g>
  );
}

/** Bulleted lines. `y` is the first baseline. Items may contain <tspan>s. */
export function Bullets(props: { x: number; y: number; items: React.ReactNode[]; step?: number; size?: number }) {
  const { x, y, items, step = 21, size = 13.5 } = props;
  return (
    <g>
      {items.map((t, i) => (
        <g key={i}>
          <circle cx={x + 2.5} cy={y + i * step - size * 0.33} r="2" fill={C.muted} />
          <text x={x + 13} y={y + i * step} fontSize={size} fill={C.body}>{t}</text>
        </g>
      ))}
    </g>
  );
}

/** Inline monospace run for use inside a text line. */
export const Code = (p: { children: React.ReactNode }) => <tspan fontFamily={MONO} fontSize="12.5">{p.children}</tspan>;

/* ---------- connectors ---------- */

export function Wire(props: { d: string; dashed?: boolean }) {
  return (
    <path d={props.d} fill="none" stroke={C.wire} strokeWidth="1.3" strokeLinejoin="round"
          strokeDasharray={props.dashed ? "5 3.5" : undefined} markerEnd="url(#ah)" />
  );
}

export const hwire = (x1: number, x2: number, y: number) => `M ${x1} ${y} H ${x2}`;

/** Orthogonal polyline through `pts` with rounded corners of radius `r`. */
export function orth(pts: [number, number][], r = 8) {
  let d = `M ${pts[0][0]} ${pts[0][1]}`;
  for (let i = 1; i < pts.length - 1; i++) {
    const [px, py] = pts[i - 1], [cx, cy] = pts[i], [nx, ny] = pts[i + 1];
    const l1 = Math.hypot(cx - px, cy - py), l2 = Math.hypot(nx - cx, ny - cy);
    const rr = Math.min(r, l1 / 2, l2 / 2);
    const ax = cx - ((cx - px) / l1) * rr, ay = cy - ((cy - py) / l1) * rr;
    const bx = cx + ((nx - cx) / l2) * rr, by = cy + ((ny - cy) / l2) * rr;
    d += ` L ${ax} ${ay} Q ${cx} ${cy} ${bx} ${by}`;
  }
  const [lx, ly] = pts[pts.length - 1];
  return `${d} L ${lx} ${ly}`;
}

/** Connector label: monospace text in a pill sitting on the wire, centred on (x, y),
 *  with an optional small caption above or below. */
export function Chip(props: { x: number; y: number; text: string; caption?: string; captionAbove?: boolean }) {
  const { x, y, text, caption, captionAbove } = props;
  const w = Math.round(monoWidth(text, 12.5) + 24);
  return (
    <g>
      <rect x={x - w / 2} y={y - 11.5} width={w} height="23" rx="11.5" fill={C.chip} stroke={C.chipLine} />
      <text x={x} y={y + 4.3} textAnchor="middle" fontSize="12.5" fontFamily={MONO} fill={C.ink}>{text}</text>
      {caption && (
        <text x={x} y={captionAbove ? y - 20 : y + 29} textAnchor="middle" fontSize="11.5" fill={C.muted}>{caption}</text>
      )}
    </g>
  );
}
