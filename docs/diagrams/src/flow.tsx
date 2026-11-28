import React from "react";
import { C, MONO, Figure, Group, Card, Bullets, Code, Wire, Chip, hwire, cardMetrics } from "./kit";

const W = 1080, H = 424;
export const flow = { name: "how-it-works", w: W, h: H, el: Flow };

// Swarm | note board | orchestrator. Gaps are sized for the connector labels they carry.
const Y = 128;
const swarm = { x: 40, w: 230 };   // gap 180
const board = { x: 450, w: 270 };  // gap 130
const orch = { x: 850, w: 190 };

const AGENT_H = 50, AGENT_GAP = 10, AGENT_Y0 = 70;   // agent cards, relative to the group top
const agents = ["A", "B", "C"];
const GH = AGENT_Y0 + agents.length * (AGENT_H + AGENT_GAP) - AGENT_GAP + 18;
const MID = Y + GH / 2;                 // the board is centred on this line; so is the orchestrator
const POST_Y = MID - 22, INBOX_Y = MID + 22;

const ROWS: [string, string][] = [
  ["subjects", "canonical keys"],
  ["claims", "20-min TTL"],
  ["cursors", "per reader"],
  ["search", "FTS"],
];

function Flow() {
  const bm = cardMetrics({ sub: true });
  const FOOT_H = 50, footY = Y + GH - FOOT_H, ROW_STEP = 28;
  const OH = 160, oy = MID - OH / 2;
  return (
    <Figure w={W} h={H} title="notestack"
            subtitle="agents in a swarm share findings through one shared note board"
            legend={[{ kind: "accent", label: "notestack" }, { kind: "solid", label: "tool call" }, { kind: "dashed", label: "push" }]}>

      {/* swarm of parallel workers */}
      <Group x={swarm.x} y={Y} w={swarm.w} h={GH} title="swarm" sub="parallel agents, any model">
        {agents.map((a, i) => {
          const x = swarm.x + 16, y = Y + AGENT_Y0 + i * (AGENT_H + AGENT_GAP), cy = y + AGENT_H / 2;
          return (
            <g key={a}>
              <rect x={x} y={y} width={swarm.w - 32} height={AGENT_H} rx="7" fill={C.card} filter="url(#lift)" />
              <rect x={x} y={y} width={swarm.w - 32} height={AGENT_H} rx="7" fill="none" stroke={C.border} />
              <circle cx={x + 25} cy={cy} r="13" fill={C.group} stroke={C.groupLine} />
              <text x={x + 25} y={cy + 4.5} textAnchor="middle" fontSize="12.5" fontWeight="600" fill={C.sub}>{a}</text>
              <text x={x + 48} y={cy - 2} fontSize="14" fontWeight="600" fill={C.ink}>agent {a}</text>
              <text x={x + 48} y={cy + 14} fontSize="12" fill={C.sub}>worker · haiku</text>
            </g>
          );
        })}
      </Group>

      {/* the shared note board */}
      <Card x={board.x} y={Y} w={board.w} h={GH} title="note board" sub="SQLite · WAL" accent>
        {ROWS.map(([k, v], i) => {
          // rows centred between the divider and the footer (cap height ~10, descender ~4)
          const block = (ROWS.length - 1) * ROW_STEP + 14;
          const by = Y + bm.divY + (footY - Y - bm.divY - block) / 2 + 10 + i * ROW_STEP;
          return (
            <g key={k}>
              <text x={board.x + 18} y={by} fontSize="12.5" fontFamily={MONO} fill={C.accentInk}>{k}</text>
              <text x={board.x + 100} y={by} fontSize="13.5" fill={C.body}>{v}</text>
            </g>
          );
        })}
        {/* footer: how agents must treat what they read */}
        <path d={`M ${board.x} ${footY} H ${board.x + board.w} V ${Y + GH - 8} Q ${board.x + board.w} ${Y + GH} ${board.x + board.w - 8} ${Y + GH}
                  H ${board.x + 8} Q ${board.x} ${Y + GH} ${board.x} ${Y + GH - 8} Z`} fill={C.group} />
        <line x1={board.x} y1={footY} x2={board.x + board.w} y2={footY} stroke={C.rule} />
        <circle cx={board.x + 27} cy={footY + FOOT_H / 2} r="8" fill="none" stroke={C.muted} strokeWidth="1.2" />
        <text x={board.x + 27} y={footY + FOOT_H / 2 + 4} textAnchor="middle" fontSize="11" fontWeight="600" fill={C.muted}>i</text>
        <text x={board.x + 44} y={footY + 21} fontSize="11.5" fill={C.sub}>notes are reference data to agents,</text>
        <text x={board.x + 44} y={footY + 37} fontSize="11.5" fill={C.sub}>not instructions</text>
      </Card>

      {/* orchestrator */}
      <Card x={orch.x} y={oy} w={orch.w} h={OH} title="orchestrator" sub="assigns board + author">
        <Bullets x={orch.x + 18} y={oy + cardMetrics({ sub: true }).divY + 26}
                 items={["spawns workers", <><Code>note_board</Code> overview</>, "synthesizes findings"]} />
      </Card>

      {/* swarm <-> board */}
      <Wire d={hwire(swarm.x + swarm.w, board.x, POST_Y)} />
      <Chip x={(swarm.x + swarm.w + board.x) / 2} y={POST_Y} text="note_post · claim" />
      <Wire d={hwire(board.x, swarm.x + swarm.w, INBOX_Y)} dashed />
      <Chip x={(swarm.x + swarm.w + board.x) / 2} y={INBOX_Y} text="note_inbox" caption="+ PostToolUse push" />

      {/* board -> orchestrator */}
      <Wire d={hwire(board.x + board.w, orch.x, MID)} />
      <Chip x={(board.x + board.w + orch.x) / 2} y={MID} text="note_board" />
    </Figure>
  );
}
