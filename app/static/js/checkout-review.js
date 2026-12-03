document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("checkout-form");
  if (!form) return;

  const addressField = document.getElementById("delivery-address-field");
  const review = document.getElementById("checkout-review");
  const content = document.getElementById("receipt-review-content");
  const paymentAction = document.getElementById("review-payment-action");
  const confirmLabel = document.getElementById("confirm-checkout-label");
  const firstName = form.elements.customer_first_name;
  const lastName = form.elements.customer_last_name;
  const customerName = form.elements.customer_name;
  const radioValue = () => form.querySelector('[name="fulfilment_method"]:checked')?.value || "Collection";
  const carSvg = '<svg viewBox="0 0 96 56"><path d="M13 34h6l7-13h34l12 13h8a5 5 0 0 1 5 5v7H10v-7a5 5 0 0 1 3-5Z"/><path class="car-window" d="m30 24-5 10h19V24Zm18 0v10h19l-9-10Z"/><circle class="car-wheel" cx="25" cy="45" r="6"/><circle class="car-wheel" cx="72" cy="45" r="6"/></svg>';
  const walkSvg = '<svg viewBox="0 0 64 64"><circle cx="33" cy="9" r="6"/><path class="walker-body" d="m31 18 9 17-8 6-11-13 4-9Z"/><path class="walker-arm" d="m27 21-11 8-5 11"/><path class="walker-arm" d="m37 22 11 8 4 8"/><path class="walker-leg-a" d="m32 39-9 12-7 8"/><path class="walker-leg-b" d="m33 40 9 10 10 3"/></svg>';
  const escapeHtml = (value) => String(value || "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
  const get = (name) => form.elements[name]?.value || "";
  const syncCustomerName = () => {
    if (customerName) customerName.value = [firstName?.value, lastName?.value].filter(Boolean).join(" ").trim();
  };
  let confirmed = false;
  firstName?.addEventListener("input", syncCustomerName);
  lastName?.addEventListener("input", syncCustomerName);
  form.addEventListener("submit", (event) => {
    syncCustomerName();
    document.getElementById("cart-json").value = JSON.stringify(activeCartItems());
    if (confirmed) return;
    event.preventDefault();
    if (!form.reportValidity()) return;

    const delivery = radioValue() === "Nearby delivery";
    const pickup = radioValue() === "Pickup point";
    if (delivery || pickup) {
      const latitude = Number(get("delivery_latitude"));
      const longitude = Number(get("delivery_longitude"));
      const locationLabel = get("delivery_location_label");
      if (!Number.isFinite(latitude) || !Number.isFinite(longitude)
          || latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) {
        const status = addressField.querySelector("[data-place-status]");
        status.textContent = "Choose a place or click the map to set your location before continuing.";
        status.scrollIntoView({ behavior: "smooth", block: "center" });
        return;
      }
      if (pickup && !locationLabel) {
        const status = addressField.querySelector("[data-place-status]");
        status.textContent = "Choose a search result or map point for your pickup location.";
        status.scrollIntoView({ behavior: "smooth", block: "center" });
        return;
      }
    }
    const address = [
      ["Country", get("delivery_country")],
      ["County", get("delivery_county")],
      ["Town/area", get("delivery_town")],
      ["Estate/building", get("delivery_estate")],
      ["Street/road", get("delivery_street")],
      ["Landmark", get("delivery_landmark")],
    ].filter(([, value]) => value).map(([label, value]) => `${label}: ${value}`).join(", ");
    const selectedPaymentMethod = form.querySelector('[name="payment_method"]:checked')?.value || "manual";
    if (confirmLabel) {
      confirmLabel.textContent = selectedPaymentMethod === "stk_push"
        ? "Pay with M-Pesa Express"
        : "Submit order to FityStores";
    }
    if (paymentAction) {
      paymentAction.textContent = selectedPaymentMethod === "stk_push"
        ? `Confirm to send a Safaricom payment prompt to ${get("stk_phone")}. Enter your PIN on your phone, not on this website.`
        : "Confirm to send your order and Send Money details directly to FityStores. No WhatsApp message is required. Staff must verify the payment before it is marked paid.";
      paymentAction.hidden = false;
    }
    const paymentRows = selectedPaymentMethod === "stk_push"
      ? [
          ["Payment method", "M-Pesa Express"],
          ["Safaricom phone", get("stk_phone")],
        ]
      : [
          ["Payment method", "Send Money"],
          ["M-Pesa payer", get("mpesa_payer_name")],
          ["Payment phone", get("mpesa_payer_phone")],
          ["Transaction code", get("payment_reference") || "Not provided"],
        ];
    const rows = [
      ["Name", get("customer_name")],
      ["Contact", get("customer_phone")],
      ["Fulfilment", radioValue()],
      ...(delivery
        ? [["Delivery address", address], ["Selected place", get("delivery_location_label") || "Pinned location"]]
        : pickup
          ? [["Pickup point", get("delivery_location_label")], ["Area", address]]
          : [["Collection note", "Call the seller before leaving"]]),
      ...paymentRows,
    ];

    content.innerHTML = `<div class="review-receipt">${rows.map(([label, value]) => `<div><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`).join("")}</div><div class="review-items"><strong>Items</strong><div id="review-items-loading">Checking stock and prices…</div></div>`;
    const summary = document.getElementById("checkout-summary");
    if (summary) document.getElementById("review-items-loading").textContent = summary.innerText;

    const icon = document.getElementById("receipt-motion");
    icon.innerHTML = delivery || pickup ? carSvg : walkSvg;
    icon.classList.toggle("walking", !delivery && !pickup);
    icon.classList.toggle("delivery", delivery || pickup);
    form.hidden = true;
    review.hidden = false;
    review.scrollIntoView({
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      block: "start",
    });
  });

  document.getElementById("edit-checkout").addEventListener("click", () => {
    review.hidden = true;
    form.hidden = false;
    form.scrollIntoView({ behavior: "smooth", block: "start" });
  });

  document.getElementById("confirm-checkout").addEventListener("click", () => {
    confirmed = true;
    form.requestSubmit();
  });
});
