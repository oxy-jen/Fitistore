(() => {
  const imageTypes = new Set(['image/jpeg', 'image/png', 'image/webp']);
  const maximumUploadBytes = 3 * 1024 * 1024;
  const compressibleImageExtensions = /\.(jpe?g|png|webp)$/i;
  let lightbox = null;

  function createDownloadLink(attachment) {
    const link = document.createElement('a');
    link.className = 'support-message-attachment-download';
    link.href = attachment.url;
    link.textContent = `Download ${attachment.filename}`;
    link.setAttribute('download', attachment.filename);
    link.setAttribute('rel', 'noopener');
    return link;
  }

  function createDocumentAttachment(attachment, fallbackClass) {
    const wrapper = document.createElement('div');
    wrapper.className = 'support-document-attachment';
    const preview = document.createElement('a');
    preview.className = fallbackClass;
    preview.href = attachment.preview_url || attachment.url;
    preview.target = '_blank';
    preview.rel = 'noopener';
    preview.textContent = attachment.content_type === 'application/pdf'
      ? `Preview PDF · ${attachment.filename}`
      : `Open attachment · ${attachment.filename}`;
    const download = createDownloadLink(attachment);
    download.textContent = `Download ${attachment.filename}`;
    wrapper.append(preview, download);
    return wrapper;
  }

  function createImageAttachment(attachment) {
    const wrapper = document.createElement('div');
    wrapper.className = 'support-image-attachment is-loading';

    const preview = document.createElement('a');
    preview.className = 'support-image-preview-link';
    preview.href = attachment.preview_url;
    preview.target = '_blank';
    preview.rel = 'noopener';
    preview.dataset.supportImagePreview = 'true';
    preview.dataset.previewUrl = attachment.preview_url;
    preview.dataset.downloadUrl = attachment.url;
    preview.dataset.filename = attachment.filename;
    preview.setAttribute('aria-label', `Open image preview: ${attachment.filename}`);

    const image = document.createElement('img');
    image.alt = `Image attachment: ${attachment.filename}`;
    image.loading = 'lazy';
    image.decoding = 'async';
    image.hidden = true;

    const loading = document.createElement('span');
    loading.className = 'support-image-loading';
    loading.setAttribute('role', 'status');
    loading.textContent = 'Loading image...';

    const error = document.createElement('div');
    error.className = 'support-image-error';
    error.hidden = true;
    const errorMessage = document.createElement('span');
    errorMessage.textContent = 'Image could not be loaded.';
    const openOriginal = document.createElement('a');
    openOriginal.href = attachment.url;
    openOriginal.target = '_blank';
    openOriginal.rel = 'noopener';
    openOriginal.textContent = 'Open original';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.textContent = 'Retry';
    error.append(errorMessage, retry, openOriginal);

    const download = createDownloadLink(attachment);
    const loadImage = (url) => {
      wrapper.classList.add('is-loading');
      wrapper.classList.remove('has-error');
      image.hidden = true;
      error.hidden = true;
      loading.hidden = false;
      image.src = url;
    };

    image.addEventListener('load', () => {
      wrapper.classList.remove('is-loading');
      image.hidden = false;
      loading.hidden = true;
    });
    image.addEventListener('error', () => {
      wrapper.classList.remove('is-loading');
      wrapper.classList.add('has-error');
      image.hidden = true;
      loading.hidden = true;
      error.hidden = false;
    });
    retry.addEventListener('click', () => {
      const retryUrl = new URL(attachment.preview_url, window.location.href);
      retryUrl.searchParams.set('_retry', String(Date.now()));
      loadImage(retryUrl.href);
    });

    preview.append(image, loading);
    wrapper.append(preview, error, download);
    loadImage(attachment.preview_url);
    return wrapper;
  }

  function createAttachment(attachment, fallbackClass) {
    if (!attachment?.url) return null;
    if (
      attachment.preview_url
      && (
        attachment.content_type === 'application/pdf'
        || attachment.content_type === 'text/plain'
        || attachment.content_type === 'text/csv'
      )
    ) {
      return createDocumentAttachment(attachment, fallbackClass);
    }
    if (
      imageTypes.has(attachment.content_type)
      && attachment.preview_url
    ) {
      return createImageAttachment(attachment);
    }

    const link = document.createElement('a');
    link.className = fallbackClass;
    link.href = attachment.url;
    link.target = '_blank';
    link.rel = 'noopener';
    link.textContent = `📎 ${attachment.filename}`;
    return link;
  }

  async function compressImageForUpload(file, maxDimension = 960) {
    if (
      !file
      || (
        !imageTypes.has(file.type)
        && !compressibleImageExtensions.test(file.name)
      )
    ) return file;
    if (file.size < 350 * 1024) return file;

    let source = null;
    let objectUrl = '';
    try {
      if ('createImageBitmap' in window) {
        source = await createImageBitmap(file, {
          resizeWidth: maxDimension,
          resizeQuality: 'high',
        });
      } else {
        objectUrl = URL.createObjectURL(file);
        source = await new Promise((resolve, reject) => {
          const image = new Image();
          image.onload = () => resolve(image);
          image.onerror = () => reject(new Error('Image could not be decoded'));
          image.src = objectUrl;
        });
      }
      const width = source.naturalWidth || source.width;
      const height = source.naturalHeight || source.height;
      if (!width || !height) return file;
      const scale = Math.min(1, maxDimension / Math.max(width, height));
      if (scale >= 1 && file.size < 850 * 1024) return file;

      for (const [dimension, quality] of [[maxDimension, 0.78], [720, 0.68], [540, 0.58]]) {
        const outputScale = Math.min(1, dimension / Math.max(width, height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(width * outputScale));
        canvas.height = Math.max(1, Math.round(height * outputScale));
        const context = canvas.getContext('2d', { alpha: true });
        if (!context) return file;
        context.drawImage(source, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise((resolve) => {
          canvas.toBlob(resolve, 'image/webp', quality);
        });
        canvas.width = 0;
        canvas.height = 0;
        if (!blob) return file;
        if (blob.size < file.size || file.size > maximumUploadBytes) {
          const baseName = file.name.replace(/\.(jpeg|jpg|png|webp)$/i, '') || 'image';
          const compressed = new File([blob], `${baseName}-compressed.webp`, {
            type: 'image/webp',
            lastModified: file.lastModified,
          });
          if (compressed.size < file.size || compressed.size <= maximumUploadBytes) {
            return compressed;
          }
        }
      }
      return file;
    } catch {
      return file;
    } finally {
      if (typeof source?.close === 'function') source.close();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    }
  }

  function createLightbox() {
    const dialog = document.createElement('dialog');
    dialog.className = 'support-image-lightbox';
    const heading = document.createElement('strong');
    heading.id = 'support-image-lightbox-title';
    heading.textContent = 'Image preview';
    dialog.setAttribute('aria-labelledby', heading.id);

    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'support-image-lightbox-close';
    close.setAttribute('aria-label', 'Close image preview');
    close.textContent = '×';

    const toolbar = document.createElement('header');
    toolbar.className = 'support-image-lightbox-toolbar';
    const download = document.createElement('a');
    download.className = 'support-image-lightbox-download';
    download.textContent = 'Download image';
    toolbar.append(heading, download, close);

    const image = document.createElement('img');
    image.alt = '';
    image.hidden = true;
    const status = document.createElement('p');
    status.className = 'support-image-lightbox-status';
    status.setAttribute('role', 'status');
    status.textContent = 'Loading image...';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'support-image-lightbox-retry';
    retry.textContent = 'Retry';
    retry.hidden = true;
    dialog.append(toolbar, image, status, retry);
    document.body.append(dialog);

    let activeUrl = '';
    let loadSequence = 0;
    const loadImage = (url) => {
      const currentSequence = ++loadSequence;
      image.hidden = true;
      status.hidden = false;
      status.textContent = 'Loading image...';
      retry.hidden = true;
      image.onload = () => {
        if (currentSequence !== loadSequence) return;
        image.hidden = false;
        status.hidden = true;
      };
      image.onerror = () => {
        if (currentSequence !== loadSequence) return;
        image.hidden = true;
        status.textContent = 'Image could not be loaded.';
        retry.hidden = false;
      };
      image.src = url;
    };

    close.addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) dialog.close();
    });
    retry.addEventListener('click', () => {
      const retryUrl = new URL(activeUrl, window.location.href);
      retryUrl.searchParams.set('_retry', String(Date.now()));
      loadImage(retryUrl.href);
    });

    return {
      dialog,
      heading,
      image,
      download,
      loadImage(url) {
        activeUrl = url;
        loadImage(url);
      },
    };
  }

  document.addEventListener('click', (event) => {
    if (!(event.target instanceof Element)) return;
    const preview = event.target.closest('[data-support-image-preview]');
    if (
      !preview
      || !preview.dataset.previewUrl
      || !window.HTMLDialogElement
      || typeof window.HTMLDialogElement.prototype.showModal !== 'function'
    ) return;
    event.preventDefault();
    if (!lightbox) lightbox = createLightbox();
    const filename = preview.dataset.filename || 'Image attachment';
    lightbox.heading.textContent = filename;
    lightbox.image.alt = `Image preview: ${filename}`;
    lightbox.download.href = preview.dataset.downloadUrl;
    lightbox.download.setAttribute('download', filename);
    lightbox.loadImage(preview.dataset.previewUrl);
    if (!lightbox.dialog.open) lightbox.dialog.showModal();
  });

  window.FitySupportMedia = Object.freeze({
    createAttachment,
    compressImageForUpload,
  });
})();
