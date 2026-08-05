class FuelRouteApp {
    constructor() {
        this.map = null;
        this.routeLayer = null;
        this.fuelStopMarkers = [];
        this.detourLines = [];
        this.startMarker = null;
        this.finishMarker = null;
        this.picking = null;
        this.currentData = null;
        this.forcedStationIds = [];

        this.initMap();
        this.bindEvents();
    }

    initMap() {
        // Constrain the map to the Americas (roughly US coverage) so users can't
        // zoom out infinitely or pan into empty ocean tiles.
        const americasBounds = L.latLngBounds(
            L.latLng(-56, -165), // southwest (tip of South America)
            L.latLng(83, -30)    // northeast (Greenland / Atlantic)
        );
        this.map = L.map('map', {
            minZoom: 3,
            maxBounds: americasBounds,
            maxBoundsViscosity: 1.0,
            worldCopyJump: false
        }).setView([39.8283, -98.5795], 4);

        L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
            maxZoom: 18
        }).addTo(this.map);

        this.map.on('click', (e) => this.handleMapClick(e));
    }

    bindEvents() {
        const form = document.getElementById('route-form');
        form.addEventListener('submit', (e) => this.handleSubmit(e));

        document.getElementById('start-location').addEventListener('input', (e) => this.handleInput(e, 'start'));
        document.getElementById('finish-location').addEventListener('input', (e) => this.handleInput(e, 'finish'));

        document.getElementById('pick-start-btn').addEventListener('click', () => this.startPicking('start'));
        document.getElementById('pick-finish-btn').addEventListener('click', () => this.startPicking('finish'));
        document.getElementById('swap-btn').addEventListener('click', () => this.swapLocations());

        document.querySelectorAll('.clear-btn').forEach(btn => {
            btn.addEventListener('click', (e) => this.clearInput(e.target.dataset.target));
        });

        document.addEventListener('click', (e) => {
            if (!e.target.closest('.field')) {
                this.hideSuggestions();
            }
        });
    }

    // ---------- Autocomplete ----------

    handleInput(event, which) {
        const input = event.target;
        const value = input.value.trim();
        const clearBtn = input.parentElement.querySelector('.clear-btn');
        clearBtn.style.display = value ? 'block' : 'none';

        if (value.length < 3) {
            this.hideSuggestions();
            return;
        }

        clearTimeout(this._suggestTimer);
        this._suggestTimer = setTimeout(() => this.fetchSuggestions(which, value), 300);
    }

    async fetchSuggestions(which, query) {
        try {
            const response = await fetch(`/api/location/suggest/?q=${encodeURIComponent(query)}`);
            const results = await response.json();
            this.renderSuggestions(which, results);
        } catch (error) {
            this.hideSuggestions();
        }
    }

    renderSuggestions(which, results) {
        const container = document.getElementById(`${which}-suggestions`);
        if (!results.length) {
            this.hideSuggestions();
            return;
        }
        container.innerHTML = results.map(r => `
            <div class="suggestion-item" data-lat="${r.lat}" data-lng="${r.lng}" data-label="${this.escapeHtml(r.label)}">
                ${this.escapeHtml(r.label)}
            </div>
        `).join('');

        container.querySelectorAll('.suggestion-item').forEach(item => {
            item.addEventListener('mousedown', (e) => {
                e.preventDefault();
                this.selectSuggestion(which, item);
            });
        });
    }

    selectSuggestion(which, item) {
        const input = document.getElementById(`${which}-location`);
        input.value = item.dataset.label;
        input.dataset.lat = item.dataset.lat;
        input.dataset.lng = item.dataset.lng;
        input.parentElement.querySelector('.clear-btn').style.display = 'block';
        this.hideSuggestions();
        this.placePickedMarker(which, parseFloat(item.dataset.lat), parseFloat(item.dataset.lng), item.dataset.label);
    }

    hideSuggestions() {
        document.querySelectorAll('.suggestions').forEach(s => s.innerHTML = '');
    }

    // ---------- Map marker picking ----------

    startPicking(which) {
        if (this.picking === which) {
            this.picking = null;
            document.getElementById(`pick-${which}-btn`).classList.remove('active');
            this.resetMapHint();
            return;
        }
        this.picking = which;
        document.getElementById('pick-start-btn').classList.toggle('active', which === 'start');
        document.getElementById('pick-finish-btn').classList.toggle('active', which === 'finish');
        const hint = document.getElementById('map-hint');
        hint.textContent = which === 'start'
            ? 'Click the map to set the start point'
            : 'Click the map to set the finish point';
        hint.style.opacity = 1;
    }

    handleMapClick(e) {
        if (!this.picking) return;

        const which = this.picking;
        this.placePickedMarker(which, e.latlng.lat, e.latlng.lng, null);
        this.picking = null;
        document.getElementById(`pick-${which}-btn`).classList.remove('active');
        this.resetMapHint();
    }

    placePickedMarker(which, lat, lng, label) {
        const input = document.getElementById(`${which}-location`);
        if (!label) {
            this.reverseGeocode(lat, lng).then(place => {
                input.value = place;
                input.dataset.lat = lat;
                input.dataset.lng = lng;
                input.parentElement.querySelector('.clear-btn').style.display = 'block';
            });
        }

        const iconClass = which === 'start' ? 'start-marker' : 'end-marker';
        const letter = which === 'start' ? 'S' : 'F';

        const marker = L.marker([lat, lng], {
            icon: L.divIcon({
                className: 'custom-marker',
                html: `<div class="fuel-marker ${iconClass}">${letter}</div>`,
                iconSize: [30, 30],
                iconAnchor: [15, 15]
            }),
            draggable: true
        });

        if (which === 'start') {
            if (this.startMarker) this.map.removeLayer(this.startMarker);
            this.startMarker = marker;
        } else {
            if (this.finishMarker) this.map.removeLayer(this.finishMarker);
            this.finishMarker = marker;
        }

        marker.addTo(this.map);
        this.map.flyTo([lat, lng], Math.max(this.map.getZoom(), 8));
    }

    async reverseGeocode(lat, lng) {
        try {
            const response = await fetch(
                `https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=${lat}&lon=${lng}`,
                { headers: { 'User-Agent': 'FuelRouteAPI/1.0' } }
            );
            const data = await response.json();
            if (data && data.display_name) {
                const parts = data.display_name.split(',');
                return parts.slice(0, 2).map(p => p.trim()).join(', ');
            }
            return `${lat.toFixed(4)}, ${lng.toFixed(4)}`;
        } catch (error) {
            return `${lat.toFixed(4)}, ${lng.toFixed(4)}`;
        }
    }

    swapLocations() {
        const start = document.getElementById('start-location');
        const finish = document.getElementById('finish-location');
        const sVal = start.value, fVal = finish.value;
        const sLat = start.dataset.lat, fLat = finish.dataset.lat;
        const sLng = start.dataset.lng, fLng = finish.dataset.lng;

        start.value = fVal; finish.value = sVal;
        if (fLat !== undefined) start.dataset.lat = fLat;
        if (fLng !== undefined) start.dataset.lng = fLng;
        if (sLat !== undefined) finish.dataset.lat = sLat;
        if (sLng !== undefined) finish.dataset.lng = sLng;

        const sMarker = this.startMarker, fMarker = this.finishMarker;
        this.startMarker = null; this.finishMarker = null;
        if (fMarker) {
            const pos = fMarker.getLatLng();
            this.placePickedMarker('start', pos.lat, pos.lng, start.value);
        }
        if (sMarker) {
            const pos = sMarker.getLatLng();
            this.placePickedMarker('finish', pos.lat, pos.lng, finish.value);
        }
        this.resetMapHint();
    }

    resetMapHint() {
        const hint = document.getElementById('map-hint');
        hint.textContent = 'Pick a point on the map to set start or finish';
        hint.style.opacity = 1;
    }

    clearInput(id) {
        const input = document.getElementById(id);
        input.value = '';
        delete input.dataset.lat;
        delete input.dataset.lng;
        input.parentElement.querySelector('.clear-btn').style.display = 'none';
        this.hideSuggestions();
        if (id === 'start-location' && this.startMarker) {
            this.map.removeLayer(this.startMarker);
            this.startMarker = null;
        }
        if (id === 'finish-location' && this.finishMarker) {
            this.map.removeLayer(this.finishMarker);
            this.finishMarker = null;
        }
    }

    // ---------- Route calculation ----------

    async handleSubmit(event) {
        event.preventDefault();

        const startInput = document.getElementById('start-location');
        const finishInput = document.getElementById('finish-location');
        const startLocation = startInput.value.trim();
        const finishLocation = finishInput.value.trim();

        if (!startLocation || !finishLocation) {
            this.showError('Enter both a start and finish location, or pick them on the map.');
            return;
        }

        const payload = {
            start_location: startLocation,
            finish_location: finishLocation,
            forced_station_ids: this.forcedStationIds,
            initial_fuel: document.getElementById('initial-fuel').value
        };

        // If the user picked exact points on the map, send the coordinates so the
        // backend does not re-geocode the (possibly unaddressable) label text.
        if (startInput.dataset.lat && startInput.dataset.lng) {
            payload.start_lat = parseFloat(startInput.dataset.lat);
            payload.start_lng = parseFloat(startInput.dataset.lng);
        }
        if (finishInput.dataset.lat && finishInput.dataset.lng) {
            payload.finish_lat = parseFloat(finishInput.dataset.lat);
            payload.finish_lng = parseFloat(finishInput.dataset.lng);
        }

        this.setLoading(true);
        this.hideError();
        this.hideResults();
        this.showSkeleton();
        this.clearMap();

        try {
            const response = await fetch('/api/route/calculate/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this.getCSRFToken()
                },
                body: JSON.stringify(payload)
            });

            let data = null;
            try {
                data = await response.json();
            } catch (e) {
                // Non-JSON body (proxy/error page). Surface a readable message.
            }

            if (!response.ok) {
                const msg = (data && data.error)
                    ? data.error
                    : (response.status >= 500
                        ? 'Route service is temporarily unavailable. Please try again later.'
                        : `Request failed (HTTP ${response.status})`);
                throw new Error(msg);
            }

            if (!data || data.error) {
                throw new Error(data && data.error
                    ? data.error
                    : 'Route service is temporarily unavailable. Please try again later.');
            }

            this.currentData = data;
            this.displayResults(data);
            this.displayMap(data);

        } catch (error) {
            this.showError(error.message || 'Route service is temporarily unavailable. Please try again later.');
        } finally {
            this.setLoading(false);
            this.hideSkeleton();
        }
    }

    getCSRFToken() {
        const cookies = document.cookie.split(';');
        for (let cookie of cookies) {
            const [name, value] = cookie.trim().split('=');
            if (name === 'csrftoken') {
                return value;
            }
        }
        return '';
    }

    setLoading(loading) {
        document.getElementById('loading-overlay').style.display = loading ? 'flex' : 'none';
        const btn = document.getElementById('calculate-btn');
        const btnText = btn.querySelector('.btn-text');
        const btnLoading = btn.querySelector('.btn-loading');
        btn.disabled = loading;
        btnText.style.display = loading ? 'none' : 'inline';
        btnLoading.style.display = loading ? 'inline' : 'none';
    }

    showSkeleton() {
        const stopsList = document.getElementById('fuel-stops-list');
        stopsList.innerHTML = `
            <div class="skeleton-block"></div>
            <div class="skeleton-block"></div>
            <div class="skeleton-block"></div>
        `;
        const results = document.getElementById('results-section');
        results.style.display = 'block';
        results.querySelectorAll('.summary-value').forEach(el => {
            el.textContent = '...';
        });
    }

    hideSkeleton() {
        if (document.getElementById('error-section').style.display === 'block') {
            document.getElementById('results-section').style.display = 'none';
        }
    }

    showError(message) {
        const errorSection = document.getElementById('error-section');
        const errorMessage = document.getElementById('error-message');
        errorMessage.textContent = message;
        errorSection.style.display = 'block';
    }

    hideError() {
        document.getElementById('error-section').style.display = 'none';
    }

    hideResults() {
        document.getElementById('results-section').style.display = 'none';
    }

    displayResults(data) {
        const resultsSection = document.getElementById('results-section');
        const fuelStopsList = document.getElementById('fuel-stops-list');
        const suggestionsList = document.getElementById('suggestions-list');
        const warningBox = document.getElementById('warning-box');

        data.fuel_stops = data.fuel_stops || [];
        data.suggestions = data.suggestions || [];
        data.warnings = data.warnings || [];

        document.getElementById('total-distance').textContent = `${Math.round(data.total_distance || 0).toLocaleString()} mi`;
        document.getElementById('total-time').textContent = this.formatDuration(data.duration_seconds);
        document.getElementById('fuel-stops-count').textContent = String(data.fuel_stops.length);
        document.getElementById('total-cost').textContent = `$${(data.total_cost || 0).toFixed(2)}`;

        // Geocoding warnings
        if (data.warnings && data.warnings.length) {
            warningBox.innerHTML = data.warnings.map(w => `<div>${this.escapeHtml(w)}</div>`).join('');
            warningBox.style.display = 'block';
        } else {
            warningBox.style.display = 'none';
        }

        // Fuel stops
        const hasFeasibilityIssue = (data.warnings || []).some(w =>
            /exceeds|empty tank|not be possible|may not be/i.test(w)
        );
        if (data.fuel_stops.length === 0) {
            fuelStopsList.innerHTML = hasFeasibilityIssue
                ? '<p class="no-stops">No fuel stops could be added to the route.</p>'
                : '<p class="no-stops">No fuel stops needed - destination is within range (500 mi).</p>';
        } else {
            fuelStopsList.innerHTML = data.fuel_stops.map(stop => {
                const station = stop.station;
                const isForced = this.forcedStationIds.includes(station.opis_id);
                return `
                    <div class="fuel-stop-item">
                        <div class="fuel-stop-header">
                            <span class="fuel-stop-sequence">Stop ${stop.sequence}${isForced ? ' - added' : ''}</span>
                            <span class="fuel-stop-price">$${station.retail_price.toFixed(3)}/gal</span>
                        </div>
                        <div class="fuel-stop-name">${this.escapeHtml(station.name)}</div>
                        <div class="fuel-stop-address">${this.escapeHtml(station.city)}, ${this.escapeHtml(station.state)}</div>
                        <div class="fuel-stop-details">
                            <span>${Math.round(stop.distance_from_start).toLocaleString()} mi from start</span>
                            <span>${stop.gallons_needed.toFixed(2)} gal</span>
                            <span>$${stop.cost.toFixed(2)}</span>
                        </div>
                        ${isForced ? `
                            <button type="button" class="btn btn-small btn-danger suggestion-remove" data-opis="${station.opis_id}">
                                Remove from route
                            </button>
                        ` : ''}
                    </div>
                `;
            }).join('');

            fuelStopsList.querySelectorAll('.suggestion-remove').forEach(btn => {
                btn.addEventListener('click', () => this.removeForcedStation(parseInt(btn.dataset.opis, 10)));
            });
        }

        // Suggestions
        if (data.suggestions && data.suggestions.length) {
            suggestionsList.innerHTML = data.suggestions.map((sug, i) => {
                const station = sug.station;
                const alreadyForced = this.forcedStationIds.includes(station.opis_id);
                return `
                    <div class="suggestion-item-card">
                        <div class="suggestion-info">
                            <div class="suggestion-name">${String.fromCharCode(65 + i)}. ${this.escapeHtml(station.name)}</div>
                            <div class="suggestion-meta">${this.escapeHtml(station.city)}, ${this.escapeHtml(station.state)} - $${station.retail_price.toFixed(3)}/gal</div>
                            <div class="suggestion-meta">${sug.off_route_miles.toFixed(1)} mi off route, ${sug.detour_miles.toFixed(1)} mi / ${sug.detour_minutes} min detour, +$${sug.detour_cost.toFixed(2)}</div>
                        </div>
                        <button type="button" class="btn btn-small suggestion-add" data-opis="${station.opis_id}"
                            ${alreadyForced ? 'disabled' : ''}>
                            ${alreadyForced ? 'Added' : 'Add to route'}
                        </button>
                    </div>
                `;
            }).join('');

            suggestionsList.querySelectorAll('.suggestion-add').forEach(btn => {
                btn.addEventListener('click', () => this.addForcedStation(parseInt(btn.dataset.opis, 10)));
            });
        } else {
            suggestionsList.innerHTML = '<p class="no-stops">No nearby pumps found in the dataset.</p>';
        }

        resultsSection.style.display = 'block';
    }

    formatDuration(seconds) {
        if (!seconds && seconds !== 0) return '-';
        const hours = Math.floor(seconds / 3600);
        const minutes = Math.round((seconds % 3600) / 60);
        if (hours === 0) return `${minutes} min`;
        return `${hours} h ${minutes} min`;
    }

    addForcedStation(opisId) {
        if (!this.currentData) return;
        this.forcedStationIds.push(opisId);
        document.getElementById('calculate-btn').click();
    }

    removeForcedStation(opisId) {
        this.forcedStationIds = this.forcedStationIds.filter(id => id !== opisId);
        document.getElementById('calculate-btn').click();
    }

    // ---------- Map display ----------

    displayMap(data) {
        const { start_lat, start_lng, finish_lat, finish_lng, route_geometry, fuel_stops, suggestions } = data;

        if (route_geometry && route_geometry.coordinates) {
            const coords = route_geometry.coordinates.map(([lng, lat]) => [lat, lng]);
            const bounds = L.latLngBounds(coords);
            this.map.fitBounds(bounds, { padding: [50, 50] });

            this.routeLayer = L.geoJSON(route_geometry, {
                style: {
                    color: '#16a34a',
                    weight: 4,
                    opacity: 0.85
                }
            }).addTo(this.map);
        }        if (this.startMarker) {
            this.startMarker.setLatLng([start_lat, start_lng]);
        } else {
            this.startMarker = L.marker([start_lat, start_lng], {
                icon: L.divIcon({
                    className: 'custom-marker',
                    html: '<div class="fuel-marker start-marker">S</div>',
                    iconSize: [30, 30],
                    iconAnchor: [15, 15]
                })
            }).addTo(this.map);
        }
        this.startMarker.bindPopup(`<strong>Start</strong><br>${this.escapeHtml(data.start_location)}`);

        if (this.finishMarker) {
            this.finishMarker.setLatLng([finish_lat, finish_lng]);
        } else {
            this.finishMarker = L.marker([finish_lat, finish_lng], {
                icon: L.divIcon({
                    className: 'custom-marker',
                    html: '<div class="fuel-marker end-marker">F</div>',
                    iconSize: [30, 30],
                    iconAnchor: [15, 15]
                })
            }).addTo(this.map);
        }
        this.finishMarker.bindPopup(`<strong>Finish</strong><br>${this.escapeHtml(data.finish_location)}`);

        fuel_stops.forEach(stop => {
            const station = stop.station;
            if (station.latitude && station.longitude) {
                const marker = L.marker([station.latitude, station.longitude], {
                    icon: L.divIcon({
                        className: 'custom-marker',
                        html: `<div class="fuel-marker">${stop.sequence}</div>`,
                        iconSize: [30, 30],
                        iconAnchor: [15, 15]
                    })
                }).addTo(this.map);

                marker.bindPopup(`
                    <strong>Stop ${stop.sequence}: ${this.escapeHtml(station.name)}</strong><br>
                    ${this.escapeHtml(station.city)}, ${this.escapeHtml(station.state)}<br>
                    $${station.retail_price.toFixed(3)}/gal
                `);

                this.fuelStopMarkers.push(marker);
            }
        });

        if (suggestions) {
            suggestions.forEach((sug, i) => {
                const station = sug.station;
                if (station.latitude && station.longitude) {
                    const letter = String.fromCharCode(65 + i);
                    const marker = L.marker([station.latitude, station.longitude], {
                        icon: L.divIcon({
                            className: 'custom-marker',
                            html: `<div class="fuel-marker suggestion-marker">${letter}</div>`,
                            iconSize: [30, 30],
                            iconAnchor: [15, 15]
                        }),
                        zIndexOffset: 2000
                    }).addTo(this.map);

                    // Detour segment: closest point on the route -> this pump, in a
                    // contrasting color so the off-route detour is visible against
                    // the green main route.
                    if (sug.nearest_lat && sug.nearest_lng) {
                        const line = L.polyline([
                            [sug.nearest_lat, sug.nearest_lng],
                            [station.latitude, station.longitude]
                        ], {
                            color: '#f97316',
                            weight: 3,
                            opacity: 0.9,
                            dashArray: '6 4'
                        }).addTo(this.map);
                        this.detourLines.push(line);
                    }

                    marker.bindPopup(`
                        <strong>Nearby: ${this.escapeHtml(station.name)}</strong><br>
                        ${this.escapeHtml(station.city)}, ${this.escapeHtml(station.state)}<br>
                        $${station.retail_price.toFixed(3)}/gal<br>
                        ${sug.off_route_miles.toFixed(1)} mi off route
                    `);

                    this.fuelStopMarkers.push(marker);
                }
            });
        }
    }

    clearMap() {
        if (this.routeLayer) {
            this.map.removeLayer(this.routeLayer);
            this.routeLayer = null;
        }

        (this.detourLines || []).forEach(line => this.map.removeLayer(line));
        this.detourLines = [];

        this.fuelStopMarkers.forEach(marker => this.map.removeLayer(marker));
        this.fuelStopMarkers = [];
    }

    escapeHtml(str) {
        if (!str) return '';
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }
}

document.addEventListener('DOMContentLoaded', () => {
    new FuelRouteApp();
});
