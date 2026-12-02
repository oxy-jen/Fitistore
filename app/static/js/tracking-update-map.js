document.addEventListener("DOMContentLoaded", () => {
  const mapElements = document.querySelectorAll("[data-tracking-update-map]");
  if (!mapElements.length) return;

  mapElements.forEach((element) => {
    const details = element.closest("details");
    const initializeMap = () => {
      if (element.dataset.mapReady === "true" || !details.open) return;
      if (!window.L) {
        element.textContent = "Interactive map unavailable. Enter coordinates manually.";
        element.dataset.mapReady = "true";
        return;
      }

      const latitudeInput = document.getElementById(element.dataset.latitudeInput);
      const longitudeInput = document.getElementById(element.dataset.longitudeInput);
      const initialLatitude = Number(element.dataset.centerLatitude);
      const initialLongitude = Number(element.dataset.centerLongitude);
      const hasInitialPoint = Number.isFinite(initialLatitude)
        && Number.isFinite(initialLongitude)
        && element.dataset.centerLatitude !== ""
        && element.dataset.centerLongitude !== "";
      const center = hasInitialPoint ? [initialLatitude, initialLongitude] : [0, 37.9];
      const map = L.map(element, { scrollWheelZoom: false }).setView(center, hasInitialPoint ? 13 : 6);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap contributors",
      }).addTo(map);
      map.attributionControl.setPrefix(false);

      let marker = null;
      const setPoint = (latitude, longitude, updateInputs = true) => {
        if (!Number.isFinite(latitude) || !Number.isFinite(longitude)
          || latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) return;
        const point = [latitude, longitude];
        if (updateInputs) {
          latitudeInput.value = latitude.toFixed(6);
          longitudeInput.value = longitude.toFixed(6);
        }
        if (!marker) {
          marker = L.circleMarker(point, {
            radius: 8,
            color: "#b42331",
            weight: 3,
            fillColor: "#e32636",
            fillOpacity: 0.9,
          }).addTo(map);
        } else {
          marker.setLatLng(point);
        }
      };

      map.on("click", (event) => {
        setPoint(event.latlng.lat, event.latlng.lng);
      });
      [latitudeInput, longitudeInput].forEach((input) => {
        input.addEventListener("change", () => {
          if (!latitudeInput.value || !longitudeInput.value) return;
          setPoint(Number(latitudeInput.value), Number(longitudeInput.value), false);
        });
      });
      element.dataset.mapReady = "true";
      window.setTimeout(() => map.invalidateSize(), 100);
    };

    details.addEventListener("toggle", initializeMap);
    initializeMap();
  });
});
