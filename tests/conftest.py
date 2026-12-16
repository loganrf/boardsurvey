import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The build tool and the plugin are not installed packages. Import them from the tree.
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "package" / "plugins"))
