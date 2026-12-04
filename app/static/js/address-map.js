const initializeAddressMaps = () => {
  const countryCenters = {
    Kenya: [-0.0236, 37.9062, 6],
    Uganda: [1.3733, 32.2903, 6],
    Tanzania: [-6.369, 34.8888, 6],
    Rwanda: [-1.9403, 29.8739, 7],
    Ethiopia: [9.145, 40.4897, 5],
    "South Sudan": [6.877, 31.307, 6],
  };
  const countryCodes = {
    Kenya: "ke",
    Uganda: "ug",
    Tanzania: "tz",
    Rwanda: "rw",
    Ethiopia: "et",
    "South Sudan": "ss",
  };
  const setField = (root, names, value) => {
    for (const name of names) {
      const field = root.querySelector(`[name="${name}"]`);
      if (field && value) field.value = value;
    }
  };
  const labelFor = (properties) => {
    const parts = [
      properties.name,
      properties.street,
      properties.district,
      properties.city,
      properties.state,
      properties.country,
    ].map((part) => String(part || "").trim()).filter(Boolean);
    return [...new Set(parts)].join(", ");
  };

  document.querySelectorAll("[data-place-picker]").forEach((picker) => {
    if (picker.dataset.placePickerInitialized === "true") return;
    picker.dataset.placePickerInitialized = "true";
    const mapElement = picker.querySelector("[data-place-map]");
    const search = picker.querySelector("[data-place-search]");
    const results = picker.querySelector("[data-place-results]");
    const status = picker.querySelector("[data-place-status]");
    const country = picker.closest("form")?.querySelector("[data-place-country]");
    const latitudeInput = picker.querySelector("[data-place-latitude]");
    const longitudeInput = picker.querySelector("[data-place-longitude]");
    const locationLabel = picker.closest("form")?.querySelector('[name="location_label"], [name="delivery_location_label"]');
    const geolocate = picker.querySelector("[data-place-geolocate]");
    const clearButton = picker.querySelector("[data-place-clear]");
    let map = null;
    let selectedMarker = null;
    let resultMarkers = [];
    let searchTimer = 0;
    let searchController = null;

    const validPoint = (lat, lon) => Number.isFinite(lat) && Number.isFinite(lon)
      && lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180;

    const setPoint = (lat, lon, label, zoom = true) => {
      if (!validPoint(lat, lon)) return false;
      latitudeInput.value = lat.toFixed(6);
      longitudeInput.value = lon.toFixed(6);
      if (locationLabel) locationLabel.value = label || "Pinned map point";
      if (map) {
        const point = [lat, lon];
        if (!selectedMarker) {
          selectedMarker = L.circleMarker(point, {
            radius: 9,
            color: "#b42331",
            weight: 3,
            fillColor: "#e32636",
            fillOpacity: 0.9,
          }).addTo(map);
        } else {
          selectedMarker.setLatLng(point);
        }
        if (zoom) map.setView(point, Math.max(map.getZoom(), 15));
      }
      if (status) status.textContent = label ? `${label} selected on the map.` : "Location pin set. Add any remaining address details.";
      return true;
    };

    const initializeMap = () => {
      if (map || !window.L || !mapElement) return Boolean(map);
      const initialPoint = latitudeInput?.value && longitudeInput?.value
        ? [Number(latitudeInput.value), Number(longitudeInput.value)]
        : null;
      const validInitialPoint = initialPoint && validPoint(initialPoint[0], initialPoint[1]);
      const center = countryCenters[country?.value] || countryCenters.Kenya;
      map = window.L.map(mapElement, { scrollWheelZoom: false })
        .setView(validInitialPoint ? initialPoint : center.slice(0, 2), validInitialPoint ? 15 : center[2]);
      const tiles = window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        updateWhenIdle: true,
        updateWhenZooming: false,
        keepBuffer: 1,
        attribution: "&copy; OpenStreetMap contributors",
      }).addTo(map);
      map.attributionControl.setPrefix(false);
      map.on("click", (event) => setPoint(event.latlng.lat, event.latlng.lng, "Pinned map point"));
      map.on("tileerror", () => {
        if (status) status.textContent = "Map tiles could not be loaded. Place search may still be available.";
      });
      if (validInitialPoint) {
        setPoint(initialPoint[0], initialPoint[1], locationLabel?.value || "Saved location", false);
      } else if (status) {
        status.textContent = "Loading map tiles…";
        tiles.once("load", () => {
          if (status.textContent === "Loading map tiles…") {
            status.textContent = "Search for a place or pin the location.";
          }
        });
      }
      return true;
    };

    const showMap = () => {
      if (!mapElement?.getBoundingClientRect().width || !initializeMap()) return false;
      window.requestAnimationFrame(() => map?.invalidateSize());
      return true;
    };

    mapElement?.addEventListener("map-visible", showMap);
    mapElement?.closest("details")?.addEventListener("toggle", (event) => {
      if (event.currentTarget.open) showMap();
    });
    if (mapElement && "IntersectionObserver" in window) {
      const mapObserver = new IntersectionObserver((entries) => {
        if (entries.some((entry) => entry.isIntersecting) && showMap()) mapObserver.disconnect();
      });
      mapObserver.observe(mapElement);
    } else {
      showMap();
    }

    const updateAddressFields = (properties) => {
      const county = properties.state || properties.county || properties.region || "";
      const town = properties.city || properties.town || properties.district || properties.locality || "";
      setField(picker.closest("form"), ["county", "delivery_county"], county);
      setField(picker.closest("form"), ["town", "delivery_town"], town);
      setField(picker.closest("form"), ["street", "delivery_street"], properties.street || "");
      setField(picker.closest("form"), ["landmark", "delivery_landmark"], properties.name || "");
    };

    const clearResultMarkers = () => {
      if (!map) return;
      resultMarkers.forEach((marker) => map.removeLayer(marker));
      resultMarkers = [];
    };

    const selectPlace = (place) => {
      if (!setPoint(place.latitude, place.longitude, place.label)) return;
      updateAddressFields(place.properties || {});
      results.hidden = true;
    };

    picker.addEventListener("place-select", (event) => {
      const place = event.detail || {};
      if (setPoint(Number(place.latitude), Number(place.longitude), place.label)) {
        updateAddressFields(place.properties || {});
      }
    });

    const renderResults = (places) => {
      results.replaceChildren();
      clearResultMarkers();
      if (!places.length) {
        results.hidden = false;
        const empty = document.createElement("p");
        empty.className = "account-muted";
        empty.textContent = "No matching places found. Try a nearby town, landmark, or street.";
        results.append(empty);
        return;
      }
      results.hidden = false;
      const bounds = [];
      places.forEach((place) => {
        const button = document.createElement("button");
        button.type = "button";
        button.setAttribute("role", "option");
        const title = document.createElement("strong");
        title.textContent = place.properties.name || place.properties.city || place.properties.country || place.label;
        const subtitle = document.createElement("span");
        subtitle.textContent = place.label;
        button.append(title, subtitle);
        button.addEventListener("click", () => selectPlace(place));
        results.append(button);
        if (map) {
          const point = [place.latitude, place.longitude];
          bounds.push(point);
          const marker = L.circleMarker(point, {
            radius: 6,
            color: "#155e75",
            weight: 2,
            fillColor: "#38bdf8",
            fillOpacity: 0.9,
          }).addTo(map);
          marker.bindTooltip(place.label, { direction: "top" });
          marker.on("click", () => selectPlace(place));
          resultMarkers.push(marker);
        }
      });
      if (map && bounds.length) map.fitBounds(bounds, { padding: [28, 28], maxZoom: 14 });
    };

    const searchPlaces = async () => {
      const query = search.value.trim();
      if (query.length < 3) {
        results.replaceChildren();
        results.hidden = true;
        clearResultMarkers();
        status.textContent = "Enter at least 3 characters to search for a place.";
        return;
      }
      if (searchController) searchController.abort();
      searchController = new AbortController();
      status.textContent = "Searching nearby places…";
      const countryName = country?.value || "Kenya";
      const form = picker.closest("form");
      const county = form?.querySelector('[name="county"], [name="delivery_county"]')?.value.trim();
      const town = form?.querySelector('[name="town"], [name="delivery_town"]')?.value.trim();
      const contextParts = [query];
      [town, county].forEach((part) => {
        if (part && !contextParts.join(" ").toLowerCase().includes(part.toLowerCase())) contextParts.push(part);
      });
      if (!contextParts.join(" ").toLowerCase().includes(countryName.toLowerCase())) contextParts.push(countryName);
      const contextQuery = contextParts.join(", ");
      const countryCode = countryCodes[countryName] || "";
      const nominatimParams = new URLSearchParams({
        q: contextQuery,
        format: "jsonv2",
        addressdetails: "1",
        limit: "12",
        "accept-language": "en",
        ...(countryCode ? { countrycodes: countryCode } : {}),
      });
      try {
        let places = [];
        const nominatimResponse = await fetch(`https://nominatim.openstreetmap.org/search?${nominatimParams}`, {
          signal: searchController.signal,
          headers: { Accept: "application/json" },
        });
        if (nominatimResponse.ok) {
          const data = await nominatimResponse.json();
          places = (Array.isArray(data) ? data : []).map((item) => {
            const address = item.address || {};
            const name = item.name || address.road || address.neighbourhood || address.suburb
              || address.village || address.town || address.city || address.county || address.country || item.display_name;
            const properties = {
              name,
              street: address.road || "",
              district: address.neighbourhood || address.suburb || "",
              city: address.city || address.town || address.village || address.municipality || "",
              state: address.state || address.county || "",
              county: address.county || address.state || "",
              region: address.state || "",
              country: address.country || countryName,
            };
            return {
              latitude: Number(item.lat),
              longitude: Number(item.lon),
              label: item.display_name || labelFor(properties),
              properties,
            };
          }).filter((place) => place.label && validPoint(place.latitude, place.longitude));
        }

        if (!places.length) {
          const photonParams = new URLSearchParams({ q: contextQuery, limit: "12", lang: "en" });
          const photonResponse = await fetch(`https://photon.komoot.io/api/?${photonParams}`, {
            signal: searchController.signal,
            headers: { Accept: "application/json" },
          });
          if (photonResponse.ok) {
            const data = await photonResponse.json();
            places = (data.features || []).map((feature) => {
              const coordinates = feature.geometry?.coordinates || [];
              const properties = feature.properties || {};
              return {
                latitude: Number(coordinates[1]),
                longitude: Number(coordinates[0]),
                label: labelFor(properties),
                properties,
              };
            }).filter((place) => place.label && validPoint(place.latitude, place.longitude));
          }
        }

        const seenLabels = new Set();
        places = places.filter((place) => {
          const key = place.label.toLowerCase();
          if (seenLabels.has(key)) return false;
          seenLabels.add(key);
          return true;
        });
        renderResults(places);
        if (status) status.textContent = places.length
          ? "Choose a search result or its map marker to set the location."
          : "No matching places found. Try another search.";
      } catch (error) {
        if (error.name === "AbortError") return;
        results.replaceChildren();
        results.hidden = true;
        clearResultMarkers();
        status.textContent = "Place search is unavailable right now. You can still click the map to pin a location.";
      }
    };

    if (search) {
      search.addEventListener("input", () => {
        window.clearTimeout(searchTimer);
        searchTimer = window.setTimeout(searchPlaces, 350);
      });
    }
    country?.addEventListener("change", () => {
      const center = countryCenters[country.value];
      if (map && center) map.setView(center.slice(0, 2), center[2]);
      if (search?.value.trim().length >= 3) searchPlaces();
    });
    if (geolocate) {
      geolocate.addEventListener("click", () => {
        if (!navigator.geolocation) {
          status.textContent = "Location sharing is not available in this browser. Search for a nearby place instead.";
          return;
        }
        status.textContent = "Requesting your location…";
        navigator.geolocation.getCurrentPosition(
          ({ coords }) => setPoint(coords.latitude, coords.longitude, "Current location"),
          () => { status.textContent = "We could not access your location. Search for a nearby place instead."; },
          { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 },
        );
      });
    }
    clearButton?.addEventListener("click", () => {
      latitudeInput.value = "";
      longitudeInput.value = "";
      if (locationLabel) locationLabel.value = "";
      if (selectedMarker && map) map.removeLayer(selectedMarker);
      selectedMarker = null;
      status.textContent = "Search for a nearby place, or click the map to pin your location.";
    });
    if (!window.L && status) {
      status.textContent = "The map is unavailable. Search results can still set a location pin.";
    }
  });
};

window.initializeAddressMaps = initializeAddressMaps;

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initializeAddressMaps, { once: true });
} else {
  initializeAddressMaps();
}
