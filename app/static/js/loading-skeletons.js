(() => {
  const imageStates = new WeakMap();
  const imageSource = image => {
    const pictureSources = image.closest('picture');
    const pictureSrcset = pictureSources
      ? [...pictureSources.querySelectorAll('source[srcset]')].map(source => source.getAttribute('srcset')).join('|')
      : '';
    return [image.getAttribute('src') || '', image.getAttribute('srcset') || '', pictureSrcset].join('\u0000');
  };

  const manageImage = image => {
    const source = imageSource(image);
    if (!source.replace(/\u0000/g, '')) {
      image.classList.remove('fity-image-loading');
      image.dataset.fityImageState = 'idle';
      imageStates.delete(image);
      return;
    }

    const previous = imageStates.get(image);
    if (previous?.source === source) return;

    const request = {source};
    imageStates.set(image, request);
    image.dataset.fityImageState = 'loading';
    image.classList.add('fity-image-loading');

    const finish = loaded => {
      if (imageStates.get(image) !== request || imageSource(image) !== source) return;
      image.classList.remove('fity-image-loading');
      image.dataset.fityImageState = loaded ? 'loaded' : 'error';
    };

    image.addEventListener('load', () => finish(true), {once: true});
    image.addEventListener('error', () => finish(false), {once: true});
    if (image.complete) finish(image.naturalWidth > 0);
  };

  const manageImages = node => {
    if (!(node instanceof Element)) return;
    if (node instanceof HTMLImageElement) manageImage(node);
    node.querySelectorAll('img').forEach(manageImage);
  };

  manageImages(document.documentElement);
  new MutationObserver(records => {
    records.forEach(record => {
      if (record.type === 'childList') {
        record.addedNodes.forEach(manageImages);
      } else if (record.target instanceof HTMLImageElement) {
        manageImage(record.target);
      } else if (record.target instanceof HTMLSourceElement) {
        const image = record.target.closest('picture')?.querySelector('img');
        if (image) manageImage(image);
      }
    });
  }).observe(document.documentElement, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ['src', 'srcset'],
  });

  const navigationSkeleton = document.querySelector('[data-fity-navigation-skeleton]');
  const navigationLayouts = navigationSkeleton
    ? [...navigationSkeleton.querySelectorAll('[data-fity-navigation-layout]')]
    : [];
  const hideNavigationSkeleton = () => {
    if (!navigationSkeleton) return;
    navigationSkeleton.hidden = true;
    navigationSkeleton.setAttribute('aria-hidden', 'true');
  };
  const showNavigationSkeleton = url => {
    if (!navigationSkeleton) return;
    const path = url.pathname;
    const layout = /^\/admin(?:\/|$)|^\/support\/(?:admin|team)(?:\/|$)/.test(path)
      ? 'admin'
      : /^\/account(?:\/|$)|^\/wishlist(?:\/|$)|^\/inbox(?:\/|$)/.test(path)
        ? 'account'
        : /^\/product\//.test(path)
          ? 'product'
          : 'catalog';
    navigationLayouts.forEach(section => {
      section.hidden = section.dataset.fityNavigationLayout !== layout;
    });
    navigationSkeleton.hidden = false;
    navigationSkeleton.setAttribute('aria-hidden', 'false');
  };

  const eligibleNavigation = (url, currentUrl) => (
    url.origin === currentUrl.origin
    && (url.pathname !== currentUrl.pathname || url.search !== currentUrl.search)
  );

  document.addEventListener('click', event => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    if (!link || link.hasAttribute('download') || (link.target && link.target !== '_self')) return;

    let destination;
    try {
      destination = new URL(link.href, window.location.href);
    } catch {
      return;
    }
    if (!eligibleNavigation(destination, window.location)) return;

    showNavigationSkeleton(destination);
    window.setTimeout(() => {
      if (event.defaultPrevented) hideNavigationSkeleton();
    }, 0);
  }, true);

  document.addEventListener('submit', event => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || (form.target && form.target !== '_self')) return;

    let destination;
    try {
      destination = new URL(form.action || window.location.href, window.location.href);
    } catch {
      return;
    }
    if (destination.origin !== window.location.origin) return;
    if (form.method.toLowerCase() === 'get' && !eligibleNavigation(destination, window.location)) return;

    showNavigationSkeleton(destination);
    window.setTimeout(() => {
      if (event.defaultPrevented) hideNavigationSkeleton();
    }, 0);
  }, true);

  window.addEventListener('pageshow', hideNavigationSkeleton);
})();
