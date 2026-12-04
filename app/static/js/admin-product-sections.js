(() => {
  const rows = document.getElementById('product-content-section-rows');
  const template = document.getElementById('product-content-section-template');
  const addButton = document.getElementById('add-product-content-section');
  if (!rows || !template || !addButton) return;

  const clearImagePreview = item => {
    const preview = item.querySelector('[data-content-section-image-preview]');
    if (!preview) return;
    if (preview.dataset.objectUrl) URL.revokeObjectURL(preview.dataset.objectUrl);
    delete preview.dataset.objectUrl;
    preview.querySelector('img')?.removeAttribute('src');
    const filename = preview.querySelector('span');
    if (filename) filename.textContent = '';
    preview.hidden = true;
  };

  const updateImagePreview = (item, input) => {
    clearImagePreview(item);
    const file = input.files?.[0];
    if (!file) return;
    const preview = item.querySelector('[data-content-section-image-preview]');
    const image = preview?.querySelector('img');
    const filename = preview?.querySelector('span');
    if (!preview || !image || !filename) return;
    const objectUrl = URL.createObjectURL(file);
    preview.dataset.objectUrl = objectUrl;
    image.src = objectUrl;
    filename.textContent = file.name;
    preview.hidden = false;
  };

  const refreshSections = () => {
    const items = [...rows.querySelectorAll('[data-product-content-row]')];
    items.forEach((item, index) => {
      const heading = item.querySelector('.product-content-section-heading strong');
      const moveUp = item.querySelector('[data-move-product-content-up]');
      const moveDown = item.querySelector('[data-move-product-content-down]');
      const imageInput = item.querySelector('[data-content-section-image-file]');
      if (heading) heading.textContent = `Story section ${index + 1}`;
      if (moveUp) moveUp.disabled = index === 0;
      if (moveDown) moveDown.disabled = index === items.length - 1;
      if (imageInput) imageInput.name = `content_section_image_file_${index}`;
    });
  };

  addButton.addEventListener('click', () => {
    const item = template.content.firstElementChild.cloneNode(true);
    rows.append(item);
    refreshSections();
    item.querySelector('[name="content_section_title"]')?.focus();
  });

  rows.addEventListener('click', event => {
    const item = event.target.closest('[data-product-content-row]');
    if (!item) return;

    if (event.target.closest('[data-move-product-content-up]')) {
      const previous = item.previousElementSibling;
      if (previous) rows.insertBefore(item, previous);
      refreshSections();
      return;
    }

    if (event.target.closest('[data-move-product-content-down]')) {
      const next = item.nextElementSibling;
      if (next) rows.insertBefore(next, item);
      refreshSections();
      return;
    }

    if (!event.target.closest('[data-remove-product-content]')) return;
    if (rows.querySelectorAll('[data-product-content-row]').length > 1) {
      clearImagePreview(item);
      item.remove();
    } else {
      clearImagePreview(item);
      item.querySelectorAll('input,textarea').forEach(field => { field.value = ''; });
      item.querySelectorAll('select').forEach(select => { select.selectedIndex = 0; });
    }
    refreshSections();
  });

  rows.addEventListener('change', event => {
    const item = event.target.closest('[data-product-content-row]');
    if (!item) return;

    if (event.target.matches('[data-content-section-image-file]')) {
      const imageSelect = item.querySelector('[name="content_section_image_id"]');
      if (event.target.files?.length && imageSelect) imageSelect.value = '';
      updateImagePreview(item, event.target);
      return;
    }

    if (event.target.matches('[name="content_section_image_id"]') && event.target.value) {
      const fileInput = item.querySelector('[data-content-section-image-file]');
      if (fileInput) fileInput.value = '';
      clearImagePreview(item);
    }
  });

  refreshSections();
})();
