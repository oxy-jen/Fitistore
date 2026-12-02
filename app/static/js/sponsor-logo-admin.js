(() => {
  const forms = Array.from(document.querySelectorAll("[data-sponsor-form]"));

  forms.forEach((form) => {
    const entry = form.closest("[data-sponsor-entry]");
    const preview = form.querySelector("[data-sponsor-preview]") || entry?.querySelector("[data-sponsor-preview]");
    const image = preview?.querySelector("[data-sponsor-image]");
    const circle = preview?.querySelector(".home-sponsor-logo-circle");
    const placeholder = preview?.querySelector("[data-sponsor-empty]");
    const offsetXField = form.querySelector("[data-sponsor-offset-x]");
    const offsetYField = form.querySelector("[data-sponsor-offset-y]");
    const scaleInput = form.querySelector("[data-sponsor-scale]");
    const scaleField = form.querySelector("[data-sponsor-scale-hidden]") || scaleInput;
    const scaleOutput = form.querySelector("[data-sponsor-scale-value]");
    const nameInput = form.querySelector("[data-sponsor-name-input]");
    const nameOutput = preview?.querySelector("[data-sponsor-preview-name]");
    let previewUrl = null;
    let pointer = null;

    if (!preview || !image || !circle || !offsetXField || !offsetYField) return;

    const clampOffset = (value) => Math.max(-50, Math.min(50, Math.round(value)));
    const updatePosition = (x, y) => {
      const boundedX = clampOffset(x);
      const boundedY = clampOffset(y);
      offsetXField.value = String(boundedX);
      offsetYField.value = String(boundedY);
      image.style.left = `${50 + boundedX}%`;
      image.style.top = `${50 + boundedY}%`;
    };
    const updateScale = () => {
      if (!scaleInput || !scaleField) return;
      const minimum = Number(scaleInput.min) || 40;
      const maximum = Number(scaleInput.max) || 180;
      const value = Math.max(minimum, Math.min(maximum, Number(scaleInput.value) || 88));
      scaleInput.value = String(value);
      scaleField.value = String(value);
      image.style.width = `${value}%`;
      image.style.height = `${value}%`;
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
        if (placeholder) placeholder.hidden = true;
      }
    });

    const centerButton = form.querySelector("[data-sponsor-center]");
    if (centerButton) {
      centerButton.addEventListener("click", () => updatePosition(0, 0));
    }

    image.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || image.hidden) return;
      const bounds = circle.getBoundingClientRect();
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

    const startingScale = scaleInput || scaleField;
    if (startingScale) {
      image.style.width = `${startingScale.value}%`;
      image.style.height = `${startingScale.value}%`;
      if (scaleOutput) scaleOutput.textContent = `${startingScale.value}%`;
    }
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
