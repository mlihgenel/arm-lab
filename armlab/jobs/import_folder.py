"""Run a reviewed local import with the current device's dataset roots."""

from pathlib import Path

from armlab.config import load_device
from armlab.dataset_import import run_folder


def run(params, ctx):
    roots = ()
    if params.get("device"):
        config = load_device(Path(params["device"])).datasets
        if str(Path(config.write_root).resolve()) != params["write_root"]:
            raise ValueError("The destination changed. Review the dataset again.")
        roots = config.read_roots
    return run_folder(params, ctx, read_roots=roots)
