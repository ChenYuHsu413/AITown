// Resident portraits for the UI (live column, inspector, chips): each 3-D figure's head
// and shoulders, rendered into a small image with a throwaway renderer. Asked for by id
// (ui.js Avatar): the opening ten have looks in residents.json, anyone who came later
// gets theirs from looks.js, so a newcomer has a face as soon as they are on the roster.
import {reactive} from 'vue';
import {lookFor} from './looks.js';

export const PORTRAIT = reactive({});
const want = new Set();
let busy = false, timer = null;
export function ensurePortrait(id) {
  if (!id || id in PORTRAIT || want.has(id)) return;
  want.add(id);
  clearTimeout(timer); timer = setTimeout(run, 400);
}
async function run() {
  if (busy) { timer = setTimeout(run, 400); return; }
  busy = true;
  const ids = [...want]; want.clear();
  try { await render(ids); } catch (e) { console.warn('portraits', e); }
  busy = false;
  if (want.size) timer = setTimeout(run, 200);
}
async function render(ids) {
  const THREE = await import('three');
  const {Figure} = await import('./figure.js');
  const FS = await (await fetch('/static/js/town3d/residents.json')).json();
  const S = 128, r = new THREE.WebGLRenderer({alpha: true, antialias: true, preserveDrawingBuffer: true});
  r.setSize(S, S); r.setPixelRatio(1); r.outputColorSpace = THREE.SRGBColorSpace; r.toneMapping = THREE.ACESFilmicToneMapping; r.toneMappingExposure = 1.0;
  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xe8f2f6, 0xc8b8a0, 1.6));
  const key = new THREE.DirectionalLight(0xfff4e6, 2.2); key.position.set(2, 4, 5); scene.add(key);
  const cam = new THREE.PerspectiveCamera(24, 1, 0.1, 50);
  const css = getComputedStyle(document.documentElement);
  for (const id of ids) {
    const f = new Figure(lookFor(id, FS), FS, css.getPropertyValue(`--r-${id}`).trim() || '#888');
    f.seed = 0; f.t = 0; f.pose('idle', 0.001); f.head.rotation.set(-f.stoop * 0.6, 0.18, 0);
    scene.add(f.root); f.root.updateMatrixWorld(true);
    const h = new THREE.Vector3(); f.head.getWorldPosition(h);
    cam.position.set(h.x + 0.55, h.y + 0.15, h.z + 2.6); cam.lookAt(h.x, h.y - 0.12, h.z);
    r.render(scene, cam);
    PORTRAIT[id] = r.domElement.toDataURL('image/png');
    scene.remove(f.root);
  }
  r.dispose(); r.forceContextLoss();
}
