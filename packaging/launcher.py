"""PyInstaller entry script for the Windows single-file executable."""

import multiprocessing
import sys

from zhixue_scores.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())