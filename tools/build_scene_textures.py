"""Makes the surfaces of the tables in user scenes: python tools/build_scene_textures.py [folder]

Every picture is computed, 1024 pixels for a metre, and can be repeated without a seam. A change
gives every user scene with that surface another ``scene_id``.
"""

import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1]))
from armlab.sim.scenelook import MATERIALS, TEXTURES  # noqa: E402

SIZE, PLANKS = 1024, 8


def noise(rng: np.random.Generator, along: float, across: float) -> np.ndarray:
    """Spots of about this many pixels, repeating at the edges; mean 0, deviation 1."""
    f = np.fft.fftfreq(SIZE)
    soft = np.exp(-2 * np.pi**2 * ((f[None, :] * along) ** 2 + (f[:, None] * across) ** 2))
    out = np.fft.ifft2(np.fft.fft2(rng.standard_normal((SIZE, SIZE))) * soft).real
    return (out - out.mean()) / out.std()


def oak(rng: np.random.Generator) -> np.ndarray:
    """What is added to the colour, for each channel: planks with their grain."""
    y = np.mgrid[0:SIZE, 0:SIZE][0].astype(float)
    wide = SIZE // PLANKS
    out = np.zeros((SIZE, SIZE, 3))
    for plank in range(PLANKS):
        bend, broad = noise(rng, 160, 18), noise(rng, 220, 14)
        fine, pores = noise(rng, 50, 0.8), noise(rng, 14, 0.6)
        rings = np.sin(2 * np.pi * (3.2 * y / wide + 1.1 * bend + rng.uniform()))
        tone = 5 * rings + 5.5 * fine + 5 * broad + rng.uniform(-9, 9)
        tone -= 9 * np.clip(pores - 1.6, 0, 2)
        rows = slice(plank * wide, (plank + 1) * wide)
        out[rows] = (tone[..., None] * [1, 0.93, 0.8])[rows]
    to_seam = np.minimum(y % wide, wide - 1 - y % wide)
    return out - np.select([to_seam < 1, to_seam < 2], [34, 10], 0)[..., None]


def white(rng: np.random.Generator) -> np.ndarray:
    return (1.3 * noise(rng, 0.8, 0.8) + 0.5 * noise(rng, 90, 90))[..., None]


def felt(rng: np.random.Generator) -> np.ndarray:
    threads = 2.2 * noise(rng, 3, 0.7) + 2.2 * noise(rng, 0.7, 3)
    return (5 * noise(rng, 0.6, 0.6) + threads + noise(rng, 70, 70))[..., None]


def steel(rng: np.random.Generator) -> np.ndarray:
    brushed = 4.5 * noise(rng, 40, 0.5) + 2 * noise(rng, 14, 0.5)
    return (brushed + 1.5 * noise(rng, 150, 120))[..., None]


def main() -> None:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else TEXTURES
    folder.mkdir(parents=True, exist_ok=True)
    for seed, make in enumerate((oak, white, felt, steel), 1):
        color = MATERIALS[make.__name__]
        added = make(np.random.default_rng(seed))
        added = added - added.mean(axis=(0, 1))  # as a whole it has the colour of the panel
        picture = [int(color[i : i + 2], 16) for i in (1, 3, 5)] + added
        pixels = np.clip(picture, 0, 255).round().astype(np.uint8)[:, :, ::-1]
        file = folder / f"{make.__name__}.png"
        if not cv2.imwrite(str(file), pixels, [cv2.IMWRITE_PNG_COMPRESSION, 9]):
            raise SystemExit(f"{file} could not be written")


if __name__ == "__main__":
    main()
