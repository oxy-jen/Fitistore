(() => {
  const editor = document.querySelector('[data-home-category-card-editor]');
  if (!editor) return;

  const list = editor.querySelector('[data-sortable-list]');
  const status = editor.querySelector('[data-order-status]');
  let draggedCard = null;
  let orderBeforeDrag = null;
  let savingOrder = false;

  const cards = () => Array.from(list.querySelectorAll('[data-sortable-card]'));
  const setStatus = (message) => {
    status.textContent = message;
  };
  const clamp = (value, limit) => Math.max(-limit, Math.min(limit, value));

  function setImagePosition(card, x, y) {
    const composer = card.querySelector('[data-image-composer]');
    const image = composer.querySelector('[data-positionable-image]');
    const form = card.querySelector('form[action]');
    const xField = form.querySelector('[data-image-offset-x]');
    const yField = form.querySelector('[data-image-offset-y]');
    const boundedX = Math.round(clamp(x, Number(composer.dataset.offsetXMax) || 50));
    const boundedY = Math.round(clamp(y, Number(composer.dataset.offsetYMax) || 50));

    composer.dataset.offsetX = String(boundedX);
    composer.dataset.offsetY = String(boundedY);
    image.style.left = `${50 + boundedX}%`;
    image.style.top = `${50 + boundedY}%`;
    xField.value = String(boundedX);
    yField.value = String(boundedY);
  }

  function setImageScale(input, image) {
    const minimum = Number(input.min) || 40;
    const maximum = Number(input.max) || 150;
    const value = Math.max(minimum, Math.min(maximum, Number(input.value) || 78));
    input.value = String(value);
    image.style.width = `${value}%`;
    image.style.height = `${value}%`;
    const output = input.closest('label').querySelector('[data-image-scale-value]');
    if (output) output.textContent = `${value}%`;
  }

  function currentOffset(composer, axis) {
    return Number(composer.dataset[`offset${axis.toUpperCase()}`]) || 0;
  }

  async function saveOrder(previousOrder) {
    if (savingOrder) return;
    savingOrder = true;
    setStatus('Saving card order…');

    try {
      const response = await fetch(editor.dataset.reorderUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': editor.dataset.csrfToken || '',
          Accept: 'application/json',
        },
        body: JSON.stringify({
          card_keys: cards().map((card) => card.dataset.cardKey),
        }),
      });
      const result = await response.json();
      if (!response.ok || !result.ok) {
        throw new Error(result.error || 'The card order could not be saved.');
      }
      setStatus('Card order saved.');
    } catch (error) {
      previousOrder.forEach((card) => list.append(card));
      setStatus(error.message || 'The card order could not be saved. Try again.');
    } finally {
      savingOrder = false;
    }
  }

  editor.addEventListener('click', (event) => {
    const resetButton = event.target.closest('[data-reset-position]');
    if (resetButton) {
      setImagePosition(resetButton.closest('[data-sortable-card]'), 0, 0);
      return;
    }

    const moveButton = event.target.closest('[data-move-card]');
    if (!moveButton || savingOrder) return;
    const card = moveButton.closest('[data-sortable-card]');
    const previousOrder = cards();
    const direction = Number(moveButton.dataset.moveCard);
    const sibling = direction < 0 ? card.previousElementSibling : card.nextElementSibling;
    if (!sibling) return;
    if (direction < 0) list.insertBefore(card, sibling);
    else list.insertBefore(sibling, card);
    saveOrder(previousOrder);
  });

  editor.addEventListener('submit', (event) => {
    const form = event.target.closest('[data-confirm-delete-custom-card]');
    if (form && !window.confirm('Delete this custom card and its uploaded image?')) {
      event.preventDefault();
    }
  });

  editor.addEventListener('input', (event) => {
    const input = event.target.closest('[data-image-scale], [data-new-card-image-scale]');
    if (!input) return;
    const card = input.closest('[data-sortable-card]');
    const image = card
      ? card.querySelector('[data-positionable-image]')
      : editor.querySelector('[data-new-card-image-preview]');
    if (image) setImageScale(input, image);
  });

  list.addEventListener('dragstart', (event) => {
    const handle = event.target.closest('[data-card-drag-handle]');
    if (!handle || savingOrder) {
      event.preventDefault();
      return;
    }
    draggedCard = handle.closest('[data-sortable-card]');
    orderBeforeDrag = cards();
    draggedCard.classList.add('is-card-dragging');
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', draggedCard.dataset.cardKey);
  });

  list.addEventListener('dragover', (event) => {
    if (!draggedCard) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
  });

  list.addEventListener('drop', (event) => {
    if (!draggedCard) return;
    event.preventDefault();
    const target = event.target.closest('[data-sortable-card]');
    if (!target || target === draggedCard) {
      if (!target) list.append(draggedCard);
    } else {
      const bounds = target.getBoundingClientRect();
      if (event.clientY >= bounds.top + bounds.height / 2) {
        list.insertBefore(draggedCard, target.nextElementSibling);
      } else {
        list.insertBefore(draggedCard, target);
      }
    }
    const previousOrder = orderBeforeDrag;
    draggedCard.classList.remove('is-card-dragging');
    draggedCard = null;
    orderBeforeDrag = null;
    if (previousOrder && cards().some((card, index) => card !== previousOrder[index])) {
      saveOrder(previousOrder);
    }
  });

  list.addEventListener('dragend', () => {
    if (draggedCard) draggedCard.classList.remove('is-card-dragging');
    draggedCard = null;
    orderBeforeDrag = null;
  });

  cards().forEach((card) => {
    const composer = card.querySelector('[data-image-composer]');
    const image = composer.querySelector('[data-positionable-image]');
    let pointer = null;

    image.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      const bounds = composer.getBoundingClientRect();
      pointer = {
        id: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        offsetX: currentOffset(composer, 'x'),
        offsetY: currentOffset(composer, 'y'),
        width: bounds.width,
        height: bounds.height,
      };
      image.setPointerCapture(event.pointerId);
      composer.classList.add('is-positioning-image');
      event.preventDefault();
    });

    image.addEventListener('pointermove', (event) => {
      if (!pointer || pointer.id !== event.pointerId) return;
      const x = pointer.offsetX + ((event.clientX - pointer.startX) / pointer.width) * 100;
      const y = pointer.offsetY + ((event.clientY - pointer.startY) / pointer.height) * 100;
      setImagePosition(card, x, y);
    });

    const endPointer = (event) => {
      if (!pointer || pointer.id !== event.pointerId) return;
      pointer = null;
      composer.classList.remove('is-positioning-image');
    };
    image.addEventListener('pointerup', endPointer);
    image.addEventListener('pointercancel', endPointer);

    image.addEventListener('keydown', (event) => {
      const steps = {
        ArrowLeft: [-5, 0],
        ArrowRight: [5, 0],
        ArrowUp: [0, -5],
        ArrowDown: [0, 5],
      };
      const step = steps[event.key];
      if (!step) return;
      event.preventDefault();
      setImagePosition(
        card,
        currentOffset(composer, 'x') + step[0],
        currentOffset(composer, 'y') + step[1],
      );
    });

    const fileInput = card.querySelector('[data-image-file]');
    fileInput.addEventListener('change', () => {
      const file = fileInput.files && fileInput.files[0];
      if (!file) return;
      if (image.dataset.previewUrl) URL.revokeObjectURL(image.dataset.previewUrl);
      image.dataset.previewUrl = URL.createObjectURL(file);
      image.src = image.dataset.previewUrl;
    });
  });

  const newCardImageInput = editor.querySelector('[data-new-card-image-file]');
  const newCardImagePreview = editor.querySelector('[data-new-card-image-preview]');
  if (newCardImageInput && newCardImagePreview) {
    let previewUrl = null;
    newCardImageInput.addEventListener('change', () => {
      const file = newCardImageInput.files && newCardImageInput.files[0];
      if (!file) return;
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = URL.createObjectURL(file);
      newCardImagePreview.src = previewUrl;
      newCardImagePreview.hidden = false;
    });
    window.addEventListener('pagehide', () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    });
  }

  window.addEventListener('pagehide', () => {
    cards().forEach((card) => {
      const image = card.querySelector('[data-positionable-image]');
      if (image.dataset.previewUrl) URL.revokeObjectURL(image.dataset.previewUrl);
    });
  });
})();
