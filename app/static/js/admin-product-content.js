(() => {
  const editor = document.querySelector('[data-rich-editor]');
  if (!editor) return;
  const surface = editor.querySelector('[data-rich-editor-surface]');
  const stored = editor.querySelector('[data-rich-editor-value]');
  if (!surface || !stored) return;

  let savedRange = null;
  const rememberSelection = () => {
    const selection = window.getSelection();
    if (selection?.rangeCount && surface.contains(selection.anchorNode)) {
      savedRange = selection.getRangeAt(0).cloneRange();
    }
  };
  document.addEventListener('selectionchange', rememberSelection);

  const restoreSelection = () => {
    surface.focus();
    if (!savedRange) return;
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(savedRange);
  };

  editor.querySelectorAll('[data-rich-command]').forEach(button => {
    button.addEventListener('mousedown', event => event.preventDefault());
    button.addEventListener('click', () => {
      const command = button.dataset.richCommand;
      let value = button.dataset.richValue || null;
      if (command === 'createLink') {
        value = window.prompt('Enter a secure link URL');
        if (!value || !/^(https:\/\/|mailto:|\/(?!\/))/.test(value.trim())) return;
        value = value.trim();
      }
      restoreSelection();
      document.execCommand(command, false, value);
      rememberSelection();
    });
  });

  const insertImage = editor.querySelector('[data-rich-insert-image]');
  const imagePicker = editor.querySelector('[data-rich-gallery-image]');
  const cloudinaryInput = editor.querySelector('[data-rich-cloudinary-image]');
  const imageAltInput = editor.querySelector('[data-rich-image-alt]');
  const imageStatus = editor.querySelector('[data-rich-image-status]');
  const showImageStatus = message => {
    if (!imageStatus) return;
    imageStatus.textContent = message;
    imageStatus.hidden = !message;
  };
  imagePicker?.addEventListener('change', () => {
    if (imagePicker.value && cloudinaryInput) cloudinaryInput.value = '';
    showImageStatus('');
  });
  cloudinaryInput?.addEventListener('input', () => {
    if (cloudinaryInput.value && imagePicker) imagePicker.selectedIndex = 0;
    showImageStatus('');
  });
  insertImage?.addEventListener('mousedown', event => event.preventDefault());
  insertImage?.addEventListener('click', () => {
    const selected = imagePicker?.selectedOptions?.[0];
    let imageUrl = selected?.value || '';
    let altText = selected?.dataset.alt || '';
    if (!imageUrl) {
      imageUrl = cloudinaryInput?.value.trim() || '';
      altText = imageAltInput?.value.trim() || '';
      let parsedUrl;
      try {
        parsedUrl = new URL(imageUrl);
      } catch {
        showImageStatus('Choose a gallery image or paste a valid Cloudinary delivery URL.');
        return;
      }
      if (
        parsedUrl.protocol !== 'https:' ||
        parsedUrl.hostname !== 'res.cloudinary.com' ||
        !parsedUrl.pathname.includes('/image/upload/')
      ) {
        showImageStatus('Use a secure https://res.cloudinary.com/.../image/upload/... URL.');
        return;
      }
      if (!altText) {
        showImageStatus('Add descriptive alt text for this image.');
        imageAltInput?.focus();
        return;
      }
    }
    if (!imageUrl) {
      showImageStatus('Choose a gallery image or paste a Cloudinary delivery URL.');
      return;
    }
    const figure = document.createElement('figure');
    const image = document.createElement('img');
    image.src = imageUrl;
    image.alt = altText;
    figure.append(image);
    const caption = editor.querySelector('[data-rich-image-caption]')?.value.trim();
    if (caption) {
      const figcaption = document.createElement('figcaption');
      figcaption.textContent = caption;
      figure.append(figcaption);
    }
    restoreSelection();
    const selection = window.getSelection();
    if (!selection?.rangeCount) {
      surface.append(figure);
      return;
    }
    const range = selection.getRangeAt(0);
    range.deleteContents();
    range.insertNode(figure);
    range.setStartAfter(figure);
    range.collapse(true);
    selection.removeAllRanges();
    selection.addRange(range);
    savedRange = range.cloneRange();
    if (imagePicker) imagePicker.selectedIndex = 0;
    if (cloudinaryInput) cloudinaryInput.value = '';
    if (imageAltInput) imageAltInput.value = '';
    const captionInput = editor.querySelector('[data-rich-image-caption]');
    if (captionInput) captionInput.value = '';
    showImageStatus('Image inserted into the description.');
  });

  editor.closest('form')?.addEventListener('submit', () => {
    stored.value = surface.innerHTML;
  });
})();
