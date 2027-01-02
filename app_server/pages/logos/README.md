# Detector belt logos

Logos for the scrolling "Suitable for" belt on the home page. Each belt item in `home.html`
has a `data-logo="<name>"`; the page loads `<name>.svg`, or `<name>.png` if there is no SVG.
Use a transparent background.

| File | Shown for |
|---|---|
| `gptzero.png` | GPTZero |
| `aiseo.png` | AISEO |
| `writefull.png` | Writefull |
| `turnitin.png` | Turnitin |

Content at Scale is shown as styled text (no `data-logo`). To use its logo, add
`data-logo="content-at-scale"` to both of its belt items and save `content-at-scale.png` here.

- Any colours are fine: the page turns every logo white in dark mode and near-black in light mode.
- A wide wordmark works best. The logo is shown 1.9rem tall, at its own width.
- Until a file is added, the belt shows that company's name as styled text.
- These are other companies' trademarks. Use files from their official press or brand pages,
  and check their brand guidelines allow this use.
