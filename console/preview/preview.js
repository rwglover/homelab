// Preview only: hands the console made-up readings instead of the Pi's.
let current = "Normal day";
window.LAB_FEED = async (what) => {
  if (what === "map") return DATA.map;
  if (what === "drill") return DATA.drill[Math.floor(Math.random() * DATA.drill.length)];
  const s = structuredClone(DATA.scenarios[current]);
  const shift = Date.now() / 1000 - s.now;
  s.now += shift;
  for (const row of s.timetable) if (row.due) row.due += shift;
  for (const p of s.problems) p.since += shift;
  for (const line of Object.values(s.lines)) {
    for (const h of line.history) h[0] += shift;
    if (line.in != null) for (const dir of ["in", "out"]) line[dir] *= 0.8 + Math.random() * 0.4;
  }
  return s;
};
addEventListener("DOMContentLoaded", () => {
  const bar = document.createElement("div");
  bar.id = "try";
  const note = document.createElement("p");
  note.textContent = "Sample readings, not your live lab. Pick a situation, then tap stations and line names on the screen.";
  bar.append(note);
  for (const name of Object.keys(DATA.scenarios)) {
    const b = document.createElement("button");
    b.textContent = name;
    b.setAttribute("aria-pressed", name === current);
    b.addEventListener("click", () => {
      current = name;
      for (const other of bar.querySelectorAll("button")) other.setAttribute("aria-pressed", other === b);
      window.LAB_REFRESH();
    });
    bar.append(b);
  }
  document.body.append(bar);
  const fit = () => {
    const k = Math.min(1, document.documentElement.clientWidth / 1280), screen = document.getElementById("screen");
    screen.style.transform = `scale(${k})`;
    screen.style.marginBottom = `${720 * (k - 1)}px`;
  };
  addEventListener("resize", fit);
  fit();
});
