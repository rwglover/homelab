"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const NS = "http://www.w3.org/2000/svg";
  let net, state, open = null, view = "map", wokenAt = 0, touchedAt = 0, lastGood = 0;
  const tracks = {}, stops = {};

  // Text from the lab always goes in as text, never as HTML.
  function el(tag, attrs = {}, ...kids) {
    const node = tag.startsWith("svg:") ? document.createElementNS(NS, tag.slice(4)) : document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    node.append(...kids);
    return node;
  }
  function tappable(node, action) {
    node.addEventListener("click", action);
    node.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); action(); }
    });
    return node;
  }

  const rate = (bps) => bps == null ? "No reading"
    : bps >= 1e9 ? `${(bps / 1e9).toFixed(1)} Gb/s`
    : bps >= 1e6 ? `${(bps / 1e6).toFixed(1)} Mb/s`
    : bps >= 1e3 ? `${Math.round(bps / 1e3)} kb/s` : `${Math.round(bps)} b/s`;
  function ago(s) {
    if (s < 90) return "just now";
    if (s < 5400) return `${Math.round(s / 60)} min ago`;
    if (s < 129600) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)} days ago`;
  }
  function until(s) {
    if (s <= 0) return "Overdue";
    if (s < 5400) return `in ${Math.max(1, Math.round(s / 60))} min`;
    if (s < 172800) return `in ${Math.round(s / 3600)} h`;
    return `in ${Math.round(s / 86400)} days`;
  }

  // ---- Map ----
  // Turns a list of corners into a path with rounded bends.
  function route(pts) {
    let d = `M${pts[0]}`;
    for (let i = 1; i < pts.length - 1; i++) {
      const [a, b, c] = [pts[i - 1], pts[i], pts[i + 1]];
      const cut = (p, q) => {
        const len = Math.hypot(q[0] - p[0], q[1] - p[1]), t = Math.min(22, len / 2) / len;
        return [p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t];
      };
      d += `L${cut(b, a)}Q${b} ${cut(b, c)}`;
    }
    return `${d}L${pts.at(-1)}`;
  }

  function drawMap() {
    const layers = { track: el("svg:g"), train: el("svg:g"), label: el("svg:g"), stop: el("svg:g") };
    for (const line of net.line) {
      const path = el("svg:path", { class: "track", d: route(line.points), stroke: line.color });
      layers.track.append(path);
      const text = el("svg:tspan", { class: "line-rate", dx: 12 });
      const [x, y] = line.label;
      const g = el("svg:g", { role: "button", tabindex: 0, "aria-label": `${line.name} line` },
        el("svg:rect", { class: "hit", x: x - 12, y: y - 30, width: 250, height: 64 }),
        el("svg:text", { class: "line-name", x, y, fill: line.color }, line.name, text));
      layers.label.append(tappable(g, () => show("line", line.id)));
      tracks[line.id] = { path, text, trains: [], layer: layers.train, line };
    }
    for (const s of net.station) {
      const [x, y] = s.at, sub = el("svg:text", { class: "sub" });
      const g = el("svg:g", { role: "button", tabindex: 0 });
      if (s.hub) {
        const [top, bottom] = s.hub;
        sub.setAttribute("x", x); sub.setAttribute("y", bottom + 58);
        g.append(el("svg:rect", { class: "hit", x: x - 60, y: top - 10, width: 120, height: bottom - top + 80 }),
          el("svg:rect", { class: "stop", x: x - 19, y: top, width: 38, height: bottom - top, rx: 19 }),
          el("svg:text", { class: "name hubname", x, y: bottom + 34 }, s.name), sub);
      } else {
        sub.setAttribute("x", x); sub.setAttribute("y", y + 63);
        g.append(el("svg:rect", { class: "hit", x: x - 90, y: y - 26, width: 180, height: 98 }),
          el("svg:circle", { class: "stop", cx: x, cy: y, r: 14 }),
          el("svg:path", { class: "mark bar", d: `M${x - 6} ${y}h12` }),
          el("svg:path", { class: "mark cross", d: `M${x - 6} ${y - 6}l12 12m0-12l-12 12` }),
          el("svg:text", { class: "name", x, y: y + 41 }, s.name), sub);
      }
      layers.stop.append(tappable(g, () => show("station", s.id)));
      stops[s.id] = { g, sub, name: s.name };
    }
    $("map").replaceChildren(layers.track, layers.train, layers.label, layers.stop);
  }

  // More traffic means more trains and faster ones, on a log scale: 1 kb/s is one, 100 Mb/s is six.
  let solid = null, want3d = true, slow = 0;
  const showing3d = () => view === "map" && want3d && solid;
  function placeMap() {
    $("map").toggleAttribute("hidden", view !== "map" || !!showing3d());
    $("map3d").toggleAttribute("hidden", !showing3d());
    $("flat").toggleAttribute("hidden", view !== "map");
    $("flat").textContent = showing3d() ? "Flat map" : "3D map";
  }
  async function start3d() {
    try {
      const { createMap3d } = await import("./map3d.js");
      solid = createMap3d($("map3d"), net, show);
      window.LAB_3D = solid.info; // draw calls and triangles, for checking the load on the Pi
      if (state) drawState();
    } catch (err) { console.warn("No 3D here, staying flat", err); want3d = false; }
    placeMap();
  }
  $("flat").addEventListener("click", () => {
    want3d = !showing3d();
    slow = 0;
    try { localStorage.setItem("map", want3d ? "3d" : "flat"); } catch { /* not remembered, no harm */ }
    if (want3d && !solid) start3d(); else placeMap();
  });

  const trainsFor = (bps) => bps >= 1e3 ? Math.min(6, Math.round(Math.log10(bps) - 2)) : 0;
  function schedule(id, traffic, shut) {
    const t = tracks[id];
    t.path.classList.toggle("shut", shut);
    const want = { in: shut || calm ? 0 : trainsFor(traffic.in), out: shut || calm ? 0 : trainsFor(traffic.out) };
    const length = t.path.getTotalLength();
    for (const dir of ["in", "out"]) {
      const mine = t.trains.filter((x) => x.dir === dir);
      const had = mine.length;
      for (const extra of mine.splice(want[dir])) { extra.node.remove(); t.trains.splice(t.trains.indexOf(extra), 1); }
      const changed = had !== want[dir];
      while (mine.length < want[dir]) {
        const node = el("svg:rect", { class: "train", x: -13, y: -2.5, width: 26, height: 5, rx: 2.5 });
        t.layer.append(node);
        const train = { dir, node, at: 0 };
        mine.push(train); t.trains.push(train);
      }
      // Evenly spaced, so trains going the same way never pile up.
      if (changed) mine.forEach((train, i) => { train.at = (i + 0.5) / mine.length * length; });
      for (const train of mine) train.speed = 24 + want[dir] * 16;
    }
  }
  let before = 0;
  function run(now) {
    requestAnimationFrame(run);
    if (now - before < 32) return; // 30 frames a second is plenty and keeps the Pi cool
    const dt = Math.min(0.1, (now - before) / 1000);
    const late = now - before;
    before = now;
    if (view !== "map") return;
    if (showing3d()) {
      solid.frame(dt);
      // Under 8 frames a second for 5 seconds: this machine can't do 3D, so go flat.
      slow = late > 125 && late < 2000 ? slow + late : 0;
      if (slow > 5000) { console.warn("3D is too slow here, going flat"); want3d = false; placeMap(); }
      return;
    }
    for (const t of Object.values(tracks)) {
      if (!t.trains.length) continue;
      const length = t.length ??= t.path.getTotalLength();
      for (const train of t.trains) {
        train.at = (train.at + train.speed * dt * (train.dir === "out" ? 1 : -1) + length) % length;
        const p = t.path.getPointAtLength(train.at), q = t.path.getPointAtLength(Math.min(length, train.at + 2));
        const o = q.x === p.x && q.y === p.y ? t.path.getPointAtLength(length - 2) : p;
        const angle = Math.atan2(q.y - o.y, q.x - o.x) * 57.296;
        train.node.setAttribute("transform", `translate(${p.x} ${p.y}) rotate(${angle})`);
      }
    }
  }

  const SHORT = { up: "", down: "Not answering", closed: "Closed", unwatched: "No check yet", unknown: "No reading", warn: "Needs a look" };
  function drawState() {
    const { headline } = state;
    $("headline").textContent = headline.text;
    const head = document.querySelector("header");
    head.className = `${headline.state}${headline.text.length > 46 ? " long" : ""}`;
    for (const [id, s] of Object.entries(state.stations)) {
      stops[id].g.setAttribute("class", s.state);
      stops[id].g.setAttribute("aria-label", `${stops[id].name}: ${s.note}`);
      stops[id].sub.textContent = SHORT[s.state];
      solid?.setStation(id, s.state, SHORT[s.state]);
    }
    const isDown = (id) => state.stations[id].state === "down";
    for (const [id, traffic] of Object.entries(state.lines)) {
      const viaInternet = ["internet", "remote", "cloud"].includes(id);
      const shut = isDown("fw01") || (viaInternet && isDown("world"));
      const text = shut ? "Closed" : traffic.in == null ? "No data" : rate(traffic.in + traffic.out);
      tracks[id].text.textContent = text;
      schedule(id, traffic, shut);
      const count = (bps) => shut || calm ? 0 : trainsFor(bps);
      solid?.setLine(id, { shut, text, in: count(traffic.in), out: count(traffic.out) });
    }
    $("count").hidden = !state.problems.length;
    $("count").textContent = state.problems.length;
    drawTimetable();
    drawProblems();
    drawScreen();
    drawSheet();
    dim();
  }

  // ---- Timetable: a row flips over when it changes, like a station board ----
  let shown = [];
  function drawTimetable() {
    const next = state.timetable.map((row) => {
      const due = row.due && new Date(row.due * 1000);
      const far = due && row.due - state.now > 604800;
      const stamp = !due ? "" : far
        ? due.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })
        : due.toLocaleString("en-GB", { weekday: "short", hour: "2-digit", minute: "2-digit" });
      return [due ? until(row.due - state.now) : "Unknown", stamp, row.name, row.place, row.note, row.state];
    });
    next.forEach((row, i) => {
      if (String(shown[i]) === String(row)) return;
      const cell = (...kids) => el("td", {}, el("div", { class: "flip" }, ...kids));
      const status = cell(row[4]);
      status.className = `is-${row[5]}`;
      const tr = el("tr", {}, cell(row[0], el("small", {}, row[1])), cell(row[2]), cell(row[3]), status);
      if ($("rows").children[i]) $("rows").children[i].replaceWith(tr); else $("rows").append(tr);
    });
    while ($("rows").children.length > next.length) $("rows").lastChild.remove();
    shown = next;
  }

  function drawProblems() {
    if (!state.problems.length) {
      const live = state.zabbix.ok;
      $("problems").replaceChildren(el("div", { class: "empty" }, live ? "No problems" : "No data from Zabbix",
        el("p", {}, live ? "Zabbix has nothing open right now."
          : "Check that mon01 is running, then its address and token on this Pi.")));
      return;
    }
    $("problems").replaceChildren(...state.problems.map((p) => {
      const name = p.station ? stops[p.station].name : p.host;
      const row = el("button", { class: "problem" }, el("b", { class: p.severity >= 4 ? "is-crit" : "is-warn" }, name),
        el("span", {}, p.text), el("time", {}, ago(state.now - p.since)));
      if (p.station) row.addEventListener("click", () => { go("map"); show("station", p.station); });
      return row;
    }));
  }

  const station = (id) => show("station", id);
  function drawScreen() {
    if (!state) return;
    if (view === "capacity") LabScreens.capacity($("capacity"), state);
    if (view === "night") LabScreens.night($("night"), state);
    if (view === "security") LabScreens.security($("security"), state);
    if (view === "rack") LabScreens.rack($("rack"), state, net, station);
  }

  // ---- Side sheet: details for one station or one line ----
  function show(kind, id) { open = { kind, id }; drawSheet(); }
  function shut() { open = null; $("sheet").hidden = true; }
  function facts(rows) {
    return el("dl", {}, ...rows.flatMap(([k, v, bad]) => [el("dt", {}, k), el("dd", bad ? { class: "bad" } : {}, v)]));
  }
  function spark(history, color) {
    const svg = el("svg:svg", { id: "spark", viewBox: "0 0 404 150", role: "img", "aria-label": "Traffic, last hour" });
    const top = Math.max(1000, ...history.flatMap((h) => [h[1], h[2]]));
    const x = (t) => 404 - (state.now - t) / 3600 * 404, y = (v) => 146 - v / top * 138;
    for (const [i, attrs] of [[2, { class: "away" }], [1, { stroke: color }]]) {
      svg.append(el("svg:path", { ...attrs, d: history.map((h, n) => `${n ? "L" : "M"}${x(h[0]).toFixed(1)} ${y(h[i]).toFixed(1)}`).join("") }));
    }
    return svg;
  }
  function drawSheet() {
    const sheet = $("sheet");
    if (!open) return;
    const close = el("button", { id: "close" }, "Close");
    close.addEventListener("click", shut);
    let atX, body;
    if (open.kind === "station") {
      const s = net.station.find((x) => x.id === open.id), now = state.stations[open.id];
      atX = view === "rack" ? 0 : s.at[0];
      const rows = now.checks.map((c) => [`${c.name}, from ${c.by}`, c.ok == null ? "No reading" : c.ok ? "Yes" : "No", c.ok === false && now.state === "down"]);
      if (s.address) rows.unshift(["Address", s.address]);
      body = [el("h2", {}, s.name), el("p", { class: "role" }, s.role), el("p", { class: `verdict ${now.state}` }, now.note), facts([...rows, ...now.facts])];
    } else {
      const line = net.line.find((x) => x.id === open.id), t = state.lines[open.id];
      atX = line.label[0];
      const peak = Math.max(0, ...t.history.map((h) => h[1] + h[2]));
      body = [el("h2", {}, `${line.name} line`), el("p", { class: "role" }, line.detail),
        t.history.length > 1 ? spark(t.history, line.color) : el("p", { class: "verdict" }, "Collecting the last hour"),
        facts([["Towards fw01", rate(t.in)], ["Away from fw01 (white)", rate(t.out)], ["Busiest in the last hour", t.history.length ? rate(peak) : "No reading"]])];
      if (line.note) body.push(el("p", { class: "role" }, line.note));
    }
    sheet.className = atX > 640 ? "left" : "right";
    sheet.replaceChildren(close, ...body);
    sheet.hidden = false;
  }

  // ---- Views, clock, night ----
  function go(to) {
    view = to;
    shut();
    placeMap();
    for (const id of ["timetable", "problems", "capacity", "night", "security", "rack", "drill"]) $(id).toggleAttribute("hidden", id !== to);
    for (const b of document.querySelectorAll("nav button")) b.setAttribute("aria-pressed", b.dataset.view === to);
    drawScreen();
    if (to === "drill") LabScreens.drill($("drill"), read);
    if (to === "timetable") {
      [...$("rows").children].forEach((tr, i) => tr.querySelectorAll(".flip").forEach((c) => {
        c.style.animationDelay = `${i * 45}ms`;
      }));
    }
  }
  function dim() {
    $("screen").classList.toggle("night", !!state?.night && Date.now() - wokenAt > 60000);
  }
  function tick() {
    const now = new Date();
    $("time").textContent = now.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
    $("date").textContent = now.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
    if (view !== "map" || open) if (Date.now() - touchedAt > (view === "drill" ? 300000 : 120000)) go("map"); // back to the map by itself
    if (lastGood && Date.now() - lastGood > 60000) {
      $("headline").textContent = "This screen has lost its own data feed";
      document.querySelector("header").className = "down";
    }
    dim();
  }
  // The first tap on a dark screen only wakes it.
  addEventListener("click", (e) => {
    if ($("screen").classList.contains("night") && $("screen").contains(e.target)) { e.stopPropagation(); e.preventDefault(); }
    wokenAt = touchedAt = Date.now();
    dim();
  }, true);
  addEventListener("contextmenu", (e) => e.preventDefault());

  const read = window.LAB_FEED ?? (async (what) => {
    const answer = await fetch(`/api/${what}`);
    if (!answer.ok) throw new Error(answer.status);
    return answer.json();
  });
  async function refresh() {
    try {
      state = await read("state");
      lastGood = Date.now();
      drawState();
    } catch (err) { console.error(err); }
  }
  async function start() {
    try { net = await read("map"); } catch { return setTimeout(start, 2000); }
    drawMap();
    for (const b of document.querySelectorAll("nav button")) b.addEventListener("click", () => go(b.dataset.view));
    tick(); setInterval(tick, 1000);
    await refresh(); setInterval(refresh, 5000);
    window.LAB_REFRESH = refresh;
    try { want3d = localStorage.getItem("map") !== "flat"; } catch { /* 3D is the default */ }
    if (want3d) start3d(); else placeMap();
    requestAnimationFrame(run);
  }
  start();
})();
