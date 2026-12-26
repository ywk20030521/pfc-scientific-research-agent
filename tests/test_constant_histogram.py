import runpy
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


RENDERER = Path(__file__).resolve().parents[1] / "skills/pfc-scientific-visualization/scripts/charts/static_render.py"


class ConstantHistogramTest(unittest.TestCase):
    def test_single_radius_has_one_visible_mark_and_correct_units(self):
        render = runpy.run_path(str(RENDERER))["render_chart_spec"]
        spec = {
            "type": "histogram", "value_name": "radius", "unit": "count",
            "display": {"x": {"unit": "m"}},
            "bins": [{"lower": 0.0012, "upper": 0.0012, "count": 3674}],
        }
        svg = ET.fromstring(render(spec))
        self.assertEqual(len(svg.findall("{*}circle")), 1)
        self.assertIn("radius (m)", list(svg.itertext()))
        self.assertIn("3674", list(svg.itertext()))
        spec["bins"][0]["count"] = 0
        self.assertIsNone(render(spec))
        spec["bins"][0].update(upper=0.002, count=12)
        self.assertNotIn("<circle", render(spec))
