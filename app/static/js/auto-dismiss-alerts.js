(() => {
  const selector = '[data-auto-dismiss]';
  const duration = 5000;
  const timers = new WeakMap();

  function schedule(element) {
    const previousTimer = timers.get(element);
    if (previousTimer) window.clearTimeout(previousTimer);

    if (element.hidden || !element.textContent.trim()) return;

    timers.set(element, window.setTimeout(() => {
      if (!element.isConnected) return;
      const wrapper = element.closest('.flash-wrap, .support-knowledge-flashes');
      if (element.hasAttribute('data-auto-dismiss-remove')) {
        element.remove();
      } else {
        element.hidden = true;
      }

      if (wrapper && ![...wrapper.querySelectorAll(selector)].some((item) => !item.hidden)) {
        wrapper.hidden = true;
      }
    }, duration));
  }

  function collectOwner(element, matches) {
    if (!(element instanceof Element)) return;
    const owner = element.closest(selector);
    if (owner) matches.add(owner);
  }

  function collectAdded(node, matches) {
    if (!(node instanceof Element)) return;
    collectOwner(node, matches);
    node.querySelectorAll(selector).forEach((item) => matches.add(item));
  }

  document.querySelectorAll(selector).forEach(schedule);

  const observer = new MutationObserver((records) => {
    const changed = new Set();
    records.forEach((record) => {
      if (record.type === 'attributes') {
        collectOwner(record.target, changed);
      } else if (record.type === 'childList') {
        collectOwner(record.target, changed);
        record.addedNodes.forEach((node) => collectAdded(node, changed));
      } else if (record.type === 'characterData') {
        collectOwner(record.target.parentElement, changed);
      }
    });
    changed.forEach(schedule);
  });

  observer.observe(document.body, {
    attributes: true,
    attributeFilter: ['hidden'],
    childList: true,
    characterData: true,
    subtree: true,
  });
})();
