document.addEventListener("DOMContentLoaded", () => {
  const mapElement = document.getElementById("order-tracking-map");
  const dataElement = document.getElementById("order-tracking-map-data");
  const status = document.getElementById("order-tracking-map-status");
  if (!mapElement || !dataElement || !status) return;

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
  const updates = Array.isArray(trackingData.updates) ? trackingData.updates : [];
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

  const addMarker = (point, color, label) => {
    const marker = L.circleMarker(point, {
      radius: 9,
      color,
      weight: 3,
      fillColor: color,
      fillOpacity: 0.9,
    }).addTo(map);
    const popup = document.createElement("span");
    popup.textContent = label;
    marker.bindPopup(popup);
    return marker;
  };

  addMarker(destinationPoint, "#e32636", `Delivery destination: ${destination.label}`);
  const routePoints = [];
  updates.forEach((update, index) => {
    const point = [Number(update.latitude), Number(update.longitude)];
    if (!point.every(Number.isFinite)) return;
    routePoints.push(point);
    const label = index === updates.length - 1
      ? `Latest FityStores update: ${update.label} · ${update.time}`
      : `FityStores update: ${update.label} · ${update.time}`;
    addMarker(point, "#2367a8", label);
  });

  if (routePoints.length) {
    L.polyline([...routePoints, destinationPoint], {
      color: "#e32636",
      weight: 4,
      opacity: 0.78,
      dashArray: "8 9",
    }).addTo(map);
    map.fitBounds([...routePoints, destinationPoint], { padding: [24, 24], maxZoom: 14 });
    const latest = updates[updates.length - 1];
    if (latest) status.textContent = `Latest team-recorded position: ${latest.label} · ${latest.time}.`;
  } else {
    status.textContent = "Destination pin saved. The FityStores team has not recorded an in-transit location yet.";
  }

  map.on("tileerror", () => {
    status.textContent = "Map tiles could not be loaded. Your saved delivery address is shown above.";
  });
  window.setTimeout(() => map.invalidateSize(), 100);
});
