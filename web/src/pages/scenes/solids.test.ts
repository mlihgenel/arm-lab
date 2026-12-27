import { expect, test } from "vitest";
import { bounds, solidsOf, sizeOf, type Piece } from "./solids";

const box: Piece = { shape: "box", size: [0.1, 0.02, 0.04], at: [0, 0, 0], turn: [0, 0, 0] };
const long = (pieces: Piece[]) => { const [low, high] = bounds(pieces.flatMap((piece) => solidsOf(piece))); return high.map((to, axis) => to - low[axis]!); };
const near = (mine: number[], theirs: number[]) => mine.forEach((value, n) => expect(value).toBeCloseTo(theirs[n]!, 6));

test("turns go about x, then y, then z of the object", () => {
  near(long([{ ...box, turn: [0, 0, 90] }]), [0.02, 0.1, 0.04]);
  near(long([{ ...box, turn: [0, 90, 90] }]), [0.02, 0.04, 0.1]);
});
test("a round part that leans has its real size", () => {
  near(long([{ shape: "cylinder", size: [0.04, 0.04, 0.1], at: [0, 0, 0], turn: [0, 45, 0] }]), [0.14 / Math.SQRT2, 0.04, 0.14 / Math.SQRT2]);
});
test("an object of parts is as large as they are together, wherever they were measured from", () => {
  const parts: Piece[] = [{ ...box, at: [1, 1, 1] }, { ...box, at: [1.1, 1, 1] }];
  near(sizeOf({ shape: "custom", parts }), [0.2, 0.02, 0.04]);
  near(sizeOf({ shape: "box", size: [0.1, 0.2, 0.3] }), [0.1, 0.2, 0.3]);
});
