import { WebGLRenderer } from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import type { RobotDescription } from "../../api/types.gen";
import { creased, type ArmModel } from "./arm";
import { drawer, drawnBySoftware, type Graphics } from "./quality";
import { StageRenderer } from "./renderer";

/** Null when this browser has no WebGL or a model file is missing. */
export async function createRenderer(robot: RobotDescription, graphics: Graphics): Promise<StageRenderer | null> {
  if (!robot.model3d) return null;
  let gl: WebGLRenderer | null = null;
  try {
    const answer = await fetch(robot.model3d);
    if (!answer.ok) return null;
    const model = (await answer.json()).arms.follower as ArmModel;
    const { scene: parts } = await new GLTFLoader().loadAsync(new URL(model.model, new URL(robot.model3d, location.href)).href);
    parts.traverse((node) => { if ("geometry" in node) node.geometry = creased(node.geometry as Parameters<typeof creased>[0]); });
    gl = new WebGLRenderer({ antialias: true });
    return new StageRenderer(gl, robot, model, parts, graphics, drawnBySoftware(drawer(gl.getContext())));
  } catch (error) {
    gl?.dispose();
    console.info("3D view unavailable:", error);
    return null;
  }
}
