export default function ({ data, parentElement, setTriggerValue }) {
  const card = parentElement.querySelector(".card");
  const go = parentElement.querySelector(".stamp.go");
  const no = parentElement.querySelector(".stamp.no");
  const buttons = parentElement.querySelectorAll("button");
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  for (const node of parentElement.querySelectorAll("[data-field]")) {
    const value = data[node.dataset.field];
    node.textContent = node.dataset.field === "left" ? `${value} ${value === 1 ? "role" : "roles"}` : value;
  }
  for (const list of parentElement.querySelectorAll("[data-list]")) {
    list.replaceChildren(...data[list.dataset.list].map((text) => {
      const item = document.createElement("li");
      item.textContent = text;
      return item;
    }));
  }
  card.dataset.tone = data.tone;

  let start = null;
  let decided = false;
  let timer = null;

  const settle = () => {
    start = null;
    if (decided) return;
    card.classList.remove("drag");
    card.style.transform = "";
    go.style.opacity = no.style.opacity = 0;
  };

  // One decision per card. The card leaves first and the server hears about it once.
  const decide = (action) => {
    if (decided) return;
    decided = true;
    for (const button of buttons) button.disabled = true;
    card.classList.remove("drag");
    if (still) {
      setTriggerValue("action", action);
      return;
    }
    (action === "prepare" ? go : no).style.opacity = 1;
    card.classList.add("out");
    card.style.transform = `translateX(${action === "prepare" ? 120 : -120}%) rotate(${action === "prepare" ? 8 : -8}deg)`;
    timer = setTimeout(() => setTriggerValue("action", action), 200);
  };

  card.onpointerdown = (event) => {
    if (decided || !event.isPrimary || event.button !== 0) return;
    start = { x: event.clientX, y: event.clientY, pointer: event.pointerId };
  };
  card.onpointermove = (event) => {
    if (start?.pointer !== event.pointerId) return;
    const x = event.clientX - start.x;
    const y = event.clientY - start.y;
    if (!start.dragging) {
      if (Math.abs(x) < 10 || Math.abs(x) < Math.abs(y) * 1.25) return;
      start.dragging = true;
      card.setPointerCapture(event.pointerId);
      card.classList.add("drag");
    }
    if (!still) card.style.transform = `translateX(${x}px) rotate(${x / 28}deg)`;
    go.style.opacity = Math.max(0, Math.min(1, x / 90));
    no.style.opacity = Math.max(0, Math.min(1, -x / 90));
  };
  card.onpointerup = (event) => {
    if (start?.pointer !== event.pointerId) return;
    const x = event.clientX - start.x;
    const far = start.dragging && Math.abs(x) >= 90;
    if (far) decide(x > 0 ? "prepare" : "skip");
    settle();
  };
  card.onpointercancel = settle;
  // Touch starts out captured by the element under the finger. When the card takes over,
  // that element's lostpointercapture bubbles up here and must not cancel the drag.
  card.onlostpointercapture = (event) => {
    if (event.target === card) settle();
  };
  parentElement.querySelector(".skip").onclick = () => decide("skip");
  parentElement.querySelector(".apply").onclick = () => decide("prepare");

  return () => {
    clearTimeout(timer);
    card.onpointerdown = card.onpointermove = card.onpointerup = null;
    card.onpointercancel = card.onlostpointercapture = null;
    for (const button of buttons) button.onclick = null;
  };
}
