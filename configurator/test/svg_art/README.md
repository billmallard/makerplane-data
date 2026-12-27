# The SVG converter corpus (INS15)

The test of `public/svg_art.js`, the configurator's SVG face converter
(pyEfis `docs/instrument_art_spec.md` sections 2 and 9). `manifest.json` lists
every case; `test/svg_art.test.mjs` runs them, and
`tools/svg_art_roundtrip.mjs` puts every accepted case into a description for
the configurator's validator and evaluator and, in CI, pyEfis dev's validator.

Each case is an `.svg` input and either

- **accept**: its expected `canvas`, `art` (each number within 0.01, a curve's
  `d` token by token), font `substitutions` and `texts` count, in the `.json`
  beside it (requirements INSA-SUB-001 and INSA-SUB-003); or
- **refuse**: the `rules` it is refused under and no other, the converter
  `checks` that refuse it, and the `elements` the refusal names
  (INSA-SUB-002). The test also runs each refused case with its checks
  turned off and requires it then not to be refused as listed: no case
  passes without its check.

`row` says which row of the spec's section 2 table a case holds. Every check
and every rule is held by at least one refused case (the test fails
otherwise).

## Where the expected values come from

- `accept/*.json`: **worked by hand** from the SVG, before the converter ran,
  and not edited to match it. Arcs: SVG 1.1 appendix F.6.5 by hand, the
  control points at 0.5523 of the radius for a 90 degree segment.
- `faces/*.json`: written by the converter, then checked against the INS12
  prototype (pyEfis `aer-8331/ins12-prototype-pd`,
  `ins12_prototype/svg2art.py`), an independent implementation in Python: every
  element, path command and number is identical. The one difference is
  `weight: bold` on the Badseed face's 24 bold texts, which the prototype did
  not have.

## Provenance

Under pyEfis `docs/instrument_art_spec.md`, "Provenance of instrument art":

| Files | Source | Licence |
|---|---|---|
| `accept/`, `refuse/` | Our own work, written for this corpus | AGPL-3.0-or-later, as the tests around them |
| `faces/badseed_altimeter.svg` | [Altimeter.svg](https://commons.wikimedia.org/wiki/File:Altimeter.svg), by Badseed, Wikimedia Commons, unmodified (sha1 `019e5eca98cefd7ec57dc54252fe475dc1480f9b`, Commons' own) | public domain |
| `faces/badseed_altimeter_b6_removed.svg` | The same file with the three elements B6 refuses deleted (`path2594`, `path1971`, `rect6449`), as a builder would | public domain |
| `faces/bsayusd_three_pointer_altimeter.svg` | [3-Pointer Altimeter.svg](https://commons.wikimedia.org/wiki/File:3-Pointer_Altimeter.svg), by Bsayusd, Wikimedia Commons, unmodified (sha1 `3c99b69fe4c58c97aa0bfaf4da5a083b58cb4b5d`) | public domain |

The over-2-MiB case is not committed: the test makes it by padding
`accept/viewbox_origin.svg` with a comment. The large `b5_*` inputs were
written by the same Python as the rest (a repeated `h0.01`, nested `use`).
