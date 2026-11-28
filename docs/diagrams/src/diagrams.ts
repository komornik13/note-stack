/** Diagrams as Graphviz DOT. Graphviz does the layout; render.tsx rasterizes to PNG.
 *  Classic black-on-white: rounded boxes, thin gray borders, plain edges, chip edge-labels. */

const INK = "#202124", SUB = "#5f6368", BORDER = "#9aa0a6", LINE = "#5f6368", CHIP = "#e9edf1";
const FONT = "Helvetica,Arial,sans-serif";

function box(title: string, lines: string[] = []) {
  const rows = [`<tr><td align="left"><b>${esc(title)}</b></td></tr>`];
  for (const l of lines)
    rows.push(`<tr><td align="left"><font color="${SUB}" point-size="10">${esc(l)}</font></td></tr>`);
  return `<<table border="0" cellborder="0" cellspacing="0" cellpadding="1">${rows.join("")}</table>>`;
}

function chip(text: string) {
  return `<<table border="1" cellborder="0" cellspacing="0" cellpadding="4" bgcolor="${CHIP}" `
    + `color="#c7cdd4" style="rounded"><tr><td><font point-size="10">${esc(text)}</font></td></tr></table>>`;
}

function esc(s: string) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function header(title: string, subtitle: string) {
  return `label=<<table border="0" cellborder="0" cellspacing="0"><tr><td align="left">`
    + `<font point-size="20"><b>${esc(title)}</b></font></td></tr><tr><td align="left">`
    + `<font color="${SUB}" point-size="12">${esc(subtitle)}</font></td></tr>`
    + `<tr><td height="8"></td></tr></table>>;\n  labelloc="t"; labeljust="l";`;
}

export const DIAGRAMS: { name: string; dot: string }[] = [
  {
    name: "how-it-works",
    dot: `digraph {
  rankdir="LR"; compound=true; bgcolor="white"; pad="0.3"; nodesep="0.4"; ranksep="1.0"; fontname="${FONT}";
  node [shape=box, style="rounded,filled", fillcolor="white", color="${BORDER}", penwidth="1.1",
        fontname="${FONT}", fontsize="11", fontcolor="${INK}", margin="0.22,0.14"];
  edge [fontname="${FONT}", fontsize="10", color="${LINE}", arrowsize="0.8", penwidth="1.1"];
  ${header("notestack", "agents in a swarm share findings through one shared note board")}

  subgraph cluster_swarm {
    label=<<b>swarm</b>  <font color="${SUB}" point-size="10">parallel agents, any model</font>>;
    labeljust="l"; labelloc="t"; style="rounded,filled"; fillcolor="#f6f7f8"; color="#c7cdd4"; margin="14";
    a [label=${box("agent A", ["worker · haiku"])}];
    b [label=${box("agent B", ["worker · haiku"])}];
    c [label=${box("agent C", ["worker · haiku"])}];
    a -> b -> c [style=invis];
  }

  board [label=${box("note board", ["SQLite — WAL", "subjects, claims (20-min TTL),", "cursors, FTS search"])}];
  orch  [label=${box("orchestrator", ["assigns board + author", "spawns workers,", "note_board overview"])}];

  b -> board [ltail=cluster_swarm, label=${chip("note_post · claim")}];
  board -> b [lhead=cluster_swarm, label=${chip("note_inbox + push")}, style=dashed, constraint=false];
  board -> orch [label=${chip("note_board")}];
}`,
  },
];
