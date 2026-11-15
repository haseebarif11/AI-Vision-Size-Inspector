"""Write the synthetic scenes used by the studio sample picker.

These files are for exercising the pipeline. They are not photographs and
they are not a real-world accuracy set.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.synthetic_images import write_samples


def main() -> None:
    written = write_samples(ROOT / "data" / "samples")
    for path in written:
        print(path)


if __name__ == "__main__":
    main()
