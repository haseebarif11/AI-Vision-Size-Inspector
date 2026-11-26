from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path


def test_all_requirements_are_installed_in_the_test_environment():
    requirements = Path(__file__).resolve().parents[1] / "requirements.txt"
    names = [line.strip().split(">=")[0].split("<")[0]
             for line in requirements.read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    missing = []
    for name in names:
        try:
            distribution(name)
        except PackageNotFoundError:
            if name in ("opencv-contrib-python-headless", "opencv-python-headless"):
                try:
                    distribution("opencv-python-headless")
                    continue
                except PackageNotFoundError:
                    try:
                        distribution("opencv-contrib-python-headless")
                        continue
                    except PackageNotFoundError:
                        pass
            missing.append(name)
    assert not missing, f"Missing requirements.txt distributions: {', '.join(missing)}"
