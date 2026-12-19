"""Make the suite runnable from the repository root as well as from bot/.

The bot resolves resources through RES_PATH relative to the working directory,
so pytest.ini's relative default only works when run from bot/. Setting it here
to an absolute path keeps both layouts working; CI (which runs from bot/) uses
the same directory.
"""

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
os.environ["RES_PATH"] = str(REPO_ROOT / "bot" / "res")

# The bot's own modules use flat imports (channel.*, data.*, util.*) - the same
# layout it runs with - so bot/ has to be importable from any working directory.
if str(REPO_ROOT / "bot") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "bot"))
