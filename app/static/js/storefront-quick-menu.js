(() => {
  const menu = document.querySelector('#fity-site nav.storefront-quick-menu');
  if (!menu) return;

  const storageKey = 'fity-storefront-quick-menu-position';
  let drag = null;
  let suppressClickUntil = 0;

  const clamp = (value, min, max) => Math.min(Math.max(value, min), Math.max(min, max));

  function setPosition(left, top, save = false) {
    const rect = menu.getBoundingClientRect();
    const x = clamp(left, 8, window.innerWidth - rect.width - 8);
    const y = clamp(top, 8, window.innerHeight - rect.height - 8);
    menu.style.left = `${x}px`;
    menu.style.top = `${y}px`;
    menu.style.right = 'auto';
    menu.style.transform = 'none';
    if (save) {
      try {
        localStorage.setItem(storageKey, JSON.stringify({ x, y }));
      } catch (_) {}
    }
  }

  try {
    const stored = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (stored && Number.isFinite(stored.x) && Number.isFinite(stored.y)) {
      setPosition(stored.x, stored.y);
    }
  } catch (_) {}

  menu.addEventListener('pointerdown', (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    const rect = menu.getBoundingClientRect();
    drag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      left: rect.left,
      top: rect.top,
      moved: false,
    };
  });

  document.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (!drag.moved && Math.hypot(dx, dy) < 5) return;
    drag.moved = true;
    event.preventDefault();
    menu.classList.add('is-dragging');
    setPosition(drag.left + dx, drag.top + dy);
  }, { passive: false });

  function finishDrag(event) {
    if (!drag || event.pointerId !== drag.pointerId) return;
    if (drag.moved) {
      const rect = menu.getBoundingClientRect();
      setPosition(rect.left, rect.top, true);
      suppressClickUntil = Date.now() + 500;
    }
    menu.classList.remove('is-dragging');
    drag = null;
  }

  document.addEventListener('pointerup', finishDrag);
  document.addEventListener('pointercancel', finishDrag);

  menu.addEventListener('click', (event) => {
    if (Date.now() > suppressClickUntil) return;
    if (!event.target.closest('a, button')) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    suppressClickUntil = 0;
  }, true);

  window.addEventListener('resize', () => {
    if (menu.style.left) {
      const rect = menu.getBoundingClientRect();
      setPosition(rect.left, rect.top, true);
    }
  });

  menu.addEventListener('keydown', (event) => {
    if (!event.altKey || !event.key.startsWith('Arrow')) return;
    const step = event.shiftKey ? 40 : 12;
    const rect = menu.getBoundingClientRect();
    const dx = event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0;
    const dy = event.key === 'ArrowUp' ? -step : event.key === 'ArrowDown' ? step : 0;
    if (!dx && !dy) return;
    event.preventDefault();
    setPosition(rect.left + dx, rect.top + dy, true);
  });
})();
