// The same metro map as a 3D model. Layout, colours and states come from network.toml
// and state.py, so both maps always agree. Loaded only when 3D is on.
import * as T from "./three/three.module.js";

const SCALE = 1 / 70;
const LEVEL = { internet: 0.7, remote: 1.3, mgmt: 1.75, servers: 1.25, clients: 0.75, dmz: 0.6, cloud: 0.3 };
const INK = 0xe6ecf7, RED = 0xff5a5a, AMBER = 0xf4a63a, GREY = 0x5d6b8a, BOARD = 0x0e1730;
const at = ([x, y], h = 0) => new T.Vector3((x - 640) * SCALE, h, (y - 366) * SCALE * 1.2);

export function createMap3d(host, net, pick) {
  const renderer = new T.WebGLRenderer({ antialias: true, powerPreference: "low-power" });
  renderer.setPixelRatio(1); // the panel is 1280x720, so more would only heat the Pi
  renderer.setSize(1280, 552);
  const labels = document.createElement("div");
  labels.className = "labels3d";
  host.replaceChildren(renderer.domElement, labels);

  const scene = new T.Scene();
  scene.background = new T.Color(0x060a16);
  scene.add(new T.HemisphereLight(0xcfdcff, 0x141c33, 2.2));
  const sun = new T.DirectionalLight(0xffffff, 2.4);
  sun.position.set(-6, 12, 5);
  scene.add(sun);
  const camera = new T.PerspectiveCamera(30, 1280 / 552, 0.1, 100);

  const solid = (color, extra = {}) => new T.MeshStandardMaterial({ color, roughness: 0.55, metalness: 0.1, ...extra });
  const add = (geometry, material, position) => {
    const mesh = new T.Mesh(geometry, material);
    if (position) mesh.position.copy(position);
    scene.add(mesh);
    return mesh;
  };
  add(new T.BoxGeometry(18.4, 0.3, 9.6), solid(BOARD, { roughness: 0.9 }), new T.Vector3(-0.3, -0.16, 0.1));

  function tag(kind, id, name) {
    const node = document.createElement("button"), top = document.createElement("b"), sub = document.createElement("span");
    node.className = `tag ${kind}`;
    top.textContent = name;
    node.append(top, sub);
    node.addEventListener("click", () => pick(kind, id));
    labels.append(node);
    return { node, sub, kind, id };
  }
  const tags = [], lines = {}, stations = {};

  // ---- Tracks: rounded bends, climbing from the hub to the line's own level ----
  const hub = net.station.find((s) => s.hub);
  const ports = net.line.map((l) => l.points[0][1]);
  for (const line of net.line) {
    const level = LEVEL[line.id] ?? 0.8, flat = new T.CurvePath(), pts = line.points.map((p) => at(p));
    let from = pts[0];
    for (let i = 1; i < pts.length - 1; i++) {
      const cut = Math.min(0.42, pts[i].distanceTo(pts[i - 1]) / 2, pts[i].distanceTo(pts[i + 1]) / 2);
      const a = pts[i].clone().lerp(pts[i - 1], cut / pts[i].distanceTo(pts[i - 1]));
      const b = pts[i].clone().lerp(pts[i + 1], cut / pts[i].distanceTo(pts[i + 1]));
      flat.add(new T.LineCurve3(from, a));
      flat.add(new T.QuadraticBezierCurve3(a, pts[i], b));
      from = b;
    }
    flat.add(new T.LineCurve3(from, pts.at(-1)));
    const start = 0.75, n = 90, path = [];
    for (let i = 0; i <= n; i++) {
      const p = flat.getPointAt(i / n), k = Math.min(1, i / n / 0.4);
      p.y = start + (level - start) * k * k * (3 - 2 * k);
      path.push(p);
    }
    const curve = new T.CatmullRomCurve3(path);
    const material = solid(line.color, { emissive: line.color, emissiveIntensity: 0.28 });
    add(new T.TubeGeometry(curve, 110, 0.085, 8), material);
    // A soft reflection on the board shows how high the track runs.
    const floor = new T.CatmullRomCurve3(path.map((p) => new T.Vector3(p.x, 0.0, p.z)));
    const glow = new T.MeshBasicMaterial({ color: line.color, transparent: true, opacity: 0.16, depthWrite: false });
    const strip = add(new T.TubeGeometry(floor, 60, 0.13, 4), glow);
    strip.scale.y = 0.05;
    lines[line.id] = { curve, material, glow, color: line.color, length: curve.getLength(), trains: [], level };
    const l = tag("line", line.id, line.name);
    l.node.style.color = line.color;
    l.point = at([line.label[0], line.label[1] + 16], level + 0.16);
    lines[line.id].tag = l;
    tags.push(l);
  }

  // ---- Stations ----
  const levelAt = (s) => {
    const owner = net.line.find((l) => l.points.slice(1).some(([, y], i) =>
      y === s.at[1] && l.points[i][1] === y && s.at[0] >= Math.min(l.points[i][0], l.points[i + 1][0]) && s.at[0] <= Math.max(l.points[i][0], l.points[i + 1][0])));
    return owner ? LEVEL[owner.id] ?? 0.8 : 0.8;
  };
  const drum = new T.CylinderGeometry(0.24, 0.24, 0.2, 28), lid = new T.CylinderGeometry(0.15, 0.15, 0.04, 28);
  const beam = new T.CylinderGeometry(0.34, 0.2, 2.2, 20, 1, true);
  for (const s of net.station) {
    const level = s === hub ? 0.75 : levelAt(s), p = at(s.at, level);
    const rim = solid(INK), core = solid(0x060a16), post = solid(0x26345a);
    if (s === hub) {
      const depth = (s.hub[1] - s.hub[0]) * SCALE * 1.2;
      const block = add(new T.CapsuleGeometry(0.3, depth - 0.3, 6, 20), rim, at([s.at[0], (Math.min(...ports) + Math.max(...ports)) / 2], 0.75));
      block.rotation.x = Math.PI / 2;
    } else {
      add(drum, rim, p);
      add(lid, core, p.clone().add(new T.Vector3(0, 0.1, 0)));
      const pole = add(new T.CylinderGeometry(0.05, 0.07, level, 10), post, p.clone().setY(level / 2));
      pole.renderOrder = -1;
    }
    const light = new T.MeshBasicMaterial({ color: RED, transparent: true, opacity: 0.3, depthWrite: false, side: T.DoubleSide });
    const alarm = add(beam, light, p.clone().add(new T.Vector3(0, 1.15, 0)));
    alarm.visible = false;
    const t = tag("station", s.id, s.name);
    t.point = s === hub ? at([s.at[0], s.hub[1] + 14], 0.2) : at([s.at[0], s.at[1] + 16], level - 0.12);
    tags.push(t);
    stations[s.id] = { rim, core, light, alarm, tag: t, drumAt: p };
  }

  // ---- Trains: two cars, riding on top of the track ----
  const car = new T.BoxGeometry(0.1, 0.12, 0.24), paint = solid(INK, { emissive: INK, emissiveIntensity: 0.35 });
  function setLine(id, { shut, text, in: inbound, out: outbound }) {
    const l = lines[id];
    l.tag.sub.textContent = text;
    l.material.color.set(shut ? GREY : l.color);
    l.material.emissive.set(shut ? 0x000000 : l.color);
    l.glow.opacity = shut ? 0.04 : 0.16;
    const room = Math.max(1, Math.floor(l.length / 1.2)); // short lines fit fewer trains
    for (const [dir, count] of [[-1, inbound], [1, outbound]]) {
      const want = Math.min(room, count);
      const mine = l.trains.filter((t) => t.dir === dir);
      for (const t of mine) t.speed = 0.35 + count * 0.22;
      if (mine.length === want) continue;
      for (const t of mine) scene.remove(...t.cars);
      l.trains = l.trains.filter((t) => t.dir !== dir);
      for (let i = 0; i < want; i++) {
        l.trains.push({ dir, at: (i + 0.5) / want * l.length, speed: 0.35 + count * 0.22, cars: [add(car, paint), add(car, paint)] });
      }
    }
  }
  const LOOK = { up: [INK, 0x060a16], warn: [AMBER, 0x060a16], down: [RED, RED], closed: [GREY, GREY], unwatched: [GREY, 0x060a16], unknown: [GREY, 0x26345a] };
  function setStation(id, state, sub) {
    const s = stations[id], [rim, core] = LOOK[state];
    s.rim.color.set(rim);
    s.rim.emissive.set(state === "down" || state === "warn" ? rim : 0x000000);
    s.rim.emissiveIntensity = 0.5;
    s.core.color.set(core);
    s.alarm.visible = state === "down" || state === "warn";
    s.light.color.set(state === "warn" ? AMBER : RED);
    s.tag.node.className = `tag station ${state}`;
    s.tag.sub.textContent = sub;
  }

  // ---- Camera: drag to turn it. It drifts home when left alone. ----
  const HOME = { turn: 0, tilt: 0.86 }, view = { ...HOME };
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let grab = null, letGo = -1e9, clock = 0;
  const project = (v) => {
    const p = v.clone().project(camera);
    return [(p.x + 1) * 640, (1 - p.y) * 276];
  };
  const point = (e) => {
    const box = renderer.domElement.getBoundingClientRect(); // the preview may be scaled down
    return [(e.clientX - box.left) * 1280 / box.width, (e.clientY - box.top) * 552 / box.height];
  };
  host.addEventListener("pointerdown", (e) => {
    grab = { from: point(e), turn: view.turn, tilt: view.tilt, moved: false };
    host.setPointerCapture(e.pointerId);
  });
  host.addEventListener("pointermove", (e) => {
    if (!grab) return;
    const [x, y] = point(e), dx = x - grab.from[0], dy = y - grab.from[1];
    if (Math.hypot(dx, dy) > 14) grab.moved = true;
    if (!grab.moved) return;
    view.turn = T.MathUtils.clamp(grab.turn - dx / 420, -0.5, 0.5);
    view.tilt = T.MathUtils.clamp(grab.tilt + dy / 420, 0.4, 1.35);
  });
  host.addEventListener("pointercancel", () => { grab = null; });
  host.addEventListener("click", (e) => {
    const was = grab;
    grab = null;
    letGo = clock;
    if (!was || was.moved || e.target.closest?.(".tag")) return;
    const [x, y] = point(e);
    let best = null, near = 60;
    for (const t of tags) {
      const spots = [project(t.point)];
      spots[0][1] += 20;
      if (t.kind === "station") spots.push(project(stations[t.id].drumAt)); else spots[0][0] += 60;
      for (const [px, py] of spots) {
        const d = Math.hypot(px - x, py - y);
        if (d < near) { near = d; best = t; }
      }
    }
    if (best) pick(best.kind, best.id);
  });

  const ahead = new T.Vector3();
  function frame(dt) {
    clock += dt;
    if (!grab && clock - letGo > 8) {
      const sway = calm ? 0 : Math.sin(clock / 7) * 0.09;
      view.turn += (HOME.turn + sway - view.turn) * Math.min(1, dt * 1.2);
      view.tilt += (HOME.tilt - view.tilt) * Math.min(1, dt * 1.2);
    }
    const reach = 16.6, flat = Math.cos(view.tilt) * reach;
    camera.position.set(Math.sin(view.turn) * flat - 0.2, Math.sin(view.tilt) * reach, Math.cos(view.turn) * flat + 0.1);
    camera.lookAt(-0.2, 0.35, 0.1);
    camera.updateMatrixWorld();

    for (const l of Object.values(lines)) {
      for (const t of l.trains) {
        t.at = (t.at + t.speed * t.dir * dt + l.length) % l.length;
        t.cars.forEach((mesh, i) => {
          const u = T.MathUtils.clamp((t.at - i * 0.28 * t.dir) / l.length, 0, 1);
          l.curve.getPointAt(u, mesh.position);
          l.curve.getTangentAt(u, ahead);
          // Each direction keeps to its own side, so trains pass and never meet head-on.
          mesh.position.x -= ahead.z * 0.08 * t.dir;
          mesh.position.z += ahead.x * 0.08 * t.dir;
          mesh.position.y += 0.13;
          mesh.lookAt(ahead.add(mesh.position));
        });
      }
    }
    const pulse = calm ? 0.45 : 0.42 + 0.2 * Math.sin(clock * 3.6);
    for (const s of Object.values(stations)) if (s.alarm.visible) s.light.opacity = pulse;
    renderer.render(scene, camera);
    for (const t of tags) {
      const [x, y] = project(t.point);
      t.node.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)${t.kind === "station" ? " translateX(-50%)" : " translateY(-100%)"}`;
    }
  }
  return { frame, setLine, setStation, info: renderer.info };
}
