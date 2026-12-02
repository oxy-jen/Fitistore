document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("checkout-form");
  if (!form) return;
  const stkFields = form.querySelector("[data-stk-fields]");
  const manualFields = form.querySelector("[data-manual-fields]");
  const stkPhone = stkFields?.querySelector('[name="stk_phone"]');
  const manualRequired = [...form.querySelectorAll("[data-manual-required]")];
  const syncPaymentMethod = () => {
    const selected = form.querySelector('[name="payment_method"]:checked');
    const method = selected?.value || "manual";
    const stk = method === "stk_push";
    if (stkFields) {
      stkFields.hidden = !stk;
      stkFields.querySelectorAll("input").forEach((field) => { field.disabled = !stk; });
    }
    if (stkPhone) stkPhone.required = stk;
    if (manualFields) {
      manualFields.hidden = stk;
      manualFields.querySelectorAll("input").forEach((field) => { field.disabled = stk; });
    }
    manualRequired.forEach((field) => { field.required = !stk; });
  };
  form.querySelectorAll('[name="payment_method"]').forEach((radio) => {
    radio.addEventListener("change", syncPaymentMethod);
  });
  syncPaymentMethod();
});
