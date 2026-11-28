/** Render each Graphviz DOT diagram to a PNG under docs/.
 *  Layout: Graphviz (@viz-js/viz, WASM). Rasterize: @resvg/resvg-js. `npm run gen`. */
import { writeFileSync } from "node:fs";
import { instance } from "@viz-js/viz";
import { Resvg } from "@resvg/resvg-js";
import { DIAGRAMS } from "./diagrams";

const OUT = new URL("../../", import.meta.url); // -> docs/
const SCALE = 2;

const viz = await instance();

for (const d of DIAGRAMS) {
  const svg = viz.renderString(d.dot, { format: "svg" });
  const resvg = new Resvg(svg, { fitTo: { mode: "zoom", value: SCALE }, font: { loadSystemFonts: true } });
  const png = resvg.render().asPng();
  writeFileSync(new URL(`${d.name}.png`, OUT), png);
  console.log(`wrote docs/${d.name}.png  (${(png.length / 1024).toFixed(1)} KiB)`);
}
