document.addEventListener("DOMContentLoaded", () => {
  const mapElement = document.getElementById("delivery-map");
  if (!mapElement) return;

  const latitudeInput = document.getElementById("delivery-latitude");
  const longitudeInput = document.getElementById("delivery-longitude");
  const status = document.getElementById("delivery-map-status");
  const locationButton = document.getElementById("delivery-use-location");
  const clearButton = document.getElementById("delivery-clear-location");
  const addressField = document.getElementById("delivery-address-field");

  if (!window.L) {
    status.textContent = "The interactive map is unavailable. Enter the delivery coordinates below to set your pin.";
    return;
  }

  const map = L.map(mapElement, { scrollWheelZoom: false }).setView([0, 37.9], 6);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors",
  }).addTo(map);
  map.attributionControl.setPrefix(false);

  let marker = null;
  const validPoint = (latitude, longitude) => Number.isFinite(latitude)
    && Number.isFinite(longitude)
    && latitude >= -90 && latitude <= 90
    && longitude >= -180 && longitude <= 180;

  const setPoint = (latitude, longitude, zoom = true) => {
    if (!validPoint(latitude, longitude)) return false;
    latitudeInput.value = latitude.toFixed(6);
    longitudeInput.value = longitude.toFixed(6);
    const point = [latitude, longitude];
    if (!marker) {
      marker = L.circleMarker(point, {
        radius: 9,
        color: "#b42331",
        weight: 3,
        fillColor: "#e32636",
        fillOpacity: 0.9,
      }).addTo(map);
    } else {
      marker.setLatLng(point);
    }
    if (zoom) map.setView(point, Math.max(map.getZoom(), 15));
    status.textContent = `Delivery pin set at ${latitude.toFixed(6)}, ${longitude.toFixed(6)}.`;
    return true;
  };

  const readInputs = (recenter) => {
    if (!latitudeInput.value || !longitudeInput.value) return;
    const latitude = Number(latitudeInput.value);
    const longitude = Number(longitudeInput.value);
    if (!setPoint(latitude, longitude, recenter)) {
      status.textContent = "Enter a valid latitude from -90 to 90 and longitude from -180 to 180.";
    }
  };

  map.on("click", (event) => {
    setPoint(event.latlng.lat, event.latlng.lng);
  });
  latitudeInput.addEventListener("change", () => readInputs(true));
  longitudeInput.addEventListener("change", () => readInputs(true));

  locationButton.addEventListener("click", () => {
    if (!navigator.geolocation) {
      status.textContent = "Your browser does not support location sharing. Click the map or enter coordinates manually.";
      return;
    }
    status.textContent = "Requesting your location…";
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => setPoint(coords.latitude, coords.longitude),
      () => {
        status.textContent = "We could not access your location. Click the map or enter coordinates manually.";
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 },
    );
  });

  clearButton.addEventListener("click", () => {
    latitudeInput.value = "";
    longitudeInput.value = "";
    if (marker) {
      map.removeLayer(marker);
      marker = null;
    }
    status.textContent = "Choose a point on the map to set your delivery pin.";
  });

  document.querySelectorAll('[name="fulfilment_method"]').forEach((input) => {
    input.addEventListener("change", () => {
      if (input.checked && input.value === "Nearby delivery") {
        window.setTimeout(() => map.invalidateSize(), 100);
      }
    });
  });

  map.on("tileerror", () => {
    status.textContent = "Map tiles could not be loaded. You can still enter the delivery coordinates below.";
  });
  if (addressField && !addressField.hidden) window.setTimeout(() => map.invalidateSize(), 100);
});
