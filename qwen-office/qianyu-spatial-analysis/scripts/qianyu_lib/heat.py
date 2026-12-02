"""A shared sequential scale for count-based spatial overlays."""
from __future__ import annotations

# The same hue order is used for numeric road lines and grid fills.
# Use ochre for the yellow band so thin lines stay visible on light basemaps.
_COLORS = ('#23834B', '#73A12F', '#B58C15', '#D65B21', '#B7243D')
ZERO_COLOR = '#b9c6d5'
MISSING_COLOR = '#66778e'


def make_scale(values, label, unit=''):
    zero = missing = False
    positives = []
    for value in values:
        if type(value) is not int or value < 0:
            missing = True
        elif value == 0:
            zero = True
        else:
            positives.append(value)
    bins = [{'lo': 0, 'hi': 0, 'color': ZERO_COLOR}] if zero else []
    if positives:
        positives.sort()
        # Quantiles keep typical values legible when a few locations have large
        # counts. Equal counts always stay together; collapse redundant breaks.
        n = len(positives)
        maximum = positives[-1]
        ends = sorted({positives[(n * i - 1) // 5] for i in range(1, 5)} | {maximum})
        lo = positives[0]
        for i, hi in enumerate(ends):
            color_index = (i * 4) // (len(ends) - 1) if len(ends) > 1 else 2
            bins.append({'lo': lo, 'hi': hi, 'color': _COLORS[color_index]})
            lo = hi + 1
    return {'label': label, 'unit': unit, 'bins': bins, 'missing': missing}


def heat_color(value, scale):
    if type(value) is not int or value < 0:
        return MISSING_COLOR
    for band in scale['bins']:
        if band['lo'] <= value <= band['hi']:
            return band['color']
    return MISSING_COLOR
