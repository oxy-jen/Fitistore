(() => {
  const rows = document.getElementById('product-variant-rows');
  const template = document.getElementById('product-variant-row-template');
  const addButton = document.getElementById('add-product-variant');
  const modeInput = document.getElementById('inventory-mode');
  const simpleSection = document.getElementById('simple-product-inventory');
  const simpleFields = document.getElementById('simple-inventory-fields');
  const variantStudio = document.getElementById('product-variant-studio');
  const variantFields = document.getElementById('variant-inventory-fields');
  const createVariantsButton = document.querySelector('[data-create-tracked-variations]');
  const status = document.querySelector('[data-variant-mode-status]');
  if (!rows || !template || !addButton || !modeInput || !simpleSection || !simpleFields || !variantStudio || !variantFields) return;

  const showStatus = message => {
    if (!status) return;
    status.textContent = message;
    status.hidden = !message;
  };

  const fieldValue = (row, name) => row.querySelector(`[name="${name}"]`)?.value || '';
  const setFieldValue = (row, name, value) => {
    const field = row.querySelector(`[name="${name}"]`);
    if (field) field.value = value;
  };

  const updatePreview = row => {
    const preview = row.querySelector('[data-variant-image-preview]');
    const image = preview?.querySelector('img');
    const caption = preview?.querySelector('span');
    const picker = row.querySelector('[name="variant_image_id"]');
    const fileInput = row.querySelector('input[type="file"]');
    const urlInput = row.querySelector('[name="variant_image_url"]');
    if (!preview || !image || !caption) return;

    if (row.dataset.previewObjectUrl) {
      URL.revokeObjectURL(row.dataset.previewObjectUrl);
      delete row.dataset.previewObjectUrl;
    }

    const file = fileInput?.files?.[0];
    let imageUrl = '';
    let imageAlt = '';
    let imageLabel = 'Use main product image';
    if (file) {
      imageUrl = URL.createObjectURL(file);
      row.dataset.previewObjectUrl = imageUrl;
      imageAlt = file.name;
      imageLabel = file.name;
    } else if (urlInput?.value.trim()) {
      const pastedUrl = urlInput.value.trim();
      try {
        const parsedUrl = new URL(pastedUrl);
        if (parsedUrl.protocol === 'https:' && parsedUrl.hostname === 'res.cloudinary.com' && parsedUrl.pathname.includes('/image/upload/')) {
          imageUrl = pastedUrl;
          imageAlt = 'Cloudinary image preview';
          imageLabel = 'Cloudinary image preview';
        } else {
          imageLabel = 'Use a secure Cloudinary delivery URL';
        }
      } catch {
        imageLabel = 'Enter a secure Cloudinary delivery URL';
      }
    } else {
      const selected = picker?.selectedOptions?.[0];
      imageUrl = selected?.dataset.editorImageUrl || '';
      imageAlt = selected?.dataset.editorImageAlt || '';
      imageLabel = selected?.textContent?.trim() || imageLabel;
    }

    if (imageUrl) {
      image.src = imageUrl;
      image.alt = imageAlt;
      image.hidden = false;
    } else {
      image.removeAttribute('src');
      image.alt = '';
      image.hidden = true;
    }
    caption.textContent = imageLabel;
  };

  const refreshRows = () => {
    const rowList = [...rows.querySelectorAll('[data-product-variant-row]')];
    rowList.forEach((row, index) => {
      const heading = row.querySelector('.admin-variant-row-heading strong');
      const removeButton = row.querySelector('[data-remove-product-variant]');
      const fileInput = row.querySelector('input[type="file"]');
      if (heading) heading.textContent = `Variation ${index + 1}`;
      if (removeButton) removeButton.disabled = rowList.length === 1;
      if (fileInput) fileInput.name = `variant_image_file_${index}`;
      updatePreview(row);
    });
  };

  const appendRow = (source, values = {}) => {
    const row = source ? source.cloneNode(true) : template.content.firstElementChild.cloneNode(true);
    delete row.dataset.previewObjectUrl;
    row.querySelectorAll('input[type="file"]').forEach(input => { input.value = ''; });
    if (source) {
      setFieldValue(row, 'variant_sku', '');
      const imageUrl = row.querySelector('[name="variant_image_url"]');
      if (imageUrl && !fieldValue(source, 'variant_image_url')) imageUrl.value = '';
    } else {
      const firstRow = rows.querySelector('[data-product-variant-row]');
      ['variant_price', 'variant_previous_price', 'variant_unit_cost', 'variant_low_stock_threshold'].forEach(name => {
        setFieldValue(row, name, firstRow ? fieldValue(firstRow, name) : '');
      });
      setFieldValue(row, 'variant_stock_quantity', '0');
    }
    Object.entries(values).forEach(([name, value]) => setFieldValue(row, name, value));
    rows.append(row);
    refreshRows();
    row.querySelector('input:not([type="hidden"]):not([type="checkbox"]):not([type="file"]),select')?.focus();
    return row;
  };

  const setInventoryMode = mode => {
    modeInput.value = mode;
    const isVariantMode = mode === 'variants';
    simpleSection.hidden = isVariantMode;
    simpleFields.disabled = isVariantMode;
    variantStudio.hidden = !isVariantMode;
    variantFields.disabled = !isVariantMode;
  };

  const splitValues = value => {
    const values = (value || '').split(/[,\n;]+/).map(item => item.trim()).filter(Boolean);
    return [...new Map(values.map(item => [item.toLocaleLowerCase(), item])).values()];
  };

  createVariantsButton?.addEventListener('click', () => {
    const sizeInput = simpleFields.querySelector('[name="simple_size_options"]');
    const colorInput = simpleFields.querySelector('[name="simple_color_options"]');
    const sizes = splitValues(sizeInput?.value);
    const colors = splitValues(colorInput?.value);
    const sizeValues = sizes.length ? sizes : [''];
    const colorValues = colors.length ? colors : [''];
    const combinations = sizeValues.flatMap(size => colorValues.map(color => ({ size, color })));
    if (combinations.length > 100) {
      showStatus('This creates more than 100 combinations. Reduce the size or colour lists and try again.');
      return;
    }

    rows.replaceChildren();
    combinations.forEach((combination, index) => {
      appendRow(null, {
        variant_size: combination.size,
        variant_color: combination.color,
        variant_price: fieldValue(simpleFields, 'simple_price'),
        variant_previous_price: fieldValue(simpleFields, 'simple_previous_price'),
        variant_unit_cost: fieldValue(simpleFields, 'simple_unit_cost'),
        variant_stock_quantity: index === 0 ? fieldValue(simpleFields, 'simple_stock_quantity') : '0',
        variant_low_stock_threshold: fieldValue(simpleFields, 'simple_low_stock_threshold'),
      });
    });
    setInventoryMode('variants');
    showStatus(
      combinations.length > 1
        ? 'Current stock is in the first variation; other combinations start at zero. Review each row and allocate stock.'
        : (sizes.length || colors.length
          ? 'Review the variation and its stock before saving.'
          : 'Add a size, colour, style, material, or pack size to identify this variation.')
    );
    rows.querySelector('[name="variant_size"]')?.focus();
  });

  addButton.addEventListener('click', () => {
    appendRow();
    showStatus('Set the new variation’s options and stock. New rows start with zero stock.');
  });

  rows.addEventListener('change', event => {
    const target = event.target;
    const row = target.closest('[data-product-variant-row]');
    if (!row) return;
    if (target.matches('[data-variant-active-toggle]')) {
      const hidden = row.querySelector('[name="variant_active"]');
      if (hidden) hidden.value = target.checked ? '1' : '0';
    }
    if (target.matches('[name="variant_image_id"]')) {
      const fileInput = row.querySelector('input[type="file"]');
      const urlInput = row.querySelector('[name="variant_image_url"]');
      if (fileInput) fileInput.value = '';
      if (urlInput) urlInput.value = '';
      updatePreview(row);
    }
    if (target.matches('input[type="file"]')) {
      const picker = row.querySelector('[name="variant_image_id"]');
      const urlInput = row.querySelector('[name="variant_image_url"]');
      if (target.files?.length) {
        if (picker) picker.value = '';
        if (urlInput) urlInput.value = '';
      }
      updatePreview(row);
    }
  });

  rows.addEventListener('input', event => {
    const target = event.target;
    if (!target.matches('[name="variant_image_url"]')) return;
    const row = target.closest('[data-product-variant-row]');
    if (!row) return;
    if (target.value.trim()) {
      const picker = row.querySelector('[name="variant_image_id"]');
      const fileInput = row.querySelector('input[type="file"]');
      if (picker) picker.value = '';
      if (fileInput) fileInput.value = '';
    }
    updatePreview(row);
  });

  rows.addEventListener('click', event => {
    const duplicate = event.target.closest('[data-duplicate-product-variant]');
    if (duplicate) {
      appendRow(duplicate.closest('[data-product-variant-row]'));
      showStatus('Variation copied. Change its options to make the combination unique.');
      return;
    }
    const remove = event.target.closest('[data-remove-product-variant]');
    if (!remove || remove.disabled) return;
    const row = remove.closest('[data-product-variant-row]');
    if (row?.dataset.previewObjectUrl) URL.revokeObjectURL(row.dataset.previewObjectUrl);
    row?.remove();
    refreshRows();
  });

  setInventoryMode(modeInput.value === 'variants' ? 'variants' : 'simple');
  refreshRows();
})();
