"""SaveSync 启动入口:python main.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from savesync.app import main

if __name__ == "__main__":
    sys.exit(main())
