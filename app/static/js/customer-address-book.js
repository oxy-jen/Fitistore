document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector("[data-address-form]");
  if (!form) return;
  const type = form.querySelector("[data-address-type]");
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
});
