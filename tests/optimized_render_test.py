"""The optimized renderer must escape cloud-supplied strings.

src/lambda_function_optimized.py is not built by buildspec.yml, but
deploy-optimized.sh pushes it straight over the production function, so it
renders on the same origin as the dashboard's owner token. It builds its page
with jinja2.Template(), which defaults to autoescape=False; this pins the
autoescape on and pins that the values which only look like markup to a reader
- the ISO timestamp in a JS string literal, the date slices - still come out
unchanged.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# The module under test imports pylamarzocco at import time, which is a
# production dependency installed by buildspec.yml rather than something present
# on a development machine. Skip rather than error when it is absent: an
# ImportError here aborts collection for the whole suite, which is how this file
# turned a green run red and hid the result it exists to report. statistics_test
# has the same dependency and still fails this way; that is pre-existing, and
# worth fixing the same way separately.
try:
    import lambda_function_optimized
except ModuleNotFoundError as exc:  # pragma: no cover - environment dependent
    lambda_function_optimized = None
    _MISSING = exc.name
else:
    _MISSING = None


def _render(name, image_url, scale_name):
    data = {
        "machine_info": {
            "name": name,
            "model": "Linea Mini",
            "serial_number": "LM-1",
            "connected": True,
            "image_url": image_url,
        },
        "status": {
            "power_on": True,
            "mode": "BrewMode",
            "coffee_boiler_temp": 203,
            "coffee_boiler_ready": True,
            "coffee_boiler_range": "200-205F",
            "steam_boiler_status": "READY",
            "scale_connected": True,
            "scale_battery": 88,
            "scale_name": scale_name,
        },
        "statistics": {
            "total_shots": 1234,
            "total_flushes": 56,
            "last_cleaning": "2026-11-01T10:00:00+00:00",
        },
        "brewing": {
            "pre_brewing_mode": "PreBrew",
            "dose_mode": "PulsesType",
            "dose_1": 18,
            "dose_2": 20,
        },
        "maintenance": {"cleaning_status": "READY", "firmware_update_required": False},
        "timestamp": "2026-11-13T09:15:30.123456+00:00",
    }
    dashboard = object.__new__(lambda_function_optimized.LaMarzoccoDashboard)
    return lambda_function_optimized.LaMarzoccoDashboard.generate_dashboard_html(dashboard, data)


@unittest.skipIf(lambda_function_optimized is None,
                 "needs the %s production dependency" % _MISSING)
class OptimizedRenderTest(unittest.TestCase):
    def test_cloud_strings_cannot_inject_markup(self):
        html = _render(
            name="<script>alert(1)</script>",
            image_url='/x.png" onerror="alert(1)',
            scale_name="Acaia <b>Lunar</b>",
        )
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn('onerror="alert(1)', html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("&lt;b&gt;Lunar&lt;/b&gt;", html)

    def test_benign_values_render_unchanged(self):
        html = _render(name="Linea Mini", image_url="/machine.png", scale_name="Acaia Lunar")
        self.assertIn("<h2>Linea Mini</h2>", html)
        self.assertIn('<img src="/machine.png"', html)
        self.assertIn("Acaia Lunar", html)
        self.assertIn("1234", html)
        # The timestamp is interpolated into a JS string literal and into the
        # footer. HTML entities are not decoded inside <script>, so escaping
        # here would silently break the local-time conversion.
        self.assertIn("const utcTime = '2026-11-13T09:15:30.123456+00:00';", html)
        self.assertIn("2026-11-13 09:15:30 UTC", html)
        self.assertIn("2026-11-01", html)


if __name__ == "__main__":
    unittest.main()
