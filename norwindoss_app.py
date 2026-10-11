"""PyInstaller entry point: NorwinDoss.exe (settings window; `--agent` runs the companion)."""
import sys

from norwindoss.launcher import main

if __name__ == "__main__":
    sys.exit(main())
