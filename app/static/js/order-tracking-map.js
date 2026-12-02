document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-order-tracking-map]").forEach((mapElement) => {
    const mapCard = mapElement.closest(".tr-map-card");
    const dataElement = mapCard?.querySelector("[data-order-tracking-map-data]");
    const status = mapCard?.querySelector("[data-order-tracking-map-status]");
    if (!dataElement || !status) return;

    if (!window.L) {
      status.textContent = "The interactive map is unavailable. Your delivery address remains available above.";
      return;
    }

    let trackingData;
    try {
      trackingData = JSON.parse(dataElement.textContent);
    } catch {
      status.textContent = "Map details could not be loaded. Contact FityStores for help with this delivery.";
      return;
    }

    const destination = trackingData.destination;
    const destinationPoint = [Number(destination.latitude), Number(destination.longitude)];
    if (!destinationPoint.every(Number.isFinite)) {
      status.textContent = "Map details could not be loaded. Contact FityStores for help with this delivery.";
      return;
    }

    const map = L.map(mapElement, { scrollWheelZoom: false }).setView(destinationPoint, 14);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(map);
    map.attributionControl.setPrefix(false);

    const updateMarkers = L.layerGroup().addTo(map);
    const routeLayer = L.layerGroup().addTo(map);
    const addMarker = (point, color, label, radius = 8) => {
      const marker = L.circleMarker(point, {
        radius,
        color,
        weight: 3,
        fillColor: color,
        fillOpacity: 0.9,
      }).addTo(updateMarkers);
      const popup = document.createElement("span");
      popup.textContent = label;
      marker.bindPopup(popup);
    };
    const destinationMarker = L.circleMarker(destinationPoint, {
      radius: 9,
      color: "#e32636",
      weight: 3,
      fillColor: "#e32636",
      fillOpacity: 0.9,
    }).addTo(map);
    const destinationPopup = document.createElement("span");
    destinationPopup.textContent = `Delivery destination: ${destination.label}`;
    destinationMarker.bindPopup(destinationPopup);

    const distanceInKilometers = (first, second) => {
      const radians = (degrees) => degrees * Math.PI / 180;
      const latitudeDelta = radians(second[0] - first[0]);
      const longitudeDelta = radians(second[1] - first[1]);
      const rawValue = Math.sin(latitudeDelta / 2) ** 2
        + Math.cos(radians(first[0])) * Math.cos(radians(second[0]))
        * Math.sin(longitudeDelta / 2) ** 2;
      const value = Math.min(1, Math.max(0, rawValue));
      return 6371 * 2 * Math.atan2(Math.sqrt(value), Math.sqrt(1 - value));
    };

    let lastUpdateSignature = null;
    const renderUpdates = (updates, fitBounds = true) => {
      const validUpdates = (Array.isArray(updates) ? updates : []).filter((update) => {
        const latitude = Number(update.latitude);
        const longitude = Number(update.longitude);
        return Number.isFinite(latitude) && Number.isFinite(longitude)
          && latitude >= -90 && latitude <= 90 && longitude >= -180 && longitude <= 180;
      });
      const signature = JSON.stringify(validUpdates.map((update) => update.id));
      if (signature === lastUpdateSignature) return;
      lastUpdateSignature = signature;

      updateMarkers.clearLayers();
      routeLayer.clearLayers();
      validUpdates.forEach((update, index) => {
        const point = [Number(update.latitude), Number(update.longitude)];
        const isLatest = index === validUpdates.length - 1;
        const label = isLatest
          ? `Latest delivery team location · ${update.time}`
          : `Delivery team location · ${update.time}`;
        addMarker(point, isLatest ? "#2367a8" : "#8ca8c2", label, isLatest ? 9 : 6);
      });

      const latest = validUpdates[validUpdates.length - 1];
      if (latest) {
        const latestPoint = [Number(latest.latitude), Number(latest.longitude)];
        L.polyline([latestPoint, destinationPoint], {
          color: "#e32636",
          weight: 4,
          opacity: 0.78,
          dashArray: "8 9",
        }).addTo(routeLayer);
        if (fitBounds) {
          map.fitBounds([latestPoint, destinationPoint], { padding: [24, 24], maxZoom: 14 });
        }
        const distance = distanceInKilometers(latestPoint, destinationPoint);
        status.textContent = `Latest delivery team location: ${latest.label} · ${latest.time}. Approximately ${distance.toFixed(1)} km from the destination in a straight line.`;
      } else {
        status.textContent = "Destination pin saved. The delivery team has not shared an in-transit location yet.";
      }
    };

    renderUpdates(trackingData.updates);
    map.on("tileerror", () => {
      status.textContent = "Map tiles could not be loaded. Your saved delivery address is shown above.";
    });
    window.setTimeout(() => map.invalidateSize(), 100);

    let refreshInProgress = false;
    const refreshLocations = async () => {
      if (!trackingData.updates_url || refreshInProgress) return;
      refreshInProgress = true;
      try {
        const response = await fetch(trackingData.updates_url, {
          cache: "no-store",
          credentials: "same-origin",
          headers: { "Accept": "application/json" },
        });
        if (!response.ok) throw new Error("The latest position could not be loaded.");
        const result = await response.json();
        if (!Array.isArray(result.updates)) throw new Error("The latest position could not be loaded.");
        renderUpdates(result.updates);
      } catch {
        status.textContent = "Could not refresh the map just now. Showing the last saved delivery position.";
      } finally {
        refreshInProgress = false;
      }
    };

    window.setInterval(refreshLocations, 60 * 1000);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refreshLocations();
    });
  });
});
