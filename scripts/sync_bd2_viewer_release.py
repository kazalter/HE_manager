"""Import the public BD2 L2D Viewer release into an HE Manager library."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.services.bd2_release import main


if __name__ == "__main__":
    main()
