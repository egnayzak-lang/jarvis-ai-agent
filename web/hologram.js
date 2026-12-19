// JARVIS hologram: a rigged robot head rendered as a hologram.
//
// Model: RobotExpressive.glb by Tomas Laulhe (quaternius.com), CC0 1.0, with
// facial morph targets added and converted to glTF by Don McCurdy. Taken from
// the three.js examples and served from this repo, so nothing but the three.js
// module itself comes from a CDN.
//
// The character is loaded with GLTFLoader, its materials are replaced by a
// translucent emissive hologram material with a wireframe twin on every mesh,
// and the page adds the scanlines. ?view=body shows the whole robot; the
// default frames the head.

import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const canvas = document.getElementById('hologram');
const stage = document.getElementById('stage');
const fallback = document.getElementById('robotFallback');
const VIEW = new URLSearchParams(location.search).get('view') === 'body' ? 'body' : 'head';

const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(32, 1, 0.05, 100);

scene.add(new THREE.HemisphereLight(0x55ddff, 0x031525, 2.0));
const key = new THREE.PointLight(0x20bfff, 24, 12);
key.position.set(2.4, 3.2, 3.4);
scene.add(key);
const rim = new THREE.PointLight(0x0a6cff, 16, 10);
rim.position.set(-3.0, 1.2, -2.6);
scene.add(rim);

const BLUE = { color: 0x15b9ff, emissive: 0x0069b9 };
const RED = { color: 0xff3434, emissive: 0xaa0808 };

const holoMaterial = new THREE.MeshStandardMaterial({
  color: BLUE.color, emissive: BLUE.emissive, emissiveIntensity: 0.9,
  metalness: 0.35, roughness: 0.32, transparent: true, opacity: 0.86,
  side: THREE.DoubleSide, depthWrite: false,
});
const wireMaterial = new THREE.MeshBasicMaterial({
  color: 0x75eaff, wireframe: true, transparent: true, opacity: 0.16,
});
// The model ships three material slots. Keeping them apart is what makes the
// face read: the eyes are the "Black" slot, and painting them hologram blue
// turns the head into a featureless block.
const shellMaterial = new THREE.MeshStandardMaterial({
  color: 0x9fe8ff, emissive: 0x0a4f7a, emissiveIntensity: 0.55,
  metalness: 0.3, roughness: 0.35, transparent: true, opacity: 0.5,
  side: THREE.DoubleSide, depthWrite: false,
});
const eyeSlotMaterial = new THREE.MeshStandardMaterial({
  color: 0x061826, emissive: 0x0b2f45, emissiveIntensity: 0.8,
  metalness: 0.65, roughness: 0.25, transparent: true, opacity: 0.95,
  side: THREE.DoubleSide,
});
const SLOT_MATERIALS = { Main: holoMaterial, Grey: shellMaterial, Black: eyeSlotMaterial };

// The whole rig turns and breathes as one group, so the idle life never fights
// the animation clips baked into the model.
const rig = new THREE.Group();
scene.add(rig);

const state = {
  model: null,
  mixer: null,
  head: null,
  morphs: {},
  headHeight: 0.35,
  headMeshes: [],
  headSize: new THREE.Vector3(0.6, 0.6, 0.6),
  centre: new THREE.Vector3(),
  bodyRadius: 1,
  ready: false,
};

function buildFloor(radius, y) {
  const ring = new THREE.Mesh(
    new THREE.RingGeometry(radius * 0.94, radius, 72),
    new THREE.MeshBasicMaterial({ color: 0x00bfff, transparent: true, opacity: 0.45, side: THREE.DoubleSide })
  );
  ring.rotation.x = -Math.PI / 2;
  ring.position.y = y;
  scene.add(ring);
  return ring;
}

let floor = null;

function makeHologram(root) {
  // Collect first: adding children during traverse would re-visit them.
  const meshes = [];
  root.traverse((obj) => {
    if (obj.isMesh || obj.isSkinnedMesh) meshes.push(obj);
  });

  const skins = [];
  meshes.forEach((obj) => {
    const slot = obj.material && obj.material.name;
    obj.material = SLOT_MATERIALS[slot] || holoMaterial;
    obj.castShadow = false;
    obj.receiveShadow = false;
    obj.frustumCulled = false;

    // A wireframe twin that shares the skeleton, so it deforms with the rig.
    let wire;
    if (obj.isSkinnedMesh) {
      wire = new THREE.SkinnedMesh(obj.geometry, wireMaterial);
      wire.bind(obj.skeleton, obj.bindMatrix);
      wire.bindMode = obj.bindMode;
      wire.frustumCulled = false;
      if (obj.morphTargetInfluences) wire.morphTargetInfluences = obj.morphTargetInfluences;
    } else {
      wire = new THREE.Mesh(obj.geometry, wireMaterial);
    }
    // Child of the mesh, not a sibling: the parts are animated through their
    // own node transforms, so a sibling clone would drift out of sync.
    wire.position.set(0, 0, 0);
    wire.quaternion.identity();
    wire.scale.setScalar(1.002);
    wire.name = obj.name + '__wire';
    obj.add(wire);
    skins.push(wire);
  });
  return skins;
}

