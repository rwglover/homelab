"use strict";
// The screens beside the map. Each one draws itself from /api/state; text goes in as text.
window.LabScreens = (() => {
  const NS = "http://www.w3.org/2000/svg";
  function el(tag, attrs = {}, ...kids) {
    const node = tag.startsWith("svg:") ? document.createElementNS(NS, tag.slice(4)) : document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    node.append(...kids.filter((k) => k != null));
    return node;
  }
  const fill = (root, ...kids) => root.replaceChildren(...kids.filter((k) => k != null));
  const clock = (t) => new Date(t * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  const gib = (b) => `${(b / 2 ** 30).toFixed(1)} GB`;
  const word = (state, text) => el("span", { class: `word is-${state}` }, text);

  // ---- Capacity ----
  function trend(series, now, days, width, height) {
    const svg = el("svg:svg", { class: "trend", viewBox: `0 0 ${width} ${height}`, width, height, role: "img", "aria-label": `Last ${days > 1 ? `${days} days` : "24 hours"}` });
    const x = (t) => width - (now - t) / (days * 86400) * width, y = (v) => height - 2 - Math.min(100, v) / 100 * (height - 4);
    for (const limit of days > 1 ? [80] : []) {
      svg.append(el("svg:path", { class: "limit", d: `M0 ${y(limit)}H${width}` }),
        el("svg:text", { class: "axis", x: 2, y: y(limit) - 6 }, "80%"));
    }
    const seen = series.filter(([t]) => t >= now - days * 86400);
    if (seen.length > 1) {
      const d = seen.map(([t, v], i) => `${i ? "L" : "M"}${x(t).toFixed(1)} ${y(v).toFixed(1)}`).join("");
      svg.append(el("svg:path", { class: "fill", d: `${d}V${height}H${x(seen[0][0]).toFixed(1)}Z` }), el("svg:path", { class: "line", d }));
    }
    svg.append(el("svg:path", { class: "base", d: `M0 ${height - 1}H${width}` }));
    return svg;
  }
  function capacity(root, s) {
    const figure = (m) => el("div", { class: `figure${m.now == null ? " none" : ""}` }, m.now == null ? "No data" : `${Math.round(m.now)}%`);
    const loads = s.capacity.meters.filter((m) => m.kind === "load").map((m) => el("article", { class: "load" },
      el("h2", {}, m.name, el("small", {}, m.place)), figure(m), trend(m.series, s.now, 1, 250, 92), word(m.state, m.note)));
    const most = Math.max(1, ...s.capacity.guests.map((g) => g.bytes));
    const guests = s.capacity.guests.slice(0, 6).map((g) => {
      const bar = el("i");
      bar.style.width = `${g.bytes / most * 100}%`;
      return el("div", { class: "guest" }, el("span", {}, g.name), el("div", {}, bar), el("b", {}, g.bytes == null ? "No reading" : g.bytes ? gib(g.bytes) : "Off"));
    });
    const more = s.capacity.guests.length - guests.length;
    if (more > 0) guests.push(el("p", { class: "quiet" }, `and ${more} more`));
    const disks = s.capacity.meters.filter((m) => m.kind === "disk").map((m) => el("article", { class: "disk" },
      el("div", {}, el("h2", {}, m.name, el("small", {}, m.place)), word(m.state, m.note)), trend(m.series, s.now, 30, 250, 96), figure(m)));
    root.replaceChildren(
      el("div", { class: "col" }, el("div", { class: "pair" }, ...loads),
        el("h3", {}, "Memory in use, by machine"), ...(guests.length ? guests : [el("p", { class: "quiet" }, "No reading")])),
      el("div", { class: "col" }, el("h3", {}, "Disks, last 30 days"), ...disks));
  }

  // ---- Night report ----
  function night(root, s) {
    const r = s.report, when = (t) => (t < r.from ? `Before ${clock(r.from)}` : clock(t)), span = r.to - r.from, W = 1216, x = (t) => Math.max(0, Math.min(W, (t - r.from) / span * W));
    const svg = el("svg:svg", { class: "hours", viewBox: `0 0 ${W} 150`, width: W, height: 150, role: "img", "aria-label": "The night, hour by hour" });
    svg.append(el("svg:rect", { class: "sky", x: 0, y: 40, width: W, height: 64 }));
    if (s.now < r.to) svg.append(el("svg:rect", { class: "ahead", x: x(s.now), y: 40, width: W - x(s.now), height: 64 }));
    for (let t = r.from; t <= r.to; t += 3600) {
      const last = t + 3600 > r.to;
      svg.append(el("svg:path", { class: "tick", d: `M${x(t)} 104v8` }),
        el("svg:text", { class: "axis", x: x(t), y: 134, "text-anchor": t === r.from ? "start" : last ? "end" : "middle" }, clock(t)));
    }
    for (const e of r.events) {
      const a = x(e.from), b = x(e.to ?? Math.min(s.now, r.to));
      svg.append(el("svg:rect", { class: `outage ${e.state}`, x: a, y: 40, width: Math.max(6, b - a), height: 64 }));
    }
    for (const b of r.backups) {
      svg.append(el("svg:circle", { class: `job ${b.state}`, cx: x(b.due), cy: 72, r: 11 }),
        el("svg:text", { class: "axis job-name", x: x(b.due), y: 28, "text-anchor": "middle" }, `${b.place} backup`));
    }
    const rows = [
      ...r.events.map((e) => [e.from, `${when(e.from)}${e.to ? ` to ${clock(e.to)}` : ", still open"}`, e.place, e.text, e.state]),
      ...r.backups.map((b) => [b.due, clock(b.due), b.place, `Backup. ${b.note}`, b.state]),
    ].sort((a, b) => a[0] - b[0]);
    // Two backups within minutes of each other would print over each other.
    const names = [...svg.querySelectorAll(".job-name")];
    names.forEach((n, i) => { if (i && n.getAttribute("x") - names[i - 1].getAttribute("x") < 130) { names[i - 1].setAttribute("text-anchor", "end"); n.setAttribute("text-anchor", "start"); } });
    fill(root,
      el("div", { class: "verdict" }, el("h2", { class: `is-${r.state}` }, r.text),
        el("p", { class: "quiet" }, `${clock(r.from)} to ${clock(r.to)}`)), svg,
      el("table", { class: "log" }, el("tbody", {}, ...rows.map(([, when, place, text, state]) =>
        el("tr", {}, el("td", {}, when), el("td", {}, place), el("td", {}, word(state, text)))))),
      rows.length ? null : el("p", { class: "quiet" }, "Nothing to list."));
  }

  // ---- Security: 24 hourly bars per counter, each on its own scale ----
  function security(root, s) {
    root.replaceChildren(...s.security.map((c) => {
      const W = 520, H = 92, top = Math.max(1, ...c.bars.map(([, v]) => v ?? 0));
      const svg = el("svg:svg", { class: "bars", viewBox: `0 0 ${W} ${H + 22}`, width: W, height: H + 22, role: "img", "aria-label": `${c.name}, last 24 hours` });
      const step = W / 24;
      c.bars.forEach(([t, v], i) => {
        if (v == null) svg.append(el("svg:rect", { class: "gap", x: i * step + 1, y: H - 6, width: step - 2, height: 6 }));
        else if (v) {
          const h = Math.max(3, v / top * (H - 4));
          svg.append(el("svg:rect", { x: i * step + 1, y: H - h, width: step - 2, height: h, rx: 2 }));
        }
        if (i % 6 === 0) svg.append(el("svg:text", { class: "axis", x: i * step + 1, y: H + 18 }, clock(t)));
      });
      svg.append(el("svg:path", { class: "base", d: `M0 ${H}H${W}` }));
      if (c.bars.length) svg.append(el("svg:text", { class: "axis", x: W, y: H + 18, "text-anchor": "end" }, clock(c.bars.at(-1)[0] + 3600)));
      return el("article", { class: "counter" },
        el("div", {}, el("h2", {}, c.name), el("p", { class: "quiet" }, c.about)), svg,
        el("div", { class: "tally" }, el("div", { class: `figure${c.total == null ? " none" : ""}` }, c.total == null ? "No data" : Math.round(c.total).toLocaleString("en-US")), word(c.state, c.note)));
    }));
  }

  // ---- Rack: drawn to scale, 1U is 1U ----
  function rack(root, s, net, open) {
    const U = 42, WIDE = 222 / 44.45 * U, left = 34, H = net.rack.slots * U;
    const svg = el("svg:svg", { viewBox: `0 0 860 ${H + 16}`, width: 860, height: H + 16, role: "group", "aria-label": "Rack, front view" });
    svg.append(el("svg:rect", { class: "frame", x: 2, y: 2, width: WIDE + left * 2 - 4, height: H + 12, rx: 6 }));
    for (let u = 1; u <= net.rack.slots; u++) {
      svg.append(el("svg:text", { class: "slot", x: 17, y: 8 + H - (u - 0.5) * U + 6, "text-anchor": "middle" }, u));
    }
    for (const unit of net.rack.unit) {
      const y = 8 + H - unit.top * U, h = unit.height * U, mid = y + h / 2, st = unit.station && s.stations[unit.station];
      const g = el("svg:g", st ? { role: "button", tabindex: 0, "aria-label": `${unit.name}: ${st.note}` } : {});
      if (unit.look !== "empty") g.append(el("svg:rect", { class: "unit", x: left, y: y + 1.5, width: WIDE, height: h - 3, rx: 3 }));
      if (unit.look === "screen") {
        g.append(el("svg:rect", { class: "glass", x: left + 20, y: y + 10, width: WIDE - 40, height: h - 20 }));
        ["#2FD3E8", "#A78BFA", "#F283BC"].forEach((c, i) => g.append(el("svg:path", { class: "mini", stroke: c, d: `M${left + 46} ${mid}h16l${18} ${(i - 1) * 26}h84` })));
        g.append(el("svg:circle", { class: "mini-hub", cx: left + 46, cy: mid, r: 7 }));
      }
      if (unit.look === "patch" || unit.look === "switch") {
        const ports = unit.look === "patch" ? 12 : 8;
        for (let i = 0; i < ports; i++) g.append(el("svg:rect", { class: "port", x: left + 14 + i * 14.5, y: mid - 5, width: 10, height: 10 }));
      }
      if (unit.look === "box") {
        for (let i = 0; i < 9; i++) g.append(el("svg:path", { class: "vent", d: `M${left + 16 + i * 9} ${mid - h / 2 + 12}v${h - 24}` }));
      }
      if (st) g.append(el("svg:circle", { class: `led ${st.state}`, cx: left + WIDE - 20, cy: mid, r: 8 }));
      const x = WIDE + left * 2;
      if (st || unit.look === "screen") {
        g.append(el("svg:path", { class: "lead", d: `M${x} ${mid}h34` }),
          el("svg:text", { class: "unit-name", x: x + 46, y: mid + 8 }, unit.name),
          el("svg:text", { class: "unit-note", x: x + 190, y: mid + 7 }, st ? st.note : "Raspberry Pi 5, 9 inch touchscreen"));
        g.prepend(el("svg:rect", { class: "hit", x: left, y, width: 800, height: h }));
      }
      if (st) g.addEventListener("click", () => open(unit.station));
      svg.append(g);
    }
    const guests = net.station.filter((x) => x.on_pve);
    fill(root, svg, el("div", { class: "inside" }, el("h3", {}, "Running inside pve01"),
      ...guests.map((g) => {
        const b = el("button", {}, el("i", { class: `dot ${s.stations[g.id].state}` }), el("span", {}, g.name));
        b.addEventListener("click", () => open(g.id));
        return b;
      }), net.rack.confirmed ? null : el("p", { class: "quiet" }, "The rack isn't built yet, so this is a plan.")));
  }

  // ---- Network+ drill ----
  const score = { right: 0, asked: 0, run: 0 };
  function drill(root, read) {
    async function next() {
      let q;
      try { q = await read("drill"); } catch { root.replaceChildren(el("p", { class: "quiet" }, "Couldn't get a question. Trying again when you come back.")); return; }
      const tally = el("p", { class: "quiet" }, score.asked ? `${score.right} of ${score.asked} right, ${score.run} in a row` : "Tap the right answer");
      const why = el("p", { class: "why" }), more = el("button", { class: "next" }, "Next question");
      more.style.visibility = "hidden";
      more.addEventListener("click", next);
      const buttons = q.choices.map((c, i) => {
        const b = el("button", { class: "choice" }, c);
        b.addEventListener("click", () => {
          const ok = i === q.answer;
          score.asked++; score.right += ok; score.run = ok ? score.run + 1 : 0;
          buttons.forEach((x, n) => { x.disabled = true; if (n === q.answer) { x.classList.add("good"); x.append(el("small", {}, "Right answer")); } });
          if (!ok) { b.classList.add("bad"); b.append(el("small", {}, "Your pick")); }
          tally.textContent = `${score.right} of ${score.asked} right, ${score.run} in a row`;
          why.textContent = q.why;
          more.style.visibility = "visible";
        });
        return b;
      });
      root.replaceChildren(el("div", { class: "top" }, el("h2", {}, q.ask), tally), el("div", { class: "choices" }, ...buttons),
        el("div", { class: "foot" }, why, more));
    }
    if (!root.querySelector(".choice:not(:disabled)")) next();
  }
  return { capacity, night, security, rack, drill };
})();
