// The 3D view of the arm: the follower solid, the leader as a see-through ghost on top of it.
// Drawn only in this browser, from the same joint values as the strips (`telemetry`, a global of
// the classic scripts). Without WebGL or the model files the 2D drawing stays.
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { toRadians } from "./mapping.mjs";

const ASSETS = "/static/assets/so101/";
const FRAME_MS = 1000 / 30; // never draw faster than this
const MOVED_RAD = 0.001; // redraw only when a joint moved at least this much
// camera offsets from the point looked at; the arm reaches about 0.4 m up and forward
const VIEWS = { side: [0, 0.1, 1.0], front: [1.0, 0.1, 0], top: [0, 1.15, 0.001], home: [0.6, 0.45, 0.72] };
const TARGET = [0.08, 0.16, 0];
const PALETTE = {
  light: { print: 0x4a4a55, motor: 0x14141a, grid: 0xa9a18d, ghost: 0xe8620f, sky: 0xffffff, ground: 0x8f8775 },
  dark: { print: 0xe6e0cf, motor: 0x55556a, grid: 0x3a3a48, ghost: 0xff7a2f, sky: 0xffffff, ground: 0x30303c },
};

const mainHost = document.getElementById("view3d");
const mainCard = mainHost?.closest(".arm");

function isDark() {
  const chosen = document.documentElement.dataset.theme;
  return chosen ? chosen === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
}

// One arm as a tree of groups following the URDF: a fixed frame per joint, a turning group in it,
// and the child link's meshes in that group.
function assemble(info, scene) {
  const links = new Map();
  for (const node of [...scene.children]) links.set(node.name, node);
  const root = links.get(info.root) || new THREE.Group();
  const turning = {};
  const pending = [...info.joints];
  const placed = new Map([[info.root, root]]);
  while (pending.length) {
    const index = pending.findIndex((j) => placed.has(j.parent));
    if (index < 0) break;
    const [joint] = pending.splice(index, 1);
    const frame = new THREE.Group();
    frame.position.fromArray(joint.xyz);
    frame.rotation.set(joint.rpy[0], joint.rpy[1], joint.rpy[2], "ZYX");
    const child = links.get(joint.child) || new THREE.Group();
    frame.add(child);
    placed.get(joint.parent).add(frame);
    placed.set(joint.child, child);
    if (joint.type !== "fixed") {
      const meshes = []; // its own only: the links further out are added to it later
      child.traverse((object) => { if (object.isMesh) meshes.push(object); });
      turning[joint.name] = { group: child, meshes, axis: new THREE.Vector3().fromArray(joint.axis).normalize(), joint, angle: 0 };
    }
  }
  return { root, turning };
}

function paint(arm, materials) {
  arm.root.traverse((object) => {
    if (!object.isMesh) return;
    const motor = object.name.startsWith("motor") || object.parent?.name.startsWith("motor");
    object.material = motor ? materials.motor : materials.print;
  });
}

