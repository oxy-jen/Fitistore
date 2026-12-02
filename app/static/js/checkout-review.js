document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("checkout-form");
  if (!form) return;

  const fulfilmentInputs = [...form.querySelectorAll('[name="fulfilment_method"]')];
  const addressField = document.getElementById("delivery-address-field");
  const deliveryInputs = [...addressField.querySelectorAll("[data-delivery-required]")];
  const motion = document.getElementById("fulfilment-motion");
  const review = document.getElementById("checkout-review");
  const content = document.getElementById("receipt-review-content");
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
  const syncFulfilment = () => {
    const delivery = radioValue() === "Nearby delivery";
    addressField.hidden = !delivery;
    deliveryInputs.forEach((input) => {
      input.required = delivery;
    });
    motion.classList.toggle("is-delivery", delivery);
    motion.classList.toggle("is-collection", !delivery);
    motion.innerHTML = delivery
      ? `<div class="checkout-delivery-track" aria-hidden="true">${carSvg}</div><div class="checkout-motion-copy"><strong>Nearby delivery selected</strong><small>We will confirm the address and fee with you.</small></div>`
      : `<span class="motion-icon walking" aria-hidden="true">${walkSvg}</span><div class="checkout-motion-copy"><strong>Collection selected</strong><small>Call the seller before setting off.</small></div>`;
  };

  fulfilmentInputs.forEach((input) => input.addEventListener("change", syncFulfilment));
  syncFulfilment();

  let confirmed = false;
  form.addEventListener("submit", (event) => {
    document.getElementById("cart-json").value = JSON.stringify(activeCartItems());
    if (confirmed) return;
    event.preventDefault();
    if (!form.reportValidity()) return;

    const delivery = radioValue() === "Nearby delivery";
    const address = [
      ["County", get("delivery_county")],
      ["Town/area", get("delivery_town")],
      ["Estate/building", get("delivery_estate")],
      ["Street/road", get("delivery_street")],
      ["Landmark", get("delivery_landmark")],
    ].map(([label, value]) => `${label}: ${value}`).join(", ");
    const pin = `${get("delivery_latitude")}, ${get("delivery_longitude")}`;
    const rows = [
      ["Name", get("customer_name")],
      ["Contact", get("customer_phone")],
      ["Fulfilment", radioValue()],
      ...(delivery ? [["Delivery address", address], ["Map pin", pin]] : [["Collection note", "Call the seller before leaving"]]),
      ["M-Pesa payer", get("mpesa_payer_name")],
      ["Payment phone", get("mpesa_payer_phone")],
      ["M-Pesa reference", get("payment_reference") || "Not provided"],
    ];

    content.innerHTML = `<div class="review-receipt">${rows.map(([label, value]) => `<div><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`).join("")}</div><div class="review-items"><strong>Items</strong><div id="review-items-loading">Checking stock and prices…</div></div>`;
    const summary = document.getElementById("checkout-summary");
    if (summary) document.getElementById("review-items-loading").textContent = summary.innerText;

    const icon = document.getElementById("receipt-motion");
    icon.innerHTML = delivery ? carSvg : walkSvg;
    icon.classList.toggle("walking", !delivery);
    icon.classList.toggle("delivery", delivery);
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
