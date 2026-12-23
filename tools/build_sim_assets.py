"""Build ``armlab/sim/assets/`` from the Menagerie ``robotstudio_so101`` model.

Reads ``~/.cache/robot_descriptions/mujoco_menagerie/robotstudio_so101`` (commit ``feadf76``,
Apache-2.0), keeps joints, masses, actuators, and collision shapes/meshes untouched, and
simplifies only the visual STL meshes with vertex clustering (pure numpy).

Usage::

    python tools/build_sim_assets.py
"""

from __future__ import annotations

import argparse
import shutil
import struct
from pathlib import Path

import numpy as np

SOURCE_COMMIT = "feadf76"
DEFAULT_SOURCE = (
    Path.home() / ".cache" / "robot_descriptions" / "mujoco_menagerie" / "robotstudio_so101"
)
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "armlab" / "sim" / "assets"
CELL_M = 0.0014
MAX_TOTAL_BYTES = 3_000_000
COLLISION_MESHES = frozenset(
    {
        "wrist_roll_follower_so101_gripper_part0_v1.stl",
        "moving_jaw_so101_gripper_part0_v1.stl",
        "moving_jaw_so101_gripper_part1_v1.stl",
    }
)


def load_stl(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Load a binary or ASCII STL file into ``(vertices, faces)``."""
    raw = path.read_bytes()
    if len(raw) >= 84:
        count = struct.unpack_from("<I", raw, 80)[0]
        if 84 + count * 50 == len(raw):
            rec = np.dtype(
                [
                    ("n", "<f4", 3),
                    ("v0", "<f4", 3),
                    ("v1", "<f4", 3),
                    ("v2", "<f4", 3),
                    ("attr", "<u2"),
                ]
            )
            tris = np.frombuffer(raw, dtype=rec, count=count, offset=84)
            pts = np.stack([tris["v0"], tris["v1"], tris["v2"]], axis=1).reshape(-1, 3)
            faces = np.arange(len(pts), dtype=np.int32).reshape(-1, 3)
            return pts.astype(np.float64), faces
    verts: list[list[float]] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if len(parts) == 4 and parts[0] == "vertex":
            verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
    pts = np.asarray(verts, dtype=np.float64)
    faces = np.arange(len(pts), dtype=np.int32).reshape(-1, 3)
    return pts, faces


def write_binary_stl(path: Path, points: np.ndarray, faces: np.ndarray) -> None:
    """Write ``(points, faces)`` as a compact binary STL."""
    tris = points[faces].astype(np.float32)
    v1 = tris[:, 1] - tris[:, 0]
    v2 = tris[:, 2] - tris[:, 0]
    normals = np.cross(v1, v2)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.where(norms > 1e-12, normals / np.maximum(norms, 1e-12), 0.0).astype(np.float32)
    rec = np.dtype(
        [
            ("n", "<f4", 3),
            ("v0", "<f4", 3),
            ("v1", "<f4", 3),
            ("v2", "<f4", 3),
            ("attr", "<u2"),
        ]
    )
    out = np.zeros(len(tris), dtype=rec)
    out["n"] = normals
    out["v0"] = tris[:, 0]
    out["v1"] = tris[:, 1]
    out["v2"] = tris[:, 2]
    header = f"arm-lab robotstudio_so101 {SOURCE_COMMIT}".encode("ascii")[:80].ljust(80, b"\0")
    path.write_bytes(header + struct.pack("<I", len(tris)) + out.tobytes())


def clustered(points: np.ndarray, faces: np.ndarray, cell: float) -> tuple[np.ndarray, np.ndarray]:
    """Merge vertices sharing a grid cell and drop collapsed faces."""
    keys = np.round(points / cell).astype(np.int64)
    _, owner = np.unique(keys, axis=0, return_inverse=True)
    owner = owner.ravel()
    merged = np.zeros((owner.max() + 1, 3), dtype=np.float64)
    np.add.at(merged, owner, points)
    merged /= np.bincount(owner)[:, None]
    out = owner[faces]
    out = out[(out[:, 0] != out[:, 1]) & (out[:, 1] != out[:, 2]) & (out[:, 0] != out[:, 2])]
    _, first = np.unique(np.sort(out, axis=1), axis=0, return_index=True)
    out = out[np.sort(first)]
    used = np.unique(out)
    remap = np.zeros(len(merged), dtype=np.int64)
    remap[used] = np.arange(len(used))
    return merged[used].astype(np.float32), remap[out].astype(np.int32)


def build(src: Path, dst: Path, cell: float = CELL_M) -> int:
    """Copy ``so101.xml``, ``LICENSE``, collision meshes, and decimate visual meshes."""
    if not (src / "so101.xml").is_file():
        raise FileNotFoundError(f"so101.xml not found in {src}")
    assets_dst = dst / "assets"
    assets_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src / "so101.xml", dst / "so101.xml")
    shutil.copy2(src / "LICENSE", dst / "LICENSE")

    for stl in sorted((src / "assets").glob("*.stl")):
        out_stl = assets_dst / stl.name
        if stl.name in COLLISION_MESHES:
            shutil.copy2(stl, out_stl)
        else:
            pts, faces = load_stl(stl)
            pts_s, faces_s = clustered(pts, faces, cell)
            write_binary_stl(out_stl, pts_s, faces_s)

    total = sum(p.stat().st_size for p in dst.rglob("*") if p.is_file())
    if total > MAX_TOTAL_BYTES:
        raise RuntimeError(f"assets total {total} bytes exceeds {MAX_TOTAL_BYTES} byte limit")
    return total


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--cell", type=float, default=CELL_M)
    args = parser.parse_args()
    total = build(args.src, args.out, cell=args.cell)
    print(f"built {args.out} ({total / 1024:.1f} KB, source commit {SOURCE_COMMIT})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
