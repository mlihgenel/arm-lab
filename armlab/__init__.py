"""arm-lab: web panel and agent for LeRobot SO-101 arms."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("arm-lab")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0.0.0+unknown"
