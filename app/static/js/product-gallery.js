(() => {
  const gallery = document.querySelector('.product-gallery');
  const stage = gallery?.querySelector('[data-product-gallery]');
  const image = stage?.querySelector('#detail-product-image');
  const zoomLens = stage?.querySelector('[data-product-zoom-lens]');
  if (!gallery || !stage || !image) return;

  const zoomPane = document.createElement('div');
  zoomPane.className = 'product-image-zoom-pane';
  zoomPane.setAttribute('aria-hidden', 'true');
  document.body.append(zoomPane);
  const zoomMedia = window.matchMedia('(min-width: 1000px) and (hover: hover) and (pointer: fine)');
  const zoomFactor = 2.25;
  let zoomFrame = 0;

  const hideZoom = () => {
    stage.classList.remove('is-zooming');
    zoomPane.classList.remove('is-visible');
  };

  const updateZoom = event => {
    if (!zoomMedia.matches || !image.complete || !image.naturalWidth || event.pointerType === 'touch') {
      hideZoom();
      return;
    }

    const imageRect = image.getBoundingClientRect();
    const stageRect = stage.getBoundingClientRect();
    const pointerX = event.clientX - imageRect.left;
    const pointerY = event.clientY - imageRect.top;
    if (pointerX < 0 || pointerY < 0 || pointerX > imageRect.width || pointerY > imageRect.height) {
      hideZoom();
      return;
    }

    const paneWidth = Math.min(680, window.innerWidth * .49);
    const paneHeight = Math.min(700, window.innerHeight * .76);
    const lensWidth = Math.min(imageRect.width, paneWidth / zoomFactor);
    const lensHeight = Math.min(imageRect.height, paneHeight / zoomFactor);
    const imageX = Math.max(lensWidth / 2, Math.min(imageRect.width - lensWidth / 2, pointerX));
    const imageY = Math.max(lensHeight / 2, Math.min(imageRect.height - lensHeight / 2, pointerY));
    const lensLeft = imageRect.left - stageRect.left + imageX - lensWidth / 2;
    const lensTop = imageRect.top - stageRect.top + imageY - lensHeight / 2;

    if (zoomLens) {
      zoomLens.style.width = `${lensWidth}px`;
      zoomLens.style.height = `${lensHeight}px`;
      zoomLens.style.transform = `translate(${lensLeft}px, ${lensTop}px)`;
    }

    const paneLeft = stageRect.right + 16 + paneWidth <= window.innerWidth - 12
      ? stageRect.right + 16
      : Math.max(12, stageRect.left - paneWidth - 16);
    const paneTop = Math.max(12, Math.min(stageRect.top, window.innerHeight - paneHeight - 12));
    zoomPane.style.width = `${paneWidth}px`;
    zoomPane.style.height = `${paneHeight}px`;
    zoomPane.style.left = `${paneLeft}px`;
    zoomPane.style.top = `${paneTop}px`;
    zoomPane.style.backgroundImage = `url("${image.currentSrc || image.src}")`;
    zoomPane.style.backgroundSize = `${imageRect.width * zoomFactor}px ${imageRect.height * zoomFactor}px`;
    zoomPane.style.backgroundPosition = `${paneWidth / 2 - imageX * zoomFactor}px ${paneHeight / 2 - imageY * zoomFactor}px`;
    stage.classList.add('is-zooming');
    zoomPane.classList.add('is-visible');
  };

  stage.addEventListener('pointermove', event => {
    if (zoomFrame) cancelAnimationFrame(zoomFrame);
    zoomFrame = requestAnimationFrame(() => {
      zoomFrame = 0;
      updateZoom(event);
    });
  });
  stage.addEventListener('pointerleave', hideZoom);
  image.addEventListener('load', hideZoom);
  zoomMedia.addEventListener?.('change', hideZoom);
  window.addEventListener('resize', hideZoom, { passive: true });

  const thumbs = () => [...gallery.querySelectorAll('[data-product-thumb]')];
  const counter = gallery.querySelector('[data-product-image-count]');
  const dialog = gallery.querySelector('[data-product-image-dialog]');
  const lightboxImage = dialog?.querySelector('[data-product-lightbox-image]');
  const lightboxThumbs = () => [...(dialog?.querySelectorAll('[data-product-lightbox-thumb]') || [])];
  let currentIndex = thumbs().findIndex(thumb => thumb.dataset.productThumb === image.getAttribute('src'));

  const setImage = (source, alt, filename = '', scroll = false) => {
    if (!source) return;
    hideZoom();
    const items = thumbs();
    let index = items.findIndex(thumb => thumb.dataset.productThumb === source);
    if (index < 0 && filename) {
      index = items.findIndex(thumb => thumb.dataset.productThumbName === filename);
    }

    if (index >= 0) {
      const selected = items[index];
      source = selected.dataset.productThumb;
      alt = selected.dataset.productThumbAlt || alt;
      currentIndex = index;
    } else {
      currentIndex = -1;
    }

    image.src = source;
    image.alt = alt || image.dataset.productDefaultAlt || 'Product photo';
    items.forEach((thumb, thumbIndex) => {
      const active = thumbIndex === currentIndex;
      thumb.classList.toggle('active', active);
      if (active) thumb.setAttribute('aria-current', 'true');
      else thumb.removeAttribute('aria-current');
    });
    const dialogItems = lightboxThumbs();
    dialogItems.forEach((thumb, thumbIndex) => {
      const active = thumbIndex === currentIndex;
      thumb.classList.toggle('active', active);
      if (active) thumb.setAttribute('aria-current', 'true');
      else thumb.removeAttribute('aria-current');
    });

    if (counter) {
      counter.textContent = currentIndex >= 0
        ? `Photo ${currentIndex + 1} of ${items.length}`
        : 'Selected option photo';
    }
    if (scroll && currentIndex >= 0) {
      const behavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
      items[currentIndex].scrollIntoView({
        block: 'nearest',
        inline: 'nearest',
        behavior,
      });
      dialogItems[currentIndex]?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior });
    }
    if (dialog?.open && lightboxImage) {
      lightboxImage.src = image.src;
      lightboxImage.alt = image.alt;
    }
  };

  const stepImage = direction => {
    const items = thumbs();
    if (items.length < 2) return;
    const baseIndex = currentIndex >= 0 ? currentIndex : (direction > 0 ? -1 : 0);
    const nextIndex = (baseIndex + direction + items.length) % items.length;
    setImage(items[nextIndex].dataset.productThumb, items[nextIndex].dataset.productThumbAlt, '', true);
  };

  const syncSelectedVariant = () => {
    const option = document.querySelector('#variant-choice')?.selectedOptions[0];
    if (option?.value && option.dataset.image) {
      setImage(option.dataset.image, option.dataset.imageAlt, option.dataset.imageName || '');
    }
  };

  gallery.addEventListener('click', event => {
    const step = event.target.closest('[data-product-gallery-step]');
    if (step) {
      stepImage(Number(step.dataset.productGalleryStep));
      return;
    }

    const thumb = event.target.closest('[data-product-thumb]');
    if (thumb) {
      setImage(thumb.dataset.productThumb, thumb.dataset.productThumbAlt, thumb.dataset.productThumbName || '');
      return;
    }

    const lightboxStep = event.target.closest('[data-product-lightbox-step]');
    if (lightboxStep) {
      stepImage(Number(lightboxStep.dataset.productLightboxStep));
      return;
    }

    const lightboxThumb = event.target.closest('[data-product-lightbox-thumb]');
    if (lightboxThumb) {
      setImage(
        lightboxThumb.dataset.productLightboxThumb,
        lightboxThumb.dataset.productLightboxThumbAlt,
        lightboxThumb.dataset.productLightboxThumbName || '',
      );
      return;
    }

    if (event.target.closest('[data-product-image-zoom]') && dialog) {
      if (lightboxImage) {
        lightboxImage.src = image.src;
        lightboxImage.alt = image.alt;
      }
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
    }

    if (event.target.closest('[data-product-image-close]') && dialog?.open) {
      dialog.close();
    }
  });

  gallery.addEventListener('keydown', event => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    stepImage(event.key === 'ArrowRight' ? 1 : -1);
  });

  let touchStart = null;
  stage.addEventListener('touchstart', event => {
    touchStart = event.changedTouches.length === 1
      ? { x: event.changedTouches[0].clientX, y: event.changedTouches[0].clientY }
      : null;
  }, { passive: true });
  stage.addEventListener('touchend', event => {
    if (!touchStart || event.changedTouches.length !== 1) return;
    const deltaX = event.changedTouches[0].clientX - touchStart.x;
    const deltaY = event.changedTouches[0].clientY - touchStart.y;
    touchStart = null;
    if (Math.abs(deltaX) > 48 && Math.abs(deltaX) > Math.abs(deltaY) * 1.3) {
      stepImage(deltaX < 0 ? 1 : -1);
    }
  }, { passive: true });

  dialog?.addEventListener('click', event => {
    if (event.target === dialog) dialog.close();
  });

  document.addEventListener('change', event => {
    if (event.target?.id === 'variant-choice') syncSelectedVariant();
  });
  document.addEventListener('click', event => {
    if (event.target.closest('[data-variant-card], [data-variant-dimension]')) {
      window.requestAnimationFrame(syncSelectedVariant);
    }
  });
  document.addEventListener('DOMContentLoaded', syncSelectedVariant, { once: true });
})();
