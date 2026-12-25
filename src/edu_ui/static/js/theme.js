(() => {
  "use strict";
  const key = "eduagent-theme";
  const root = document.documentElement;
  const read = () => root.dataset.theme === "dark" ? "dark" : "light";
  const drags = new WeakMap();
  const suppressClick = new WeakSet();
  const apply = (mode) => {
    root.dataset.theme = mode;
    const label = mode === "dark" ? "Chuyển sang giao diện sáng" : "Chuyển sang giao diện tối";
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.setAttribute("aria-label", label);
      button.setAttribute("title", label);
      button.setAttribute("aria-pressed", String(mode === "dark"));
    });
  };
  const save = (mode, button) => {
    try {
      localStorage.setItem(key, mode);
    } catch {
      button.title = "Giao diện đã đổi nhưng không thể lưu lựa chọn";
    }
    apply(mode);
  };
  apply(read());
  document.addEventListener("DOMContentLoaded", () => {
    apply(read());
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.addEventListener("pointerdown", (event) => {
        if (!event.isPrimary || (event.pointerType === "mouse" && event.button !== 0)) return;
        drags.set(button, {pointerId: event.pointerId, x: event.clientX, y: event.clientY});
        button.setPointerCapture?.(event.pointerId);
      });
      button.addEventListener("pointerup", (event) => {
        const drag = drags.get(button);
        if (!drag || drag.pointerId !== event.pointerId) return;
        drags.delete(button);
        const dx = event.clientX - drag.x;
        const dy = event.clientY - drag.y;
        if (Math.max(Math.abs(dx), Math.abs(dy)) < 8) return;
        suppressClick.add(button);
        setTimeout(() => suppressClick.delete(button), 0);
        if (Math.abs(dx) <= Math.abs(dy)) return;
        const midpoint = button.getBoundingClientRect().left + button.getBoundingClientRect().width / 2;
        const mode = event.clientX < midpoint ? "light" : "dark";
        if (root.dataset.theme !== mode) save(mode, button);
      });
      button.addEventListener("pointercancel", () => drags.delete(button));
      button.addEventListener("click", () => {
        if (suppressClick.has(button)) {suppressClick.delete(button); return;}
        const next = root.dataset.theme === "dark" ? "light" : "dark";
        save(next, button);
      });
    });
  });
})();
