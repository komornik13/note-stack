# Diagram generator

The README diagrams are written as [Graphviz](https://graphviz.org) DOT and rendered to PNG —
layout by Graphviz ([`@viz-js/viz`](https://github.com/mdaines/viz-js), a WASM build, no system
binary), rasterized by [`@resvg/resvg-js`](https://github.com/yisibl/resvg-js). No browser.

```
npm install
npm run gen        # writes ../*.png
```

- `src/diagrams.ts` — the diagrams as DOT, with small helpers for titled boxes and chip edge labels.
- `src/render.tsx` — runs Graphviz, then resvg, writing `docs/<name>.png` at 2x.

Edit a DOT string in `diagrams.ts` and re-run `npm run gen`; commit the regenerated PNGs.
