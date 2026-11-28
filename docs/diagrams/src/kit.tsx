/** Classic black-on-white block-diagram primitives for the README figures.
 *  Thin gray borders, plain arrows, no gradients or color accents. */
import React from "react";

export const C = {
  bg: "#ffffff",
  ink: "#202124",   // titles / strong text
  sub: "#5f6368",   // secondary text
  line: "#5f6368",  // connectors + arrowheads
  border: "#9aa0a6",
  rule: "#e3e3e3",
  fill: "#ffffff",
  fill2: "#f6f7f8", // grouping container
  chip: "#e9edf1", // connector label background (darker than the canvas)
  chipLine: "#c7cdd4",
};

export const FONT = "'Helvetica Neue', Helvetica, Arial, 'Segoe UI', sans-serif";
export const MONO = "'SFMono-Regular', 'Consolas', 'Cascadia Code', ui-monospace, monospace";

export function Panel(props: { w: number; h: number; title: string; subtitle?: string; children: React.ReactNode }) {
  const { w, h, title, subtitle, children } = props;
  return (
    <svg xmlns="http://www.w3.org/2000/svg" width={w} height={h} viewBox={`0 0 ${w} ${h}`} fontFamily={FONT}>
      <defs>
        <marker id="ah" markerWidth="12" markerHeight="12" refX="8" refY="4" orient="auto" markerUnits="userSpaceOnUse">
          <path d="M0,0 L9,4 L0,8 Z" fill={C.line} />
        </marker>
      </defs>
      <rect x="0.5" y="0.5" width={w - 1} height={h - 1} rx="6" fill={C.bg} stroke={C.rule} />
      <text x="28" y="40" fontSize="20" fontWeight="700" fill={C.ink}>{title}</text>
      {subtitle && <text x="28" y="61" fontSize="13" fill={C.sub}>{subtitle}</text>}
      <line x1="28" y1="78" x2={w - 28} y2="78" stroke={C.rule} />
      {children}
    </svg>
  );
}

export function Node(props: {
  x: number; y: number; w: number; h: number; title: string; sub?: string; lines?: string[]; mono?: boolean; fill?: string;
}) {
  const { x, y, w, h, title, sub, lines = [], mono, fill = C.fill } = props;
  const ty = y + (sub ? 67 : 46);
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx="4" fill={fill} stroke={C.border} strokeWidth="1.2" />
      <text x={x + 16} y={y + 27} fontSize="15" fontWeight="700" fill={C.ink}>{title}</text>
      {sub && <text x={x + 16} y={y + 45} fontSize="12" fill={C.sub} fontStyle="italic">{sub}</text>}
      {lines.map((ln, i) => (
        <text key={i} x={x + 16} y={ty + i * 19} fontSize="12.5" fill={C.sub} fontFamily={mono ? MONO : FONT}>{ln}</text>
      ))}
    </g>
  );
}

export function Link(props: { x1: number; x2: number; y: number; label?: string; dir?: "r" | "l"; dashed?: boolean }) {
  const { x1, x2, y, label, dir = "r", dashed } = props;
  return (
    <g>
      <line x1={x1} y1={y} x2={x2} y2={y} stroke={C.line} strokeWidth="1.3" strokeDasharray={dashed ? "5 4" : undefined}
            markerEnd={dir === "r" ? "url(#ah)" : undefined} markerStart={dir === "l" ? "url(#ah)" : undefined} />
      {label && <Label x={(x1 + x2) / 2} y={y} text={label} />}
    </g>
  );
}

export function Curve(props: { x1: number; x2: number; y: number; dip: number; label?: string; dashed?: boolean }) {
  const { x1, x2, y, dip, label, dashed = true } = props;
  return (
    <g>
      <path d={`M ${x1} ${y} C ${x1} ${y + dip}, ${x2} ${y + dip}, ${x2} ${y}`} fill="none" stroke={C.line}
            strokeWidth="1.3" strokeDasharray={dashed ? "5 4" : undefined} markerEnd="url(#ah)" />
      {label && <Label x={(x1 + x2) / 2} y={y + dip} text={label} />}
    </g>
  );
}

/** A label chip sitting on a connector: light-gray fill + thin border so it reads on the canvas. */
export function Label(props: { x: number; y: number; text: string }) {
  const { x, y, text } = props;
  const w = text.length * 7.1 + 18;
  return (
    <g>
      <rect x={x - w / 2} y={y - 12} width={w} height="24" rx="5" fill={C.chip} stroke={C.chipLine} />
      <text x={x} y={y + 4.5} fontSize="12.5" textAnchor="middle" fill={C.ink} fontFamily={MONO}>{text}</text>
    </g>
  );
}
