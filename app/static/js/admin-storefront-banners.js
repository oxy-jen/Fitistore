document.addEventListener('submit', event => {
  const form = event.target;
  if (!form.matches('[data-confirm-banner-delete]')) return;
  if (!window.confirm('Delete this banner?')) event.preventDefault();
});