// Draw the arms into ``host`` from ``source()`` (``{follower, leader}`` joint values, the same units
// as the status, and optionally ``moving``: the joint to show in orange). ``card`` gets the class that gives the canvas its size. Returns a stop function.
async function start(host, card, source) {
  const info = await (await fetch(`${ASSETS}so101.json`)).json();
  const loader = new GLTFLoader();
  const [follower, leader] = await Promise.all(["follower", "leader"].map(async (name) => {
    const gltf = await loader.loadAsync(ASSETS + info.arms[name].model);
    return assemble(info.arms[name], gltf.scene);
  }));

  card.classList.add("has-3d"); // gives the canvas its size; undone if WebGL fails
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  host.prepend(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(36, 4 / 3, 0.01, 10);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = false;
  controls.minDistance = 0.2;
  controls.maxDistance = 1.5;

  const materials = {
    follower: {
      print: new THREE.MeshStandardMaterial({ flatShading: true, roughness: 0.7 }),
      motor: new THREE.MeshStandardMaterial({ flatShading: true, roughness: 0.45 }),
    },
  };
  const ghost = new THREE.MeshStandardMaterial({ flatShading: true, transparent: true, opacity: 0.28, depthWrite: false });
  paint(follower, materials.follower);
  paint(leader, { print: ghost, motor: ghost });
  const orange = new THREE.MeshStandardMaterial({ flatShading: true, roughness: 0.6 });
  let marked = "";
  function mark(name) {
    if (name === marked) return false;
    for (const [joint, on] of [[marked, false], [name, true]]) {
      for (const mesh of follower.turning[joint]?.meshes || []) {
        if (on) mesh.userData.plain = mesh.material;
        mesh.material = on ? orange : mesh.userData.plain;
      }
    }
    marked = name;
    return true;
  }
  const world = new THREE.Group();
  world.rotation.x = -Math.PI / 2; // the URDF is Z-up
  world.add(follower.root, leader.root);
  const light = new THREE.HemisphereLight(0xffffff, 0x444444, 1.9);
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(0.6, 1, 0.8);
  let grid = null;
  scene.add(world, light, sun);

  let dirty = true;
  function recolor() {
    const colors = PALETTE[isDark() ? "dark" : "light"];
    materials.follower.print.color.setHex(colors.print);
    materials.follower.motor.color.setHex(colors.motor);
    ghost.color.setHex(colors.ghost);
    orange.color.setHex(colors.ghost);
    light.color.setHex(colors.sky);
    light.groundColor.setHex(colors.ground);
    if (grid) scene.remove(grid);
    grid = new THREE.GridHelper(0.8, 16, colors.grid, colors.grid);
    scene.add(grid);
    dirty = true;
  }

  function view(name) {
    controls.target.fromArray(TARGET);
    camera.position.fromArray(VIEWS[name]).add(controls.target);
    controls.update();
    dirty = true;
  }

  function resize() {
    const { clientWidth: width, clientHeight: height } = host;
    if (!width || !height) return;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    renderer.render(scene, camera); // setSize empties the canvas: never show that
    dirty = true;
  }

  function pose(arm, values) {
    let moved = false;
    for (const [name, part] of Object.entries(arm.turning)) {
      const angle = toRadians(name, values?.[name], part.joint);
      if (angle === null || Math.abs(angle - part.angle) < MOVED_RAD) continue;
      part.angle = angle;
      part.group.quaternion.setFromAxisAngle(part.axis, angle);
      moved = true;
    }
    return moved;
  }

  recolor();
  view("home");
  resize();
  controls.addEventListener("change", () => { dirty = true; });
  const sizes = new ResizeObserver(resize);
  sizes.observe(host);
  const themes = new MutationObserver(recolor);
  themes.observe(document.documentElement, { attributeFilter: ["data-theme"] });
  const scheme = matchMedia("(prefers-color-scheme: dark)");
  scheme.addEventListener("change", recolor);
  for (const button of host.querySelectorAll("[data-view]")) {
    button.addEventListener("click", () => view(button.dataset.view));
  }

  let last = 0;
  let running = true;
  function frame(now) {
    if (!running) return;
    requestAnimationFrame(frame);
    // a hidden tab or a page without the arm card costs nothing
    if (now - last < FRAME_MS || document.hidden || !host.offsetParent) return;
    const shown = source();
    const ghostShown = Number.isFinite(shown.leader.shoulder_pan);
    if (leader.root.visible !== ghostShown) { leader.root.visible = ghostShown; dirty = true; }
    const moved = [pose(follower, shown.follower), pose(leader, shown.leader), mark(shown.moving || "")].some(Boolean);
    if (!moved && !dirty) return;
    last = now;
    dirty = false;
    renderer.render(scene, camera);
  }
  renderer.domElement.addEventListener("webglcontextlost", () => {
    running = false;
    card.classList.remove("has-3d"); // back to the 2D drawing
  });
  requestAnimationFrame(frame);
  return () => {
    running = false;
    sizes.disconnect();
    themes.disconnect();
    scheme.removeEventListener("change", recolor);
    controls.dispose();
    renderer.dispose();
    renderer.forceContextLoss(); // a browser gives a page only a few of these
    renderer.domElement.remove();
  };
}

if (mainHost && mainCard) {
  start(mainHost, mainCard, () => telemetry.shown).catch((error) => { // eslint-disable-line no-undef
    mainCard.classList.remove("has-3d");
    console.warn("3D view unavailable, keeping the 2D drawing:", error);
  });
}

// The setup page draws one more arm (the one being calibrated) in its own box, created later by
// Alpine: it calls this when the box appears. Without WebGL the box keeps its text.
window.armlabMount3d = (host, source) =>
  start(host, host, source).catch((error) => {
    host.classList.remove("has-3d");
    console.warn("3D view unavailable:", error);
    return () => {};
  });
