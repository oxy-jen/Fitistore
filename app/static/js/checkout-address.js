document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("checkout-form");
  const section = document.querySelector("[data-checkout-address-field]");
  if (!form || !section) return;
  const radios = [...form.querySelectorAll('[name="fulfilment_method"]')];
  const savedSelect = section.querySelector("[data-saved-address-select]");
  const mapElement = section.querySelector("[data-place-map]");
  const saveCheckbox = section.querySelector("[data-save-address]");
  const saveLabel = section.querySelector("[data-save-address-label]");
  const savedPanel = section.querySelector("[data-saved-location-panel]");
  const locationChoice = section.querySelector("[data-location-choice]");
  const locationEditor = section.querySelector("[data-location-editor]");
  const savedName = section.querySelector("[data-saved-location-name]");
  const savedDetail = section.querySelector("[data-saved-location-detail]");
  const motion = document.getElementById("fulfilment-motion");
  const typeValue = () => form.querySelector('[name="fulfilment_method"]:checked')?.value || "Collection";
  const selectedAddressType = () => typeValue() === "Nearby delivery" ? "door" : "pickup";

  const resetNewAddress = () => {
    [
      "delivery_country",
      "delivery_county",
      "delivery_town",
      "delivery_estate",
      "delivery_street",
      "delivery_landmark",
      "delivery_location_label",
      "delivery_latitude",
      "delivery_longitude",
    ].forEach((name) => {
      const field = form.elements[name];
      if (field) field.value = name === "delivery_country" ? "Kenya" : "";
    });
  };

  const matchingSavedOption = () => {
    if (!savedSelect) return null;
    return [...savedSelect.options].find((option) =>
      option.value
      && option.dataset.addressType === selectedAddressType()
      && option.dataset.default === "1"
    ) || [...savedSelect.options].find((option) =>
      option.value && option.dataset.addressType === selectedAddressType()
    ) || null;
  };

  const setEditorEnabled = (enabled) => {
    if (!locationEditor) return;
    locationEditor.querySelectorAll("input, select, button").forEach((field) => {
      field.disabled = !enabled;
      if (!enabled) field.required = false;
    });
  };

  const applySavedOption = (option) => {
    if (!option?.value) return false;
    savedSelect.value = option.value;
    const values = {
      delivery_country: option.dataset.country,
      delivery_county: option.dataset.county,
      delivery_town: option.dataset.town,
      delivery_estate: option.dataset.estate,
      delivery_street: option.dataset.street,
      delivery_landmark: option.dataset.landmark,
      delivery_location_label: option.dataset.locationLabel,
      delivery_latitude: option.dataset.latitude,
      delivery_longitude: option.dataset.longitude,
    };
    Object.entries(values).forEach(([name, value]) => {
      if (form.elements[name]) form.elements[name].value = value || "";
    });
    if (savedName) savedName.textContent = option.textContent.trim().split(" — ")[0] || "Saved location";
    if (savedDetail) savedDetail.textContent = option.dataset.locationLabel
      || [option.dataset.estate, option.dataset.street, option.dataset.town, option.dataset.county, option.dataset.country].filter(Boolean).join(", ");
    section.querySelector("[data-place-picker]")?.dispatchEvent(new CustomEvent("place-select", {
      detail: {
        latitude: Number(option.dataset.latitude),
        longitude: Number(option.dataset.longitude),
        label: option.dataset.locationLabel || "Saved location",
      },
    }));
    return true;
  };

  const showSavedLocation = (option) => {
    if (!option) return false;
    if (savedPanel) savedPanel.hidden = false;
    if (locationChoice) locationChoice.hidden = false;
    if (locationEditor) locationEditor.hidden = true;
    setEditorEnabled(false);
    const savedChoice = section.querySelector('[name="delivery_location_choice"][value="saved"]');
    if (savedChoice) savedChoice.checked = true;
    return applySavedOption(option);
  };

  const showLocationEditor = (reset = true) => {
    if (savedPanel) savedPanel.hidden = true;
    if (locationChoice) locationChoice.hidden = false;
    if (locationEditor) locationEditor.hidden = false;
    setEditorEnabled(true);
    if (savedSelect) savedSelect.value = "";
    if (reset) resetNewAddress();
    const otherChoice = section.querySelector('[name="delivery_location_choice"][value="other"]');
    if (otherChoice) otherChoice.checked = true;
    if (mapElement) mapElement.dispatchEvent(new Event("map-visible"));
  };

  const syncFulfilment = () => {
    const method = typeValue();
    const isDoor = method === "Nearby delivery";
    const isPickup = method === "Pickup point";
    const visible = isDoor || isPickup;
    section.hidden = !visible;
    section.querySelectorAll("input, select, button").forEach((field) => { field.disabled = !visible; });
    if (!visible) return;
    section.querySelectorAll("[data-door-required]").forEach((field) => { field.required = isDoor; });
    section.querySelectorAll("[data-pickup-required]").forEach((field) => { field.required = isPickup; });
    section.querySelectorAll(".checkout-door-field").forEach((field) => {
      const input = field.querySelector("input");
      field.hidden = isPickup;
      if (input) {
        input.required = isDoor;
        input.disabled = !isDoor;
      }
    });
    if (saveLabel) {
      saveLabel.hidden = !saveCheckbox?.checked;
      if (saveLabel.querySelector("input")) saveLabel.querySelector("input").required = Boolean(saveCheckbox?.checked);
    }
    const title = document.getElementById("delivery-location-title");
    if (title) title.textContent = isPickup ? "Pickup point" : "Delivery address";

    const savedOption = matchingSavedOption();
    if (savedOption) {
      showSavedLocation(savedOption);
    } else {
      if (savedPanel) savedPanel.hidden = true;
      if (locationChoice) locationChoice.hidden = true;
      if (locationEditor) locationEditor.hidden = false;
      setEditorEnabled(true);
      if (savedSelect) savedSelect.value = "";
    }
    motion.classList.toggle("is-delivery", visible);
    motion.classList.toggle("is-collection", !visible);
    motion.innerHTML = visible
      ? `<div class="checkout-delivery-track" aria-hidden="true"><svg viewBox="0 0 96 56"><path d="M13 34h6l7-13h34l12 13h8a5 5 0 0 1 5 5v7H10v-7a5 5 0 0 1 3-5Z"/><circle cx="25" cy="45" r="6"/><circle cx="72" cy="45" r="6"/></svg></div><div class="checkout-motion-copy"><strong>${isPickup ? "Pickup point selected" : "Door delivery selected"}</strong><small>Use your saved address or choose another location.</small></div>`
      : `<span class="motion-icon walking" aria-hidden="true">●</span><div class="checkout-motion-copy"><strong>Collection selected</strong><small>Call the seller before setting off.</small></div>`;
  };

  savedSelect?.addEventListener("change", () => {
    const option = savedSelect.selectedOptions[0];
    if (!option?.value) { resetNewAddress(); return; }
    if (option.dataset.addressType !== selectedAddressType()) { savedSelect.value = ""; resetNewAddress(); return; }
    applySavedOption(option);
    if (saveCheckbox) saveCheckbox.checked = false;
    if (saveLabel) saveLabel.hidden = true;
  });

  section.querySelectorAll('[name="delivery_location_choice"]').forEach((choice) => {
    choice.addEventListener("change", () => {
      if (!choice.checked) return;
      if (choice.value === "saved") {
        showSavedLocation(matchingSavedOption());
      } else {
        showLocationEditor(true);
      }
    });
  });

  saveCheckbox?.addEventListener("change", () => {
    if (savedSelect?.value) {
      savedSelect.value = "";
      resetNewAddress();
    }
    saveLabel.hidden = !saveCheckbox.checked;
    saveLabel.querySelector("input").required = saveCheckbox.checked;
  });
  radios.forEach((radio) => radio.addEventListener("change", syncFulfilment));
  syncFulfilment();
});
