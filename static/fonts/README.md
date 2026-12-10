# Display numerals

`cloneardo-metrics.ttf` is a small, renamed derivative of Cascadia Code (regular,
weight 400). Cascadia Code and Cascadia Mono share their numeral designs. The
display subset retains the original numeral outlines and spacing, removing only
the zero's inner dot contour. It is retained as an unused historical asset. The current interface does not
load it; counts, percentages and other text use the system sans-serif font stack.

Source: [Google Fonts' Cascadia Code distribution](https://github.com/google/fonts/tree/main/ofl/cascadiacode),
`CascadiaCode[wght].ttf`, downloaded 2026-11-06. Upstream source revision reported
in that distribution's metadata: `56bcca3f2c1e4cb19458954f0e2bb4635960df91`.
Copyright Microsoft Corporation. The derivative remains under the SIL Open Font
License 1.1; see [OFL.txt](OFL.txt). The font was renamed to respect the reserved
font name.

Rebuild with `python tests/build_metrics_font.py path/to/CascadiaCode.ttf` using
FontTools. No additional runtime dependency or external font request is needed.
