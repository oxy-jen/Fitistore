document.addEventListener('submit', event => {
  const form = event.target;
  if (!form.matches('[data-confirm-banner-delete]')) return;
  if (!window.confirm('Delete this banner?')) event.preventDefault();
});

document.querySelectorAll('.storefront-banner-edit-form').forEach(form => {
  const preview = form.querySelector('[data-banner-preview]');
  const stage = form.querySelector('[data-preview-stage]');
  const slide = preview?.querySelector('[data-banner-preview-slide]');
  const image = preview?.querySelector('[data-banner-preview-image]');
  const copy = preview?.querySelector('[data-banner-preview-copy]');
  const height = form.querySelector('[data-banner-height]');
  const width = form.querySelector('[data-banner-width]');
  const zoom = form.querySelector('[data-banner-zoom]');
  const offsetX = form.querySelector('[data-banner-offset-x]');
  const offsetY = form.querySelector('[data-banner-offset-y]');
  const textX = form.querySelector('[data-banner-text-x]');
  const textY = form.querySelector('[data-banner-text-y]');
  const darken = form.querySelector('[data-banner-darken]');
  const backgroundColor = form.querySelector('[data-banner-background-color]');
  const imageUpload = form.querySelector('[data-banner-image-upload]');
  const actionGroup = preview?.querySelector('[data-preview-actions]');
  const buttonX = form.querySelector('[data-banner-button-x]');
  const buttonY = form.querySelector('[data-banner-button-y]');
  let previewUrl = '';
  let dragOffset = null;
  let buttonDragOffset = null;

  const clamp = (value, minimum, maximum) => Math.min(maximum, Math.max(minimum, value));
  const readNumber = (input, fallback, minimum, maximum) => {
    const value = Number(input?.value);
    return Number.isFinite(value) ? clamp(value, minimum, maximum) : fallback;
  };
  const field = name => form.querySelector(`[name="${name}"]`);
  const setText = (element, value) => {
    if (!element) return;
    element.textContent = value;
    element.hidden = !value;
  };

  const updateCopy = () => {
    setText(preview?.querySelector('[data-preview-eyebrow]'), field('eyebrow')?.value.trim() || '');
    const heading = field('heading')?.value.trim() || '';
    const accent = field('heading_accent')?.value.trim() || '';
    const headingElement = preview?.querySelector('[data-preview-heading]');
    const mainHeading = preview?.querySelector('[data-preview-heading-main]');
    const accentHeading = preview?.querySelector('[data-preview-heading-accent]');
    const headingBreak = preview?.querySelector('[data-preview-heading-break]');
    setText(mainHeading, heading);
    setText(accentHeading, accent);
    if (headingElement) headingElement.hidden = !heading && !accent;
    if (headingBreak) headingBreak.hidden = !heading || !accent;
    setText(preview?.querySelector('[data-preview-description]'), field('description')?.value.trim() || '');

    const primaryLabel = field('button_label')?.value.trim() || '';
    const secondaryLabel = field('secondary_button_label')?.value.trim() || '';
    const primaryButton = actionGroup?.querySelector('[data-preview-button]');
    setText(preview?.querySelector('[data-preview-button-label]'), primaryLabel);
    if (primaryButton) primaryButton.hidden = !primaryLabel;
    const secondaryButton = actionGroup?.querySelector('[data-preview-secondary-button]');
    setText(secondaryButton, secondaryLabel);
    if (secondaryButton) secondaryButton.hidden = !secondaryLabel;
    if (actionGroup) actionGroup.hidden = !primaryLabel && !secondaryLabel;

    const theme = field('theme')?.value === 'light' ? 'light' : 'dark';
    slide?.classList.remove('home-banner-slide--light', 'home-banner-slide--dark');
    slide?.classList.add(`home-banner-slide--${theme}`);
    const textBackground = field('text_background')?.value === 'white';
    copy?.classList.toggle('home-banner-copy--white', textBackground);
    copy?.setAttribute('data-theme', theme);
    const hasCopy = Boolean(
      field('eyebrow')?.value.trim()
      || heading
      || accent
      || field('description')?.value.trim()
    );
    if (copy) copy.hidden = !hasCopy;
    slide?.classList.toggle(
      'home-banner-slide--image-only',
      !hasCopy
    );
  };

  const updatePreview = () => {
    if (!preview || !slide) return;
    const heightPixels = readNumber(height, 340, 240, 720);
    const widthPercent = readNumber(width, 100, 60, 100);
    const zoomPercent = readNumber(zoom, 100, 50, 100);
    const horizontalOffset = readNumber(offsetX, 0, -50, 50);
    const verticalOffset = readNumber(offsetY, 0, -50, 50);
    const darkenPercent = readNumber(darken, 0, 0, 80);
    const heading = field('heading')?.value.trim() || '';
    const accent = field('heading_accent')?.value.trim() || '';
    const hasCopy = Boolean(
      field('eyebrow')?.value.trim()
      || heading
      || accent
      || field('description')?.value.trim()
    );

    preview.style.setProperty('--banner-width', `${widthPercent}%`);
    const imageFitHeight = image?.naturalWidth && image.naturalHeight
      ? Math.ceil(preview.clientWidth * image.naturalHeight / image.naturalWidth)
      : heightPixels;
    const mobileImageOnly = stage?.dataset.previewSize === 'mobile' && !hasCopy;
    preview.style.setProperty(
      '--banner-height',
      `${Math.min(720, mobileImageOnly ? imageFitHeight : Math.max(heightPixels, imageFitHeight))}px`,
    );
    const color = /^#[0-9a-f]{6}$/i.test(backgroundColor?.value || '') ? backgroundColor.value : '#ffffff';
    preview.style.setProperty('--banner-background-color', color);
    slide.style.setProperty('--banner-background-color', color);
    slide.style.setProperty('--banner-image-zoom', String(zoomPercent / 100));
    slide.style.setProperty('--banner-image-offset-x', `${horizontalOffset}%`);
    slide.style.setProperty('--banner-image-offset-y', `${verticalOffset}%`);
    slide.style.setProperty('--banner-darken', String(darkenPercent / 100));
    slide.style.setProperty('--banner-button-x', `${readNumber(buttonX, 6, 0, 100)}%`);
    slide.style.setProperty('--banner-button-y', `${readNumber(buttonY, 60, 0, 100)}%`);

    if (height) height.value = String(heightPixels);
    if (width) width.value = String(widthPercent);
    if (zoom) zoom.value = String(zoomPercent);
    if (offsetX) offsetX.value = String(horizontalOffset);
    if (offsetY) offsetY.value = String(verticalOffset);
    if (darken) darken.value = String(darkenPercent);
    form.querySelector('[data-banner-height-value]')?.replaceChildren(`${heightPixels}px`);
    form.querySelector('[data-banner-width-value]')?.replaceChildren(`${widthPercent}%`);
    form.querySelector('[data-banner-zoom-value]')?.replaceChildren(`${zoomPercent}%`);
    form.querySelector('[data-banner-offset-x-value]')?.replaceChildren(`${horizontalOffset}%`);
    form.querySelector('[data-banner-offset-y-value]')?.replaceChildren(`${verticalOffset}%`);
    form.querySelector('[data-banner-darken-value]')?.replaceChildren(`${darkenPercent}%`);
    form.querySelector('[data-banner-text-x-value]')?.replaceChildren(`${readNumber(textX, 28, 0, 100)}%`);
    form.querySelector('[data-banner-text-y-value]')?.replaceChildren(`${readNumber(textY, 50, 0, 100)}%`);
    form.querySelector('[data-banner-button-x-value]')?.replaceChildren(`${readNumber(buttonX, 6, 0, 100)}%`);
    form.querySelector('[data-banner-button-y-value]')?.replaceChildren(`${readNumber(buttonY, 60, 0, 100)}%`);

    const horizontalPosition = readNumber(textX, 28, 0, 100);
    const verticalPosition = readNumber(textY, 50, 0, 100);
    slide.style.setProperty('--banner-text-x', `${horizontalPosition}%`);
    slide.style.setProperty('--banner-text-y', `${verticalPosition}%`);
    updateCopy();
    requestAnimationFrame(() => {
      clampTextPosition();
      clampButtonPosition();
    });
  };

  function clampButtonPosition() {
    if (!stage || !actionGroup || !slide || !buttonX || !buttonY || actionGroup.hidden) return;
    const slideRect = slide.getBoundingClientRect();
    const actionsRect = actionGroup.getBoundingClientRect();
    if (!slideRect.width || !slideRect.height || !actionsRect.width || !actionsRect.height) return;
    const maxX = Math.floor((Math.max(0, slideRect.width - actionsRect.width) / slideRect.width) * 100);
    const maxY = Math.floor((Math.max(0, slideRect.height - actionsRect.height) / slideRect.height) * 100);
    buttonX.max = String(maxX);
    buttonY.max = String(maxY);
    const x = readNumber(buttonX, 6, 0, maxX);
    const y = readNumber(buttonY, 60, 0, maxY);
    buttonX.value = String(x);
    buttonY.value = String(y);
    slide.style.setProperty('--banner-button-x', `${x}%`);
    slide.style.setProperty('--banner-button-y', `${y}%`);
    form.querySelector('[data-banner-button-x-value]')?.replaceChildren(`${x}%`);
    form.querySelector('[data-banner-button-y-value]')?.replaceChildren(`${y}%`);
  }

  function clampTextPosition() {
    if (!stage || !copy || !slide || !textX || !textY) return;
    const slideRect = slide.getBoundingClientRect();
    const copyRect = copy.getBoundingClientRect();
    if (!slideRect.width || !slideRect.height || copy.hidden) return;
    const maxLeft = Math.max(0, slideRect.width - copyRect.width);
    const halfCopyHeight = Math.min(copyRect.height / 2, slideRect.height / 2);
    const maxX = Math.floor((maxLeft / slideRect.width) * 100);
    const minY = Math.ceil((halfCopyHeight / slideRect.height) * 100);
    const maxY = Math.floor(((slideRect.height - halfCopyHeight) / slideRect.height) * 100);
    textX.max = String(maxX);
    textY.min = String(minY);
    textY.max = String(Math.max(minY, maxY));
    const x = readNumber(textX, 28, 0, maxX);
    const y = readNumber(textY, 50, minY, Math.max(minY, maxY));
    textX.value = String(x);
    textY.value = String(y);
    slide.style.setProperty('--banner-text-x', `${x}%`);
    slide.style.setProperty('--banner-text-y', `${y}%`);
    form.querySelector('[data-banner-text-x-value]')?.replaceChildren(`${x}%`);
    form.querySelector('[data-banner-text-y-value]')?.replaceChildren(`${y}%`);
  }

  [height, width, zoom, offsetX, offsetY, textX, textY, buttonX, buttonY, darken, backgroundColor].forEach(input => {
    input?.addEventListener('input', updatePreview);
  });
  image?.addEventListener('load', updatePreview);
  ['eyebrow', 'heading', 'heading_accent', 'description', 'button_label', 'secondary_button_label', 'theme', 'text_background']
    .map(field)
    .forEach(input => {
      input?.addEventListener('input', updatePreview);
      input?.addEventListener('change', updatePreview);
    });

  form.querySelectorAll('[data-banner-preview-mode]').forEach(button => {
    button.addEventListener('click', () => {
      const mode = button.dataset.bannerPreviewMode === 'mobile' ? 'mobile' : 'desktop';
      stage?.setAttribute('data-preview-size', mode);
      form.querySelectorAll('[data-banner-preview-mode]').forEach(modeButton => {
        modeButton.setAttribute('aria-pressed', String(modeButton === button));
      });
      requestAnimationFrame(updatePreview);
    });
  });

  actionGroup?.addEventListener('pointerdown', event => {
    if (!stage) return;
    const actionsRect = actionGroup.getBoundingClientRect();
    buttonDragOffset = {
      pointerId: event.pointerId,
      x: event.clientX - actionsRect.left,
      y: event.clientY - actionsRect.top,
    };
    actionGroup.setPointerCapture(event.pointerId);
    actionGroup.classList.add('is-dragging');
    event.preventDefault();
  });
  actionGroup?.addEventListener('pointermove', event => {
    if (!buttonDragOffset || buttonDragOffset.pointerId !== event.pointerId || !stage || !buttonX || !buttonY) return;
    const slideRect = slide.getBoundingClientRect();
    const actionsRect = actionGroup.getBoundingClientRect();
    if (!slideRect.width || !slideRect.height) return;
    const maxLeft = Math.max(0, slideRect.width - actionsRect.width);
    const maxTop = Math.max(0, slideRect.height - actionsRect.height);
    const left = clamp(event.clientX - slideRect.left - buttonDragOffset.x, 0, maxLeft);
    const top = clamp(event.clientY - slideRect.top - buttonDragOffset.y, 0, maxTop);
    buttonX.value = String(Math.round((left / slideRect.width) * 100));
    buttonY.value = String(Math.round((top / slideRect.height) * 100));
    updatePreview();
  });
  const stopButtonDragging = event => {
    if (!buttonDragOffset || buttonDragOffset.pointerId !== event.pointerId) return;
    buttonDragOffset = null;
    actionGroup?.classList.remove('is-dragging');
    if (actionGroup?.hasPointerCapture(event.pointerId)) actionGroup.releasePointerCapture(event.pointerId);
  };
  actionGroup?.addEventListener('pointerup', stopButtonDragging);
  actionGroup?.addEventListener('pointercancel', stopButtonDragging);

  copy?.addEventListener('pointerdown', event => {
    if (event.target.closest('.actions') || !stage) return;
    const copyRect = copy.getBoundingClientRect();
    dragOffset = {
      pointerId: event.pointerId,
      x: event.clientX - copyRect.left,
      y: event.clientY - (copyRect.top + copyRect.height / 2),
    };
    copy.setPointerCapture(event.pointerId);
    copy.classList.add('is-dragging');
    event.preventDefault();
  });
  copy?.addEventListener('pointermove', event => {
    if (!dragOffset || dragOffset.pointerId !== event.pointerId || !stage || !textX || !textY) return;
    const slideRect = slide.getBoundingClientRect();
    if (!slideRect.width || !slideRect.height) return;
    const left = event.clientX - slideRect.left - dragOffset.x;
    const centerY = event.clientY - slideRect.top - dragOffset.y;
    textX.value = String(Math.round(clamp((left / slideRect.width) * 100, 0, Number(textX.max))));
    textY.value = String(Math.round(clamp((centerY / slideRect.height) * 100, Number(textY.min), Number(textY.max))));
    updatePreview();
  });
  const stopDragging = event => {
    if (!dragOffset || dragOffset.pointerId !== event.pointerId) return;
    dragOffset = null;
    copy?.classList.remove('is-dragging');
    if (copy?.hasPointerCapture(event.pointerId)) copy.releasePointerCapture(event.pointerId);
  };
  copy?.addEventListener('pointerup', stopDragging);
  copy?.addEventListener('pointercancel', stopDragging);

  imageUpload?.addEventListener('change', () => {
    const file = imageUpload.files?.[0];
    if (!file || !image) return;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(file);
    image.src = previewUrl;
    image.hidden = false;
  });
  window.addEventListener('resize', updatePreview);
  window.addEventListener('pagehide', () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, { once: true });

  updatePreview();
});
