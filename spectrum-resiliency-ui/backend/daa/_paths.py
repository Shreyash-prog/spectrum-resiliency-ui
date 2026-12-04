"""Spectrum One integration: where DAA's non-code assets live (static UI, vendored JS, scripts).

DAA originally resolved these as <package>/../static. In the unified tree the package is
backend/daa and the assets are kept, unchanged, under backend/daa_home/.
"""
import os
from pathlib import Path

BUNDLED_HOME = Path(__file__).resolve().parent.parent / "daa_home"            # the assets shipped inside this tree
DAA_HOME = Path(os.environ.get("DAA_HOME", BUNDLED_HOME))
STATIC = DAA_HOME / "static"
BUNDLED_STATIC = BUNDLED_HOME / "static"
# On the real server DAA_HOME comes from the DAA settings file and can point at an old install that has no vendor/ folder: the report builder then failed with
# "missing echarts.min.js" and the agent fell back to a chart-less page. The shipped copy of the charting libraries is used when the configured folder lacks them.
if not (STATIC / "vendor" / "echarts.min.js").exists() and (BUNDLED_STATIC / "vendor" / "echarts.min.js").exists():
    STATIC = BUNDLED_STATIC


def static_path(*parts: str) -> Path:
    """An asset under static/, from the configured folder, else from the copy shipped with this tree."""
    p = STATIC.joinpath(*parts)
    return p if p.exists() else BUNDLED_STATIC.joinpath(*parts)
