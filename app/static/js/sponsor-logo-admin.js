(() => {
  const forms = Array.from(document.querySelectorAll("[data-sponsor-form]"));

  forms.forEach((form) => {
    const entry = form.closest("[data-sponsor-entry]");
    const preview = form.querySelector("[data-sponsor-preview]") || entry?.querySelector("[data-sponsor-preview]");
    const logoLayer = preview?.querySelector("[data-sponsor-logo-layer]");
    const image = preview?.querySelector("[data-sponsor-image]");
    const offsetXField = form.querySelector("[data-sponsor-offset-x]");
    const offsetYField = form.querySelector("[data-sponsor-offset-y]");
    const scaleInput = form.querySelector("[data-sponsor-scale]");
    const scaleOutput = form.querySelector("[data-sponsor-scale-value]");
    const nameInput = form.querySelector("[data-sponsor-name-input]");
    const nameOutput = preview?.querySelector("[data-sponsor-preview-name]");
    let previewUrl = null;
    let pointer = null;

    if (!preview || !logoLayer || !image || !offsetXField || !offsetYField) return;

    const clampOffset = (value) => Math.max(-50, Math.min(50, Math.round(value)));
    const updatePosition = (x, y) => {
      const boundedX = clampOffset(x);
      const boundedY = clampOffset(y);
      offsetXField.value = String(boundedX);
      offsetYField.value = String(boundedY);
      logoLayer.style.left = `${50 + boundedX}%`;
      logoLayer.style.top = `${40 + boundedY}%`;
    };
    const updateScale = (rawValue = scaleInput?.value) => {
      if (!scaleInput) return;
      const value = Number(rawValue);
      if (!Number.isSafeInteger(value) || value < 1 || value > 2147483647) {
        scaleInput.setCustomValidity("Enter a whole-number logo width of at least 1%.");
        return;
      }
      scaleInput.setCustomValidity("");
      scaleInput.value = String(value);
      logoLayer.style.width = `${value}%`;
      if (scaleOutput) scaleOutput.textContent = `${value}%`;
    };
    const updateName = () => {
      if (!nameInput || !nameOutput) return;
      nameOutput.textContent = nameInput.value.trim();
      nameOutput.hidden = !nameInput.value.trim();
    };
    const updateColors = () => {
      form.querySelectorAll("[data-sponsor-color]").forEach((input) => {
        preview.style.setProperty(input.dataset.sponsorColor, input.value);
      });
    };

    form.addEventListener("input", (event) => {
      if (event.target.matches("[data-sponsor-scale]")) updateScale();
      if (event.target.matches("[data-sponsor-name-input]")) updateName();
      if (event.target.matches("[data-sponsor-color]")) updateColors();
    });
    form.addEventListener("change", (event) => {
      if (event.target.matches("[data-sponsor-scale]")) updateScale();
      if (event.target.matches("[data-sponsor-name-input]")) updateName();
      if (event.target.matches("[data-sponsor-color]")) updateColors();
      if (event.target.matches("[data-sponsor-image-file]")) {
        const file = event.target.files && event.target.files[0];
        if (!file) return;
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = URL.createObjectURL(file);
        image.src = previewUrl;
        image.hidden = false;
      }
    });

    form.querySelectorAll("[data-sponsor-zoom-step]").forEach((button) => {
      button.addEventListener("click", () => {
        const current = Number(scaleInput?.value) || 58;
        const step = Number(button.dataset.sponsorZoomStep) || 0;
        updateScale(Math.max(1, Math.min(2147483647, current + step)));
      });
    });

    const centerButton = form.querySelector("[data-sponsor-center]");
    if (centerButton) {
      centerButton.addEventListener("click", () => updatePosition(0, 0));
    }

    image.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || image.hidden) return;
      const bounds = preview.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return;
      pointer = {
        id: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        offsetX: Number(offsetXField.value) || 0,
        offsetY: Number(offsetYField.value) || 0,
        width: bounds.width,
        height: bounds.height,
      };
      image.setPointerCapture(event.pointerId);
      preview.classList.add("is-positioning-image");
      event.preventDefault();
    });
    image.addEventListener("pointermove", (event) => {
      if (!pointer || pointer.id !== event.pointerId) return;
      updatePosition(
        pointer.offsetX + ((event.clientX - pointer.startX) / pointer.width) * 100,
        pointer.offsetY + ((event.clientY - pointer.startY) / pointer.height) * 100,
      );
    });
    const finishDrag = (event) => {
      if (!pointer || pointer.id !== event.pointerId) return;
      pointer = null;
      preview.classList.remove("is-positioning-image");
      if (image.hasPointerCapture(event.pointerId)) {
        image.releasePointerCapture(event.pointerId);
      }
    };
    image.addEventListener("pointerup", finishDrag);
    image.addEventListener("pointercancel", finishDrag);
    image.addEventListener("keydown", (event) => {
      const steps = {
        ArrowLeft: [-5, 0],
        ArrowRight: [5, 0],
        ArrowUp: [0, -5],
        ArrowDown: [0, 5],
      };
      const step = steps[event.key];
      if (!step || image.hidden) return;
      event.preventDefault();
      updatePosition(
        (Number(offsetXField.value) || 0) + step[0],
        (Number(offsetYField.value) || 0) + step[1],
      );
    });

    updateScale();
    updateName();
    updateColors();

    if (entry) {
      const deleteForm = entry.querySelector("[data-delete-sponsor]");
      if (deleteForm) {
        deleteForm.addEventListener("submit", (event) => {
          if (!window.confirm("Delete this sponsor logo and its uploaded image?")) {
            event.preventDefault();
          }
        });
      }
    }
    window.addEventListener("pagehide", () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    }, { once: true });
  });
})();
