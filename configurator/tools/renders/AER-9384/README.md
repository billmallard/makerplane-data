# DSC3 (AER-9384, makerplane-data#501): the options list, before and after

The moving map's properties panel as the real editor draws it, over the dev
schema (pyEfis `e7ce475`, which carries DSC2's groups and tiers, pyEfis#1117).
The design sets `range_nm: 20` and a custom `road_color`, so the changed
filter and the colour note have something to show.

| File | What it shows |
|---|---|
| `overview_before_after.png` | Left, `origin/dev`: all 93 options in one flat list (4673 px). Right, this branch: the 12 basic options in five open sections. Both scaled to 50 %. |
| `after_views.png` | This branch at 1:1, left to right: as it opens, Show all (Layers opened), a search for a word of an option's help ("victor"), the Range help card, the Changed filter, a search for "colour" with the theme notes. |
| `preview_before_after.png` | The instrument preview with nothing selected, before and after: pixel-identical (PIL `ImageChops.difference(...).getbbox()` is `None`). |
| `before_*.png`, `after_*.png` | The single captures the composites are made from. |

## Regenerate

```bash
export PW=/path/to/playwright CHROME=/path/to/chrome-headless-shell
git worktree add /tmp/before origin/dev
PUBLIC=/tmp/before/configurator/public node tools/options_list_capture.mjs /tmp/cap/before panel canvas
node tools/options_list_capture.mjs /tmp/cap/after
```

The composites are the captures pasted side by side with a caption row
(PIL); the overview halves both panels with a Lanczos filter.
