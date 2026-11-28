# Diagram generator

The README diagrams are TypeScript + React components (SVG) rendered to PNG with
[`@resvg/resvg-js`](https://github.com/yisibl/resvg-js) — no browser needed.

```
npm install
npm run gen        # writes ../how-it-works.png
```

- `src/kit.tsx` — palette and SVG primitives (panel, node, arrows, labels).
- `src/flow.tsx` — the diagrams.
- `src/render.tsx` — renders each component to `docs/<name>.png` at 2x.

Edit a component and re-run `npm run gen`; commit the regenerated PNGs.
