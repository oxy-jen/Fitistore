const initializeAddressBook = () => {
  const form = document.querySelector("[data-address-form]");
  if (!form || form.dataset.addressFormInitialized === "true") return;
  form.dataset.addressFormInitialized = "true";
  const type = form.querySelector("[data-address-type]");
  if (!type) return;
  const syncType = () => {
    const pickup = type.value === "pickup";
    form.querySelectorAll(".address-door-field").forEach((field) => {
      const input = field.querySelector("input");
      field.hidden = pickup;
      if (input) input.required = !pickup;
    });
  };
  type.addEventListener("change", syncType);
  syncType();
};

window.initializeAddressBook = initializeAddressBook;

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initializeAddressBook, { once: true });
} else {
  initializeAddressBook();
}
