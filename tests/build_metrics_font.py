"""Build the small display-numeral subset, retaining Cascadia's outlines.

Requires fonttools for this one-time build, not for running the app.
Usage: python tests/build_metrics_font.py path/to/CascadiaCode.ttf
Source and license: static/fonts/README.md and OFL.txt.
"""
from array import array
from pathlib import Path
import sys

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.ttProgram import Program
from fontTools.ttLib.tables._g_l_y_f import GlyphCoordinates
from fontTools.varLib.instancer import instantiateVariableFont


def main():
    font = instantiateVariableFont(TTFont(sys.argv[1]), {"wght": 400})
    zero = font["glyf"][font.getBestCmap()[ord("0")]]
    assert not zero.isComposite() and zero.numberOfContours == 3
    contours = []
    start = 0
    for end in zero.endPtsOfContours:
        points = zero.coordinates[start:end + 1]
        xs, ys = zip(*points)
        contours.append((start, end, (max(xs) - min(xs)) * (max(ys) - min(ys))))
        start = end + 1
    dot = min(contours, key=lambda contour: contour[2])
    assert dot[2] < max(contour[2] for contour in contours) / 5
    coordinates, flags, endpoints = [], [], []
    for start, end, area in contours:
        if (start, end, area) == dot:
            continue
        coordinates.extend(zero.coordinates[start:end + 1])
        flags.extend(zero.flags[start:end + 1])
        endpoints.append(len(coordinates) - 1)
    zero.coordinates = GlyphCoordinates(coordinates)
    zero.flags = array("B", flags)
    zero.endPtsOfContours = endpoints
    zero.numberOfContours = 2
    zero.program = Program()  # Original hints refer to the removed dot points.
    zero.program.fromBytecode([])
    options = subset.Options()
    options.layout_features = []
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6, 13, 14, 16, 17]
    subsetter = subset.Subsetter(options=options)
    subsetter.populate(text="0123456789%+−-., ")
    subsetter.subset(font)
    names = {1: "Cloneardo Metrics", 2: "Regular", 3: "Cloneardo Metrics Regular 1.0",
             4: "Cloneardo Metrics Regular", 6: "CloneardoMetrics-Regular",
             16: "Cloneardo Metrics", 17: "Regular"}
    for record in font["name"].names:
        if record.nameID in names:
            record.string = names[record.nameID].encode(record.getEncoding())
    target = Path(__file__).resolve().parents[1] / "static/fonts/cloneardo-metrics.ttf"
    font.save(target)
    verified = TTFont(target)
    assert verified["glyf"][verified.getBestCmap()[48]].numberOfContours == 2
    print(f"Saved plain-zero numeral font ({target.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
