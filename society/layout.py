"""The drawn map of a society: plot positions taken from the surveyor's PDF."""
import json
from functools import lru_cache
from pathlib import Path

from .models import Plot

LAYOUT_FILE = Path(__file__).resolve().parent / "layouts" / "malik_lal_din.json"
STATUS_COLORS = {"booked": "#2563eb", "sold": "#1e293b", "reserved": "#ec4899"}


@lru_cache
def load_layout():
    return json.loads(LAYOUT_FILE.read_text(encoding="utf-8"))


def drawn_map(society):
    """Data for the SVG map, or None when this society has no drawing."""
    if not society or load_layout()["society"].lower() not in society.name.lower():
        return None
    layout = load_layout()
    saved = {p.plot_number: p for p in Plot.objects.filter(block__phase__society=society)}
    plots = []
    for item in layout["plots"]:
        plot = saved.get(item["n"])
        color = STATUS_COLORS.get(plot.status, item["color"]) if plot else "#d1d5db"
        plots.append({
            **item, "plot": plot, "color": color,
            "text": "#fff" if plot and plot.status in ("booked", "sold") else "#111",
            "cx": round(item["x"] + item["w"] / 2, 1), "cy": round(item["y"] + item["h"] / 2 + 2.3, 1),
        })
    return {"plots": plots, "shapes": layout["shapes"], "cable": layout["cable"]}
