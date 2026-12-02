export default function ({data, parentElement, setTriggerValue}) {
  const card = parentElement.querySelector(".job-card");
  const fields = ["employer", "title", "location", "kind", "signal", "detail"];
  for (const field of fields) {
    card.querySelector(`[data-field="${field}"]`).textContent = data[field];
  }

  let start = null;
  let locked = false;
  const clear = () => {
    start = null;
    card.style.transform = "";
  };
  card.onpointerdown = (event) => {
    if (locked || !event.isPrimary || event.button !== 0) return;
    start = {x: event.clientX, y: event.clientY, pointer: event.pointerId};
    card.setPointerCapture(event.pointerId);
  };
  card.onpointermove = (event) => {
    if (start?.pointer !== event.pointerId) return;
    const x = event.clientX - start.x;
    const y = event.clientY - start.y;
    if (Math.abs(x) > 9 && Math.abs(x) > Math.abs(y) * 1.25) {
      const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (!reducedMotion) card.style.transform = `translateX(${Math.max(-28, Math.min(28, x / 4))}px)`;
    }
  };
  card.onpointerup = (event) => {
    if (start?.pointer !== event.pointerId) return;
    const x = event.clientX - start.x;
    const y = event.clientY - start.y;
    clear();
    if (Math.abs(x) >= 58 && Math.abs(x) > Math.abs(y) * 1.25) {
      locked = true;
      setTriggerValue("action", x > 0 ? "prepare" : "skip");
    }
  };
  card.onpointercancel = clear;
  card.onlostpointercapture = clear;
  return () => {
    card.onpointerdown = null;
    card.onpointermove = null;
    card.onpointerup = null;
    card.onpointercancel = null;
    card.onlostpointercapture = null;
  };
}
