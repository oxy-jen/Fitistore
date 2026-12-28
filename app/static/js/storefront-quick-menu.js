(() => {
  const menu = document.querySelector('.storefront-quick-menu');
  if (!menu) return;

  const mobile = window.matchMedia('(max-width: 620px)');
  let footerObserver;

  const syncFooterVisibility = () => {
    footerObserver?.disconnect();
    menu.classList.remove('is-footer-visible');
    if (!mobile.matches) return;

    const footer = document.querySelector('footer.footer, footer.customer-account-footer');
    if (!footer || !('IntersectionObserver' in window)) return;
    footerObserver = new IntersectionObserver(([entry]) => {
      menu.classList.toggle('is-footer-visible', entry.isIntersecting);
    }, { threshold: 0 });
    footerObserver.observe(footer);
  };

  mobile.addEventListener?.('change', syncFooterVisibility);
  syncFooterVisibility();
})();
