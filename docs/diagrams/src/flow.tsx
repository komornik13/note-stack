import React from "react";
import { C, Panel, Node, Link, Curve, MONO } from "./kit";

export const flow = { name: "how-it-works", w: 1060, h: 400, el: Flow };

function Flow() {
  const gx = 30, gy = 100, gw = 270;
  const chipH = 58, chipGap = 11, chipY0 = gy + 42;
  const agents = ["agent A", "agent B", "agent C"];
  const gH = chipY0 - gy + agents.length * (chipH + chipGap) - chipGap + 14;

  const bx = 430, by = 140, bw = 250, bh = 180;
  return (
    <Panel w={1060} h={400} title="notestack"
           subtitle="agents in a swarm share findings through one shared note board">
      {/* swarm container */}
      <rect x={gx} y={gy} width={gw} height={gH} rx="4" fill={C.fill2} stroke={C.border} strokeWidth="1.2" />
      <text x={gx + 16} y={gy + 27} fontSize="14" fontWeight="700" fill={C.ink}>swarm</text>
      <text x={gx + 86} y={gy + 27} fontSize="12" fill={C.sub}>parallel agents, any model</text>
      {agents.map((t, i) => (
        <Node key={i} x={gx + 16} y={chipY0 + i * (chipH + chipGap)} w={gw - 32} h={chipH}
              title={t} sub="worker · haiku" />
      ))}

      {/* note board */}
      <Node x={bx} y={by} w={bw} h={bh} title="note board" sub="SQLite — WAL"
            lines={["subjects (canonical),", "claims (20-min TTL),", "cursors, FTS search"]} />
      <text x={bx + 16} y={by + bh - 16} fontSize="11.5" fill={C.sub} fontFamily={MONO}>reference data,</text>
      <text x={bx + 16} y={by + bh - 1} fontSize="11.5" fill={C.sub} fontFamily={MONO}>not instructions</text>

      {/* orchestrator */}
      <Node x={790} y={158} w={240} h={140} title="orchestrator" sub="assigns board + author"
            lines={["spawns workers,", "note_board overview,", "synthesizes findings"]} />

      {/* edges */}
      <Link x1={gx + gw} x2={bx} y={by + 36} label="note_post · claim" />
      <Curve x1={bx} x2={gx + gw} y={by + bh - 20} dip={44} label="note_inbox + push hook" />
      <Link x1={bx + bw} x2={790} y={by + 70} label="note_board" />
    </Panel>
  );
}
