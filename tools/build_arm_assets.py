"""Build the panel's 3D arm assets from the SO-ARM100 simulation files.

Run by hand when the model changes; it is not part of the package. The input folder holds
``so101_new_calib.urdf``, ``so101_leader_new_calib.urdf``, ``assets/*.stl`` and ``COMMIT`` from
https://github.com/TheRobotStudio/SO-ARM100 (Simulation/SO101, Apache-2.0)::

    uv run --with trimesh --with fast-simplification \\
        python -I tools/build_arm_assets.py <folder> armlab/web/static/assets/so101

It writes one GLB per arm (meshes simplified and shared between uses; one node per link, named
after it) and ``so101.json`` with the joint tree the viewer needs.
"""

from __future__ import annotations

import json
import math
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import fast_simplification
import numpy as np
import trimesh

ARMS = {"follower": "so101_new_calib.urdf", "leader": "so101_leader_new_calib.urdf"}
CELL_M = 0.0008  # vertex clustering grid (the models are in metres)
MAX_FACES = 2600  # per mesh, aimed for by the second pass
GLB_BUDGET = 700_000  # bytes per arm


def floats(text: str | None, default: str = "0 0 0") -> list[float]:
    return [float(v) for v in (text or default).split()]


def matrix(xyz: list[float], rpy: list[float]) -> list[float]:
    """URDF origin (R = Rz(yaw) Ry(pitch) Rx(roll)) as a column-major glTF matrix."""
    (cr, cp, cy), (sr, sp, sy) = [math.cos(a) for a in rpy], [math.sin(a) for a in rpy]
    r = [
        [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
        [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
        [-sp, cp * sr, cp * cr],
    ]
    columns = [[r[0][i], r[1][i], r[2][i], 0.0] for i in range(3)]
    return [v for col in columns for v in col] + [*xyz, 1.0]


def clustered(points: np.ndarray, faces: np.ndarray, cell: float):
    """Merge the vertices that share a grid cell; drop the faces that collapse. Unlike quadric
    simplification this also reduces parts full of screw holes and open edges."""
    keys = np.round(points / cell).astype(np.int64)
    _, owner = np.unique(keys, axis=0, return_inverse=True)
    owner = owner.ravel()
    merged = np.zeros((owner.max() + 1, 3))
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


def simplified(path: Path) -> tuple[np.ndarray, np.ndarray]:
    mesh = trimesh.load(path, force="mesh")
    mesh.merge_vertices()
    points, faces = clustered(np.asarray(mesh.vertices), np.asarray(mesh.faces), CELL_M)
    if len(faces) > MAX_FACES:
        points, faces = fast_simplification.simplify(
            points, faces, target_reduction=1 - MAX_FACES / len(faces)
        )
    return np.asarray(points, dtype=np.float32), np.asarray(faces, dtype=np.uint32)


class Glb:
    def __init__(self) -> None:
        self.data = bytearray()
        self.views: list[dict] = []
        self.accessors: list[dict] = []
        self.meshes: list[dict] = []
        self.nodes: list[dict] = []

    def _accessor(self, array: np.ndarray, kind: str, component: int, target: int, **extra) -> int:
        while len(self.data) % 4:
            self.data.append(0)
        raw = array.tobytes()
        self.views.append(
            {"buffer": 0, "byteOffset": len(self.data), "byteLength": len(raw), "target": target}
        )
        self.data += raw
        count = len(array) if kind == "VEC3" else array.size
        self.accessors.append(
            {
                "bufferView": len(self.views) - 1,
                "componentType": component,
                "count": count,
                "type": kind,
                **extra,
            }
        )
        return len(self.accessors) - 1

    def mesh(self, name: str, points: np.ndarray, faces: np.ndarray) -> int:
        position = self._accessor(
            points, "VEC3", 5126, 34962, min=points.min(0).tolist(), max=points.max(0).tolist()
        )
        small = len(points) < 65535
        indices = faces.astype(np.uint16 if small else np.uint32).ravel()
        index = self._accessor(indices, "SCALAR", 5123 if small else 5125, 34963)
        primitive = {"attributes": {"POSITION": position}, "indices": index}
        self.meshes.append({"name": name, "primitives": [primitive]})
        return len(self.meshes) - 1

    def node(self, **fields) -> int:
        self.nodes.append(fields)
        return len(self.nodes) - 1

    def write(self, path: Path, roots: list[int]) -> int:
        while len(self.data) % 4:
            self.data.append(0)
        doc = {
            "asset": {"version": "2.0", "generator": "arm-lab tools/build_arm_assets.py"},
            "scene": 0,
            "scenes": [{"nodes": roots}],
            "nodes": self.nodes,
            "meshes": self.meshes,
            "accessors": self.accessors,
            "bufferViews": self.views,
            "buffers": [{"byteLength": len(self.data)}],
        }
        text = json.dumps(doc, separators=(",", ":")).encode()
        text += b" " * (-len(text) % 4)
        total = 12 + 8 + len(text) + 8 + len(self.data)
        with path.open("wb") as out:
            out.write(struct.pack("<4sII", b"glTF", 2, total))
            out.write(struct.pack("<I4s", len(text), b"JSON") + text)
            out.write(struct.pack("<I4s", len(self.data), b"BIN\0") + bytes(self.data))
        return total


def build(source: Path, urdf: str, out: Path) -> dict:
    robot = ET.parse(source / urdf).getroot()
    glb = Glb()
    meshes: dict[str, int] = {}
    links: list[int] = []
    for link in robot.findall("link"):
        children = []
        for visual in link.findall("visual"):
            mesh = visual.find("geometry/mesh")
            if mesh is None:
                continue
            name = Path(mesh.get("filename")).name
            if name not in meshes:
                meshes[name] = glb.mesh(name, *simplified(source / "assets" / name))
            origin = visual.find("origin")
            xyz = floats(origin.get("xyz") if origin is not None else None)
            rpy = floats(origin.get("rpy") if origin is not None else None)
            kind = "motor" if name.startswith(("sts3215", "waveshare")) else "print"
            children.append(
                glb.node(name=f"{kind}:{name}", mesh=meshes[name], matrix=matrix(xyz, rpy))
            )
        fields = {"name": link.get("name")}
        if children:
            fields["children"] = children
        links.append(glb.node(**fields))
    size = glb.write(out, links)
    print(f"{out.name}: {size} bytes, {len(meshes)} meshes")
    if size > GLB_BUDGET:
        raise SystemExit(f"{out.name} is over the {GLB_BUDGET} byte budget")

    joints = []
    children = set()
    for joint in robot.findall("joint"):
        origin = joint.find("origin")
        limit = joint.find("limit")
        axis = joint.find("axis")
        entry = {
            "name": joint.get("name"),
            "type": joint.get("type"),
            "parent": joint.find("parent").get("link"),
            "child": joint.find("child").get("link"),
            "xyz": floats(origin.get("xyz") if origin is not None else None),
            "rpy": floats(origin.get("rpy") if origin is not None else None),
        }
        children.add(entry["child"])
        if joint.get("type") != "fixed":
            entry["axis"] = floats(axis.get("xyz") if axis is not None else None, "1 0 0")
            entry["lower"] = float(limit.get("lower"))
            entry["upper"] = float(limit.get("upper"))
        joints.append(entry)
    names = [link.get("name") for link in robot.findall("link")]
    root = next(name for name in names if name not in children)
    return {"model": out.name, "root": root, "joints": joints}


def main() -> None:
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    target.mkdir(parents=True, exist_ok=True)
    info = {
        "source": "TheRobotStudio/SO-ARM100 Simulation/SO101 (Apache-2.0)",
        "commit": (source / "COMMIT").read_text().strip(),
        "arms": {arm: build(source, urdf, target / f"{arm}.glb") for arm, urdf in ARMS.items()},
    }
    (target / "so101.json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
