(() => {
  const launcher = document.querySelector("[data-support-launcher]");
  document.querySelectorAll("[data-contact-open-chat]").forEach((button) => {
    if (!launcher) {
      button.disabled = true;
      return;
    }
    button.addEventListener("click", () => launcher.click());
  });
})();