function frameCamera() {
  if (!state.ready) return;
  const aspect = Math.max(canvas.clientWidth, 1) / Math.max(canvas.clientHeight, 1);
  const vFov = (camera.fov * Math.PI) / 180;
  const horizontalFov = 2 * Math.atan(Math.tan(vFov / 2) * aspect);

  if (VIEW === 'body') {
    // Fit the whole robot in either direction.
    const distH = (state.bodyRadius / Math.tan(vFov / 2)) * 1.1;
    const distW = (state.bodyRadius / Math.tan(horizontalFov / 2)) * 1.05;
    camera.position.set(0, state.centre.y, Math.max(distH, distW));
  } else {
    // Frame the head from its measured box, with a quarter of margin.
    const halfH = Math.max(state.headSize.y / 2, 0.05);
    const halfW = Math.max(state.headSize.x / 2, 0.05);
    const distH = (halfH / Math.tan(vFov / 2)) * 1.45;
    const distW = (halfW / Math.tan(horizontalFov / 2)) * 1.45;
    camera.position.set(0, state.centre.y, Math.max(distH, distW));
  }
  camera.lookAt(0, state.centre.y, 0);
  camera.updateProjectionMatrix();
}

function onLoaded(gltf) {
  const model = gltf.scene;
  rig.add(model);
  state.model = model;

  makeHologram(model);

  // Sit the robot on the floor and centre it on x/z.
  model.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(model);
  const size = box.getSize(new THREE.Vector3());
  const centre = box.getCenter(new THREE.Vector3());
  model.position.x -= centre.x;
  model.position.z -= centre.z;
  model.position.y -= box.min.y;
  model.updateMatrixWorld(true);

  // The head bone is the reliable anchor: it is where the rig actually puts the
  // head after the idle clip has run.
  let headBone = null;
  model.traverse((o) => {
    if (!headBone && o.isBone && o.name === 'Head') headBone = o;
  });
  // The head is split across meshes named Head_2..4 (one per material slot);
  // getObjectByName('Head') would return the bone.
  const headMeshes = [];
  model.traverse((o) => {
    if (o.isMesh && /^Head_/.test(o.name) && !/_wire$/.test(o.name)) headMeshes.push(o);
  });
  state.head = headBone;
  const headPos = new THREE.Vector3();
  if (headBone) headBone.getWorldPosition(headPos);
  const headBox = new THREE.Box3();
  if (headMeshes.length) {
    for (const mesh of headMeshes) {
      mesh.updateWorldMatrix(true, false);
      headBox.expandByObject(mesh);
    }
  } else {
    headBox.setFromCenterAndSize(
      new THREE.Vector3(0, size.y * 0.85, 0),
      new THREE.Vector3(size.x * 0.4, size.y * 0.25, size.x * 0.4)
    );
  }
  state.headMeshes = headMeshes;
  state.headSize = headBox.getSize(new THREE.Vector3());
  state.headHeight = Math.max(state.headSize.y, 0.06);
  state.centre.set(0, (headBox.min.y + headBox.max.y) / 2, 0);
  if (VIEW === 'body') state.centre.set(0, size.y * 0.5, 0);
  state.bodyRadius = Math.max(size.y * 0.55, size.x * 0.55);

  floor = buildFloor(
    VIEW === 'body' ? Math.max(size.x * 0.42, 0.2) : state.headHeight * 0.95,
    VIEW === 'body' ? 0 : Math.max(state.centre.y - state.headHeight * 1.1, 0.02)
  );

  // Facial expressions come from the model's morph targets.
  for (const mesh of headMeshes) {
    if (!mesh.morphTargetDictionary) continue;
    for (const [name, index] of Object.entries(mesh.morphTargetDictionary)) {
      state.morphs[name] = index;
      mesh.morphTargetInfluences[index] = 0;
    }
  }

  state.mixer = new THREE.AnimationMixer(model);
  const clips = gltf.animations || [];
  const idle = clips.find((c) => c.name === 'Idle') || clips[0];
  if (idle) state.mixer.clipAction(idle).play();

  state.ready = true;
  fallback.style.display = 'none';
  console.info('JARVIS: model ready', {
    height: +size.y.toFixed(2), width: +size.x.toFixed(2),
    head: state.head ? 'bone' : 'fallback', view: VIEW,
    centreY: +state.centre.y.toFixed(2), headHeight: +state.headHeight.toFixed(2),
    headW: +state.headSize.x.toFixed(2), headD: +state.headSize.z.toFixed(2),
    camZ: +camera.position.z.toFixed(2), canvas: [canvas.clientWidth, canvas.clientHeight],
  });
  resize();
  frameCamera();
}

