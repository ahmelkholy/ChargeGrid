const el = id => document.getElementById(id);
function update() {
  const kw = Number(el("power").value);
  const rate = Math.min(50, kw * 0.9);
  const knee = 60 - 12 * rate / 50;
  function minutes(energy) {
    const flat = (Math.min(energy, knee) - 12) / rate;
    const tail = energy > knee ? 12 / 50 * Math.log((60 - knee) / (60 - energy)) : 0;
    return 60 * (flat + tail);
  }
  const total = minutes(54);
  el("watts").textContent = kw + " kW";
  el("kw").textContent = kw;
  el("axis").textContent = el("minutes").textContent = total.toFixed(2) + " min";
  const points = Array.from({length: 141}, (_, i) =>
    (38 + 306 * minutes(12 + i * 0.3) / total) + "," + (150 - 130 * i / 140));
  el("curve").setAttribute("d", "M" + points.join(" L"));
}
el("power").addEventListener("input", update);
update();
