document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("checkout-form");
  if (!form) return;

  const addressField = document.getElementById("delivery-address-field");
  const review = document.getElementById("checkout-review");
  const content = document.getElementById("receipt-review-content");
  const purchaseItems = document.getElementById("review-purchase-items");
  const orderSummary = document.getElementById("review-order-summary");
  const reviewError = document.getElementById("checkout-review-error");
  const paymentAction = document.getElementById("review-payment-action");
  const confirmLabel = document.getElementById("confirm-checkout-label");
  const submitButton = form.querySelector('[type="submit"]');
  const firstName = form.elements.customer_first_name;
  const lastName = form.elements.customer_last_name;
  const customerName = form.elements.customer_name;
  const radioValue = () => form.querySelector('[name="fulfilment_method"]:checked')?.value || "Collection";
  const escapeHtml = (value) => String(value || "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
  const formatMoney = (value) => value === null || value === undefined
    ? "Price to be confirmed"
    : `KSh ${(value / 100).toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
  const renderPurchase = (data) => {
    const lines = data.lines || [];
    const issues = data.issues || [];
    const tableRows = [
      ...lines.map((line) => `<tr>
        <td><div class="checkout-review-product">${line.image_url ? `<img src="${escapeHtml(line.image_url)}" alt="${escapeHtml(line.image_alt || line.name)}" loading="lazy">` : ""}<span><strong>${escapeHtml(line.name)}</strong>${line.variant_label ? `<small>${escapeHtml(line.variant_label)}</small>` : ""}</span></div></td>
        <td>${escapeHtml(line.quantity)}</td>
        <td>${escapeHtml(formatMoney(line.price_cents))}</td>
        <td>${escapeHtml(formatMoney(line.subtotal_cents))}</td>
      </tr>`),
      ...issues.map((issue) => `<tr class="checkout-review-unavailable">
        <td><div class="checkout-review-product"><span><strong>${escapeHtml(issue.name)}</strong><small>${escapeHtml(issue.reason)}</small></span></div></td>
        <td>${escapeHtml(issue.quantity)}</td><td>—</td><td>Unavailable</td>
      </tr>`),
    ].join("");
    const emptyMessage = '<p class="checkout-review-empty">No selected items yet. Add products from the shop first.</p>';
    purchaseItems.innerHTML = tableRows
      ? `<div class="checkout-review-table-wrap"><table class="checkout-review-table">
          <thead><tr><th>Product</th><th>Qty</th><th>Price</th><th>Subtotal</th></tr></thead>
          <tbody>${tableRows}</tbody>
        </table></div>`
      : emptyMessage;

    const summaryRows = lines.map((line) => `<div class="checkout-review-summary-line">
      <span>${escapeHtml(line.name)}${line.variant_label ? `<small>${escapeHtml(line.variant_label)}</small>` : ""}<small>Qty ${escapeHtml(line.quantity)}</small></span>
      <strong>${escapeHtml(formatMoney(line.subtotal_cents))}</strong>
    </div>`).join("");
    const issueRows = issues.map((issue) => `<div class="checkout-review-summary-line checkout-review-unavailable">
      <span>${escapeHtml(issue.name)}<small>${escapeHtml(issue.reason)}</small></span><strong>Unavailable</strong>
    </div>`).join("");
    const itemCount = lines.reduce((total, line) => total + Number(line.quantity || 0), 0);
    orderSummary.innerHTML = `<div class="checkout-review-summary-items">${summaryRows}${issueRows || (!summaryRows ? emptyMessage : "")}</div>
      <div class="checkout-review-summary-total"><span>Subtotal (${itemCount} ${itemCount === 1 ? "item" : "items"})</span><strong>${escapeHtml(formatMoney(data.total_cents))}</strong></div>
      <div class="checkout-review-summary-total checkout-review-summary-grand"><span>Total</span><strong>${escapeHtml(formatMoney(data.total_cents))}</strong></div>`;
  };
  const get = (name) => form.elements[name]?.value || "";
  const syncCustomerName = () => {
    if (customerName) customerName.value = [firstName?.value, lastName?.value].filter(Boolean).join(" ").trim();
  };
  let confirmed = false;
  firstName?.addEventListener("input", syncCustomerName);
  lastName?.addEventListener("input", syncCustomerName);
  form.addEventListener("submit", async (event) => {
    syncCustomerName();
    document.getElementById("cart-json").value = JSON.stringify(activeCartItems());
    if (confirmed) return;
    event.preventDefault();
    if (!form.reportValidity()) return;
    reviewError.hidden = true;
    submitButton.disabled = true;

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
        submitButton.disabled = false;
        return;
      }
      if (pickup && !locationLabel) {
        const status = addressField.querySelector("[data-place-status]");
        status.textContent = "Choose a search result or map point for your pickup location.";
        status.scrollIntoView({ behavior: "smooth", block: "center" });
        submitButton.disabled = false;
        return;
      }
    }
    let cartData;
    try {
      cartData = await validateCart(activeCartItems());
      if (!cartData || !Array.isArray(cartData.lines)) {
        throw new Error("The cart validation response was incomplete.");
      }
    } catch (error) {
      console.error("Could not validate checkout items.", error);
      reviewError.textContent = "We couldn’t verify current stock and prices. Please try again.";
      reviewError.hidden = false;
      submitButton.disabled = false;
      return;
    }
    renderPurchase(cartData);
    if (cartData.errors?.length) {
      reviewError.textContent = cartData.errors.join(" ");
      reviewError.hidden = false;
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

    content.innerHTML = `<div class="review-receipt">${rows.map(([label, value]) => `<div><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`).join("")}</div>`;
    form.hidden = true;
    review.hidden = false;
    submitButton.disabled = false;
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