const loader = new GLTFLoader();
loader.load(
  '/assets/models/RobotExpressive.glb',
  onLoaded,
  undefined,
  () => {
    // No model: keep the static glyph and say why in the console.
    fallback.style.display = 'grid';
    console.warn('JARVIS: could not load the 3D model; showing the fallback glyph.');
  }
);

// --- orbiting particles
const particleCount = 320;
const positions = new Float32Array(particleCount * 3);
for (let i = 0; i < particleCount; i += 1) {
  const angle = i * 2.399963;
  const radius = 0.7 + 0.9 * (((i * 37) % 101) / 101);
  positions[3 * i] = Math.cos(angle) * radius;
  positions[3 * i + 1] = (((i * 73) % 347) / 347) * 2.1 - 1.0;
  positions[3 * i + 2] = Math.sin(angle) * radius * 0.6;
}
const particleGeo = new THREE.BufferGeometry();
particleGeo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
const particleMat = new THREE.PointsMaterial({
  color: 0x37caff, size: 0.016, transparent: true, opacity: 0.7, depthWrite: false,
});
const particles = new THREE.Points(particleGeo, particleMat);
scene.add(particles);

function resize() {
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / Math.max(h, 1);
  camera.updateProjectionMatrix();
  frameCamera();
}
new ResizeObserver(resize).observe(canvas);
resize();

const clock = new THREE.Clock();
let expression = 0;
let previousTime = 0;

function tick() {
  requestAnimationFrame(tick);
  const t = clock.getElapsedTime();
  const dt = Math.min(Math.max(t - previousTime, 0), 0.05);
  previousTime = t;
  const listening = stage.classList.contains('listening');
  const speaking = stage.classList.contains('speaking');

  const tint = listening ? RED : BLUE;
  holoMaterial.color.setHex(tint.color);
  holoMaterial.emissive.setHex(tint.emissive);
  shellMaterial.color.setHex(listening ? 0xffb3b3 : 0x9fe8ff);
  eyeSlotMaterial.emissive.setHex(listening ? 0x5c1010 : 0x0b2f45);
  shellMaterial.emissive.setHex(listening ? 0x6b0d0d : 0x0a4f7a);
  wireMaterial.color.setHex(listening ? 0xff8888 : 0x75eaff);
  particleMat.color.setHex(listening ? 0xff5252 : 0x37caff);
  key.color.setHex(listening ? 0xff2222 : 0x20bfff);
  if (floor) floor.material.color.setHex(listening ? 0xff3333 : 0x00bfff);

  // idle life on top of the baked clip: turn, tilt and breathe
  rig.rotation.y = 0.26 * Math.sin(t * 0.42);
  rig.rotation.z = 0.02 * Math.sin(t * 0.55);
  rig.position.y = 0.02 * Math.sin(t * 1.5);
  if (state.mixer) state.mixer.update(dt);
  // the clip drives the bones, so the head offset has to come after it
  if (state.head) {
    state.head.rotation.x += 0.03 * Math.sin(t * 0.8) + (speaking ? 0.02 * Math.sin(t * 6.0) : 0);
    state.head.rotation.z += 0.02 * Math.sin(t * 0.65);
  }

  // a surprised face while listening, neutral otherwise
  if (state.ready && Object.keys(state.morphs).length) {
    const target = listening ? 0.75 : 0;
    expression += (target - expression) * 0.08;
    const idx = state.morphs.Surprised ?? state.morphs.surprised;
    if (idx !== undefined) {
      for (const mesh of state.headMeshes) {
        if (mesh.morphTargetInfluences && idx < mesh.morphTargetInfluences.length) {
          mesh.morphTargetInfluences[idx] = expression;
        }
      }
    }
  }

  particles.rotation.y = t * 0.07;
  renderer.render(scene, camera);
}
tick();
