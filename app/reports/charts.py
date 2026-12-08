"""Server-rendered inline SVG for the RPT-5 bar chart. No JavaScript; the table holds the same numbers."""

_BAR = 40
_GAP = 16
_PLOT_HEIGHT = 220
_TOP = 24      # room for the total above the tallest bar
_BOTTOM = 28   # room for the month label


def visit_volume_chart(months):
    """Stacked bars per month: established visits at the bottom, new-patient visits on top."""
    peak = max((month["total"] for month in months), default=0)
    if not peak:
        return None
    bars = []
    for index, month in enumerate(months):
        x = _GAP + index * (_BAR + _GAP)
        established = round(_PLOT_HEIGHT * month["established"] / peak, 1)
        new = round(_PLOT_HEIGHT * month["new"] / peak, 1)
        base = _TOP + _PLOT_HEIGHT
        bars.append({
            "x": x,
            "center": x + _BAR / 2,
            "established_y": base - established,
            "established_height": established,
            "new_y": base - established - new,
            "new_height": new,
            "label_y": base - established - new - 6,
            "month": month["month"],
            "total": month["total"],
            "new": month["new"],
            "established": month["established"],
        })
    return {
        "bars": bars,
        "bar_width": _BAR,
        "width": _GAP + len(months) * (_BAR + _GAP),
        "height": _TOP + _PLOT_HEIGHT + _BOTTOM,
        "axis_y": _TOP + _PLOT_HEIGHT,
        "month_y": _TOP + _PLOT_HEIGHT + 20,
    }
