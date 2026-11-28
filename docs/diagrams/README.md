# Diagram generator

The README diagrams are TypeScript + React components (SVG) rendered to PNG with
[`@resvg/resvg-js`](https://github.com/yisibl/resvg-js) — no browser needed.

```
npm install
npm run gen        # writes ../how-it-works.png
```

- `src/kit.tsx` — palette, type scale and SVG primitives (`Figure`, `Card`, `Group`, `Pill`,
  `Bullets`, `Wire`/`orth`, `Chip`). Shared verbatim between idalab and notestack.
- `src/flow.tsx` — the diagram.
- `src/render.tsx` — renders each component to `docs/<name>.png` at 2x and refuses to
  write a PNG whose size isn't exactly `w*2 x h*2` (guards against rotated output).

Every coordinate is hand-placed; there is no auto-layout. Edit a component and re-run
`npm run gen`; commit the regenerated PNGs.

Fonts come from the system (Segoe UI + Consolas on Windows). Keep font stacks to plain
family names: a quoted hyphenated name such as `'SFMono-Regular'` makes resvg discard the
whole stack. Chip widths are computed from the Consolas advance width.
