/** Render the notestack README diagram(s) to PNG under docs/. `npm run gen`. */
import { writeFileSync } from "node:fs";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Resvg } from "@resvg/resvg-js";
import { flow } from "./flow";

const OUT = new URL("../../", import.meta.url); // -> notestack/docs/
const SCALE = 2;

for (const d of [flow]) {
  const svg = renderToStaticMarkup(React.createElement(d.el));
  const resvg = new Resvg(svg, {
    fitTo: { mode: "width", value: d.w * SCALE },
    font: { loadSystemFonts: true },
    background: "transparent",
  });
  const png = resvg.render().asPng();
  writeFileSync(new URL(`${d.name}.png`, OUT), png);
  console.log(`wrote docs/${d.name}.png  (${d.w}x${d.h} @${SCALE}x, ${(png.length / 1024).toFixed(1)} KiB)`);
}
