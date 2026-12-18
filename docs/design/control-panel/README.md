# RSS4 control panel — design preparation

Status: **design mock only.** Nothing in `xmd/` changed. Open `index.html`
in a browser: it is static (no script, no network) and every value is a
placeholder.

## Where it comes from

Design 12 ("Control panel", an industrial HMI look) from the 2D design
previews of another project was set aside there and kept for this one. Here
it restyles the existing `xmd serve` page (`xmd/web/templates/index.html`,
titled RSS4): same content, same order, a different look.

- `index.html`: the mock.
- `panel.css`: the style. Light and dark follow the system setting.

## The look

- **Panels as channels:** each card of the page becomes a numbered panel
  (`CH 01`…), on a 12-column grid.
- **LEDs for state:** green = ok, blinking green = briefs being made,
  red = failed or not found, grey = not fetched yet.
- **A gauge** for the wait until the next briefs.
- **Type:** condensed DIN-like (Bahnschrift, DIN Alternate, Roboto Condensed,
  Arial Narrow), mono for handles and times.
- **Colours:** steel grey panels; blue accent by day, amber by night.

## What each channel maps to

| Mock | Page today (`index.html`) | Data (`xmd/web/status.py`, `app.py`) |
| --- | --- | --- |
| Header: RSS4, This machine / VPS chip, clock, Keys, ↻ | `header`, `.corner`, `.chip`, `.keys`, `/do/refresh` | `remote`, `clock`, `s.keys` (set or not, never the value) |
| CH 01 Briefs: X, Feeds, YouTube, size line, Read | `.brief-card .part` | `s.briefs[kind]`: `at`, `size` (e.g. "~900 lines · 231 pictures") |
| CH 02 Next briefs: gauge, in, at | "Next briefs" part, `<progress>` | `until_next()`: `left` ("2 h 40"), `pct`; `s.next_run`; `s.running` |
| CH 03 Run: last 24 h, since the last brief, daily time | `.actions`, `details.when` | `/do/run` with `window`; the root one-liner from `schedule` |
| CH 04 X to MD: following, last fetch, problems, list, Follow | `section.src-x` | `s.x_list`, `s.x_fetched_at`, `s.x_report` (not found, failed, warnings) |
| CH 05 Feeds: list with kind and state, Subscribe, Fetch now | `section.src-feeds` | `s.feeds` (`kind`, `state`, `ok`, `moved_to`), `/do/feed-add`, `/do/fetch-feeds` |
| CH 06 YouTube: channels, Follow | `section.src-yt` | `s.channels`, feeds of kind youtube from `rss.md`, `/do/yt-add` |

The LED for a source comes from what the page already has: `f.ok` false →
red, a feed or channel never fetched → grey, otherwise green.

## Applying it

- **Templates stay script-free:** the look needs no JavaScript, so the rule
  that templates hold no `<script>` and no `on*=` (and its test) is kept.
- **CSS only, mostly:** `panel.css` uses its own token names (`--fg`,
  `--muted`, `--surface`, `--led-*`); moving it into
  `xmd/web/templates/style.css` means renaming them to the page's (`--ink`,
  `--dim`, `--card`, `--ok`, `--bad`) or the reverse.
- **Small markup additions:** a `.led` span per source row and per brief, the
  channel number in each `h2`, and the gauge in place of `<progress>`
  (keep `<progress>` as the accessible value, or give the gauge
  `role="img"` and an `aria-label`, as the mock does).
- **Gauge value:** the needle needs `--used` set from `until.pct`. With the
  CSP's `style-src 'self'` an inline `style=` attribute is blocked, so either
  emit one of a few classes (`.used-0` … `.used-100` in steps of 5), or keep
  the native `<progress>` styled instead of the needle.
- **Not checked:** contrast of the amber accent in dark mode, and the page on
  a phone (the mock stacks the panels under 40 rem).
