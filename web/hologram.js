// JARVIS hologram: a floating head, built from procedural geometry.
// Requires internet to load Three.js from the CDN; the page shows a static
// glyph when the module cannot load.
import * as THREE from 'https://cdn.jsdelivr.net/npm/three@0.160.1/build/three.module.js';

const canvas = document.getElementById('hologram');
const stage = document.getElementById('stage');
const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 100);
camera.position.set(0, 0.05, 4.05);
camera.lookAt(0, -0.12, 0);

scene.add(new THREE.HemisphereLight(0x55ddff, 0x031525, 2.1));
const key = new THREE.PointLight(0x20bfff, 26, 9);
key.position.set(1.6, 2.2, 2.6);
scene.add(key);
const rim = new THREE.PointLight(0x0a6cff, 18, 8);
rim.position.set(-2.2, 0.6, -1.8);
scene.add(rim);

const mat = new THREE.MeshPhysicalMaterial({
  color: 0x15b9ff, metalness: 0.42, roughness: 0.23, transparent: true, opacity: 0.66,
  emissive: 0x0069b9, emissiveIntensity: 0.7, side: THREE.DoubleSide,
});
const edgeMat = new THREE.MeshBasicMaterial({
  color: 0x75eaff, wireframe: true, transparent: true, opacity: 0.14,
});
const eyeMat = new THREE.MeshBasicMaterial({
  color: 0xeaf9ff, transparent: true, opacity: 0.9, side: THREE.DoubleSide,
});
const irisMat = new THREE.MeshBasicMaterial({
  color: 0x1478d4, transparent: true, opacity: 1.0, side: THREE.DoubleSide,
});
const pupilMat = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.95 });

const head = new THREE.Group();
scene.add(head);

// Every part is a primitive with its own transform; the wireframe twin sits
// 1.2% larger so the mesh reads as a hologram rather than a solid toy.
function piece(geo, x, y, z, sx, sy, sz, parent = head, material = mat) {
  const mesh = new THREE.Mesh(geo, material);
  mesh.position.set(x, y, z);
  mesh.scale.set(sx, sy, sz);
  parent.add(mesh);
  if (material === mat) {
    const wire = new THREE.Mesh(geo, edgeMat);
    wire.scale.copy(mesh.scale).multiplyScalar(1.012);
    wire.position.copy(mesh.position);
    parent.add(wire);
  }
  return mesh;
}

const ball = new THREE.SphereGeometry(1, 28, 20);
const cyl = new THREE.CylinderGeometry(1, 1, 1, 18);

// --- skull, jaw and chin: overlapping masses so the profile is not a ball
piece(ball, 0, 0.12, -0.03, 0.50, 0.60, 0.55);          // cranium
piece(ball, 0, -0.26, 0.04, 0.40, 0.32, 0.42);          // jaw
piece(ball, 0, -0.45, 0.18, 0.17, 0.13, 0.15);          // chin

// --- brow ridge, cheekbones, temples, ears
for (const side of [-1, 1]) {
  piece(ball, side * 0.175, 0.28, 0.40, 0.20, 0.05, 0.09);   // brow
  piece(ball, side * 0.29, 0.00, 0.29, 0.15, 0.11, 0.11);    // cheekbone
  piece(ball, side * 0.44, 0.10, 0.02, 0.10, 0.22, 0.20);    // temple
  piece(ball, side * 0.51, 0.02, -0.02, 0.055, 0.14, 0.09);  // ear
}

// --- eyes: a soft sclera, a flat iris disc, a small catchlight
const eyes = [];
for (const side of [-1, 1]) {
  piece(ball, side * 0.175, 0.10, 0.436, 0.105, 0.074, 0.05, head, eyeMat);
  const iris = new THREE.Mesh(cyl, irisMat);
  iris.scale.set(0.055, 0.012, 0.055);
  iris.rotation.x = Math.PI / 2;
  iris.position.set(side * 0.175, 0.095, 0.480);
  head.add(iris);
  const glint = piece(ball, side * 0.158, 0.118, 0.490, 0.017, 0.017, 0.010, head, pupilMat);
  eyes.push({ iris, glint, side });
}

