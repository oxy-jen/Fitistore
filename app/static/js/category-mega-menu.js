document.addEventListener('DOMContentLoaded', () => {
  const header = document.querySelector('.site-header.storefront-header');
  const nav = header?.querySelector('#nav');
  const more = nav?.querySelector('[data-nav-more]');
  const menu = header?.querySelector('[data-category-mega-menu]');
  const trigger = header?.querySelector('[data-category-menu-trigger]');
  const backdrop = document.querySelector('[data-category-menu-backdrop]');
  if (!header || !nav || !menu || !trigger || !backdrop) return;

  const groupLinks = Array.from(nav.querySelectorAll('[data-category-menu-group]'));
  const panels = Array.from(menu.querySelectorAll('[data-category-menu-panel]'));
  const groupButtons = Array.from(menu.querySelectorAll('[data-category-menu-select]'));
  let closeTimer;
  let restoreFocusTarget = null;
  let triggerOpenedByHover = false;

  function setActiveGroup(group) {
    const activeGroup = panels.some((panel) => panel.dataset.categoryMenuPanel === group) ? group : 'all';
    for (const panel of panels) panel.hidden = panel.dataset.categoryMenuPanel !== activeGroup;
    for (const button of groupButtons) {
      button.setAttribute('aria-pressed', String(button.dataset.categoryMenuSelect === activeGroup));
    }
    for (const link of groupLinks) {
      link.setAttribute('aria-expanded', String(!menu.hidden && link.dataset.categoryMenuGroup === activeGroup));
    }
    menu.dataset.activeGroup = activeGroup;
  }

  function openMenu(group, opener = null) {
    window.clearTimeout(closeTimer);
    if (opener === trigger) restoreFocusTarget = trigger;
    menu.hidden = false;
    backdrop.hidden = false;
    header.classList.add('category-menu-open');
    setActiveGroup(group);
    trigger.setAttribute('aria-expanded', 'true');
  }

  function closeMenu() {
    window.clearTimeout(closeTimer);
    menu.hidden = true;
    backdrop.hidden = true;
    header.classList.remove('category-menu-open');
    trigger.setAttribute('aria-expanded', 'false');
    triggerOpenedByHover = false;
    restoreFocusTarget = null;
    for (const link of groupLinks) link.setAttribute('aria-expanded', 'false');
  }

  function openForCategory(event) {
    const link = event.target.closest('[data-category-menu-group]');
    if (
      link
      && nav.contains(link)
      && !link.closest('.nav-more-menu')
      && !nav.classList.contains('nav-more-open')
    ) {
      openMenu(link.dataset.categoryMenuGroup);
    }
  }

  more?.addEventListener('toggle', () => {
    if (more.open) closeMenu();
  });

  trigger.addEventListener('pointerenter', () => {
    triggerOpenedByHover = true;
    openMenu('all');
  });
  trigger.addEventListener('pointerleave', () => {
    triggerOpenedByHover = false;
  });
  trigger.addEventListener('click', (event) => {
    event.preventDefault();
    if (menu.hidden) openMenu('all', trigger);
    else if (menu.dataset.activeGroup !== 'all') openMenu('all', trigger);
    else if (triggerOpenedByHover) triggerOpenedByHover = false;
    else closeMenu();
  });

  nav.addEventListener('pointerover', openForCategory);
  nav.addEventListener('focusin', openForCategory);

  function selectSidebarCategory(event) {
    const button = event.target.closest('[data-category-menu-select]');
    if (button && menu.contains(button)) openMenu(button.dataset.categoryMenuSelect);
  }

  menu.addEventListener('pointerover', selectSidebarCategory);
  menu.addEventListener('focusin', selectSidebarCategory);
  menu.addEventListener('click', selectSidebarCategory);

  header.addEventListener('pointerenter', () => window.clearTimeout(closeTimer));
  header.addEventListener('pointerleave', () => {
    closeTimer = window.setTimeout(closeMenu, 180);
  });
  header.addEventListener('focusout', (event) => {
    if (!header.contains(event.relatedTarget)) closeMenu();
  });

  backdrop.addEventListener('click', closeMenu);
  document.addEventListener('pointerdown', (event) => {
    if (!menu.hidden && !header.contains(event.target)) closeMenu();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || menu.hidden) return;
    const focusTarget = restoreFocusTarget;
    closeMenu();
    focusTarget?.focus();
  });

  setActiveGroup('all');
});
