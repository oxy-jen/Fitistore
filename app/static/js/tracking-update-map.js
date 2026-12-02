document.addEventListener("DOMContentLoaded", () => {
  const updateInterval = 5 * 60 * 1000;
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const trackers = document.querySelectorAll("[data-order-location-tracker]");
  if (!trackers.length) return;

  const readPoint = (latitude, longitude) => {
    if (latitude === "" || longitude === "") return null;
    const lat = Number(latitude);
    const lng = Number(longitude);
    if (!Number.isFinite(lat) || !Number.isFinite(lng)
      || lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
    return [lat, lng];
  };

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

  trackers.forEach((tracker) => {
    const mapElement = tracker.querySelector("[data-tracking-update-map]");
    const mapStatus = tracker.querySelector("[data-tracking-map-status]");
    const sharingStatus = tracker.querySelector("[data-location-sharing-status]");
    const startButton = tracker.querySelector("[data-location-share-start]");
    const stopButton = tracker.querySelector("[data-location-share-stop]");
    const destinationPoint = readPoint(
      mapElement.dataset.destinationLatitude,
      mapElement.dataset.destinationLongitude,
    );
    let currentPoint = readPoint(
      mapElement.dataset.currentLatitude,
      mapElement.dataset.currentLongitude,
    );
    let currentTime = mapElement.dataset.currentTime || "";
    let map = null;
    let currentMarker = null;
    let routeLine = null;
    let isSharing = false;
    let requestInProgress = false;
    let updateTimer = null;

    const updateMap = (fitToRoute = true) => {
      if (!map) return;
      if (routeLine) {
        map.removeLayer(routeLine);
        routeLine = null;
      }
      if (currentPoint && destinationPoint) {
        routeLine = L.polyline([currentPoint, destinationPoint], {
          color: "#e32636",
          weight: 3,
          opacity: 0.78,
          dashArray: "8 9",
        }).addTo(map);
        if (fitToRoute) {
          map.fitBounds([currentPoint, destinationPoint], { padding: [24, 24], maxZoom: 14 });
        }
      } else if (currentPoint && fitToRoute) {
        map.panTo(currentPoint);
      }

      if (mapStatus) {
        if (currentPoint && destinationPoint) {
          const distance = distanceInKilometers(currentPoint, destinationPoint);
          const label = currentTime ? `Latest team position (${currentTime})` : "Current team position";
          mapStatus.textContent = `${label} is approximately ${distance.toFixed(1)} km from the customer (straight-line distance).`;
        } else if (destinationPoint) {
          mapStatus.textContent = "Customer destination shown. Start sharing to show the delivery team’s current position.";
        } else if (currentPoint) {
          mapStatus.textContent = "Current delivery team position shown. This order has no saved customer map pin.";
        } else {
          mapStatus.textContent = "No current team position has been shared yet.";
        }
      }
    };

    const setCurrentPoint = (point) => {
      currentPoint = point;
      if (!map) return;
      if (!currentMarker) {
        currentMarker = L.circleMarker(point, {
          radius: 8,
          color: "#2367a8",
          weight: 3,
          fillColor: "#2367a8",
          fillOpacity: 0.9,
        }).addTo(map);
        const popup = document.createElement("span");
        popup.textContent = "Latest delivery team location";
        currentMarker.bindPopup(popup);
      } else {
        currentMarker.setLatLng(point);
      }
      updateMap();
    };

    const initializeMap = () => {
      if (mapElement.dataset.mapReady === "true" || !tracker.open) return;
      if (!window.L) {
        mapElement.textContent = "Interactive map unavailable. Location sharing can still send updates.";
        mapElement.dataset.mapReady = "true";
        return;
      }

      const center = readPoint(mapElement.dataset.centerLatitude, mapElement.dataset.centerLongitude)
        || destinationPoint
        || [0, 37.9];
      map = L.map(mapElement, { scrollWheelZoom: false }).setView(center, destinationPoint ? 13 : 6);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap contributors",
      }).addTo(map);
      map.attributionControl.setPrefix(false);

      if (destinationPoint) {
        const destinationMarker = L.circleMarker(destinationPoint, {
          radius: 8,
          color: "#b42331",
          weight: 3,
          fillColor: "#e32636",
          fillOpacity: 0.9,
        }).addTo(map);
        const popup = document.createElement("span");
        popup.textContent = "Customer delivery destination";
        destinationMarker.bindPopup(popup);
      }

      if (currentPoint) {
        currentMarker = L.circleMarker(currentPoint, {
          radius: 8,
          color: "#2367a8",
          weight: 3,
          fillColor: "#2367a8",
          fillOpacity: 0.9,
        }).addTo(map);
        const popup = document.createElement("span");
        popup.textContent = "Latest delivery team location";
        currentMarker.bindPopup(popup);
      }

      mapElement.dataset.mapReady = "true";
      updateMap(Boolean(currentPoint && destinationPoint));
      window.setTimeout(() => map.invalidateSize(), 100);
    };

    const stopSharing = (message) => {
      isSharing = false;
      if (updateTimer) window.clearInterval(updateTimer);
      updateTimer = null;
      startButton.hidden = false;
      stopButton.hidden = true;
      sharingStatus.textContent = message;
    };

    const requestCurrentLocation = () => {
      if (!isSharing || requestInProgress) return;
      if (!navigator.geolocation) {
        stopSharing("This device does not support browser location. Use a phone or browser with location enabled.");
        return;
      }

      requestInProgress = true;
      try {
        navigator.geolocation.getCurrentPosition(async (position) => {
          try {
            if (!isSharing) return;
            const point = [position.coords.latitude, position.coords.longitude];
            if (!readPoint(String(point[0]), String(point[1]))) {
              throw new Error("The device returned an invalid location.");
            }
            currentTime = "not yet saved";
            setCurrentPoint(point);
            sharingStatus.textContent = "Current location found. Sending it to the customer…";

            const response = await fetch(tracker.dataset.locationUpdateUrl, {
              method: "POST",
              credentials: "same-origin",
              headers: {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-CSRFToken": csrfToken,
              },
              body: JSON.stringify({ latitude: point[0], longitude: point[1] }),
            });
            const result = await response.json().catch(() => null);
            if (response.redirected || response.status === 401 || response.status === 403) {
              stopSharing("Your admin session is no longer active. Sign in again before sharing a location.");
              return;
            }
            if (response.status >= 400 && response.status < 500) {
              stopSharing(result?.error || "This location could not be shared. Check the order and try again.");
              return;
            }
            if (!response.ok || !result?.ok || !result.location) {
              throw new Error(result?.error || "Could not save this location.");
            }
            if (!isSharing) return;
            currentTime = result.location.time;
            updateMap(false);
            sharingStatus.textContent = `Location sent at ${result.location.time}. The next update will be sent in 5 minutes.`;
          } catch (error) {
            if (isSharing) {
              sharingStatus.textContent = `${error.message || "Could not send this location."} Sharing will retry in 5 minutes.`;
            }
          } finally {
            requestInProgress = false;
          }
        }, (error) => {
          requestInProgress = false;
          if (!isSharing) return;
          if (error.code === error.PERMISSION_DENIED) {
            stopSharing("Location permission was denied. Allow location access in your browser, then start sharing again.");
          } else {
            sharingStatus.textContent = "Could not read the device’s current location. Sharing will retry in 5 minutes.";
          }
        }, {
          enableHighAccuracy: true,
          maximumAge: 0,
          timeout: 20000,
        });
      } catch {
        requestInProgress = false;
        if (isSharing) {
          stopSharing("The browser could not access location. Check location permissions and try again.");
        }
      }
    };

    startButton.addEventListener("click", () => {
      if (isSharing) return;
      isSharing = true;
      startButton.hidden = true;
      stopButton.hidden = false;
      sharingStatus.textContent = "Finding the device’s current location…";
      updateTimer = window.setInterval(requestCurrentLocation, updateInterval);
      requestCurrentLocation();
    });

    stopButton.addEventListener("click", () => {
      stopSharing("Location sharing stopped. The customer can still see the last saved position.");
    });

    tracker.addEventListener("toggle", initializeMap);
    initializeMap();
  });
});
