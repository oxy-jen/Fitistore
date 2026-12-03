document.addEventListener('submit', event => {
  const form = event.target;
  if (!form.matches('[data-confirm-banner-delete]')) return;
  if (!window.confirm('Delete this banner?')) event.preventDefault();
});

document.querySelectorAll('.storefront-banner-edit-form').forEach(form => {
  const preview = form.querySelector('[data-banner-preview]');
  const image = preview?.querySelector('[data-banner-preview-image]');
  const height = form.querySelector('[data-banner-height]');
  const zoom = form.querySelector('[data-banner-zoom]');
  const offsetX = form.querySelector('[data-banner-offset-x]');
  const offsetY = form.querySelector('[data-banner-offset-y]');
  const zoomValue = form.querySelector('[data-banner-zoom-value]');
  const heightValue = form.querySelector('[data-banner-height-value]');
  const offsetXValue = form.querySelector('[data-banner-offset-x-value]');
  const offsetYValue = form.querySelector('[data-banner-offset-y-value]');
  const imageUpload = form.querySelector('[data-banner-image-upload]');
  let previewUrl = '';

  const updatePreview = () => {
    if (!preview) return;
    const heightPixels = Number(height?.value || 340);
    const zoomPercent = Number(zoom?.value || 100);
    const horizontalOffset = Number(offsetX?.value || 0);
    const verticalOffset = Number(offsetY?.value || 0);
    preview.style.setProperty('--banner-height', `${heightPixels}px`);
    preview.style.setProperty('--banner-image-zoom', String(zoomPercent / 100));
    preview.style.setProperty('--banner-image-offset-x', `${horizontalOffset}%`);
    preview.style.setProperty('--banner-image-offset-y', `${verticalOffset}%`);
    if (heightValue) heightValue.value = `${heightPixels}px`;
    if (zoomValue) zoomValue.value = `${zoomPercent}%`;
    if (offsetXValue) offsetXValue.value = `${horizontalOffset}%`;
    if (offsetYValue) offsetYValue.value = `${verticalOffset}%`;
  };

  [height, zoom, offsetX, offsetY].forEach(input => {
    input?.addEventListener('input', updatePreview);
  });
  imageUpload?.addEventListener('change', () => {
    const file = imageUpload.files?.[0];
    if (!file || !image) return;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(file);
    image.src = previewUrl;
    image.hidden = false;
  });
  window.addEventListener('pagehide', () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, { once: true });
  updatePreview();
});
