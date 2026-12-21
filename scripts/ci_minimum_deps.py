"""Install the lowest direct dependency set supported by this Python interpreter."""
from __future__ import annotations

from importlib import metadata
import subprocess
import sys


MINIMUMS = {
    (3, 11): (
        "numpy==1.26.4",
        "Pillow==10.0.0",
        "jsonschema==4.21.0",
        "PyYAML==6.0",
    ),
    (3, 12): (
        "numpy==1.26.4",
        "Pillow==10.1.0",
        "jsonschema==4.21.0",
        "PyYAML==6.0.1",
    ),
    (3, 13): (
        "numpy==2.1.0",
        "Pillow==11.0.0",
        "jsonschema==4.21.0",
        "PyYAML==6.0.2",
    ),
}


def main() -> int:
    version = sys.version_info[:2]
    try:
        requirements = MINIMUMS[version]
    except KeyError:
        raise SystemExit(f"Unsupported Python {version[0]}.{version[1]}")
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--force-reinstall",
            *requirements,
        ],
        check=True,
    )
    expected = {item.split("==", 1)[0]: item.split("==", 1)[1] for item in requirements}
    for package, wanted in expected.items():
        actual = metadata.version(package)
        if actual != wanted:
            raise SystemExit(f"Dependency check failed for {package}")
    print(f"Minimum dependency set verified for Python {version[0]}.{version[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
