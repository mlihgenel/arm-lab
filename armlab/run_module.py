"""Run a module of this arm-lab: ``python .../armlab/run_module.py armlab.agent --port 8000``.

As ``python -m``, but the current folder is not searched. That search comes first, so a folder
called ``armlab`` there, as every source checkout has, would run instead of the arm-lab that was
asked. See ``oscompat.module_command``."""

import os
import runpy
import sys

if __name__ == "__main__":
    package = os.path.dirname(os.path.realpath(__file__))
    root = os.path.dirname(package)
    # Python put the folder of this file first: `config` or `jobs` must not mean ours.
    sys.path[:] = [p for p in sys.path if p and os.path.realpath(p) != package]
    if root not in map(os.path.realpath, sys.path):  # a checkout that is not installed
        sys.path.insert(0, root)
    del sys.argv[0]
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