// --- nose: a tapered prism with a tip
const nose = new THREE.Mesh(cyl, mat);
nose.scale.set(0.095, 0.17, 0.09);
nose.rotation.x = Math.PI / 2.05;
nose.position.set(0, 0.0, 0.50);
head.add(nose);
const noseWire = new THREE.Mesh(cyl, edgeMat);
noseWire.scale.copy(nose.scale).multiplyScalar(1.02);
noseWire.rotation.copy(nose.rotation);
noseWire.position.copy(nose.position);
head.add(noseWire);
piece(ball, 0, -0.07, 0.56, 0.062, 0.05, 0.055);           // nose tip
piece(ball, 0, -0.205, 0.482, 0.085, 0.016, 0.032, head, irisMat);   // mouth line

// --- neck and a rounded bust, so the head sits in the scene without a slab
piece(cyl, 0, -0.66, -0.02, 0.17, 0.34, 0.17);
piece(ball, 0, -1.06, -0.04, 0.66, 0.30, 0.34);

// --- floor ring under the bust
const floor = new THREE.Mesh(
  new THREE.RingGeometry(0.62, 0.68, 64),
  new THREE.MeshBasicMaterial({ color: 0x00bfff, transparent: true, opacity: 0.5, side: THREE.DoubleSide })
);
floor.rotation.x = -Math.PI / 2;
floor.position.y = -1.22;
scene.add(floor);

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
  color: 0x37caff, size: 0.016, transparent: true, opacity: 0.75, depthWrite: false,
});
const particles = new THREE.Points(particleGeo, particleMat);
scene.add(particles);

function resize() {
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / Math.max(h, 1);
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(canvas);
resize();
document.getElementById('robotFallback').style.display = 'none';

const clock = new THREE.Clock();
function tick() {
  requestAnimationFrame(tick);
  const t = clock.getElapsedTime();
  const listening = stage.classList.contains('listening');
  const speaking = stage.classList.contains('speaking');

  // colour state: red while listening, blue otherwise
  const tint = listening ? 0xff3434 : 0x15b9ff;
  const glow = listening ? 0xaa0808 : 0x0069b9;
  const wireTint = listening ? 0xff8888 : 0x75eaff;
  mat.color.setHex(tint);
  mat.emissive.setHex(glow);
  edgeMat.color.setHex(wireTint);
  eyeMat.color.setHex(listening ? 0xffe0e0 : 0xeaf9ff);
  irisMat.color.setHex(listening ? 0x8c1717 : 0x1478d4);
  particleMat.color.setHex(listening ? 0xff5252 : 0x37caff);
  key.color.setHex(listening ? 0xff2222 : 0x20bfff);
  floor.material.color.setHex(listening ? 0xff3333 : 0x00bfff);

  // idle life: slow turn, small tilt, breathing bob; a nod when it speaks
  head.rotation.y = 0.30 * Math.sin(t * 0.45);
  head.rotation.x = 0.07 * Math.sin(t * 0.72) + (speaking ? 0.05 * Math.sin(t * 5.5) : 0);
  head.rotation.z = 0.035 * Math.sin(t * 0.58);
  head.position.y = 0.035 * Math.sin(t * 1.55);
  particles.rotation.y = t * 0.07;
  for (const [i, eye] of eyes.entries()) {
    const dx = 0.010 * Math.sin(t * 0.9 + i);
    const dy = 0.007 * Math.sin(t * 1.3 + i);
    eye.iris.position.x = eye.side * 0.175 + dx;
    eye.iris.position.y = 0.095 + dy;
    eye.glint.position.x = eye.side * 0.158 + dx;
    eye.glint.position.y = 0.118 + dy;
  }
  renderer.render(scene, camera);
}
tick();
